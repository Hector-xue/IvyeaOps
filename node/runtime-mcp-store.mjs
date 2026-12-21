import { openDatabase, transaction } from "./sqlite.mjs";

export const MCP_DB_FILENAME = "ivyea_mcp.sqlite3";
export const MCP_SCHEMA_VERSION = 1;

function safeId(value, fallback = "") {
  const text = String(value || "").trim();
  return text && text.length <= 200 ? text : fallback;
}

function encode(value, fallback = {}, field = "json") {
  const normalized = value === undefined || value === null ? fallback : value;
  try {
    const text = JSON.stringify(normalized);
    if (!text) throw new Error("empty JSON");
    return text;
  } catch (error) {
    throw new McpStoreCorruptionError(`unable to serialize ${field}`, { cause: error });
  }
}

function decode(value, fallback = {}, field = "json") {
  if (value === null || value === undefined || String(value) === "") return fallback;
  try {
    const parsed = JSON.parse(String(value));
    return parsed === null ? fallback : parsed;
  } catch (error) {
    throw new McpStoreCorruptionError(`invalid ${field}`, { cause: error });
  }
}

function rowTool(row) {
  if (!row) return null;
  return {
    name: String(row.name),
    schema_version: Number(row.schema_version || 0),
    status: String(row.status || "active"),
    metadata: decode(row.metadata_json, {}, "mcp_tools.metadata_json"),
    created: Number(row.created_at || 0),
    updated: Number(row.updated_at || 0),
  };
}

function rowCall(row) {
  if (!row) return null;
  return {
    idempotency_key: String(row.idempotency_key),
    principal: String(row.principal_key || ""),
    tool: String(row.tool_name || ""),
    arguments_hash: String(row.arguments_hash || ""),
    status: String(row.status || "running"),
    attempt: Number(row.attempt || 0),
    result: decode(row.result_json, null, "mcp_calls.result_json"),
    error: decode(row.error_json, null, "mcp_calls.error_json"),
    created: Number(row.created_at || 0),
    updated: Number(row.updated_at || 0),
  };
}

export class McpStoreError extends Error {
  constructor(message, code = "mcp_store_error", status = 503, options = {}) {
    super(message, options);
    this.name = "McpStoreError";
    this.code = code;
    this.status = status;
  }
}

export class McpStoreCorruptionError extends McpStoreError {
  constructor(message, options = {}) {
    super(message, "mcp_store_corrupt", 503, options);
    this.name = "McpStoreCorruptionError";
  }
}

export class McpStoreSchemaError extends McpStoreError {
  constructor(message, options = {}) {
    super(message, "mcp_store_schema_unsupported", 503, options);
    this.name = "McpStoreSchemaError";
  }
}

export class McpStore {
  constructor({ dataDir, filename = MCP_DB_FILENAME } = {}) {
    this.dataDir = dataDir;
    this.filename = filename;
    this.db = null;
  }

  _database() {
    if (this.db) return this.db;
    let db;
    try {
      db = openDatabase({ dataDir: this.dataDir, filename: this.filename });
      const integrity = db.prepare("PRAGMA integrity_check").get();
      if (String(integrity?.integrity_check || "").toLowerCase() !== "ok") {
        throw new McpStoreCorruptionError("MCP database integrity check failed");
      }
      const userVersion = Number(db.prepare("PRAGMA user_version").get()?.user_version || 0);
      if (userVersion > MCP_SCHEMA_VERSION) {
        throw new McpStoreSchemaError(`MCP database schema ${userVersion} is newer than ${MCP_SCHEMA_VERSION}`);
      }
      db.exec(`
        CREATE TABLE IF NOT EXISTS mcp_meta (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS mcp_tools (
          name TEXT PRIMARY KEY,
          schema_version INTEGER NOT NULL,
          status TEXT NOT NULL DEFAULT 'active',
          metadata_json TEXT NOT NULL,
          created_at INTEGER NOT NULL,
          updated_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS mcp_calls (
          idempotency_key TEXT NOT NULL,
          principal_key TEXT NOT NULL,
          tool_name TEXT NOT NULL,
          arguments_hash TEXT NOT NULL,
          status TEXT NOT NULL,
          attempt INTEGER NOT NULL DEFAULT 1,
          result_json TEXT,
          error_json TEXT,
          created_at INTEGER NOT NULL,
          updated_at INTEGER NOT NULL,
          PRIMARY KEY (idempotency_key, principal_key)
        );
        CREATE TABLE IF NOT EXISTS mcp_audit (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          created_at INTEGER NOT NULL,
          principal_key TEXT NOT NULL DEFAULT '',
          session_id TEXT NOT NULL DEFAULT '',
          task_id TEXT NOT NULL DEFAULT '',
          tool_name TEXT NOT NULL DEFAULT '',
          action TEXT NOT NULL,
          status TEXT NOT NULL,
          detail_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS mcp_calls_tool_idx ON mcp_calls(tool_name, updated_at DESC);
        CREATE INDEX IF NOT EXISTS mcp_audit_session_idx ON mcp_audit(session_id, id DESC);
        CREATE INDEX IF NOT EXISTS mcp_audit_principal_idx ON mcp_audit(principal_key, id DESC);
      `);
      const schemaRow = db.prepare("SELECT value FROM mcp_meta WHERE key='schema_version'").get();
      const storedVersion = Number(schemaRow?.value || 0);
      if (storedVersion > MCP_SCHEMA_VERSION) {
        throw new McpStoreSchemaError(`MCP catalog schema ${storedVersion} is newer than ${MCP_SCHEMA_VERSION}`);
      }
      db.prepare("INSERT OR REPLACE INTO mcp_meta (key, value) VALUES ('schema_version', ?)").run(String(MCP_SCHEMA_VERSION));
      db.exec(`PRAGMA user_version = ${MCP_SCHEMA_VERSION}`);
      this.db = db;
      return db;
    } catch (error) {
      try { db?.close(); } catch {}
      if (error instanceof McpStoreError) throw error;
      throw new McpStoreCorruptionError("unable to open MCP database", { cause: error });
    }
  }

  close() {
    if (this.db) {
      this.db.close();
      this.db = null;
    }
  }

  status() {
    const db = this._database();
    return {
      filename: this.filename,
      schema_version: MCP_SCHEMA_VERSION,
      tools: Number(db.prepare("SELECT COUNT(*) AS count FROM mcp_tools").get()?.count || 0),
      calls: Number(db.prepare("SELECT COUNT(*) AS count FROM mcp_calls").get()?.count || 0),
      audit_events: Number(db.prepare("SELECT COUNT(*) AS count FROM mcp_audit").get()?.count || 0),
    };
  }

  upsertTool({ name, schemaVersion = MCP_SCHEMA_VERSION, status = "active", metadata = {} } = {}) {
    const key = safeId(name);
    if (!key) throw new McpStoreError("invalid MCP tool name", "invalid_tool", 422);
    const version = Number(schemaVersion);
    if (!Number.isInteger(version) || version !== MCP_SCHEMA_VERSION) {
      throw new McpStoreSchemaError(`unsupported MCP tool schema ${version}`);
    }
    const now = Date.now();
    const db = this._database();
    transaction(db, () => {
      db.prepare(`
        INSERT INTO mcp_tools (name, schema_version, status, metadata_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(name) DO UPDATE SET schema_version=excluded.schema_version,
          status=excluded.status, metadata_json=excluded.metadata_json, updated_at=excluded.updated_at
      `).run(key, version, String(status || "active"), encode(metadata, {}, "mcp_tools.metadata_json"), now, now);
    });
    return this.getTool(key);
  }

  getTool(name) {
    const key = safeId(name);
    if (!key) return null;
    return rowTool(this._database().prepare("SELECT * FROM mcp_tools WHERE name=?").get(key));
  }

  listTools() {
    return this._database().prepare("SELECT * FROM mcp_tools ORDER BY name ASC").all().map(rowTool);
  }

  beginCall({ idempotencyKey, principal = "", toolName, argumentsHash, retry = false } = {}) {
    const key = safeId(idempotencyKey);
    const principalKey = safeId(principal, "anonymous");
    const tool = safeId(toolName);
    const hash = safeId(argumentsHash);
    if (!key || !tool || !hash) throw new McpStoreError("invalid MCP idempotency input", "invalid_idempotency", 422);
    const db = this._database();
    const now = Date.now();
    return transaction(db, () => {
      const existing = db.prepare("SELECT * FROM mcp_calls WHERE idempotency_key=? AND principal_key=?").get(key, principalKey);
      if (existing) {
        const call = rowCall(existing);
        if (call.tool !== tool || call.arguments_hash !== hash) {
          throw new McpStoreError("idempotency key was already used for a different call", "idempotency_conflict", 409);
        }
        if (call.status === "completed") return { state: "replay", call };
        if (call.status === "running") return { state: "duplicate", call };
        if (call.status === "failed" && retry && call.attempt < 2) {
          db.prepare("UPDATE mcp_calls SET status='running', attempt=attempt+1, error_json=NULL, updated_at=? WHERE idempotency_key=? AND principal_key=?")
            .run(now, key, principalKey);
          return { state: "retry", call: rowCall(db.prepare("SELECT * FROM mcp_calls WHERE idempotency_key=? AND principal_key=?").get(key, principalKey)) };
        }
        return { state: "retry_denied", call };
      }
      db.prepare(`
        INSERT INTO mcp_calls (idempotency_key, principal_key, tool_name, arguments_hash, status, attempt, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'running', 1, ?, ?)
      `).run(key, principalKey, tool, hash, now, now);
      return { state: "started", call: rowCall(db.prepare("SELECT * FROM mcp_calls WHERE idempotency_key=? AND principal_key=?").get(key, principalKey)) };
    });
  }

  finishCall({ idempotencyKey, principal = "", status, result = null, error = null } = {}) {
    const key = safeId(idempotencyKey);
    const principalKey = safeId(principal, "anonymous");
    if (!key) return null;
    const normalized = String(status || "failed");
    if (!["completed", "failed"].includes(normalized)) throw new McpStoreError("invalid MCP call status", "invalid_call_status", 422);
    const db = this._database();
    db.prepare(`
      UPDATE mcp_calls SET status=?, result_json=?, error_json=?, updated_at=?
      WHERE idempotency_key=? AND principal_key=?
    `).run(normalized, result === null ? null : encode(result, null, "mcp_calls.result_json"), error === null ? null : encode(error, null, "mcp_calls.error_json"), Date.now(), key, principalKey);
    return rowCall(db.prepare("SELECT * FROM mcp_calls WHERE idempotency_key=? AND principal_key=?").get(key, principalKey));
  }

  getCall({ idempotencyKey, principal = "" } = {}) {
    const key = safeId(idempotencyKey);
    const principalKey = safeId(principal, "anonymous");
    if (!key) return null;
    return rowCall(this._database().prepare("SELECT * FROM mcp_calls WHERE idempotency_key=? AND principal_key=?").get(key, principalKey));
  }

  appendAudit({ principal = "", sessionId = "", taskId = "", toolName = "", action = "call", status = "ok", detail = {} } = {}) {
    const db = this._database();
    const row = db.prepare(`
      INSERT INTO mcp_audit (created_at, principal_key, session_id, task_id, tool_name, action, status, detail_json)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    `).run(Date.now(), safeId(principal, "anonymous"), safeId(sessionId), safeId(taskId), safeId(toolName), String(action || "call"), String(status || "ok"), encode(detail, {}, "mcp_audit.detail_json"));
    return { id: Number(row.lastInsertRowid), created: Date.now(), action: String(action || "call"), status: String(status || "ok") };
  }

  listAudit({ principal = "", sessionId = "", limit = 100 } = {}) {
    const db = this._database();
    const safeLimit = Math.max(1, Math.min(Number.parseInt(limit, 10) || 100, 500));
    const clauses = [];
    const params = [];
    if (principal) {
      clauses.push("principal_key=?");
      params.push(safeId(principal));
    }
    if (sessionId) {
      clauses.push("session_id=?");
      params.push(safeId(sessionId));
    }
    const where = clauses.length ? ` WHERE ${clauses.join(" AND ")}` : "";
    const rows = db.prepare(`SELECT * FROM mcp_audit${where} ORDER BY id DESC LIMIT ?`).all(...params, safeLimit);
    return rows.map((row) => ({
      id: Number(row.id), created: Number(row.created_at || 0), principal: String(row.principal_key || ""),
      session_id: String(row.session_id || ""), task_id: String(row.task_id || ""), tool: String(row.tool_name || ""),
      action: String(row.action || ""), status: String(row.status || ""), detail: decode(row.detail_json, {}, "mcp_audit.detail_json"),
    }));
  }
}

export { decode as parseMcpJson, safeId };
