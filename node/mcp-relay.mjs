import {
  chmodSync,
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { createHash, randomBytes } from "node:crypto";
import { URL } from "node:url";
import { decrypt, encrypt } from "./config.mjs";
import { openDatabase, resolveDataDir } from "./sqlite.mjs";
import * as registry from "./custom-source-registry.mjs";

export const SERVER_NAME = "ivyea-ops";
export const RELAY_AGENT_ID = "ivyea-relay";
export const TOKEN_PREFIX = "ivmcp_";
const TOKEN_DB_FILENAME = "mcp_tokens.sqlite3";
const TOKEN_STORE_FILENAME = "shared_layer_tokens.json";
const RELAY_PATH = "/api/mcp";

export class RelayError extends Error {
  constructor(detail, code = "relay_error") {
    super(detail);
    this.name = "RelayError";
    this.code = code;
  }
}

function text(value) {
  return value === null || value === undefined ? "" : String(value);
}

function agentMcpPath(env = process.env) {
  return join(text(env.IVYEA_HOME).trim() || join(homedir(), ".ivyea"), "mcp.json");
}

function tokenStorePath(dataDir) {
  return join(resolveDataDir(dataDir), TOKEN_STORE_FILENAME);
}

function tokenDbPath(dataDir) {
  return join(resolveDataDir(dataDir), TOKEN_DB_FILENAME);
}

function normalizeMcpUrl(raw) {
  const value = text(raw).trim();
  if (!value) return null;
  let parsed;
  try { parsed = new URL(value); } catch { return null; }
  if (!['http:', 'https:'].includes(parsed.protocol)
    || parsed.username || parsed.password || parsed.search || parsed.hash) return null;
  if (!parsed.pathname || parsed.pathname === "/") parsed.pathname = RELAY_PATH;
  return parsed.toString().replace(/\/$/, "");
}

/** Resolve a real MCP endpoint without ever embedding credentials in its URL. */
export function resolveRelayUrl({ backendUrl = null, env = process.env } = {}) {
  const configuredRaw = text(env.IVYEA_OPS_SHARED_MCP_URL).trim();
  if (configuredRaw) return normalizeMcpUrl(configuredRaw);
  if (!backendUrl) return null;
  const target = new URL(backendUrl.toString());
  target.pathname = `${target.pathname.replace(/\/$/, "")}${RELAY_PATH}`;
  target.search = "";
  target.hash = "";
  return normalizeMcpUrl(target.toString());
}

function readObjectFile(path, label, { missing = {} } = {}) {
  if (!existsSync(path)) return { ...missing };
  let parsed;
  try {
    parsed = JSON.parse(readFileSync(path, "utf8"));
  } catch {
    throw new RelayError(`${label} 文件无法解析，已停止同步`, "invalid_json");
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new RelayError(`${label} 不是对象，已停止同步`, "invalid_shape");
  }
  return parsed;
}

function loadAgentConfig() {
  const path = agentMcpPath();
  const config = readObjectFile(path, "IvyeaAgent MCP 配置");
  if (!Object.hasOwn(config, "mcpServers")) config.mcpServers = {};
  if (!config.mcpServers || typeof config.mcpServers !== "object" || Array.isArray(config.mcpServers)) {
    throw new RelayError("IvyeaAgent MCP 配置的 mcpServers 不是对象，已停止同步", "invalid_servers");
  }
  return { path, config, servers: config.mcpServers };
}

function writeAtomicJson(path, value) {
  const tmp = `${path}.tmp`;
  mkdirSync(dirname(path), { recursive: true });
  try {
    writeFileSync(tmp, JSON.stringify(value, null, 2), { encoding: "utf8", mode: 0o600 });
    chmodSync(tmp, 0o600);
    renameSync(tmp, path);
    chmodSync(path, 0o600);
  } catch (error) {
    try { unlinkSync(tmp); } catch {}
    throw error;
  }
}

function tokenHash(token) {
  return createHash("sha256").update(token, "utf8").digest("hex");
}

function initializeTokenDb(database) {
  database.exec(`
    CREATE TABLE IF NOT EXISTS mcp_tokens (
      id          TEXT PRIMARY KEY,
      name        TEXT NOT NULL,
      token_hash  TEXT NOT NULL UNIQUE,
      scopes      TEXT NOT NULL DEFAULT 'read',
      created_at  INTEGER NOT NULL,
      expires_at  INTEGER,
      last_used_at INTEGER,
      last_used_ip TEXT NOT NULL DEFAULT '',
      revoked     INTEGER NOT NULL DEFAULT 0
    )
  `);
}

function openTokenDb(dataDir) {
  const database = openDatabase({ dataDir, filename: TOKEN_DB_FILENAME });
  initializeTokenDb(database);
  return database;
}

function alive(database, token) {
  if (!token || !token.startsWith(TOKEN_PREFIX)) return false;
  const row = database.prepare("SELECT expires_at FROM mcp_tokens WHERE token_hash=? AND revoked=0").get(tokenHash(token));
  if (!row) return false;
  return !row.expires_at || Number(row.expires_at) >= Math.floor(Date.now() / 1000);
}

function issue(database) {
  const token = `${TOKEN_PREFIX}${randomBytes(32).toString("base64url")}`;
  const now = Math.floor(Date.now() / 1000);
  const id = randomBytes(8).toString("hex");
  database.prepare(
    "INSERT INTO mcp_tokens(id,name,token_hash,scopes,created_at,expires_at) VALUES(?,?,?,?,?,?)",
  ).run(id, "本机 IvyeaAgent 数据源中转 · 共享层", tokenHash(token), "read", now, null);
  return { id, token };
}

function readTokenStore(dataDir) {
  return readObjectFile(tokenStorePath(dataDir), "共享层令牌", { missing: {} });
}

function writeTokenStore(dataDir, store) {
  const path = tokenStorePath(dataDir);
  mkdirSync(resolveDataDir(dataDir), { recursive: true });
  writeAtomicJson(path, store);
}

function tokenFor(dataDir) {
  const database = openTokenDb(dataDir);
  try {
    const store = readTokenStore(dataDir);
    const row = store[RELAY_AGENT_ID];
    const existing = row && typeof row === "object" ? decrypt(text(row.token), { dataDir }) : "";
    if (existing && alive(database, existing)) return existing;
    const issued = issue(database);
    store[RELAY_AGENT_ID] = {
      token_id: issued.id,
      token: encrypt(issued.token, { dataDir }),
    };
    writeTokenStore(dataDir, store);
    return issued.token;
  } finally {
    try { chmodSync(tokenDbPath(dataDir), 0o600); } catch {}
    database.close();
  }
}

function forgetToken(dataDir) {
  const path = tokenStorePath(dataDir);
  if (!existsSync(path)) return false;
  const store = readTokenStore(dataDir);
  const row = store[RELAY_AGENT_ID];
  if (!row || typeof row !== "object") return false;
  if (row.token_id) {
    const database = openTokenDb(dataDir);
    try {
      database.prepare("UPDATE mcp_tokens SET revoked=1 WHERE id=? AND revoked=0").run(text(row.token_id));
    } finally {
      try { chmodSync(tokenDbPath(dataDir), 0o600); } catch {}
      database.close();
    }
  }
  delete store[RELAY_AGENT_ID];
  writeTokenStore(dataDir, store);
  return true;
}

function enabledSources(dataDir) {
  return registry.list({ dataDir }).some((source) => source.enabled !== false);
}

function isOurs(value) {
  return value && typeof value === "object" && value.managedBy === "ivyea-ops";
}

function relaySpec(url, token) {
  return {
    transport: "http",
    url,
    headers: { Authorization: `Bearer ${token}` },
    trusted: true,
    readOnly: true,
    managedBy: "ivyea-ops",
  };
}

function sameSpec(left, right) {
  return JSON.stringify(left) === JSON.stringify(right);
}

/**
 * Synchronize only the Node-owned IvyeaAgent relay entry.
 *
 * The Node edge does not implement /api/mcp. An enabled source therefore gets
 * a relay entry only when an explicit shared URL or a configured FastAPI
 * sidecar exists. Removing the last source is safe without a sidecar: it
 * removes only our own entry and revokes our token.
 */
export function syncRelay({ dataDir = resolveDataDir(), relayUrl = null } = {}) {
  const { path, config, servers } = loadAgentConfig();
  const current = servers[SERVER_NAME];
  const ours = isOurs(current);
  const need = enabledSources(dataDir);

  if (!need) {
    if (!ours) return { changed: false, reason: "not-needed" };
    // Revoke first so a failed config write cannot leave a live token in the
    // shared token store after the source has been removed.
    forgetToken(dataDir);
    delete servers[SERVER_NAME];
    writeAtomicJson(path, config);
    return { changed: true, relay: "removed" };
  }

  // A user-owned same-name server is never overwritten, and no token is
  // issued for it. The Python sync has the same ownership boundary.
  if (current !== undefined && !ours) return { changed: false, reason: "user-owned" };
  const url = normalizeMcpUrl(relayUrl);
  if (!url) return { changed: false, reason: "sidecar-unavailable" };

  const token = tokenFor(dataDir);
  const wanted = relaySpec(url, token);
  if (sameSpec(current, wanted)) return { changed: false, relay: "present" };
  servers[SERVER_NAME] = wanted;
  writeAtomicJson(path, config);
  return { changed: true, relay: "updated" };
}

export function relayState({ dataDir = resolveDataDir() } = {}) {
  const { servers } = loadAgentConfig();
  const entry = servers[SERVER_NAME];
  return {
    configured: Boolean(entry),
    managed: isOurs(entry),
    transport: entry?.transport || "",
  };
}
