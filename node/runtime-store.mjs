import { randomUUID } from "node:crypto";
import { openDatabase, transaction } from "./sqlite.mjs";

export const RUNTIME_DB_FILENAME = "ivyea_runtime.sqlite3";
const MAX_ID_LENGTH = 160;

function safeId(value, fallback = "") {
  const id = String(value || "").trim();
  return id && id.length <= MAX_ID_LENGTH ? id : fallback;
}

function jsonObject(value, fallback = {}) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return fallback;
  return value;
}

function parseJson(value, fallback = {}) {
  try {
    const parsed = JSON.parse(String(value || ""));
    return parsed && typeof parsed === "object" ? parsed : fallback;
  } catch {
    return fallback;
  }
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
    meta: parseJson(row.meta_json),
    checkpoint_id: row.last_checkpoint_id === null || row.last_checkpoint_id === undefined
      ? null
      : Number(row.last_checkpoint_id),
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
    metadata: parseJson(row.metadata_json),
  };
}

function checkpointView(row) {
  if (!row) return null;
  return {
    id: Number(row.id),
    session_id: String(row.session_id),
    seq: Number(row.seq || 0),
    created: Number(row.created_at || 0),
    state: parseJson(row.state_json),
  };
}

function taskView(row) {
  if (!row) return null;
  return {
    id: String(row.id),
    session_id: String(row.session_id),
    owner: String(row.owner || ""),
    status: String(row.status || "queued"),
    cancel_requested: Boolean(row.cancel_requested),
    created: Number(row.created_at || 0),
    updated: Number(row.updated_at || 0),
    result: parseJson(row.result_json, null),
    error: parseJson(row.error_json, null),
    checkpoint_id: row.checkpoint_id === null || row.checkpoint_id === undefined
      ? null
      : Number(row.checkpoint_id),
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
    payload: parseJson(row.payload_json),
    response: parseJson(row.response_json, null),
    created: Number(row.created_at || 0),
    expires_at: row.expires_at === null || row.expires_at === undefined ? null : Number(row.expires_at),
    resolved_at: row.resolved_at === null || row.resolved_at === undefined ? null : Number(row.resolved_at),
  };
}

export class RuntimeStore {
  constructor({ dataDir, filename = RUNTIME_DB_FILENAME } = {}) {
    this.dataDir = dataDir;
    this.filename = filename;
    this.db = null;
  }

  _database() {
    if (this.db) return this.db;
    this.db = openDatabase({ dataDir: this.dataDir, filename: this.filename });
    this.db.exec(`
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
      CREATE INDEX IF NOT EXISTS runtime_messages_session_idx
        ON runtime_messages(session_id, seq);
      CREATE TABLE IF NOT EXISTS runtime_checkpoints (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT NOT NULL,
        seq INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL,
        state_json TEXT NOT NULL DEFAULT '{}'
      );
      CREATE INDEX IF NOT EXISTS runtime_checkpoints_session_idx
        ON runtime_checkpoints(session_id, id DESC);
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
      CREATE INDEX IF NOT EXISTS runtime_tasks_session_idx
        ON runtime_tasks(session_id, updated_at DESC);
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
      CREATE INDEX IF NOT EXISTS runtime_interrupts_pending_idx
        ON runtime_interrupts(status, expires_at);
    `);
    return this.db;
  }

  close() {
    if (this.db) {
      this.db.close();
      this.db = null;
    }
  }

  createSession({ id = randomUUID(), owner = "", provider = "", model = "", meta = {} } = {}) {
    const sessionId = safeId(id);
    if (!sessionId) throw new TypeError("invalid session id");
    const now = Date.now();
    const db = this._database();
    transaction(db, () => {
      db.prepare(`
        INSERT INTO runtime_sessions
          (id, owner, created_at, updated_at, status, provider, model, meta_json)
        VALUES (?, ?, ?, ?, 'idle', ?, ?, ?)
      `).run(sessionId, String(owner || ""), now, now, String(provider || ""), String(model || ""), JSON.stringify(jsonObject(meta)));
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
    const row = this._database().prepare("SELECT * FROM runtime_sessions WHERE id=?").get(sessionId);
    return sessionView(row);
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
      `).run(id, seq, String(role || "user"), String(content || ""), now, JSON.stringify(jsonObject(metadata)));
      db.prepare("UPDATE runtime_sessions SET updated_at=? WHERE id=?").run(now, id);
      return messageView(db.prepare("SELECT * FROM runtime_messages WHERE id=?").get(result.lastInsertRowid));
    });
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

  createCheckpoint(sessionId, { seq = 0, state = {} } = {}) {
    const id = safeId(sessionId);
    if (!id || !this.getSession(id)) throw new Error("session not found");
    const now = Date.now();
    const db = this._database();
    return transaction(db, () => {
      const result = db.prepare(`
        INSERT INTO runtime_checkpoints (session_id, seq, created_at, state_json)
        VALUES (?, ?, ?, ?)
      `).run(id, Number(seq) || 0, now, JSON.stringify(jsonObject(state)));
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
    return checkpointView(row);
  }

  createTask({ id = randomUUID(), sessionId, owner = "", status = "queued", result = null, error = null } = {}) {
    const taskId = safeId(id);
    const session = safeId(sessionId);
    if (!taskId || !session || !this.getSession(session)) throw new Error("session not found");
    const now = Date.now();
    const db = this._database();
    db.prepare(`
      INSERT INTO runtime_tasks
        (id, session_id, owner, status, created_at, updated_at, result_json, error_json)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    `).run(taskId, session, String(owner || ""), String(status || "queued"), now, now,
      result === null ? null : JSON.stringify(result), error === null ? null : JSON.stringify(error));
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

  updateTask(id, patch = {}) {
    const taskId = safeId(id);
    const current = this.getTask(taskId);
    if (!current) return null;
    const fields = [];
    const values = [];
    if (patch.status !== undefined) { fields.push("status=?"); values.push(String(patch.status)); }
    if (patch.cancel_requested !== undefined) { fields.push("cancel_requested=?"); values.push(patch.cancel_requested ? 1 : 0); }
    if (patch.result !== undefined) { fields.push("result_json=?"); values.push(patch.result === null ? null : JSON.stringify(patch.result)); }
    if (patch.error !== undefined) { fields.push("error_json=?"); values.push(patch.error === null ? null : JSON.stringify(patch.error)); }
    if (patch.checkpoint_id !== undefined) { fields.push("checkpoint_id=?"); values.push(patch.checkpoint_id === null ? null : Number(patch.checkpoint_id)); }
    if (!fields.length) return current;
    fields.push("updated_at=?"); values.push(Date.now(), taskId);
    this._database().prepare(`UPDATE runtime_tasks SET ${fields.join(", ")} WHERE id=?`).run(...values);
    return this.getTask(taskId);
  }

  createInterrupt({ requestId = randomUUID(), sessionId, owner = "", kind, payload = {}, expiresAt = null } = {}) {
    const request = safeId(requestId);
    const session = safeId(sessionId);
    if (!request || !session || !["permission", "question"].includes(String(kind))) {
      throw new TypeError("invalid interrupt");
    }
    if (!this.getSession(session)) throw new Error("session not found");
    const now = Date.now();
    const db = this._database();
    db.prepare(`
      INSERT INTO runtime_interrupts
        (request_id, session_id, owner, kind, status, payload_json, created_at, expires_at)
      VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)
    `).run(request, session, String(owner || ""), String(kind), JSON.stringify(jsonObject(payload)), now,
      expiresAt === null || expiresAt === undefined ? null : Number(expiresAt));
    return this.getInterrupt(request);
  }

  getInterrupt(requestId) {
    const request = safeId(requestId);
    if (!request) return null;
    const row = this._database().prepare("SELECT * FROM runtime_interrupts WHERE request_id=?").get(request);
    const view = interruptView(row);
    if (view?.status === "pending" && view.expires_at !== null && view.expires_at <= Date.now()) {
      this._database().prepare("UPDATE runtime_interrupts SET status='expired', resolved_at=? WHERE request_id=? AND status='pending'").run(Date.now(), request);
      return interruptView(this._database().prepare("SELECT * FROM runtime_interrupts WHERE request_id=?").get(request));
    }
    return view;
  }

  listInterrupts({ owner = "", kind = "", status = "pending" } = {}) {
    const db = this._database();
    const clauses = ["status=?"];
    const values = [String(status || "pending")];
    if (owner) { clauses.push("owner=?"); values.push(String(owner)); }
    if (kind) { clauses.push("kind=?"); values.push(String(kind)); }
    const rows = db.prepare(`SELECT * FROM runtime_interrupts WHERE ${clauses.join(" AND ")} ORDER BY created_at ASC`).all(...values);
    return rows.map((row) => this.getInterrupt(row.request_id)).filter(Boolean).filter((row) => row.status === status);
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
    `).run(JSON.stringify(jsonObject(response)), now, request);
    const next = this.getInterrupt(request);
    return { state: next?.status === "resolved" ? "resolved" : "conflict", interrupt: next };
  }
}

export { safeId, sessionView, messageView, checkpointView, taskView, interruptView };
