import { createHash, randomBytes } from "node:crypto";
import { chmodSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { decrypt, encrypt } from "./config.mjs";
import { resolveDataDir } from "./sqlite.mjs";

const PENDING_TTL_MS = 15 * 60 * 1000;
const REFRESH_SKEW_SECONDS = 90;
const SECRET_FIELDS = ["access_token", "refresh_token", "client_secret"];
const pending = new Map();

export class OAuthError extends Error {
  constructor(detail) {
    super(detail);
    this.name = "OAuthError";
  }
}

function text(value) {
  return value === null || value === undefined ? "" : String(value);
}

function oauthPath(dataDir) {
  return join(resolveDataDir(dataDir), "mcp_oauth.json");
}

function cryptRecord(record, fn, dataDir) {
  const result = { ...record };
  for (const field of SECRET_FIELDS) if (typeof result[field] === "string" && result[field]) result[field] = fn(result[field], { dataDir });
  return result;
}

function load(dataDir) {
  let raw;
  try { raw = JSON.parse(readFileSync(oauthPath(dataDir), "utf8")); } catch { raw = {}; }
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) raw = {};
  const tokens = raw.tokens && typeof raw.tokens === "object" ? raw.tokens : {};
  const clients = raw.clients && typeof raw.clients === "object" ? raw.clients : {};
  return {
    tokens: Object.fromEntries(Object.entries(tokens).filter(([, value]) => value && typeof value === "object").map(([key, value]) => [key, cryptRecord(value, decrypt, dataDir)])),
    clients: Object.fromEntries(Object.entries(clients).filter(([, value]) => value && typeof value === "object").map(([key, value]) => [key, cryptRecord(value, decrypt, dataDir)])),
  };
}

function save(data, dataDir) {
  const path = oauthPath(dataDir);
  mkdirSync(resolveDataDir(dataDir), { recursive: true });
  const onDisk = {
    tokens: Object.fromEntries(Object.entries(data.tokens || {}).map(([key, value]) => [key, cryptRecord(value, encrypt, dataDir)])),
    clients: Object.fromEntries(Object.entries(data.clients || {}).map(([key, value]) => [key, cryptRecord(value, encrypt, dataDir)])),
  };
  const temp = `${path}.tmp`;
  writeFileSync(temp, JSON.stringify(onDisk, null, 2), "utf8");
  try { chmodSync(temp, 0o600); } catch {}
  renameSync(temp, path);
}

export function resourceKey(url) {
  const value = new URL(text(url).trim());
  value.protocol = value.protocol.toLowerCase();
  value.hostname = value.hostname.toLowerCase();
  value.username = "";
  value.password = "";
  value.search = "";
  value.hash = "";
  value.pathname = value.pathname.replace(/\/+$/, "") || "/";
  return value.toString();
}

function requireHttps(value, what) {
  let parsed;
  try { parsed = new URL(text(value)); } catch { parsed = null; }
  if (!parsed || parsed.protocol !== "https:" || !parsed.hostname) {
    throw new OAuthError(`对方给的${what}不是 https 地址（${text(value).slice(0, 80) || "空"}），不安全，已停止登录`);
  }
  return parsed.toString();
}

function wellKnown(base, name, insert) {
  const value = new URL(base);
  const path = value.pathname.replace(/\/+$/, "");
  value.pathname = insert ? `/.well-known/${name}${path}` : `${path}/.well-known/${name}`;
  value.search = "";
  value.hash = "";
  return value.toString();
}

async function fetchWithTimeout(url, options = {}, timeoutMs = 20_000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal, redirect: "error" });
  } catch (error) {
    if (error instanceof OAuthError) throw error;
    throw new OAuthError(`连不上 OAuth 服务：${error?.name === "AbortError" ? "请求超时" : text(error?.message || error)}`);
  } finally {
    clearTimeout(timer);
  }
}

async function jsonResponse(response, label, { success = (status) => status === 200 } = {}) {
  if (!response || !success(response.status)) return null;
  try {
    const value = await response.json();
    return value && typeof value === "object" && !Array.isArray(value) ? value : null;
  } catch {
    throw new OAuthError(`${label}响应不是 JSON`);
  }
}

async function getJson(url, label) {
  try {
    return await jsonResponse(await fetchWithTimeout(requireHttps(url, label), { headers: { accept: "application/json" } }), label);
  } catch (error) {
    if (error instanceof OAuthError) return null;
    return null;
  }
}

async function discover(url) {
  const endpoint = requireHttps(url, "OAuth 端点");
  let initial;
  try {
    initial = await fetchWithTimeout(endpoint, {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json, text/event-stream" },
      body: JSON.stringify({
        jsonrpc: "2.0", id: 0, method: "initialize",
        params: { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "IvyeaOps", version: "1.0" } },
      }),
    });
  } catch (error) {
    if (error instanceof OAuthError) throw error;
    throw new OAuthError(`连不上端点：${text(error.message || error)}`);
  }
  const authenticate = initial.headers.get("www-authenticate") || "";
  const match = /resource_metadata="?([^",\s]+)"?/i.exec(authenticate);
  const candidates = [];
  if (match) candidates.push(requireHttps(match[1], "资源元数据地址"));
  candidates.push(wellKnown(endpoint, "oauth-protected-resource", true), wellKnown(endpoint, "oauth-protected-resource", false));
  let resourceMeta = null;
  for (const candidate of candidates) {
    resourceMeta = await getJson(candidate, "资源元数据");
    if (resourceMeta?.authorization_servers?.length) break;
    resourceMeta = null;
  }
  if (initial.status < 400 && !match) throw new OAuthError("这个端点不需要登录，直接点「自动配置」就行");
  if (!resourceMeta) throw new OAuthError("对方没有公布 OAuth 授权信息（找不到受保护资源元数据），这个源只能用密钥接");
  const issuer = requireHttps(resourceMeta.authorization_servers[0], "授权服务器地址");
  let serverMeta = null;
  for (const candidate of [
    wellKnown(issuer, "oauth-authorization-server", true),
    wellKnown(issuer, "oauth-authorization-server", false),
    wellKnown(issuer, "openid-configuration", true),
    wellKnown(issuer, "openid-configuration", false),
  ]) {
    serverMeta = await getJson(candidate, "授权服务器元数据");
    if (serverMeta?.authorization_endpoint && serverMeta?.token_endpoint) break;
    serverMeta = null;
  }
  if (!serverMeta) throw new OAuthError(`读不到授权服务器 ${issuer} 的元数据`);
  requireHttps(serverMeta.authorization_endpoint, "授权页地址");
  requireHttps(serverMeta.token_endpoint, "令牌地址");
  if (serverMeta.registration_endpoint) requireHttps(serverMeta.registration_endpoint, "客户端注册地址");
  const methods = serverMeta.code_challenge_methods_supported;
  if (Array.isArray(methods) && methods.length && !methods.includes("S256")) throw new OAuthError("对方的授权服务器不支持 PKCE S256，没法安全登录");
  const scopes = (resourceMeta.scopes_supported || serverMeta.scopes_supported || []).filter((scope) => typeof scope === "string");
  return { resource: text(resourceMeta.resource || endpoint), issuer, scopes, serverMeta };
}

async function clientFor(info, redirectUri, dataDir) {
  const key = `${info.issuer}|${redirectUri}`;
  const cached = load(dataDir).clients[key];
  if (cached?.client_id) return cached;
  const registration = info.serverMeta.registration_endpoint;
  if (!registration) throw new OAuthError("对方不支持自动注册客户端（没有 registration_endpoint），暂时接不了");
  const response = await fetchWithTimeout(requireHttps(registration, "客户端注册地址"), {
    method: "POST",
    headers: { "content-type": "application/json", accept: "application/json" },
    body: JSON.stringify({
      client_name: "IvyeaOps", redirect_uris: [redirectUri], grant_types: ["authorization_code", "refresh_token"],
      response_types: ["code"], token_endpoint_auth_method: "none",
    }),
  });
  const body = await jsonResponse(response, "注册客户端", { success: (status) => status >= 200 && status < 300 });
  if (!body?.client_id) throw new OAuthError(`注册客户端被拒（HTTP ${response.status}）`);
  const client = {
    client_id: body.client_id, client_secret: body.client_secret || "",
    auth_method: body.token_endpoint_auth_method || "none", registered_at: Date.now() / 1000,
  };
  const data = load(dataDir);
  data.clients[key] = client;
  save(data, dataDir);
  return client;
}

function pkce() {
  const verifier = randomBytes(64).toString("base64url").slice(0, 96);
  const challenge = createHash("sha256").update(verifier).digest("base64url");
  return { verifier, challenge };
}

export async function oauthStart(url, redirectUri, user, { dataDir = resolveDataDir() } = {}) {
  if (!text(url).trim().toLowerCase().startsWith("https://")) throw new OAuthError("OAuth 登录只支持 https 端点");
  const info = await discover(url);
  const client = await clientFor(info, redirectUri, dataDir);
  const { verifier, challenge } = pkce();
  const state = randomBytes(24).toString("base64url");
  const query = new URLSearchParams({
    response_type: "code", client_id: client.client_id, redirect_uri: redirectUri,
    code_challenge: challenge, code_challenge_method: "S256", state, resource: info.resource,
  });
  if (info.scopes.length) query.set("scope", info.scopes.join(" "));
  pending.set(state, {
    url: text(url).trim(), verifier, redirectUri, user: text(user), client,
    tokenEndpoint: info.serverMeta.token_endpoint, resource: info.resource, issuer: info.issuer,
    at: Date.now(), revocationEndpoint: info.serverMeta.revocation_endpoint || "",
  });
  for (const [key, value] of pending) if (Date.now() - value.at > PENDING_TTL_MS) pending.delete(key);
  return { authorize_url: `${requireHttps(info.serverMeta.authorization_endpoint, "授权页地址")}?${query}`, state, issuer: info.issuer };
}

async function tokenRequest(endpoint, form, client) {
  const values = new URLSearchParams({ ...form, client_id: client.client_id });
  let headers = { "content-type": "application/x-www-form-urlencoded", accept: "application/json" };
  if (client.client_secret && client.auth_method === "client_secret_basic") {
    headers = { ...headers, authorization: `Basic ${Buffer.from(`${client.client_id}:${client.client_secret}`).toString("base64")}` };
    values.delete("client_id");
  } else if (client.client_secret) values.set("client_secret", client.client_secret);
  const response = await fetchWithTimeout(requireHttps(endpoint, "令牌地址"), { method: "POST", headers, body: values });
  let body = {};
  try { body = await response.json(); } catch {}
  if (!response.ok || !body.access_token) {
    const why = body.error_description || body.error || `HTTP ${response.status}`;
    throw new OAuthError(`换令牌被拒（HTTP ${response.status}）：${text(why).slice(0, 200)}`);
  }
  return body;
}

function storeToken(key, body, meta, dataDir, old = {}) {
  const expires = body.expires_in ? Date.now() / 1000 + Number(body.expires_in) : 0;
  const data = load(dataDir);
  data.tokens[key] = {
    ...meta,
    access_token: body.access_token,
    refresh_token: body.refresh_token || old.refresh_token || "",
    token_type: body.token_type || "Bearer",
    scope: body.scope || old.scope || "",
    expires_at: Number.isFinite(expires) ? expires : 0,
    updated_at: Date.now() / 1000,
  };
  save(data, dataDir);
}

export async function oauthFinish(state, code, user, { dataDir = resolveDataDir() } = {}) {
  const record = pending.get(text(state));
  pending.delete(text(state));
  if (!record || Date.now() - record.at > PENDING_TTL_MS) throw new OAuthError("登录链接已过期或已经用过，请回到数据源页面重新点登录");
  if (record.user && text(user) && record.user !== text(user)) throw new OAuthError("发起登录的不是当前用户，已拒绝");
  if (!text(code)) throw new OAuthError("授权页没有返回 code（可能点了拒绝）");
  const body = await tokenRequest(record.tokenEndpoint, {
    grant_type: "authorization_code", code: text(code), redirect_uri: record.redirectUri,
    code_verifier: record.verifier, resource: record.resource,
  }, record.client);
  storeToken(resourceKey(record.url), body, {
    client_id: record.client.client_id, client_secret: record.client.client_secret || "",
    auth_method: record.client.auth_method || "none", token_endpoint: record.tokenEndpoint,
    resource: record.resource, issuer: record.issuer, revocation_endpoint: record.revocationEndpoint,
  }, dataDir);
  return { ok: true, url: record.url };
}

export function oauthStatus(url, { dataDir = resolveDataDir() } = {}) {
  let key;
  try { key = resourceKey(url); } catch { return { connected: false }; }
  const record = load(dataDir).tokens[key];
  if (!record?.access_token) return { connected: false };
  const expiresAt = Number(record.expires_at || 0);
  return {
    connected: true,
    issuer: text(record.issuer),
    scope: text(record.scope),
    expires_at: expiresAt,
    can_refresh: Boolean(record.refresh_token),
    expired: Boolean(expiresAt && expiresAt < Date.now() / 1000 && !record.refresh_token),
  };
}

export function oauthLogout(url, { dataDir = resolveDataDir() } = {}) {
  let key;
  try { key = resourceKey(url); } catch { return false; }
  const data = load(dataDir);
  if (!Object.hasOwn(data.tokens, key)) return false;
  delete data.tokens[key];
  save(data, dataDir);
  return true;
}

export async function oauthAccessToken(url, { dataDir = resolveDataDir() } = {}) {
  const key = resourceKey(url);
  const data = load(dataDir);
  const record = data.tokens[key];
  if (!record?.access_token) throw new OAuthError("这个数据源要先登录：到「系统配置 → 自定义数据源」点「登录授权」");
  const expiresAt = Number(record.expires_at || 0);
  if (!expiresAt || expiresAt - REFRESH_SKEW_SECONDS > Date.now() / 1000) return record.access_token;
  if (!record.refresh_token) throw new OAuthError("登录已过期：到「系统配置 → 自定义数据源」重新登录");
  try {
    const body = await tokenRequest(record.token_endpoint, { grant_type: "refresh_token", refresh_token: record.refresh_token, resource: record.resource || url }, {
      client_id: record.client_id, client_secret: record.client_secret || "", auth_method: record.auth_method || "none",
    });
    storeToken(key, body, record, dataDir, record);
    return body.access_token;
  } catch (error) {
    throw new OAuthError(`登录已过期且自动续期失败（${text(error.message || error)}）：到「系统配置 → 自定义数据源」重新登录`);
  }
}

export function pendingCount() {
  return pending.size;
}
