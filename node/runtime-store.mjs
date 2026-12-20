import { randomUUID } from "node:crypto";
import { openDatabase, transaction } from "./sqlite.mjs";

export const RUNTIME_DB_FILENAME = "ivyea_runtime.sqlite3";
export const RUNTIME_SCHEMA_VERSION = 3;
export const DEFAULT_TASK_LEASE_MS = 60_000;
const MAX_ID_LENGTH = 160;
const ACTIVE_TASK_STATUSES = ["queued", "running", "live", "waiting", "recovering"];
const TERMINAL_TASK_STATUSES = ["completed", "failed", "cancelled", "restart_failed", "recovered"];

function safeId(value, fallback = "") {
  const id = String(value || "").trim();
  return id && id.length <= MAX_ID_LENGTH ? id : fallback;
}

function jsonObject(value, fallback = {}) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return fallback;
  return value;
}

function serializeJson(value, fallback = {}, field = "json") {
  const normalized = value === null || value === undefined ? fallback : value;
  try {
    const encoded = JSON.stringify(normalized);
    if (!encoded) throw new Error("empty JSON");
    return encoded;
  } catch (error) {
    throw new RuntimeStoreCorruptionError(`unable to serialize ${field}`, { cause: error });
  }
}

function parseJson(value, fallback = {}, field = "json") {
  if (value === null || value === undefined || String(value) === "") return fallback;
  let parsed;
  try {
    parsed = JSON.parse(String(value));
  } catch (error) {
    throw new RuntimeStoreCorruptionError(`invalid ${field}`, { cause: error });
  }
  if (parsed === null) return fallback;
  if (typeof parsed !== "object") throw new RuntimeStoreCorruptionError(`invalid ${field}`);
  return parsed;
}

function numericOrNull(value) {
  return value === null || value === undefined ? null : Number(value);
}

function sessionView(row) {
  if (!row) return null;
  return {
    id: String(row.id),
    owner: String(row.owner || ""),
    created: Number(row.created_at || 0),
    updated: Number(row.updated_at || 0),
    status: String(row.status || "idle"),
    provider: String(row.provider || ""),
    model: String(row.model || ""),
    meta: parseJson(row.meta_json, {}, "runtime_sessions.meta_json"),
    checkpoint_id: numericOrNull(row.last_checkpoint_id),
    parent_session_id: row.parent_session_id ? String(row.parent_session_id) : null,
    branch_anchor_seq: numericOrNull(row.branch_anchor_seq),
    version: Number(row.version || 1),
  };
}

function messageView(row) {
  if (!row) return null;
  return {
    id: Number(row.id),
    session_id: String(row.session_id),
    seq: Number(row.seq),
    role: String(row.role),
    content: String(row.content || ""),
    created: Number(row.created_at || 0),
    metadata: parseJson(row.metadata_json, {}, "runtime_messages.metadata_json"),
  };
}

function checkpointView(row) {
  if (!row) return null;
  const expiresAt = numericOrNull(row.expires_at);
  const status = String(row.status || (expiresAt !== null && expiresAt <= Date.now() ? "expired" : "ready"));
  return {
    id: Number(row.id),
    session_id: String(row.session_id),
    seq: Number(row.seq || 0),
    created: Number(row.created_at || 0),
    version: Number(row.version || 1),
    expires_at: expiresAt,
    status,
    expired: status === "expired" || (expiresAt !== null && expiresAt <= Date.now()),
    state: parseJson(row.state_json, {}, "runtime_checkpoints.state_json"),
  };
}

function taskView(row) {
  if (!row) return null;
  const leaseExpiresAt = numericOrNull(row.lease_expires_at);
  const status = String(row.status || "queued");
  const leaseExpired = leaseExpiresAt !== null && leaseExpiresAt <= Date.now();
  const request = parseJson(row.request_json, null, "runtime_tasks.request_json");
  return {
    id: String(row.id),
    session_id: String(row.session_id),
    owner: String(row.owner || ""),
    status,
    cancel_requested: Boolean(row.cancel_requested),
    created: Number(row.created_at || 0),
    updated: Number(row.updated_at || 0),
    result: parseJson(row.result_json, null, "runtime_tasks.result_json"),
    error: parseJson(row.error_json, null, "runtime_tasks.error_json"),
    checkpoint_id: numericOrNull(row.checkpoint_id),
    request,
    turn_id: row.turn_id ? String(row.turn_id) : "",
    process_id: row.process_id ? String(row.process_id) : "",
    lease_expires_at: leaseExpiresAt,
    lease_expired: leaseExpired,
    attempt: Number(row.attempt || 0),
    recovery_state: String(row.recovery_state || "none"),
    parent_task_id: row.parent_task_id ? String(row.parent_task_id) : null,
    recoverable: ACTIVE_TASK_STATUSES.includes(status)
      && request !== null
      && String(row.recovery_state || "none") !== "consumed"
      && (leaseExpiresAt === null || leaseExpired),
  };
}

function interruptView(row) {
  if (!row) return null;
  return {
    request_id: String(row.request_id),
    session_id: String(row.session_id),
    owner: String(row.owner || ""),
    kind: String(row.kind),
    status: String(row.status || "pending"),
    payload: parseJson(row.payload_json, {}, "runtime_interrupts.payload_json"),
    response: parseJson(row.response_json, null, "runtime_interrupts.response_json"),
    created: Number(row.created_at || 0),
    expires_at: numericOrNull(row.expires_at),
    resolved_at: numericOrNull(row.resolved_at),
  };
}

function eventView(row) {
  if (!row) return null;
  return {
    id: Number(row.id),
    session_id: String(row.session_id),
    task_id: String(row.task_id || ""),
    seq: Number(row.seq || 0),
    event: String(row.event || "message"),
    data: parseJson(row.data_json, {}, "runtime_events.data_json"),
    created: Number(row.created_at || 0),
    terminal: Boolean(row.terminal),
  };
}

function consolePresetView(row) {
  if (!row) return null;
  return {
    name: String(row.name || ""),
    owner: String(row.owner || ""),
    skill: String(row.skill || ""),
    approval: String(row.approval || "none"),
    workspace: String(row.workspace || ""),
    system: String(row.system || ""),
    note: String(row.note || ""),
    created: Number(row.created_at || 0),
    updated: Number(row.updated_at || row.created_at || 0),
  };
}

export class RuntimeStoreError extends Error {
  constructor(message, code = "runtime_store_error", options = {}) {
    super(message, options);
    this.name = "RuntimeStoreError";
    this.code = code;
  }
}

export class RuntimeStoreCorruptionError extends RuntimeStoreError {
  constructor(message, options = {}) {
    super(message, "runtime_store_corrupt", options);
    this.name = "RuntimeStoreCorruptionError";
  }
}

export class RuntimeStoreSchemaError extends RuntimeStoreError {
  constructor(message, options = {}) {
    super(message, "runtime_store_schema_unsupported", options);
    this.name = "RuntimeStoreSchemaError";
  }
}

function sqlColumns(db, table) {
  return new Set(db.prepare(`PRAGMA table_info(${table})`).all().map((row) => String(row.name)));
}

function ensureColumn(db, table, column, definition) {
  if (!sqlColumns(db, table).has(column)) db.exec(`ALTER TABLE ${table} ADD COLUMN ${column} ${definition}`);
}

export class RuntimeStore {
  constructor({ dataDir, filename = RUNTIME_DB_FILENAME } = {}) {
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
        throw new RuntimeStoreCorruptionError("runtime database integrity check failed");
      }
      const userVersion = Number(db.prepare("PRAGMA user_version").get()?.user_version || 0);
      if (userVersion > RUNTIME_SCHEMA_VERSION) {
        throw new RuntimeStoreSchemaError(`runtime database schema ${userVersion} is newer than ${RUNTIME_SCHEMA_VERSION}`);
      }
      db.exec(`
        CREATE TABLE IF NOT EXISTS runtime_meta (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS runtime_sessions (
          id TEXT PRIMARY KEY,
          owner TEXT NOT NULL DEFAULT '',
          created_at INTEGER NOT NULL,
          updated_at INTEGER NOT NULL,
          status TEXT NOT NULL DEFAULT 'idle',
          provider TEXT NOT NULL DEFAULT '',
          model TEXT NOT NULL DEFAULT '',
          meta_json TEXT NOT NULL DEFAULT '{}',
          last_checkpoint_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS runtime_messages (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id TEXT NOT NULL,
          seq INTEGER NOT NULL,
          role TEXT NOT NULL,
          content TEXT NOT NULL DEFAULT '',
          created_at INTEGER NOT NULL,
          metadata_json TEXT NOT NULL DEFAULT '{}',
          UNIQUE(session_id, seq)
        );
        CREATE TABLE IF NOT EXISTS runtime_checkpoints (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id TEXT NOT NULL,
          seq INTEGER NOT NULL DEFAULT 0,
          created_at INTEGER NOT NULL,
          state_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE TABLE IF NOT EXISTS runtime_tasks (
          id TEXT PRIMARY KEY,
          session_id TEXT NOT NULL,
          owner TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL DEFAULT 'queued',
          cancel_requested INTEGER NOT NULL DEFAULT 0,
          created_at INTEGER NOT NULL,
          updated_at INTEGER NOT NULL,
          result_json TEXT,
          error_json TEXT,
          checkpoint_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS runtime_interrupts (
          request_id TEXT PRIMARY KEY,
          session_id TEXT NOT NULL,
          owner TEXT NOT NULL DEFAULT '',
          kind TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending',
          payload_json TEXT NOT NULL DEFAULT '{}',
          response_json TEXT,
          created_at INTEGER NOT NULL,
          expires_at INTEGER,
          resolved_at INTEGER
        );
        CREATE TABLE IF NOT EXISTS runtime_console_presets (
          name TEXT NOT NULL,
          owner TEXT NOT NULL DEFAULT '',
          skill TEXT NOT NULL DEFAULT '',
          approval TEXT NOT NULL DEFAULT 'none',
          workspace TEXT NOT NULL DEFAULT '',
          system TEXT NOT NULL DEFAULT '',
          note TEXT NOT NULL DEFAULT '',
          created_at INTEGER NOT NULL,
          updated_at INTEGER NOT NULL,
          PRIMARY KEY (name, owner)
        );
      `);
      ensureColumn(db, "runtime_sessions", "parent_session_id", "TEXT");
      ensureColumn(db, "runtime_sessions", "branch_anchor_seq", "INTEGER");
      ensureColumn(db, "runtime_sessions", "version", "INTEGER NOT NULL DEFAULT 1");
      ensureColumn(db, "runtime_checkpoints", "version", "INTEGER NOT NULL DEFAULT 1");
      ensureColumn(db, "runtime_checkpoints", "expires_at", "INTEGER");
      ensureColumn(db, "runtime_checkpoints", "status", "TEXT NOT NULL DEFAULT 'ready'");
      ensureColumn(db, "runtime_tasks", "request_json", "TEXT");
      ensureColumn(db, "runtime_tasks", "turn_id", "TEXT NOT NULL DEFAULT ''");
      ensureColumn(db, "runtime_tasks", "process_id", "TEXT NOT NULL DEFAULT ''");
      ensureColumn(db, "runtime_tasks", "lease_expires_at", "INTEGER");
      ensureColumn(db, "runtime_tasks", "attempt", "INTEGER NOT NULL DEFAULT 0");
      ensureColumn(db, "runtime_tasks", "recovery_state", "TEXT NOT NULL DEFAULT 'none'");
      ensureColumn(db, "runtime_tasks", "parent_task_id", "TEXT");
      db.exec(`
        CREATE TABLE IF NOT EXISTS runtime_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id TEXT NOT NULL,
          task_id TEXT NOT NULL DEFAULT '',
          seq INTEGER NOT NULL,
          event TEXT NOT NULL,
          data_json TEXT NOT NULL DEFAULT '{}',
          created_at INTEGER NOT NULL,
          terminal INTEGER NOT NULL DEFAULT 0,
          UNIQUE(session_id, task_id, seq)
        );
        CREATE INDEX IF NOT EXISTS runtime_messages_session_idx
          ON runtime_messages(session_id, seq);
        CREATE INDEX IF NOT EXISTS runtime_checkpoints_session_idx
          ON runtime_checkpoints(session_id, id DESC);
        CREATE INDEX IF NOT EXISTS runtime_tasks_session_idx
          ON runtime_tasks(session_id, updated_at DESC);
        CREATE INDEX IF NOT EXISTS runtime_tasks_lease_idx
          ON runtime_tasks(status, lease_expires_at);
        CREATE INDEX IF NOT EXISTS runtime_interrupts_pending_idx
          ON runtime_interrupts(status, expires_at);
        CREATE INDEX IF NOT EXISTS runtime_events_session_idx
          ON runtime_events(session_id, task_id, seq);
        CREATE INDEX IF NOT EXISTS runtime_console_presets_owner_idx
          ON runtime_console_presets(owner, updated_at DESC);
      `);
      const schemaRow = db.prepare("SELECT value FROM runtime_meta WHERE key='schema_version'").get();
      const storedVersion = Number(schemaRow?.value || 0);
      if (storedVersion > RUNTIME_SCHEMA_VERSION) {
        throw new RuntimeStoreSchemaError(`runtime database schema ${storedVersion} is newer than ${RUNTIME_SCHEMA_VERSION}`);
      }
      db.prepare("INSERT OR REPLACE INTO runtime_meta (key, value) VALUES ('schema_version', ?)").run(String(RUNTIME_SCHEMA_VERSION));
      db.exec(`PRAGMA user_version = ${RUNTIME_SCHEMA_VERSION}`);
      this.db = db;
      return db;
    } catch (error) {
      try { db?.close(); } catch {}
      if (error instanceof RuntimeStoreError) throw error;
      throw new RuntimeStoreCorruptionError("unable to open runtime database", { cause: error });
    }
  }

  close() {
    if (this.db) {
      this.db.close();
      this.db = null;
    }
  }

  createSession({ id = randomUUID(), owner = "", provider = "", model = "", meta = {}, parentSessionId = null, branchAnchorSeq = null } = {}) {
    const sessionId = safeId(id);
    if (!sessionId) throw new TypeError("invalid session id");
    const now = Date.now();
    const db = this._database();
    transaction(db, () => {
      db.prepare(`
        INSERT INTO runtime_sessions
          (id, owner, created_at, updated_at, status, provider, model, meta_json, parent_session_id, branch_anchor_seq, version)
        VALUES (?, ?, ?, ?, 'idle', ?, ?, ?, ?, ?, 1)
      `).run(sessionId, String(owner || ""), now, now, String(provider || ""), String(model || ""),
        serializeJson(jsonObject(meta), {}, "runtime_sessions.meta_json"), parentSessionId ? safeId(parentSessionId) : null,
        branchAnchorSeq === null || branchAnchorSeq === undefined ? null : Number(branchAnchorSeq));
    });
    return this.getSession(sessionId);
  }

  ensureSession(options = {}) {
    const id = safeId(options.id);
    if (id) {
      const existing = this.getSession(id);
      if (existing) return existing;
    }
    return this.createSession(options);
  }

  getSession(id) {
    const sessionId = safeId(id);
    if (!sessionId) return null;
    return sessionView(this._database().prepare("SELECT * FROM runtime_sessions WHERE id=?").get(sessionId));
  }

  updateSessionMeta(id, patch = {}) {
    const sessionId = safeId(id);
    const current = this.getSession(sessionId);
    if (!current) return null;
    const nextMeta = { ...current.meta, ...jsonObject(patch) };
    const now = Date.now();
    this._database().prepare("UPDATE runtime_sessions SET meta_json=?, updated_at=?, version=version+1 WHERE id=?")
      .run(serializeJson(nextMeta, {}, "runtime_sessions.meta_json"), now, sessionId);
    return this.getSession(sessionId);
  }

  listSessions({ owner = "", limit = 20 } = {}) {
    const safeLimit = Math.max(1, Math.min(Number.parseInt(limit, 10) || 20, 500));
    const db = this._database();
    const rows = String(owner || "")
      ? db.prepare("SELECT * FROM runtime_sessions WHERE owner=? ORDER BY updated_at DESC LIMIT ?").all(String(owner), safeLimit)
      : db.prepare("SELECT * FROM runtime_sessions ORDER BY updated_at DESC LIMIT ?").all(safeLimit);
    return rows.map(sessionView);
  }

  deleteSession(id) {
    const sessionId = safeId(id);
    if (!sessionId) return false;
    const db = this._database();
    return transaction(db, () => {
      const result = db.prepare("DELETE FROM runtime_sessions WHERE id=?").run(sessionId);
      db.prepare("DELETE FROM runtime_messages WHERE session_id=?").run(sessionId);
      db.prepare("DELETE FROM runtime_checkpoints WHERE session_id=?").run(sessionId);
      db.prepare("DELETE FROM runtime_tasks WHERE session_id=?").run(sessionId);
      db.prepare("DELETE FROM runtime_interrupts WHERE session_id=?").run(sessionId);
      db.prepare("DELETE FROM runtime_events WHERE session_id=?").run(sessionId);
      return Number(result.changes || 0) > 0;
    });
  }

  setSessionStatus(id, status) {
    const sessionId = safeId(id);
    if (!sessionId) return null;
    const now = Date.now();
    this._database().prepare("UPDATE runtime_sessions SET status=?, updated_at=? WHERE id=?").run(String(status || "idle"), now, sessionId);
    return this.getSession(sessionId);
  }

  addMessage(sessionId, { role, content = "", metadata = {} } = {}) {
    const id = safeId(sessionId);
    if (!id || !this.getSession(id)) throw new Error("session not found");
    const db = this._database();
    const now = Date.now();
    return transaction(db, () => {
      const last = db.prepare("SELECT COALESCE(MAX(seq), 0) AS seq FROM runtime_messages WHERE session_id=?").get(id);
      const seq = Number(last?.seq || 0) + 1;
      const result = db.prepare(`
        INSERT INTO runtime_messages (session_id, seq, role, content, created_at, metadata_json)
        VALUES (?, ?, ?, ?, ?, ?)
      `).run(id, seq, String(role || "user"), String(content || ""), now, serializeJson(jsonObject(metadata), {}, "runtime_messages.metadata_json"));
      db.prepare("UPDATE runtime_sessions SET updated_at=? WHERE id=?").run(now, id);
      return messageView(db.prepare("SELECT * FROM runtime_messages WHERE id=?").get(result.lastInsertRowid));
    });
  }

  replaceMessages(sessionId, messages = []) {
    const id = safeId(sessionId);
    if (!id || !this.getSession(id)) throw new Error("session not found");
    if (!Array.isArray(messages)) throw new TypeError("messages must be an array");
    const db = this._database();
    const now = Date.now();
    return transaction(db, () => {
      db.prepare("DELETE FROM runtime_messages WHERE session_id=?").run(id);
      const insert = db.prepare(`
        INSERT INTO runtime_messages (session_id, seq, role, content, created_at, metadata_json)
        VALUES (?, ?, ?, ?, ?, ?)
      `);
      let seq = 0;
      for (const message of messages) {
        seq += 1;
        insert.run(id, seq, String(message?.role || "user"), String(message?.content || ""),
          Number(message?.created || now) || now,
          serializeJson(jsonObject(message?.metadata), {}, "runtime_messages.metadata_json"));
      }
      db.prepare("UPDATE runtime_sessions SET updated_at=? WHERE id=?").run(now, id);
      return this.listMessages(id, { limit: Math.max(1, Math.min(messages.length || 1, 2000)) });
    });
  }

  findMessageByTask(sessionId, taskId, role = "user") {
    const id = safeId(sessionId);
    const task = safeId(taskId);
    if (!id || !task) return null;
    const rows = this._database().prepare("SELECT * FROM runtime_messages WHERE session_id=? AND role=? ORDER BY seq ASC").all(id, String(role));
    return rows.map(messageView).find((row) => row.metadata?.task_id === task) || null;
  }

  listMessages(sessionId, { limit = 500, before = null } = {}) {
    const id = safeId(sessionId);
    if (!id) return [];
    const safeLimit = Math.max(1, Math.min(Number.parseInt(limit, 10) || 500, 2000));
    const db = this._database();
    const rows = before === null || before === undefined
      ? db.prepare("SELECT * FROM runtime_messages WHERE session_id=? ORDER BY seq ASC LIMIT ?").all(id, safeLimit)
      : db.prepare("SELECT * FROM runtime_messages WHERE session_id=? AND seq<? ORDER BY seq DESC LIMIT ?").all(id, Number(before), safeLimit).reverse();
    return rows.map(messageView);
  }

  createCheckpoint(sessionId, { seq = 0, state = {}, version = 1, expiresAt = null } = {}) {
    const id = safeId(sessionId);
    if (!id || !this.getSession(id)) throw new Error("session not found");
    const now = Date.now();
    const expiry = expiresAt === null || expiresAt === undefined ? null : Number(expiresAt);
    const status = expiry !== null && expiry <= now ? "expired" : "ready";
    const db = this._database();
    return transaction(db, () => {
      const result = db.prepare(`
        INSERT INTO runtime_checkpoints (session_id, seq, created_at, state_json, version, expires_at, status)
        VALUES (?, ?, ?, ?, ?, ?, ?)
      `).run(id, Number(seq) || 0, now, serializeJson(jsonObject(state), {}, "runtime_checkpoints.state_json"), Number(version) || 1, expiry, status);
      db.prepare("UPDATE runtime_sessions SET last_checkpoint_id=?, updated_at=? WHERE id=?").run(result.lastInsertRowid, now, id);
      return checkpointView(db.prepare("SELECT * FROM runtime_checkpoints WHERE id=?").get(result.lastInsertRowid));
    });
  }

  getCheckpoint(sessionId, checkpointId = null) {
    const id = safeId(sessionId);
    if (!id) return null;
    const db = this._database();
    const row = checkpointId === null || checkpointId === undefined
      ? db.prepare("SELECT * FROM runtime_checkpoints WHERE session_id=? ORDER BY id DESC LIMIT 1").get(id)
      : db.prepare("SELECT * FROM runtime_checkpoints WHERE session_id=? AND id=?").get(id, Number(checkpointId));
    if (!row) return null;
    if (row.status !== "expired" && row.expires_at !== null && Number(row.expires_at) <= Date.now()) {
      db.prepare("UPDATE runtime_checkpoints SET status='expired' WHERE id=? AND status!='expired'").run(row.id);
      row.status = "expired";
    }
    return checkpointView(row);
  }

  createTask({ id = randomUUID(), sessionId, owner = "", status = "queued", result = null, error = null, request = null, turnId = "", checkpointId = null, parentTaskId = null, recoveryState = "none" } = {}) {
    const taskId = safeId(id);
    const session = safeId(sessionId);
    if (!taskId || !session || !this.getSession(session)) throw new Error("session not found");
    const now = Date.now();
    const db = this._database();
    transaction(db, () => {
      db.prepare(`
        INSERT INTO runtime_tasks
          (id, session_id, owner, status, created_at, updated_at, result_json, error_json, checkpoint_id,
           request_json, turn_id, process_id, lease_expires_at, attempt, recovery_state, parent_task_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', NULL, 0, ?, ?)
      `).run(taskId, session, String(owner || ""), String(status || "queued"), now, now,
        result === null ? null : serializeJson(result, null, "runtime_tasks.result_json"),
        error === null ? null : serializeJson(error, null, "runtime_tasks.error_json"),
        checkpointId === null || checkpointId === undefined ? null : Number(checkpointId),
        request === null || request === undefined ? null : serializeJson(request, null, "runtime_tasks.request_json"),
        String(turnId || ""), String(recoveryState || "none"), parentTaskId ? safeId(parentTaskId) : null);
    });
    return this.getTask(taskId);
  }

  getTask(id) {
    const taskId = safeId(id);
    if (!taskId) return null;
    return taskView(this._database().prepare("SELECT * FROM runtime_tasks WHERE id=?").get(taskId));
  }

  listTasks(sessionId, { limit = 20 } = {}) {
    const session = safeId(sessionId);
    if (!session) return [];
    const safeLimit = Math.max(1, Math.min(Number.parseInt(limit, 10) || 20, 100));
    return this._database().prepare("SELECT * FROM runtime_tasks WHERE session_id=? ORDER BY updated_at DESC LIMIT ?").all(session, safeLimit).map(taskView);
  }

  latestTask(sessionId) {
    const session = safeId(sessionId);
    if (!session) return null;
    return taskView(this._database().prepare("SELECT * FROM runtime_tasks WHERE session_id=? ORDER BY updated_at DESC, created_at DESC LIMIT 1").get(session));
  }

  updateTask(id, patch = {}) {
    const taskId = safeId(id);
    const current = this.getTask(taskId);
    if (!current) return null;
    const fields = [];
    const values = [];
    if (patch.status !== undefined) { fields.push("status=?"); values.push(String(patch.status)); }
    if (patch.cancel_requested !== undefined) { fields.push("cancel_requested=?"); values.push(patch.cancel_requested ? 1 : 0); }
    if (patch.result !== undefined) { fields.push("result_json=?"); values.push(patch.result === null ? null : serializeJson(patch.result, null, "runtime_tasks.result_json")); }
    if (patch.error !== undefined) { fields.push("error_json=?"); values.push(patch.error === null ? null : serializeJson(patch.error, null, "runtime_tasks.error_json")); }
    if (patch.checkpoint_id !== undefined) { fields.push("checkpoint_id=?"); values.push(patch.checkpoint_id === null ? null : Number(patch.checkpoint_id)); }
    if (patch.request !== undefined) { fields.push("request_json=?"); values.push(patch.request === null ? null : serializeJson(patch.request, null, "runtime_tasks.request_json")); }
    if (patch.turn_id !== undefined) { fields.push("turn_id=?"); values.push(String(patch.turn_id || "")); }
    if (patch.process_id !== undefined) { fields.push("process_id=?"); values.push(String(patch.process_id || "")); }
    if (patch.lease_expires_at !== undefined) { fields.push("lease_expires_at=?"); values.push(patch.lease_expires_at === null ? null : Number(patch.lease_expires_at)); }
    if (patch.attempt !== undefined) { fields.push("attempt=?"); values.push(Number(patch.attempt) || 0); }
    if (patch.recovery_state !== undefined) { fields.push("recovery_state=?"); values.push(String(patch.recovery_state || "none")); }
    if (patch.parent_task_id !== undefined) { fields.push("parent_task_id=?"); values.push(patch.parent_task_id ? safeId(patch.parent_task_id) : null); }
    if (!fields.length) return current;
    fields.push("updated_at=?"); values.push(Date.now(), taskId);
    this._database().prepare(`UPDATE runtime_tasks SET ${fields.join(", ")} WHERE id=?`).run(...values);
    return this.getTask(taskId);
  }

  claimTask(id, { processId, leaseMs = DEFAULT_TASK_LEASE_MS, owner = "" } = {}) {
    const taskId = safeId(id);
    const process = safeId(processId);
    if (!taskId || !process) return { state: "invalid", task: null };
    const db = this._database();
    const now = Date.now();
    return transaction(db, () => {
      const row = db.prepare("SELECT * FROM runtime_tasks WHERE id=?").get(taskId);
      if (!row) return { state: "missing", task: null };
      const current = taskView(row);
      if (TERMINAL_TASK_STATUSES.includes(current.status)) return { state: "terminal", task: current };
      if (current.lease_expires_at !== null && current.lease_expires_at > now && current.process_id && current.process_id !== process) {
        return { state: "busy", task: current };
      }
      const other = db.prepare(`
        SELECT * FROM runtime_tasks
        WHERE session_id=? AND id!=? AND status IN (${ACTIVE_TASK_STATUSES.map(() => "?").join(",")})
          AND lease_expires_at IS NOT NULL AND lease_expires_at>?
        ORDER BY updated_at DESC LIMIT 1
      `).get(current.session_id, taskId, ...ACTIVE_TASK_STATUSES, now);
      if (other) return { state: "session_busy", task: current, active_task: taskView(other) };
      const nextLease = now + Math.max(1_000, Number(leaseMs) || DEFAULT_TASK_LEASE_MS);
      db.prepare(`
        UPDATE runtime_tasks
        SET status='running', process_id=?, owner=COALESCE(NULLIF(?, ''), owner), lease_expires_at=?, attempt=attempt+1,
            recovery_state=CASE WHEN recovery_state='none' THEN 'claimed' ELSE recovery_state END, updated_at=?
        WHERE id=?
      `).run(process, String(owner || ""), nextLease, now, taskId);
      return { state: "claimed", task: taskView(db.prepare("SELECT * FROM runtime_tasks WHERE id=?").get(taskId)) };
    });
  }

  heartbeatTask(id, { processId, leaseMs = DEFAULT_TASK_LEASE_MS } = {}) {
    const taskId = safeId(id);
    const process = safeId(processId);
    if (!taskId || !process) return null;
    const lease = Date.now() + Math.max(1_000, Number(leaseMs) || DEFAULT_TASK_LEASE_MS);
    this._database().prepare(`
      UPDATE runtime_tasks SET lease_expires_at=?, updated_at=?
      WHERE id=? AND process_id=? AND status IN (${ACTIVE_TASK_STATUSES.map(() => "?").join(",")})
    `).run(lease, Date.now(), taskId, process, ...ACTIVE_TASK_STATUSES);
    return this.getTask(taskId);
  }

  recoverTask(id, { processId, owner = "", leaseMs = DEFAULT_TASK_LEASE_MS } = {}) {
    const taskId = safeId(id);
    const process = safeId(processId);
    if (!taskId || !process) return { state: "invalid", task: null, previous: null };
    const db = this._database();
    const now = Date.now();
    return transaction(db, () => {
      const row = db.prepare("SELECT * FROM runtime_tasks WHERE id=?").get(taskId);
      if (!row) return { state: "missing", task: null, previous: null };
      const current = taskView(row);
      if (TERMINAL_TASK_STATUSES.includes(current.status) || ["consumed", "failed"].includes(current.recovery_state)) {
        return { state: current.recovery_state === "consumed" ? "duplicate" : "terminal", task: current, previous: current };
      }
      if (current.lease_expires_at !== null && current.lease_expires_at > now && current.process_id && current.process_id !== process) {
        return { state: "busy", task: current, previous: current };
      }
      if (!current.request) {
        db.prepare("UPDATE runtime_tasks SET status='restart_failed', recovery_state='failed', error_json=?, process_id='', lease_expires_at=NULL, updated_at=? WHERE id=?")
          .run(serializeJson({ code: "recovery_input_missing" }, null, "runtime_tasks.error_json"), now, taskId);
        return { state: "invalid_input", task: taskView(db.prepare("SELECT * FROM runtime_tasks WHERE id=?").get(taskId)), previous: current };
      }
      if (current.checkpoint_id !== null) {
        const checkpoint = this.getCheckpoint(current.session_id, current.checkpoint_id);
        if (!checkpoint || checkpoint.expired || checkpoint.status === "expired") {
          db.prepare("UPDATE runtime_tasks SET status='restart_failed', recovery_state='failed', error_json=?, process_id='', lease_expires_at=NULL, updated_at=? WHERE id=?")
            .run(serializeJson({ code: "checkpoint_expired" }, null, "runtime_tasks.error_json"), now, taskId);
          return { state: "checkpoint_expired", task: taskView(db.prepare("SELECT * FROM runtime_tasks WHERE id=?").get(taskId)), previous: current };
        }
      }
      const other = db.prepare(`
        SELECT * FROM runtime_tasks
        WHERE session_id=? AND id!=? AND status IN (${ACTIVE_TASK_STATUSES.map(() => "?").join(",")})
          AND lease_expires_at IS NOT NULL AND lease_expires_at>?
        ORDER BY updated_at DESC LIMIT 1
      `).get(current.session_id, taskId, ...ACTIVE_TASK_STATUSES, now);
      if (other) return { state: "session_busy", task: current, active_task: taskView(other), previous: current };
      if (current.recovery_state === "consumed") return { state: "duplicate", task: current, previous: current };

      const recoveryId = randomUUID();
      const recoveryTurn = `recovery-${taskId}`.slice(0, 120);
      const nextLease = now + Math.max(1_000, Number(leaseMs) || DEFAULT_TASK_LEASE_MS);
      db.prepare(`
        UPDATE runtime_tasks
        SET status='restart_failed', recovery_state='consumed', error_json=?, process_id='', lease_expires_at=NULL, updated_at=?
        WHERE id=?
      `).run(serializeJson({ code: "process_restart_recovered", recovered_task_id: recoveryId }, null, "runtime_tasks.error_json"), now, taskId);
      db.prepare(`
        INSERT INTO runtime_tasks
          (id, session_id, owner, status, cancel_requested, created_at, updated_at, result_json, error_json, checkpoint_id,
           request_json, turn_id, process_id, lease_expires_at, attempt, recovery_state, parent_task_id)
        VALUES (?, ?, ?, 'running', 0, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, 1, 'recovered', ?)
      `).run(recoveryId, current.session_id, String(owner || current.owner || ""), now, now, current.checkpoint_id,
        serializeJson(current.request, null, "runtime_tasks.request_json"), recoveryTurn, process, nextLease, taskId);
      const recovered = taskView(db.prepare("SELECT * FROM runtime_tasks WHERE id=?").get(recoveryId));
      return { state: "recovered", task: recovered, previous: taskView(db.prepare("SELECT * FROM runtime_tasks WHERE id=?").get(taskId)) };
    });
  }

  appendEvent({ sessionId, taskId = "", event = "message", data = {}, terminal = false } = {}) {
    const session = safeId(sessionId);
    if (!session || !this.getSession(session)) throw new Error("session not found");
    const task = safeId(taskId) || `session:${session}`;
    const db = this._database();
    return transaction(db, () => {
      const last = db.prepare("SELECT COALESCE(MAX(seq), 0) AS seq FROM runtime_events WHERE session_id=? AND task_id=?").get(session, task);
      const seq = Number(last?.seq || 0) + 1;
      const now = Date.now();
      const result = db.prepare(`
        INSERT INTO runtime_events (session_id, task_id, seq, event, data_json, created_at, terminal)
        VALUES (?, ?, ?, ?, ?, ?, ?)
      `).run(session, task, seq, String(event || "message"), serializeJson(jsonObject(data), {}, "runtime_events.data_json"), now, terminal ? 1 : 0);
      return eventView(db.prepare("SELECT * FROM runtime_events WHERE id=?").get(result.lastInsertRowid));
    });
  }

  listEvents(sessionId, { taskId = "", from = 0, limit = 2000 } = {}) {
    const session = safeId(sessionId);
    if (!session) return [];
    const safeLimit = Math.max(1, Math.min(Number.parseInt(limit, 10) || 2000, 5000));
    const task = safeId(taskId);
    const db = this._database();
    const rows = task
      ? db.prepare("SELECT * FROM runtime_events WHERE session_id=? AND task_id=? AND seq>? ORDER BY seq ASC LIMIT ?").all(session, task, Math.max(0, Number(from) || 0), safeLimit)
      : db.prepare("SELECT * FROM runtime_events WHERE session_id=? AND id>? ORDER BY id ASC LIMIT ?").all(session, Math.max(0, Number(from) || 0), safeLimit);
    return rows.map(eventView);
  }

  branchSession(sourceSessionId, { id = randomUUID(), owner = "", uptoSeq = null, meta = {} } = {}) {
    const sourceId = safeId(sourceSessionId);
    const branchId = safeId(id);
    if (!sourceId || !branchId) throw new TypeError("invalid session id");
    const db = this._database();
    return transaction(db, () => {
      const source = db.prepare("SELECT * FROM runtime_sessions WHERE id=?").get(sourceId);
      if (!source) return null;
      const maxSeq = Number(db.prepare("SELECT COALESCE(MAX(seq), 0) AS seq FROM runtime_messages WHERE session_id=?").get(sourceId)?.seq || 0);
      const anchor = uptoSeq === null || uptoSeq === undefined ? maxSeq : Math.max(0, Math.min(Number(uptoSeq) || 0, maxSeq));
      const now = Date.now();
      const branchMeta = {
        ...parseJson(source.meta_json, {}, "runtime_sessions.meta_json"),
        ...jsonObject(meta),
        branch: true,
        branch_of: sourceId,
        branch_anchor_seq: anchor,
        runtime: "node-native",
      };
      db.prepare(`
        INSERT INTO runtime_sessions
          (id, owner, created_at, updated_at, status, provider, model, meta_json, parent_session_id, branch_anchor_seq, version)
        VALUES (?, ?, ?, ?, 'idle', ?, ?, ?, ?, ?, 1)
      `).run(branchId, String(owner || source.owner || ""), now, now, String(source.provider || ""), String(source.model || ""),
        serializeJson(branchMeta, {}, "runtime_sessions.meta_json"), sourceId, anchor);
      const rows = db.prepare("SELECT * FROM runtime_messages WHERE session_id=? AND seq<=? ORDER BY seq ASC").all(sourceId, anchor);
      for (const row of rows) {
        db.prepare(`
          INSERT INTO runtime_messages (session_id, seq, role, content, created_at, metadata_json)
          VALUES (?, ?, ?, ?, ?, ?)
        `).run(branchId, Number(row.seq), String(row.role), String(row.content || ""), Number(row.created_at || now), String(row.metadata_json || "{}"));
      }
      return sessionView(db.prepare("SELECT * FROM runtime_sessions WHERE id=?").get(branchId));
    });
  }

  listConsolePresets({ owner = "", limit = 200 } = {}) {
    const safeLimit = Math.max(1, Math.min(Number.parseInt(limit, 10) || 200, 500));
    const db = this._database();
    const rows = String(owner || "")
      ? db.prepare("SELECT * FROM runtime_console_presets WHERE owner=? ORDER BY updated_at DESC LIMIT ?").all(String(owner), safeLimit)
      : db.prepare("SELECT * FROM runtime_console_presets ORDER BY updated_at DESC LIMIT ?").all(safeLimit);
    return rows.map(consolePresetView);
  }

  upsertConsolePreset({ name, owner = "", skill = "", approval = "none", workspace = "", system = "", note = "" } = {}) {
    const presetName = String(name || "").trim();
    const presetOwner = String(owner || "");
    if (!presetName || !presetOwner) throw new TypeError("preset name and owner are required");
    const now = Date.now();
    const db = this._database();
    transaction(db, () => {
      db.prepare(`
        INSERT INTO runtime_console_presets
          (name, owner, skill, approval, workspace, system, note, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(name, owner) DO UPDATE SET
          skill=excluded.skill, approval=excluded.approval, workspace=excluded.workspace,
          system=excluded.system, note=excluded.note, updated_at=excluded.updated_at
      `).run(presetName, presetOwner, String(skill || ""), String(approval || "none"), String(workspace || ""),
        String(system || ""), String(note || ""), now, now);
    });
    return consolePresetView(db.prepare("SELECT * FROM runtime_console_presets WHERE name=? AND owner=?").get(presetName, presetOwner));
  }

  deleteConsolePreset(name, owner) {
    const presetName = String(name || "").trim();
    const presetOwner = String(owner || "");
    if (!presetName || !presetOwner) return false;
    const result = this._database().prepare("DELETE FROM runtime_console_presets WHERE name=? AND owner=?").run(presetName, presetOwner);
    return Number(result?.changes || 0) > 0;
  }

  createInterrupt({ requestId = randomUUID(), sessionId, owner = "", kind, payload = {}, expiresAt = null } = {}) {
    const request = safeId(requestId);
    const session = safeId(sessionId);
    if (!request || !session || !["permission", "question"].includes(String(kind))) throw new TypeError("invalid interrupt");
    if (!this.getSession(session)) throw new Error("session not found");
    const now = Date.now();
    const db = this._database();
    db.prepare(`
      INSERT INTO runtime_interrupts
        (request_id, session_id, owner, kind, status, payload_json, created_at, expires_at)
      VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)
    `).run(request, session, String(owner || ""), String(kind), serializeJson(jsonObject(payload), {}, "runtime_interrupts.payload_json"), now,
      expiresAt === null || expiresAt === undefined ? null : Number(expiresAt));
    return this.getInterrupt(request);
  }

  getInterrupt(requestId) {
    const request = safeId(requestId);
    if (!request) return null;
    const db = this._database();
    const row = db.prepare("SELECT * FROM runtime_interrupts WHERE request_id=?").get(request);
    const view = interruptView(row);
    if (view?.status === "pending" && view.expires_at !== null && view.expires_at <= Date.now()) {
      db.prepare("UPDATE runtime_interrupts SET status='expired', resolved_at=? WHERE request_id=? AND status='pending'").run(Date.now(), request);
      return interruptView(db.prepare("SELECT * FROM runtime_interrupts WHERE request_id=?").get(request));
    }
    return view;
  }

  listInterrupts({ owner = "", kind = "", status = "pending" } = {}) {
    const db = this._database();
    const requestedStatus = status === null || status === undefined ? "pending" : String(status);
    const clauses = [];
    const values = [];
    if (requestedStatus) { clauses.push("status=?"); values.push(requestedStatus); }
    if (owner) { clauses.push("owner=?"); values.push(String(owner)); }
    if (kind) { clauses.push("kind=?"); values.push(String(kind)); }
    const where = clauses.length ? ` WHERE ${clauses.join(" AND ")}` : "";
    const rows = db.prepare(`SELECT * FROM runtime_interrupts${where} ORDER BY created_at ASC`).all(...values);
    return rows.map((row) => this.getInterrupt(row.request_id)).filter(Boolean)
      .filter((row) => !requestedStatus || row.status === requestedStatus);
  }

  resolveInterrupt(requestId, { response = {}, expectedKind = "", sessionId = "" } = {}) {
    const request = safeId(requestId);
    const current = this.getInterrupt(request);
    if (!current) return { state: "missing", interrupt: null };
    if (expectedKind && current.kind !== expectedKind) return { state: "kind_mismatch", interrupt: current };
    if (sessionId && current.session_id !== sessionId) return { state: "session_mismatch", interrupt: current };
    if (current.status !== "pending") return { state: current.status, interrupt: current };
    const now = Date.now();
    this._database().prepare(`
      UPDATE runtime_interrupts
      SET status='resolved', response_json=?, resolved_at=?
      WHERE request_id=? AND status='pending'
    `).run(serializeJson(jsonObject(response), {}, "runtime_interrupts.response_json"), now, request);
    const next = this.getInterrupt(request);
    return { state: next?.status === "resolved" ? "resolved" : "conflict", interrupt: next };
  }
}

export { safeId, sessionView, messageView, checkpointView, taskView, interruptView, eventView, parseJson };
