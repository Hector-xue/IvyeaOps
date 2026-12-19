import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { URL } from "node:url";
import { configuredValue, getSetting, readDecryptedSettingsFile, settingsResponse } from "./config.mjs";
import { resolveDataDir } from "./sqlite.mjs";

export const CUSTOM_PREFIX = "custom:";
export const SURFACES = Object.freeze(["home", "market", "playbook"]);
export const TRANSPORTS = Object.freeze(["http", "sse"]);
export const AUTH_MODES = Object.freeze(["auto", "none", "query", "header", "bearer", "oauth"]);
export const CAPABILITIES = Object.freeze([
  "keyword_pipeline",
  "asin_pipeline",
  "home_asin_pulse",
  "home_keyword_pulse",
  "home_keyword_extends",
  "home_keyword_purchase_evidence",
  "home_category",
  "home_market_metrics",
  "home_keyword_trend_series",
  "home_product_trend_series",
  "home_market_sales_series",
]);
export const SURFACE_REQUIRES = Object.freeze({
  home: ["home_asin_pulse"],
  market: ["keyword_pipeline"],
  playbook: ["keyword_pipeline"],
});

const CAPABILITY_LABELS = Object.freeze({
  keyword_pipeline: "关键词采集",
  asin_pipeline: "ASIN 采集",
  home_asin_pulse: "ASIN 监控卡片",
  home_keyword_pulse: "关键词监控卡片",
  home_keyword_extends: "拓展词",
  home_keyword_purchase_evidence: "关键词购买佐证",
  home_category: "类目大盘",
  home_market_metrics: "大盘指标",
  home_keyword_trend_series: "关键词趋势",
  home_product_trend_series: "ASIN 销量趋势",
  home_market_sales_series: "市场销量走势",
});

export const BUILTINS = Object.freeze([
  Object.freeze({ id: "sorftime", label: "Sorftime", use: "市场调研、关键词、类目、评论", auth: "API Key", key: "sorftime_key", keys: [], agentServer: "sorftime", managed: true, relay: true, market: true, conn: "", agentNative: false, customId: "" }),
  Object.freeze({ id: "sellersprite", label: "卖家精灵", use: "选品与流量词", auth: "API Key", key: "sellersprite_key", keys: [], agentServer: "sellersprite", managed: true, relay: true, market: true, conn: "", agentNative: false, customId: "" }),
  Object.freeze({ id: "sif", label: "SIF", use: "关键词与流量补充数据", auth: "MCP 密钥", key: "sif_key", keys: [], agentServer: "sif_mcp", managed: true, relay: false, market: true, conn: "", agentNative: false, customId: "sif-mcp" }),
  Object.freeze({ id: "lingxing", label: "领星 ERP", use: "店铺、广告、利润数据（写操作另有开关）", auth: "OpenAPI 应用凭证", key: "", keys: ["lingxing_mcp_key"], agentServer: "lingxing", managed: false, relay: false, market: false, conn: "lingxing", agentNative: false, customId: "" }),
  Object.freeze({ id: "amazon", label: "亚马逊官方 API", use: "店铺订单、库存、广告（实时）", auth: "卖家授权", key: "", keys: [], agentServer: "", managed: false, relay: false, market: false, conn: "amazon", agentNative: true, customId: "" }),
]);

const AUTH_LABEL = Object.freeze({
  oauth: "账号登录授权",
  header: "请求头令牌",
  bearer: "访问令牌",
  query: "API Key",
  none: "不需要",
  auto: "API Key",
});

export class DataSourceError extends Error {
  constructor(status, detail) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

function asString(value) {
  return value === null || value === undefined ? "" : String(value);
}

function fullId(slug) {
  return `${CUSTOM_PREFIX}${slug}`;
}

function stripPrefix(value) {
  const text = asString(value).trim();
  return text.startsWith(CUSTOM_PREFIX) ? text.slice(CUSTOM_PREFIX.length) : text;
}

function readCustomRaw(dataDir) {
  const stored = getSetting("custom_data_sources", { dataDir });
  if (Array.isArray(stored)) return stored.filter((item) => item && typeof item === "object");
  const text = asString(stored).trim();
  if (!text) return [];
  try {
    const parsed = JSON.parse(text);
    return Array.isArray(parsed) ? parsed.filter((item) => item && typeof item === "object") : [];
  } catch {
    return [];
  }
}

function redactCustom(item) {
  const result = { ...item };
  const auth = item.auth && typeof item.auth === "object" ? { ...item.auth } : {};
  result.auth = {
    ...auth,
    value: "",
    value_set: Boolean(asString(auth.value).trim()),
  };
  const headers = item.headers && typeof item.headers === "object" && !Array.isArray(item.headers)
    ? item.headers
    : {};
  result.headers = Object.fromEntries(Object.keys(headers).map((key) => [key, ""]));
  result.headers_set = Object.keys(headers).filter((key) => Boolean(asString(headers[key]).trim())).sort();
  return result;
}

function customSources(dataDir) {
  return readCustomRaw(dataDir).map(redactCustom);
}

function readConnectionsState(dataDir) {
  try {
    const value = JSON.parse(readFileSync(join(resolveDataDir(dataDir), "connections_state.json"), "utf8"));
    return value && typeof value === "object" && !Array.isArray(value) ? value : {};
  } catch {
    return {};
  }
}

function mcpFile() {
  const home = process.env.IVYEA_HOME || join(homedir(), ".ivyea");
  return join(home, "mcp.json");
}

function agentServerNames() {
  try {
    const value = JSON.parse(readFileSync(mcpFile(), "utf8"));
    const servers = value?.mcpServers;
    if (!servers || typeof servers !== "object" || Array.isArray(servers)) return new Set();
    return new Set(Object.keys(servers));
  } catch {
    return new Set();
  }
}

function lingxingConfigured(dataDir) {
  const stored = readDecryptedSettingsFile(dataDir);
  const primary = [stored.lingxing_openapi_host || "https://openapi.lingxing.com", stored.lingxing_openapi_appid, stored.lingxing_openapi_secret];
  if (primary.every((value) => Boolean(asString(value).trim()))) return true;
  const raw = stored.lingxing_accounts;
  let extras = raw;
  if (typeof raw === "string" && raw.trim()) {
    try { extras = JSON.parse(raw); } catch { extras = []; }
  }
  if (!Array.isArray(extras)) return false;
  return extras.some((item) => item && item.enabled !== false &&
    Boolean(asString(item.host || "https://openapi.lingxing.com").trim()) &&
    Boolean(asString(item.appid).trim()) && Boolean(asString(item.secret).trim()));
}

function builtinConfigured(builtin, dataDir) {
  const keys = builtin.keys.length ? builtin.keys : (builtin.key ? [builtin.key] : []);
  if (keys.some((key) => configuredValue(key, { dataDir }))) return true;
  if (builtin.id === "lingxing" && lingxingConfigured(dataDir)) return true;
  return keys.length ? false : null;
}

function checkStatus(configured, check, pending = "") {
  if (pending === "login") return { status: "unset", status_label: "没登录授权" };
  if (pending === "expired") return { status: "bad", status_label: "登录已过期", detail: "到系统配置 → 数据源重新登录一次" };
  if (configured === false) return { status: "unset", status_label: "未配置" };
  if (check && check.ok !== undefined && check.ok !== null) {
    if (check.ok) return { status: "ok", status_label: "可用", checked_at: check.checked_at };
    return {
      status: "bad",
      status_label: asString(check.kind_label || check.summary || "检查没通过"),
      detail: asString(check.detail || ""),
      checked_at: check.checked_at,
    };
  }
  if (configured === null) return { status: "unknown", status_label: "还没检查过" };
  return { status: "set", status_label: "已填写，还没检查" };
}

function marketChecks(state) {
  const market = state.market && typeof state.market === "object" ? state.market : {};
  const extra = market.extra && typeof market.extra === "object" ? market.extra : {};
  const sources = Array.isArray(extra.sources) ? extra.sources : [];
  const result = new Map();
  for (const item of sources) {
    if (!item || typeof item !== "object") continue;
    const key = asString(item.key);
    if (key) result.set(key, { ...item, checked_at: market.checked_at });
  }
  return result;
}

function customConfigured(item) {
  const auth = item.auth && typeof item.auth === "object" ? item.auth : {};
  const mode = asString(auth.mode || "auto");
  if (mode === "oauth") return { configured: false, pending: "login" };
  if (mode === "none") return { configured: true, pending: "" };
  return { configured: Boolean(auth.value_set || item.headers_set), pending: "" };
}

function customUse(item) {
  const capabilities = item.capabilities && typeof item.capabilities === "object" ? Object.keys(item.capabilities) : [];
  const labels = capabilities.map((id) => CAPABILITY_LABELS[id] || id);
  if (!labels.length) return "自己接的 MCP 数据源（还没接上任何板块）";
  return labels.slice(0, 4).join("、") + (labels.length > 4 ? ` 等 ${labels.length} 项` : "");
}

export function listCustomSources({ dataDir = resolveDataDir() } = {}) {
  return customSources(dataDir);
}

export function listDataSources({ dataDir = resolveDataDir() } = {}) {
  return {
    sources: customSources(dataDir),
    capabilities: [...CAPABILITIES],
    surfaces: [...SURFACES],
    surface_requires: Object.fromEntries(Object.entries(SURFACE_REQUIRES).map(([key, value]) => [key, [...value]])),
    prefix: CUSTOM_PREFIX,
  };
}

export function configuredSources(surface = "market", { dataDir = resolveDataDir() } = {}) {
  if (!SURFACES.includes(surface)) throw new DataSourceError(400, "surface 只能是 market / playbook / home");
  const result = [];
  for (const builtin of BUILTINS.filter((item) => item.id === "sorftime" || item.id === "sellersprite")) {
    if (configuredValue(builtin.key, { dataDir })) result.push({ id: builtin.id, label: builtin.label, modes: ["keyword", "asin"] });
  }
  for (const item of customSources(dataDir)) {
    if (!(item.enabled !== false && Array.isArray(item.surfaces) && item.surfaces.includes(surface))) continue;
    const capabilities = item.capabilities && typeof item.capabilities === "object" ? new Set(Object.keys(item.capabilities)) : new Set();
    const modes = [];
    if (["home_market_metrics", "home_keyword_pulse"].some((capability) => capabilities.has(capability))) modes.push("keyword");
    if (capabilities.has("home_asin_pulse")) modes.push("asin");
    if (modes.length) result.push({ id: fullId(item.id), label: asString(item.name || item.id), modes });
  }
  return { sources: result };
}

export function catalog({ dataDir = resolveDataDir() } = {}) {
  const state = readConnectionsState(dataDir);
  const checks = marketChecks(state);
  const servers = agentServerNames();
  const relayOn = servers.has("ivyea-ops");
  const customs = customSources(dataDir);
  const wired = new Set(customs.filter((item) => item.enabled !== false).map((item) => asString(item.id)));
  const rows = [];

  for (const builtin of BUILTINS) {
    const configured = builtinConfigured(builtin, dataDir);
    const check = builtin.market ? checks.get(builtin.key) : (builtin.conn ? state[builtin.conn] : undefined);
    const direct = builtin.agentServer && servers.has(builtin.agentServer) && configured !== false ? builtin.agentServer : "";
    const relay = builtin.relay || (builtin.customId && wired.has(builtin.customId));
    rows.push({
      id: builtin.id,
      label: builtin.label,
      kind: "builtin",
      use: builtin.use,
      auth: builtin.auth,
      configured,
      enabled: true,
      ...checkStatus(configured, check),
      agent: {
        ivyea: direct ? `direct:${direct}` : (builtin.agentNative && configured !== false
          ? "native" : (relay && relayOn && configured ? "relay" : "none")),
        others: relay && configured ? "relay" : "none",
      },
    });
  }

  const merged = new Set(BUILTINS.map((item) => item.customId).filter(Boolean));
  for (const item of customs) {
    if (merged.has(asString(item.id))) continue;
    const id = fullId(asString(item.id));
    const enabled = item.enabled !== false;
    const { configured, pending } = customConfigured(item);
    const check = checks.get(id);
    const status = enabled ? checkStatus(configured, check, pending) : { status: "off", status_label: "已停用" };
    const usable = enabled && configured;
    rows.push({
      id,
      label: asString(item.name || item.id),
      kind: "custom",
      use: customUse(item),
      auth: AUTH_LABEL[asString(item.auth?.mode || "auto")] || "API Key",
      configured,
      enabled,
      ...status,
      agent: { ivyea: usable && relayOn ? "relay" : "none", others: usable ? "relay" : "none" },
    });
  }
  return rows;
}

function sendJson(response, status, payload, headers = {}) {
  if (response.writableEnded) return;
  const body = JSON.stringify(payload);
  response.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "content-length": Buffer.byteLength(body),
    "cache-control": "no-store",
    ...headers,
  });
  response.end(body);
}

const LOCAL_READ_PATHS = new Set([
  "/api/settings",
  "/api/connections/sources",
  "/api/data-sources",
  "/api/data-sources/configured",
]);

export async function handleReadRoute(request, response, pathname, { authService, dataDir = resolveDataDir() } = {}) {
  // Only the selected GET routes are migrated. Writes must continue to reach
  // FastAPI (or produce the explicit no-sidecar 503), never a local 405 shim.
  if (!LOCAL_READ_PATHS.has(pathname) || !authService || request.method !== "GET") return false;
  try {
    if (pathname === "/api/connections/sources") authService.principal(request);
    else authService.requireAdmin(request);
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    if (pathname === "/api/settings") {
      sendJson(response, 200, settingsResponse({ dataDir }));
    } else if (pathname === "/api/connections/sources") {
      sendJson(response, 200, { items: catalog({ dataDir }), checking: [] });
    } else if (pathname === "/api/data-sources") {
      sendJson(response, 200, listDataSources({ dataDir }));
    } else {
      sendJson(response, 200, configuredSources(url.searchParams.get("surface") || "market", { dataDir }));
    }
  } catch (error) {
    if (error instanceof DataSourceError || Number.isInteger(error?.status)) {
      sendJson(response, error.status, { detail: error.detail || error.message });
    } else {
      sendJson(response, 500, { detail: "Node 只读数据源服务内部错误" });
    }
  }
  return true;
}
