import { createHash, randomUUID } from "node:crypto";
import { openDatabase, transaction } from "./sqlite.mjs";
import { redactValue } from "./business-store.mjs";
import { encodeSse } from "./runtime-stream.mjs";

export const TERMINAL_DB_FILENAME = "terminal_runtime.sqlite3";
export const TERMINAL_SCHEMA_VERSION = 1;
export const TERMINAL_SESSION_STATUSES = Object.freeze(["idle", "live", "closed", "archived"]);
export const TERMINAL_PROCESS_STATUSES = Object.freeze([
  "queued", "waiting_approval", "running", "succeeded", "failed", "cancelled", "timed_out", "killed", "orphaned",
]);
export const TERMINAL_TERMINAL_PROCESS_STATUSES = new Set(["succeeded", "failed", "cancelled", "timed_out", "killed", "orphaned"]);
export const TERMINAL_FIXTURE_COMMANDS = Object.freeze(["fixture.echo", "fixture.progress", "fixture.sleep", "fixture.fail"]);
export const DEFAULT_TERMINAL_TICK_MS = 100;
export const DEFAULT_TERMINAL_IDLE_MS = 30 * 60_000;
export const DEFAULT_TERMINAL_MAX_RUNTIME_MS = 60_000;
export const DEFAULT_TERMINAL_MAX_OUTPUT_BYTES = 256 * 1024;
export const DEFAULT_TERMINAL_MAX_CONCURRENT = 4;
export const DEFAULT_TERMINAL_MAX_SESSIONS = 32;
export const TERMINAL_MAX_EVENT_BYTES = 32 * 1024;
export const TERMINAL_MAX_EVENT_COUNT = 2_000;

const ID_RE = /^[A-Za-z0-9_-]{1,160}$/;
const TITLE_MAX = 200;
const COMMAND_RE = /^fixture\.(?:echo|progress|sleep|fail)$/;
const TERMINAL_SECRET_RE = /(token|api[_-]?key|cookie|localstorage|sessionstorage|authorization|password|secret)\s*[:=]\s*[^\s,;]+/gi;

function text(value, max = 600) {
  return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max);
}

function redactTerminal(value) {
  const redacted = redactValue(value);
  if (typeof redacted !== "string") return redacted;
  return redacted.replace(TERMINAL_SECRET_RE, (match) => `${match.split(/[:=]/, 1)[0]}=[redacted]`);
}

function safeId(value, fallback = "") {
  const candidate = String(value ?? "").trim();
  return ID_RE.test(candidate) ? candidate : fallback;
}

function objectValue(value, fallback = {}) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : fallback;
}

function nowValue(clock) {
  const value = typeof clock === "function" ? clock() : Date.now();
  return Number.isFinite(Number(value)) ? Number(value) : Date.now();
}

function encode(value, fallback = {}, maxBytes = TERMINAL_MAX_EVENT_BYTES) {
  let normalized = redactTerminal(value === undefined ? fallback : value);
  if (typeof normalized === "string") normalized = normalized.slice(0, maxBytes);
  let result;
  try { result = JSON.stringify(normalized); } catch { result = JSON.stringify(fallback); }
  if (Buffer.byteLength(result, "utf8") <= maxBytes) return result;
  return JSON.stringify({ truncated: true, value: String(result).slice(0, maxBytes - 64) });
}

function decode(value, fallback = {}) {
  if (value === null || value === undefined || value === "") return fallback;
  try {
    const parsed = JSON.parse(String(value));
    return parsed === null ? fallback : parsed;
  } catch {
    return fallback;
  }
}

function clampInteger(value, low, high, fallback) {
  const number = Number(value);
  if (!Number.isInteger(number)) return fallback;
  return Math.max(low, Math.min(high, number));
}

function normalizeCwd(value) {
  const cwd = text(value, 120).trim();
  if (!cwd || cwd === "fixture://workspace") return "fixture://workspace";
  throw new TerminalError(422, "cwd is not allowed for the fixture adapter", "cwd_not_allowed");
}

function normalizeEnv(value) {
  if (value === undefined || value === null) return {};
  if (!value || typeof value !== "object" || Array.isArray(value) || Object.keys(value).length) {
    throw new TerminalError(422, "environment variables are not allowed for the fixture adapter", "environment_not_allowed");
  }
  return {};
}

function normalizeCommand(value) {
  const command = text(value || "fixture.echo", 160).trim();
  if (!COMMAND_RE.test(command) || !TERMINAL_FIXTURE_COMMANDS.includes(command)) {
    throw new TerminalError(403, "command is not allowlisted for the fixture adapter", "command_not_allowed");
  }
  return command;
}

function sessionView(row) {
  if (!row) return null;
  return {
    id: String(row.id),
    owner: String(row.owner || ""),
    tenant_id: String(row.tenant_id || ""),
    session_id: String(row.session_id || ""),
    title: String(row.title || "Fixture terminal"),
    shell: String(row.shell || "fixture"),
    workdir: String(row.workdir || "fixture://workspace"),
    adapter: String(row.adapter || "fixture"),
    command: String(row.command || "fixture.echo"),
    status: String(row.status || "idle"),
    exit_code: row.exit_code === null || row.exit_code === undefined ? null : Number(row.exit_code),
    signal: String(row.signal || ""),
    last_preview: String(row.last_preview || ""),
    created_at: Number(row.created_at || 0),
    updated_at: Number(row.updated_at || 0),
    started_at: row.started_at === null || row.started_at === undefined ? null : Number(row.started_at),
    closed_at: row.closed_at === null || row.closed_at === undefined ? null : Number(row.closed_at),
    idle_at: row.idle_at === null || row.idle_at === undefined ? null : Number(row.idle_at),
    archived: Boolean(row.archived),
    approval_required: Boolean(row.approval_required),
    approved: Boolean(row.approved),
    cols: Number(row.cols || 80),
    rows: Number(row.rows || 24),
    max_runtime_ms: Number(row.max_runtime_ms || DEFAULT_TERMINAL_MAX_RUNTIME_MS),
    max_output_bytes: Number(row.max_output_bytes || DEFAULT_TERMINAL_MAX_OUTPUT_BYTES),
    output_bytes: Number(row.output_bytes || 0),
    process_id: row.process_id ? String(row.process_id) : null,
    result: decode(row.result_json, null),
    error: decode(row.error_json, null),
  };
}

function processView(row) {
  if (!row) return null;
  return {
    id: String(row.id),
    session_id: String(row.session_id || ""),
    owner: String(row.owner || ""),
    tenant_id: String(row.tenant_id || ""),
    adapter: String(row.adapter || "fixture"),
    command: String(row.command || "fixture.echo"),
    status: String(row.status || "queued"),
    pid: Number(row.pid || 0),
    exit_code: row.exit_code === null || row.exit_code === undefined ? null : Number(row.exit_code),
    signal: String(row.signal || ""),
    created_at: Number(row.created_at || 0),
    started_at: row.started_at === null || row.started_at === undefined ? null : Number(row.started_at),
    finished_at: row.finished_at === null || row.finished_at === undefined ? null : Number(row.finished_at),
    updated_at: Number(row.updated_at || 0),
    max_runtime_ms: Number(row.max_runtime_ms || DEFAULT_TERMINAL_MAX_RUNTIME_MS),
    max_output_bytes: Number(row.max_output_bytes || DEFAULT_TERMINAL_MAX_OUTPUT_BYTES),
    output_bytes: Number(row.output_bytes || 0),
    error: decode(row.error_json, null),
    fixture_only: true,
    child_process: false,
  };
}

function eventView(row) {
  if (!row) return null;
  return {
    id: Number(row.id),
    session_id: String(row.session_id || ""),
    seq: Number(row.seq || 0),
    stream: String(row.stream || "system"),
    event: String(row.event || "message"),
    data: decode(row.data_json, {}),
    created_at: Number(row.created_at || 0),
    terminal: Boolean(row.terminal),
  };
}

function auditView(row) {
  return {
    id: Number(row.id),
    session_id: String(row.session_id || ""),
    process_id: String(row.process_id || ""),
    owner: String(row.owner || ""),
    tenant_id: String(row.tenant_id || ""),
    action: String(row.action || ""),
    detail: decode(row.detail_json, {}),
    created_at: Number(row.created_at || 0),
  };
}

export class TerminalError extends Error {
  constructor(status, detail, code = "terminal_error", options = {}) {
    super(detail, options);
    this.name = "TerminalError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

export function terminalScopeMatches(value, scope = {}) {
  if (!value) return false;
  if (scope.admin) return !scope.tenantId || String(value.tenant_id || "") === String(scope.tenantId || "");
  return String(value.owner || "") === String(scope.owner || "") && String(value.tenant_id || "") === String(scope.tenantId || "");
}

export function parseCliEvents(input) {
  let entries = input;
  if (typeof input === "string") {
    entries = input.split(/\r?\n/).map((line) => line.trim()).filter(Boolean).map((line) => {
      try { return JSON.parse(line); } catch { return { type: "text", content: line }; }
    });
  }
  if (!Array.isArray(entries)) entries = [entries];
  if (entries.length > 500) throw new TerminalError(413, "CLI event stream is too large", "cli_events_too_large");
  return entries.map((entry) => {
    const value = objectValue(entry, { type: "text", content: String(entry ?? "") });
    const raw = String(value.type || value.kind || value.event || "text").toLowerCase();
    const type = raw === "token" || raw === "delta" || raw === "message" ? "text"
      : ["text", "tool", "permission", "question", "error", "usage", "final", "cancelled", "start"].includes(raw) ? raw
        : "text";
    const content = value.content ?? value.text ?? value.message ?? value.data ?? "";
    return {
      type,
      content: redactTerminal(content),
      tool: type === "tool" ? redactTerminal(value.tool || value.name || "") : undefined,
      usage: type === "usage" ? redactTerminal(value.usage || value) : undefined,
      request_id: text(value.request_id || value.id || "", 160) || undefined,
    };
  });
}

export function websocketAccept(key) {
  return createHash("sha1").update(`${String(key || "")}258EAFA5-E914-47DA-95CA-C5AB0DC85B11`).digest("base64");
}

function websocketFrame(payload, opcode = 1) {
  const body = Buffer.isBuffer(payload) ? payload : Buffer.from(String(payload), "utf8");
  let header;
  if (body.length < 126) header = Buffer.from([0x80 | opcode, body.length]);
  else if (body.length <= 0xffff) {
    header = Buffer.alloc(4);
    header[0] = 0x80 | opcode; header[1] = 126; header.writeUInt16BE(body.length, 2);
  } else {
    header = Buffer.alloc(10);
    header[0] = 0x80 | opcode; header[1] = 127; header.writeBigUInt64BE(BigInt(body.length), 2);
  }
  return Buffer.concat([header, body]);
}

export function rejectWebSocketUpgrade(socket, status, detail) {
  if (!socket || socket.destroyed) return;
  const reason = status === 401 ? "Unauthorized" : status === 403 ? "Forbidden" : status === 404 ? "Not Found" : "Service Unavailable";
  const body = `${detail}\n`;
  socket.end(`HTTP/1.1 ${status} ${reason}\r\nConnection: close\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: ${Buffer.byteLength(body)}\r\n\r\n${body}`);
}

export class TerminalStore {
  constructor({ dataDir, filename = TERMINAL_DB_FILENAME, clock = Date.now } = {}) {
    this.dataDir = dataDir;
    this.filename = filename;
    this.clock = clock;
    this.db = null;
    this.listeners = new Map();
  }

  now() { return nowValue(this.clock); }

  _database() {
    if (this.db) return this.db;
    let db;
    try {
      db = openDatabase({ dataDir: this.dataDir, filename: this.filename });
      const integrity = db.prepare("PRAGMA integrity_check").get();
      if (String(integrity?.integrity_check || "").toLowerCase() !== "ok") throw new TerminalError(503, "terminal database integrity check failed", "terminal_store_corrupt");
      const version = Number(db.prepare("PRAGMA user_version").get()?.user_version || 0);
      if (version > TERMINAL_SCHEMA_VERSION) throw new TerminalError(503, "terminal database schema is newer than this runtime", "terminal_store_schema_unsupported");
      db.exec(`
        CREATE TABLE IF NOT EXISTS terminal_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS terminal_sessions (
          id TEXT PRIMARY KEY, owner TEXT NOT NULL DEFAULT '', tenant_id TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '',
          title TEXT NOT NULL DEFAULT 'Fixture terminal', shell TEXT NOT NULL DEFAULT 'fixture', workdir TEXT NOT NULL DEFAULT 'fixture://workspace',
          adapter TEXT NOT NULL DEFAULT 'fixture', command TEXT NOT NULL DEFAULT 'fixture.echo', status TEXT NOT NULL DEFAULT 'idle',
          exit_code INTEGER, signal TEXT NOT NULL DEFAULT '', last_preview TEXT NOT NULL DEFAULT '',
          created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, started_at INTEGER, closed_at INTEGER, idle_at INTEGER,
          archived INTEGER NOT NULL DEFAULT 0, approval_required INTEGER NOT NULL DEFAULT 0, approved INTEGER NOT NULL DEFAULT 1,
          cols INTEGER NOT NULL DEFAULT 80, rows INTEGER NOT NULL DEFAULT 24, max_runtime_ms INTEGER NOT NULL DEFAULT ${DEFAULT_TERMINAL_MAX_RUNTIME_MS},
          max_output_bytes INTEGER NOT NULL DEFAULT ${DEFAULT_TERMINAL_MAX_OUTPUT_BYTES}, output_bytes INTEGER NOT NULL DEFAULT 0,
          process_id TEXT, result_json TEXT, error_json TEXT
        );
        CREATE TABLE IF NOT EXISTS terminal_processes (
          id TEXT PRIMARY KEY, session_id TEXT NOT NULL, owner TEXT NOT NULL DEFAULT '', tenant_id TEXT NOT NULL DEFAULT '',
          adapter TEXT NOT NULL DEFAULT 'fixture', command TEXT NOT NULL DEFAULT 'fixture.echo', status TEXT NOT NULL DEFAULT 'queued', pid INTEGER NOT NULL DEFAULT 0,
          exit_code INTEGER, signal TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL, started_at INTEGER, finished_at INTEGER, updated_at INTEGER NOT NULL,
          max_runtime_ms INTEGER NOT NULL DEFAULT ${DEFAULT_TERMINAL_MAX_RUNTIME_MS}, max_output_bytes INTEGER NOT NULL DEFAULT ${DEFAULT_TERMINAL_MAX_OUTPUT_BYTES},
          output_bytes INTEGER NOT NULL DEFAULT 0, error_json TEXT
        );
        CREATE TABLE IF NOT EXISTS terminal_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, seq INTEGER NOT NULL, stream TEXT NOT NULL DEFAULT 'system', event TEXT NOT NULL,
          data_json TEXT NOT NULL DEFAULT '{}', created_at INTEGER NOT NULL, terminal INTEGER NOT NULL DEFAULT 0, UNIQUE(session_id, seq)
        );
        CREATE TABLE IF NOT EXISTS terminal_audit (
          id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL DEFAULT '', process_id TEXT NOT NULL DEFAULT '', owner TEXT NOT NULL DEFAULT '', tenant_id TEXT NOT NULL DEFAULT '',
          action TEXT NOT NULL, detail_json TEXT NOT NULL DEFAULT '{}', created_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS terminal_sessions_scope_idx ON terminal_sessions(owner, tenant_id, updated_at DESC);
        CREATE INDEX IF NOT EXISTS terminal_process_scope_idx ON terminal_processes(owner, tenant_id, updated_at DESC);
        CREATE INDEX IF NOT EXISTS terminal_events_session_idx ON terminal_events(session_id, seq);
        CREATE INDEX IF NOT EXISTS terminal_audit_scope_idx ON terminal_audit(owner, tenant_id, created_at DESC);
      `);
      db.prepare("INSERT OR REPLACE INTO terminal_meta (key, value) VALUES ('schema_version', ?)").run(String(TERMINAL_SCHEMA_VERSION));
      db.exec(`PRAGMA user_version = ${TERMINAL_SCHEMA_VERSION}`);
      this.db = db;
      return db;
    } catch (error) {
      try { db?.close(); } catch {}
      if (error instanceof TerminalError) throw error;
      throw new TerminalError(503, "unable to open terminal database", "terminal_store_corrupt", { cause: error });
    }
  }

  close() {
    this.listeners.clear();
    if (this.db) { this.db.close(); this.db = null; }
  }

  _notify(event) {
    if (!event) return;
    for (const listener of [...(this.listeners.get(event.session_id) || [])]) {
      try { listener(event); } catch {}
    }
  }

  onEvent(sessionId, listener) {
    const id = safeId(sessionId);
    if (!id || typeof listener !== "function") return () => {};
    const bucket = this.listeners.get(id) || new Set();
    bucket.add(listener); this.listeners.set(id, bucket);
    return () => { bucket.delete(listener); if (!bucket.size) this.listeners.delete(id); };
  }

  _eventDb(db, sessionId, event, data = {}, { stream = "system", terminal = false, createdAt = this.now() } = {}) {
    const last = db.prepare("SELECT COALESCE(MAX(seq), 0) AS seq FROM terminal_events WHERE session_id=?").get(sessionId);
    const seq = Number(last?.seq || 0) + 1;
    const result = db.prepare("INSERT INTO terminal_events (session_id, seq, stream, event, data_json, created_at, terminal) VALUES (?, ?, ?, ?, ?, ?, ?)")
      .run(sessionId, seq, text(stream, 30) || "system", text(event, 80) || "message", encode(data), createdAt, terminal ? 1 : 0);
    const row = eventView(db.prepare("SELECT * FROM terminal_events WHERE id=?").get(result.lastInsertRowid));
    const count = Number(db.prepare("SELECT COUNT(*) AS count FROM terminal_events WHERE session_id=?").get(sessionId)?.count || 0);
    if (count > TERMINAL_MAX_EVENT_COUNT) db.prepare("DELETE FROM terminal_events WHERE session_id=? AND id NOT IN (SELECT id FROM terminal_events WHERE session_id=? ORDER BY seq DESC LIMIT ?)").run(sessionId, sessionId, TERMINAL_MAX_EVENT_COUNT);
    return row;
  }

  _auditDb(db, { sessionId = "", processId = "", owner = "", tenantId = "", action, detail = {}, createdAt = this.now() } = {}) {
    db.prepare("INSERT INTO terminal_audit (session_id, process_id, owner, tenant_id, action, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)")
      .run(safeId(sessionId), safeId(processId), text(owner, 180), text(tenantId, 180), text(action, 120), encode(detail), createdAt);
  }

  createSession({ id = randomUUID(), owner = "", tenantId = "", sessionId = "", title = "Fixture terminal", command = "fixture.echo", payload = {}, cwd = "fixture://workspace", env = {}, approvalRequired = false, approved = true, cols = 80, rows = 24, maxRuntimeMs = DEFAULT_TERMINAL_MAX_RUNTIME_MS, maxOutputBytes = DEFAULT_TERMINAL_MAX_OUTPUT_BYTES, autoStart = true } = {}) {
    const sessionIdValue = safeId(id);
    if (!sessionIdValue) throw new TerminalError(422, "invalid terminal session id", "invalid_terminal_session_id");
    const commandValue = normalizeCommand(command);
    const cwdValue = normalizeCwd(cwd);
    normalizeEnv(env);
    const now = this.now();
    const processId = randomUUID();
    const runtime = clampInteger(maxRuntimeMs, 50, 15 * 60_000, DEFAULT_TERMINAL_MAX_RUNTIME_MS);
    const outputLimit = clampInteger(maxOutputBytes, 256, 1024 * 1024, DEFAULT_TERMINAL_MAX_OUTPUT_BYTES);
    const db = this._database();
    let event;
    const session = transaction(db, () => {
      db.prepare(`INSERT INTO terminal_sessions
        (id, owner, tenant_id, session_id, title, shell, workdir, adapter, command, status, created_at, updated_at, idle_at, approval_required, approved, cols, rows, max_runtime_ms, max_output_bytes, process_id)
        VALUES (?, ?, ?, ?, ?, 'fixture', ?, 'fixture', ?, 'idle', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`)
        .run(sessionIdValue, text(owner, 180), text(tenantId, 180), text(sessionId, 160), text(title || "Fixture terminal", TITLE_MAX) || "Fixture terminal", cwdValue, commandValue,
          now, now, now, approvalRequired ? 1 : 0, approved ? 1 : 0, clampInteger(cols, 1, 300, 80), clampInteger(rows, 1, 200, 24), runtime, outputLimit, processId);
      db.prepare(`INSERT INTO terminal_processes
        (id, session_id, owner, tenant_id, adapter, command, status, created_at, updated_at, max_runtime_ms, max_output_bytes)
        VALUES (?, ?, ?, ?, 'fixture', ?, ?, ?, ?, ?, ?)`)
        .run(processId, sessionIdValue, text(owner, 180), text(tenantId, 180), commandValue, approvalRequired && !approved ? "waiting_approval" : "queued", now, now, runtime, outputLimit);
      event = this._eventDb(db, sessionIdValue, "created", { status: "idle", process_id: processId, adapter: "fixture", command: commandValue, payload: objectValue(payload), auto_start: Boolean(autoStart) }, { createdAt: now });
      this._auditDb(db, { sessionId: sessionIdValue, processId, owner, tenantId, action: "session_created", detail: { adapter: "fixture", command: commandValue, approval_required: Boolean(approvalRequired) }, createdAt: now });
      return sessionView(db.prepare("SELECT * FROM terminal_sessions WHERE id=?").get(sessionIdValue));
    });
    this._notify(event);
    return { session, process: this.getProcess(processId), auto_start: Boolean(autoStart) };
  }

  getSession(id) { return sessionView(this._database().prepare("SELECT * FROM terminal_sessions WHERE id=?").get(safeId(id))); }

  listSessions({ owner = "", tenantId = "", limit = 100 } = {}) {
    const clauses = []; const values = [];
    if (owner) { clauses.push("owner=?"); values.push(String(owner)); }
    if (tenantId) { clauses.push("tenant_id=?"); values.push(String(tenantId)); }
    values.push(Math.max(1, Math.min(500, Number(limit) || 100)));
    const where = clauses.length ? ` WHERE ${clauses.join(" AND ")}` : "";
    return this._database().prepare(`SELECT * FROM terminal_sessions${where} ORDER BY updated_at DESC LIMIT ?`).all(...values).map(sessionView);
  }

  updateSession(id, patch = {}) {
    const current = this.getSession(id);
    if (!current) return null;
    const title = patch.title === undefined ? current.title : text(patch.title, TITLE_MAX);
    const now = this.now();
    const db = this._database();
    let event;
    const result = transaction(db, () => {
      db.prepare("UPDATE terminal_sessions SET title=?, updated_at=? WHERE id=?").run(title || "Fixture terminal", now, current.id);
      this._auditDb(db, { sessionId: current.id, processId: current.process_id, owner: current.owner, tenantId: current.tenant_id, action: "session_updated", detail: { title }, createdAt: now });
      event = this._eventDb(db, current.id, "session", { action: "updated", title }, { createdAt: now });
      return sessionView(db.prepare("SELECT * FROM terminal_sessions WHERE id=?").get(current.id));
    });
    this._notify(event);
    return result;
  }

  approveSession(id, approved = true) {
    const current = this.getSession(id);
    if (!current) return null;
    const now = this.now();
    const db = this._database();
    let event;
    const result = transaction(db, () => {
      db.prepare("UPDATE terminal_sessions SET approved=?, updated_at=? WHERE id=?").run(approved ? 1 : 0, now, current.id);
      db.prepare("UPDATE terminal_processes SET status=?, updated_at=? WHERE id=? AND status='waiting_approval'").run(approved ? "queued" : "failed", now, current.process_id);
      event = this._eventDb(db, current.id, approved ? "approval_granted" : "approval_denied", { approved: Boolean(approved) }, { createdAt: now, terminal: !approved });
      this._auditDb(db, { sessionId: current.id, processId: current.process_id, owner: current.owner, tenantId: current.tenant_id, action: approved ? "approval_granted" : "approval_denied", detail: {}, createdAt: now });
      return sessionView(db.prepare("SELECT * FROM terminal_sessions WHERE id=?").get(current.id));
    });
    this._notify(event);
    return result;
  }

  getProcess(id) { return processView(this._database().prepare("SELECT * FROM terminal_processes WHERE id=?").get(safeId(id))); }

  listProcesses({ owner = "", tenantId = "", sessionId = "", limit = 100 } = {}) {
    const clauses = []; const values = [];
    if (owner) { clauses.push("owner=?"); values.push(String(owner)); }
    if (tenantId) { clauses.push("tenant_id=?"); values.push(String(tenantId)); }
    if (sessionId) { clauses.push("session_id=?"); values.push(String(sessionId)); }
    values.push(Math.max(1, Math.min(500, Number(limit) || 100)));
    const where = clauses.length ? ` WHERE ${clauses.join(" AND ")}` : "";
    return this._database().prepare(`SELECT * FROM terminal_processes${where} ORDER BY updated_at DESC LIMIT ?`).all(...values).map(processView);
  }

  createReplacementProcess(sessionId, { command, maxRuntimeMs, maxOutputBytes } = {}) {
    const session = this.getSession(sessionId);
    if (!session) throw new TerminalError(404, "terminal session not found", "terminal_not_found");
    const processId = randomUUID();
    const commandValue = normalizeCommand(command || session.command);
    const now = this.now();
    const runtime = clampInteger(maxRuntimeMs, 50, 15 * 60_000, session.max_runtime_ms);
    const outputLimit = clampInteger(maxOutputBytes, 256, 1024 * 1024, session.max_output_bytes);
    const db = this._database();
    let event;
    const process = transaction(db, () => {
      db.prepare("INSERT INTO terminal_processes (id, session_id, owner, tenant_id, adapter, command, status, created_at, updated_at, max_runtime_ms, max_output_bytes) VALUES (?, ?, ?, ?, 'fixture', ?, 'queued', ?, ?, ?, ?)")
        .run(processId, session.id, session.owner, session.tenant_id, commandValue, now, now, runtime, outputLimit);
      db.prepare("UPDATE terminal_sessions SET process_id=?, status='idle', exit_code=NULL, signal='', error_json=NULL, result_json=NULL, started_at=NULL, closed_at=NULL, idle_at=?, max_runtime_ms=?, max_output_bytes=?, output_bytes=0, updated_at=? WHERE id=?")
        .run(processId, now, runtime, outputLimit, now, session.id);
      event = this._eventDb(db, session.id, "restarted", { old_process_id: session.process_id, process_id: processId, status: "idle" }, { createdAt: now });
      this._auditDb(db, { sessionId: session.id, processId, owner: session.owner, tenantId: session.tenant_id, action: "process_restarted", detail: { old_process_id: session.process_id }, createdAt: now });
      return processView(db.prepare("SELECT * FROM terminal_processes WHERE id=?").get(processId));
    });
    this._notify(event);
    return process;
  }

  startProcess(processId) {
    const process = this.getProcess(processId);
    if (!process) return null;
    const session = this.getSession(process.session_id);
    if (!session) return null;
    if (process.status === "waiting_approval") throw new TerminalError(409, "terminal process requires approval", "approval_required");
    if (process.status === "running") return process;
    if (TERMINAL_TERMINAL_PROCESS_STATUSES.has(process.status)) throw new TerminalError(409, "terminal process is already terminal", "process_terminal");
    const now = this.now();
    const db = this._database();
    let event;
    const result = transaction(db, () => {
      db.prepare("UPDATE terminal_processes SET status='running', started_at=COALESCE(started_at, ?), updated_at=? WHERE id=? AND status='queued'").run(now, now, process.id);
      db.prepare("UPDATE terminal_sessions SET status='live', started_at=COALESCE(started_at, ?), updated_at=? WHERE id=?").run(now, now, session.id);
      event = this._eventDb(db, session.id, "started", { status: "running", process_id: process.id }, { createdAt: now });
      this._auditDb(db, { sessionId: session.id, processId: process.id, owner: process.owner, tenantId: process.tenant_id, action: "process_started", detail: { adapter: "fixture", command: process.command }, createdAt: now });
      return processView(db.prepare("SELECT * FROM terminal_processes WHERE id=?").get(process.id));
    });
    this._notify(event);
    return result;
  }

  appendEvent(sessionId, eventName, data = {}, { stream = "system", terminal = false } = {}) {
    const id = safeId(sessionId);
    const session = this.getSession(id);
    if (!session) return null;
    const db = this._database();
    const event = transaction(db, () => this._eventDb(db, id, eventName, data, { stream, terminal, createdAt: this.now() }));
    this._notify(event);
    return event;
  }

  setOutput(sessionId, processId, content) {
    const session = this.getSession(sessionId);
    const process = this.getProcess(processId);
    if (!session || !process) return { event: null, truncated: false, content: "" };
    const value = text(redactTerminal(content), TERMINAL_MAX_EVENT_BYTES);
    const remaining = Math.max(0, process.max_output_bytes - process.output_bytes);
    const clipped = value.slice(0, remaining);
    const truncated = clipped.length < value.length;
    const now = this.now();
    const db = this._database();
    let event;
    transaction(db, () => {
      const bytes = Buffer.byteLength(clipped, "utf8");
      db.prepare("UPDATE terminal_processes SET output_bytes=output_bytes+?, updated_at=? WHERE id=?").run(bytes, now, process.id);
      db.prepare("UPDATE terminal_sessions SET output_bytes=output_bytes+?, last_preview=?, updated_at=? WHERE id=?").run(bytes, text(redactTerminal(clipped).slice(-1000), 1000), now, session.id);
      event = this._eventDb(db, session.id, "output", { data: clipped, content: clipped, process_id: process.id }, { stream: "output", createdAt: now });
    });
    this._notify(event);
    if (truncated) this.appendEvent(session.id, "output_truncated", { process_id: process.id, max_output_bytes: process.max_output_bytes }, { stream: "system", terminal: true });
    return { event, truncated, content: clipped };
  }

  input(sessionId, processId, value) {
    const session = this.getSession(sessionId);
    const process = this.getProcess(processId);
    if (!session || !process) throw new TerminalError(404, "terminal session not found", "terminal_not_found");
    if (process.status === "waiting_approval") throw new TerminalError(409, "terminal process requires approval", "approval_required");
    if (process.status !== "running") throw new TerminalError(409, "terminal process is not running", "process_not_running");
    const content = text(redactTerminal(value), 8_000);
    const now = this.now();
    const db = this._database();
    let event;
    transaction(db, () => {
      event = this._eventDb(db, session.id, "input", { data: content, content, process_id: process.id }, { stream: "input", createdAt: now });
      this._auditDb(db, { sessionId: session.id, processId: process.id, owner: process.owner, tenantId: process.tenant_id, action: "terminal_input", detail: { bytes: Buffer.byteLength(content, "utf8") }, createdAt: now });
      db.prepare("UPDATE terminal_sessions SET idle_at=?, updated_at=? WHERE id=?").run(now, now, session.id);
    });
    this._notify(event);
    return event;
  }

  resize(sessionId, processId, cols, rows) {
    const session = this.getSession(sessionId);
    const process = this.getProcess(processId);
    if (!session || !process) throw new TerminalError(404, "terminal session not found", "terminal_not_found");
    const width = clampInteger(cols, 1, 300, 80);
    const height = clampInteger(rows, 1, 200, 24);
    const now = this.now();
    const db = this._database();
    let event;
    transaction(db, () => {
      db.prepare("UPDATE terminal_sessions SET cols=?, rows=?, idle_at=?, updated_at=? WHERE id=?").run(width, height, now, now, session.id);
      event = this._eventDb(db, session.id, "resize", { cols: width, rows: height, process_id: process.id }, { stream: "system", createdAt: now });
      this._auditDb(db, { sessionId: session.id, processId: process.id, owner: process.owner, tenantId: process.tenant_id, action: "terminal_resize", detail: { cols: width, rows: height }, createdAt: now });
    });
    this._notify(event);
    return this.getSession(session.id);
  }

  finishProcess(processId, status, { exitCode = null, signal = "", error = null, result = null, reason = "" } = {}) {
    const process = this.getProcess(processId);
    if (!process || TERMINAL_TERMINAL_PROCESS_STATUSES.has(process.status)) return process;
    const session = this.getSession(process.session_id);
    if (!session) return process;
    const normalized = TERMINAL_TERMINAL_PROCESS_STATUSES.has(String(status)) ? String(status) : "failed";
    const now = this.now();
    const db = this._database();
    let event;
    const updated = transaction(db, () => {
      db.prepare("UPDATE terminal_processes SET status=?, exit_code=?, signal=?, error_json=?, finished_at=?, updated_at=? WHERE id=?")
        .run(normalized, exitCode === null ? null : Number(exitCode), text(signal, 40), error ? encode(error) : null, now, now, process.id);
      db.prepare("UPDATE terminal_sessions SET status='closed', exit_code=?, signal=?, error_json=?, result_json=?, closed_at=?, idle_at=?, updated_at=? WHERE id=?")
        .run(exitCode === null ? null : Number(exitCode), text(signal, 40), error ? encode(error) : null, result ? encode(result) : null, now, now, now, session.id);
      event = this._eventDb(db, session.id, normalized === "succeeded" ? "exit" : normalized === "orphaned" ? "orphaned" : normalized === "cancelled" ? "cancelled" : "error", {
        status: normalized, process_id: process.id, exit_code: exitCode, signal: text(signal, 40), reason: text(reason, 160), error: error ? redactTerminal(error) : null, result: result ? redactTerminal(result) : null,
      }, { stream: "system", terminal: true, createdAt: now });
      this._auditDb(db, { sessionId: session.id, processId: process.id, owner: process.owner, tenantId: process.tenant_id, action: `process_${normalized}`, detail: { exit_code: exitCode, signal: text(signal, 40), reason: text(reason, 160) }, createdAt: now });
      return processView(db.prepare("SELECT * FROM terminal_processes WHERE id=?").get(process.id));
    });
    this._notify(event);
    return updated;
  }

  recoverOrphans() {
    const db = this._database();
    const rows = db.prepare("SELECT id FROM terminal_processes WHERE status='running'").all();
    const recovered = [];
    for (const row of rows) {
      const item = this.finishProcess(row.id, "orphaned", { signal: "SIGKILL", reason: "runtime_restart" });
      if (item) recovered.push(item);
    }
    return recovered;
  }

  closeSession(id, { reason = "user_close", archived = false } = {}) {
    const session = this.getSession(id);
    if (!session) return null;
    const process = session.process_id ? this.getProcess(session.process_id) : null;
    if (process && !TERMINAL_TERMINAL_PROCESS_STATUSES.has(process.status)) this.finishProcess(process.id, "cancelled", { signal: "SIGTERM", reason });
    const current = this.getSession(id);
    const now = this.now();
    const db = this._database();
    let event;
    const result = transaction(db, () => {
      db.prepare("UPDATE terminal_sessions SET status=?, archived=?, closed_at=COALESCE(closed_at, ?), updated_at=? WHERE id=?")
        .run(archived ? "archived" : "closed", archived ? 1 : 0, now, now, id);
      event = this._eventDb(db, id, archived ? "archived" : "closed", { reason: text(reason, 160), status: archived ? "archived" : "closed" }, { stream: "system", terminal: true, createdAt: now });
      this._auditDb(db, { sessionId: id, processId: current?.process_id, owner: current?.owner, tenantId: current?.tenant_id, action: archived ? "session_archived" : "session_closed", detail: { reason }, createdAt: now });
      return sessionView(db.prepare("SELECT * FROM terminal_sessions WHERE id=?").get(id));
    });
    this._notify(event);
    return result;
  }

  listEvents(sessionId, { from = 0, limit = 2000 } = {}) {
    return this._database().prepare("SELECT * FROM terminal_events WHERE session_id=? AND seq>? ORDER BY seq ASC LIMIT ?")
      .all(safeId(sessionId), Math.max(0, Number(from) || 0), Math.max(1, Math.min(TERMINAL_MAX_EVENT_COUNT, Number(limit) || TERMINAL_MAX_EVENT_COUNT))).map(eventView);
  }

  auditLog({ sessionId = "", processId = "", owner = "", tenantId = "", limit = 200 } = {}) {
    const clauses = []; const values = [];
    if (sessionId) { clauses.push("session_id=?"); values.push(String(sessionId)); }
    if (processId) { clauses.push("process_id=?"); values.push(String(processId)); }
    if (owner) { clauses.push("owner=?"); values.push(String(owner)); }
    if (tenantId) { clauses.push("tenant_id=?"); values.push(String(tenantId)); }
    values.push(Math.max(1, Math.min(500, Number(limit) || 200)));
    const where = clauses.length ? ` WHERE ${clauses.join(" AND ")}` : "";
    return this._database().prepare(`SELECT * FROM terminal_audit${where} ORDER BY created_at DESC LIMIT ?`).all(...values).map(auditView);
  }

  cleanupIdle({ idleMs = DEFAULT_TERMINAL_IDLE_MS, now = this.now() } = {}) {
    const cutoff = Number(now) - Math.max(1_000, Number(idleMs) || DEFAULT_TERMINAL_IDLE_MS);
    const rows = this._database().prepare("SELECT id FROM terminal_sessions WHERE status IN ('idle','live') AND updated_at<?").all(cutoff);
    return rows.map((row) => this.closeSession(row.id, { reason: "idle_timeout" })).filter(Boolean);
  }
}

function makeAbortError(reason = "cancelled") {
  const error = new Error(reason);
  error.name = "AbortError";
  error.reason = reason;
  return error;
}

function sleepWithSignal(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) { reject(makeAbortError(signal.reason || "cancelled")); return; }
    const timer = setTimeout(() => { signal.removeEventListener("abort", onAbort); resolve(); }, ms);
    const onAbort = () => { clearTimeout(timer); reject(makeAbortError(signal.reason || "cancelled")); };
    signal.addEventListener("abort", onAbort, { once: true });
    timer.unref?.();
  });
}

export class TerminalService {
  constructor({ dataDir, store, clock = Date.now, autoStart = true, tickMs = DEFAULT_TERMINAL_TICK_MS, idleMs = DEFAULT_TERMINAL_IDLE_MS, maxConcurrent = DEFAULT_TERMINAL_MAX_CONCURRENT, maxSessions = DEFAULT_TERMINAL_MAX_SESSIONS } = {}) {
    this.clock = clock;
    this.store = store || new TerminalStore({ dataDir, clock });
    this.ownsStore = !store;
    this.autoStart = autoStart !== false;
    this.tickMs = Math.max(10, Number(tickMs) || DEFAULT_TERMINAL_TICK_MS);
    this.idleMs = Math.max(1_000, Number(idleMs) || DEFAULT_TERMINAL_IDLE_MS);
    this.maxConcurrent = Math.max(1, Math.min(32, Number(maxConcurrent) || DEFAULT_TERMINAL_MAX_CONCURRENT));
    this.maxSessions = Math.max(1, Math.min(500, Number(maxSessions) || DEFAULT_TERMINAL_MAX_SESSIONS));
    this.active = new Map();
    this.subscribers = new Map();
    this.websockets = new Set();
    this.closed = false;
    this.recovered = this.store.recoverOrphans();
    this.cleanupTimer = setInterval(() => {
      try { this.cleanup(); } catch {}
    }, this.tickMs * 10);
    this.cleanupTimer.unref?.();
  }

  getSession(id) { return this.store.getSession(id); }
  listSessions(scope = {}) { return this.store.listSessions(scope); }
  getProcess(id) { return this.store.getProcess(id); }
  listProcesses(scope = {}) { return this.store.listProcesses(scope); }
  listEvents(id, options = {}) { return this.store.listEvents(id, options); }
  auditLog(options = {}) { return this.store.auditLog(options); }

  _activeCount() { return this.active.size; }

  createSession(options = {}) {
    const shouldStart = options.autoStart === undefined ? this.autoStart : options.autoStart;
    if (shouldStart && options.approved !== false && this._activeCount() >= this.maxConcurrent) {
      throw new TerminalError(429, "terminal process concurrency limit reached", "process_limit");
    }
    if (this.store.listSessions({ owner: options.owner, tenantId: options.tenantId, limit: this.maxSessions + 1 }).length >= this.maxSessions) {
      throw new TerminalError(429, "terminal session limit reached", "session_limit");
    }
    const created = this.store.createSession({ ...options, autoStart: shouldStart });
    const session = created.session;
    if (created.auto_start && session.approved && this._activeCount() < this.maxConcurrent) {
      this.startProcess(session.process_id);
    }
    return { session: this.getSession(session.id), process: this.getProcess(session.process_id) };
  }

  startProcess(processId) {
    if (this.active.has(processId)) return this.store.getProcess(processId);
    if (this._activeCount() >= this.maxConcurrent) throw new TerminalError(429, "terminal process concurrency limit reached", "process_limit");
    const process = this.store.startProcess(processId);
    if (!process) return null;
    const controller = new AbortController();
    const active = { controller, timer: null, startedAt: nowValue(this.clock), outputTruncated: false };
    this.active.set(process.id, active);
    this._runFixture(process, active).catch(() => {});
    return this.store.getProcess(process.id);
  }

  async _runFixture(process, active) {
    let timeoutReason = "";
    const timeout = setTimeout(() => { timeoutReason = "timeout"; active.controller.abort("timeout"); }, process.max_runtime_ms);
    timeout.unref?.();
    try {
      if (process.command === "fixture.echo") {
        const output = this.store.setOutput(process.session_id, process.id, "fixture.echo ready\n");
        if (output.truncated) {
          this.store.finishProcess(process.id, "failed", { exitCode: 1, error: { code: "output_limit", detail: "terminal output limit exceeded" }, reason: "output_limit" });
          return;
        }
        await sleepWithSignal(1, active.controller.signal);
        this.store.finishProcess(process.id, "succeeded", { exitCode: 0, result: { command: process.command, deterministic: true } });
      } else if (process.command === "fixture.progress") {
        const events = this.store.listEvents(process.session_id, { limit: 10 });
        const payload = payloadFromEvents(events);
        const steps = clampInteger(payload.steps, 1, 100, 3);
        const delayMs = clampInteger(payload.delay_ms, 1, 1_000, 5);
        for (let index = 1; index <= steps; index += 1) {
          await sleepWithSignal(delayMs, active.controller.signal);
          const content = `fixture.progress ${index}/${steps}\n`;
          const output = this.store.setOutput(process.session_id, process.id, content);
          this.store.appendEvent(process.session_id, "progress", { progress: Math.round(index * 100 / steps), content: output.content, process_id: process.id }, { stream: "system", terminal: false });
          if (output.truncated) { active.outputTruncated = true; break; }
        }
        if (active.outputTruncated) this.store.finishProcess(process.id, "failed", { exitCode: 1, error: { code: "output_limit", detail: "terminal output limit exceeded" }, reason: "output_limit" });
        else this.store.finishProcess(process.id, "succeeded", { exitCode: 0, result: { command: process.command, deterministic: true } });
      } else if (process.command === "fixture.sleep") {
        const events = this.store.listEvents(process.session_id, { limit: 10 });
        const delayMs = clampInteger(payloadFromEvents(events).ms, 1, process.max_runtime_ms * 2, 100);
        await sleepWithSignal(delayMs, active.controller.signal);
        this.store.finishProcess(process.id, "succeeded", { exitCode: 0, result: { slept_ms: delayMs, deterministic: true } });
      } else if (process.command === "fixture.fail") {
        const output = this.store.setOutput(process.session_id, process.id, "fixture.fail\n");
        if (output.truncated) {
          this.store.finishProcess(process.id, "failed", { exitCode: 1, error: { code: "output_limit", detail: "terminal output limit exceeded" }, reason: "output_limit" });
          return;
        }
        await sleepWithSignal(1, active.controller.signal);
        this.store.finishProcess(process.id, "failed", { exitCode: 1, error: { code: "fixture_failure", detail: "deterministic fixture failure" }, reason: "fixture_failure" });
      }
    } catch (error) {
      const reason = timeoutReason || error?.reason || "cancelled";
      if (reason === "timeout") this.store.finishProcess(process.id, "timed_out", { exitCode: null, signal: "SIGTERM", error: { code: "process_timeout", detail: "terminal process timed out" }, reason });
      else if (reason === "kill") this.store.finishProcess(process.id, "killed", { signal: "SIGKILL", reason });
      else this.store.finishProcess(process.id, "cancelled", { signal: "SIGTERM", reason });
    } finally {
      clearTimeout(timeout);
      this.active.delete(process.id);
    }
  }

  input(sessionId, value) {
    const session = this.store.getSession(sessionId);
    if (!session) throw new TerminalError(404, "terminal session not found", "terminal_not_found");
    const event = this.store.input(session.id, session.process_id, value);
    if (String(value || "").length) this.store.setOutput(session.id, session.process_id, `fixture.input ${text(value, 8_000)}\n`);
    return event;
  }

  resize(sessionId, cols, rows) {
    const session = this.store.getSession(sessionId);
    if (!session) throw new TerminalError(404, "terminal session not found", "terminal_not_found");
    return this.store.resize(session.id, session.process_id, cols, rows);
  }

  approve(sessionId, approved = true) {
    const session = this.store.approveSession(sessionId, approved);
    if (session && approved) this.startProcess(session.process_id);
    return { session: this.store.getSession(sessionId), process: this.store.getProcess(session.process_id) };
  }

  stop(processId, { kill = false, reason = "api_stop" } = {}) {
    const process = this.store.getProcess(processId);
    if (!process) throw new TerminalError(404, "process not found", "process_not_found");
    const active = this.active.get(process.id);
    if (active) { active.controller.abort(kill ? "kill" : "cancelled"); return this.store.getProcess(process.id); }
    if (!TERMINAL_TERMINAL_PROCESS_STATUSES.has(process.status)) return this.store.finishProcess(process.id, kill ? "killed" : "cancelled", { signal: kill ? "SIGKILL" : "SIGTERM", reason });
    return process;
  }

  restart(processId) {
    const process = this.store.getProcess(processId);
    if (!process) throw new TerminalError(404, "process not found", "process_not_found");
    if (this.active.has(process.id)) this.stop(process.id, { kill: false, reason: "restart" });
    const session = this.store.getSession(process.session_id);
    if (!session) throw new TerminalError(404, "terminal session not found", "terminal_not_found");
    const replacement = this.store.createReplacementProcess(session.id, { command: process.command, maxRuntimeMs: process.max_runtime_ms, maxOutputBytes: process.max_output_bytes });
    this.startProcess(replacement.id);
    return { session: this.store.getSession(session.id), process: this.store.getProcess(replacement.id) };
  }

  closeSession(sessionId, options = {}) {
    const session = this.store.getSession(sessionId);
    if (!session) throw new TerminalError(404, "terminal session not found", "terminal_not_found");
    const active = this.active.get(session.process_id);
    if (active) active.controller.abort(options.reason || "user_close");
    return this.store.closeSession(session.id, options);
  }

  subscribe(sessionId, response, { from = 0, maxQueue = 256 } = {}) {
    const session = this.store.getSession(sessionId);
    if (!session) return false;
    response.writeHead(200, { "cache-control": "no-cache, no-store", "connection": "keep-alive", "content-type": "text/event-stream; charset=utf-8", "x-accel-buffering": "no" });
    response.write(": connected\n\n");
    const subscriber = { response, queue: [], maxQueue: Math.max(8, Number(maxQueue) || 256), closed: false, paused: false, heartbeat: null };
    const send = (event) => {
      if (subscriber.closed) return;
      const frame = encodeSse(event.event, { ...event.data, session_id: event.session_id, seq: event.seq, terminal: event.terminal });
      if (subscriber.paused || !response.write(frame)) {
        subscriber.paused = true; subscriber.queue.push(frame);
        if (subscriber.queue.length > subscriber.maxQueue) {
          subscriber.closed = true;
          try { response.end(); } catch {}
        }
      }
    };
    for (const event of this.store.listEvents(session.id, { from })) send(event);
    const remove = () => {
      subscriber.closed = true;
      subscriber.unsubscribe?.();
      if (subscriber.heartbeat) clearInterval(subscriber.heartbeat);
      this.subscribers.get(session.id)?.delete(subscriber);
    };
    subscriber.onEvent = send;
    const bucket = this.subscribers.get(session.id) || new Set(); bucket.add(subscriber); this.subscribers.set(session.id, bucket);
    subscriber.unsubscribe = this.store.onEvent(session.id, send);
    response.once?.("drain", () => {
      subscriber.paused = false;
      while (subscriber.queue.length && !subscriber.closed) {
        if (!response.write(subscriber.queue.shift())) { subscriber.paused = true; break; }
      }
    });
    response.once?.("close", remove); response.once?.("error", remove);
    subscriber.heartbeat = setInterval(() => { if (!subscriber.closed) { try { response.write(": heartbeat\n\n"); } catch { remove(); } } }, Math.max(500, this.tickMs * 15));
    subscriber.heartbeat.unref?.();
    const terminal = this.store.listEvents(session.id, { from }).some((event) => event.terminal);
    if (terminal && !response.writableEnded) { try { response.end(); } catch {} }
    return true;
  }

  cleanup() {
    if (this.closed) return [];
    const rows = this.store.cleanupIdle({ idleMs: this.idleMs, now: nowValue(this.clock) });
    for (const row of rows) this.active.delete(row.process_id);
    return rows;
  }

  handleWebSocket(request, socket, head, sessionId, { from = 0 } = {}) {
    const session = this.store.getSession(sessionId);
    if (!session) { rejectWebSocketUpgrade(socket, 404, "terminal session not found"); return true; }
    const key = String(request.headers["sec-websocket-key"] || "").trim();
    if (!key) { rejectWebSocketUpgrade(socket, 400, "missing Sec-WebSocket-Key"); return true; }
    const accept = websocketAccept(key);
    socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
    const client = { socket, buffer: Buffer.alloc(0), closed: false, queue: [], maxQueue: 256, paused: false };
    this.websockets.add(client);
    const removeClient = () => {
      if (client.closed) {
        this.websockets.delete(client);
        return;
      }
      client.closed = true;
      client.unsubscribe?.();
      this.websockets.delete(client);
    };
    client.cleanup = removeClient;
    client.close = () => {
      if (client.closed) return;
      try { socket.end(websocketFrame(Buffer.alloc(0), 8)); } catch {}
      removeClient();
    };
    const send = (message) => {
      if (client.closed || socket.destroyed) return;
      const frame = websocketFrame(JSON.stringify(message));
      if (client.paused || !socket.write(frame)) {
        if (client.paused) client.queue.push(frame);
        else client.paused = true;
        if (client.queue.length > client.maxQueue) { client.closed = true; socket.end(websocketFrame(JSON.stringify({ type: "error", error: "backpressure" }), 8)); }
      }
    };
    client.send = send;
    for (const event of this.store.listEvents(session.id, { from })) send(websocketEvent(event));
    const unsubscribe = this.store.onEvent(session.id, (event) => send(websocketEvent(event)));
    client.unsubscribe = unsubscribe;
    socket.on("drain", () => { client.paused = false; while (client.queue.length && !client.closed) { if (!socket.write(client.queue.shift())) { client.paused = true; break; } } });
    const processChunk = (chunk) => { client.buffer = Buffer.concat([client.buffer, chunk]); this._readWebSocket(socket, client.buffer, session, client); client.buffer = client._remainder || Buffer.alloc(0); };
    if (head?.length) processChunk(head);
    socket.on("data", processChunk);
    socket.on("close", removeClient);
    socket.on("error", removeClient);
    socket.on("end", removeClient);
    return true;
  }

  _readWebSocket(socket, chunk, session, client = null) {
    if (!chunk?.length) return;
    let buffer = Buffer.from(chunk);
    while (buffer.length >= 2) {
      const first = buffer[0]; const second = buffer[1]; const masked = Boolean(second & 0x80); let length = second & 0x7f; let offset = 2;
      if (length === 126) { if (buffer.length < 4) break; length = buffer.readUInt16BE(2); offset = 4; }
      else if (length === 127) { if (buffer.length < 10) break; const long = buffer.readBigUInt64BE(2); if (long > 1_000_000n) { socket.end(); return; } length = Number(long); offset = 10; }
      if (!masked) { socket.end(websocketFrame(JSON.stringify({ type: "error", error: "client_frame_must_be_masked" }), 8)); return; }
      if (buffer.length < offset + 4 + length) break;
      const mask = buffer.subarray(offset, offset + 4); offset += 4;
      const payload = Buffer.alloc(length); for (let index = 0; index < length; index += 1) payload[index] = buffer[offset + index] ^ mask[index % 4];
      buffer = buffer.subarray(offset + length);
      const opcode = first & 0x0f;
      if (opcode === 8) { client?.close?.(); return; }
      if (opcode === 9) { try { socket.write(websocketFrame(payload, 10)); } catch {} continue; }
      if (opcode !== 1) continue;
      let message; try { message = JSON.parse(payload.toString("utf8")); } catch { client?.send?.({ type: "error", error: "invalid_json" }); continue; }
      try {
        if (message.type === "input") this.input(session.id, String(message.data || ""));
        else if (message.type === "resize") this.resize(session.id, message.cols, message.rows);
        else if (message.type === "ping") client?.send?.({ type: "pong" });
        else if (message.type === "close") {
          this.closeSession(session.id, { reason: "ws_close" });
          client?.close?.();
        }
        else client?.send?.({ type: "error", error: "unknown_message" });
      } catch (error) { client?.send?.({ type: "error", error: error.code || "terminal_error", detail: error.detail || "terminal operation failed" }); }
    }
    if (client) client._remainder = buffer;
  }

  close() {
    if (this.closed) return;
    this.closed = true;
    clearInterval(this.cleanupTimer);
    for (const [processId, active] of this.active) {
      active.controller.abort("runtime_closed");
      try { this.store.finishProcess(processId, "orphaned", { signal: "SIGKILL", reason: "runtime_closed" }); } catch {}
    }
    this.active.clear();
    for (const bucket of this.subscribers.values()) for (const subscriber of bucket) {
      subscriber.closed = true; subscriber.unsubscribe?.(); if (subscriber.heartbeat) clearInterval(subscriber.heartbeat); try { subscriber.response.end(); } catch {}
    }
    this.subscribers.clear();
    for (const client of this.websockets) client.close?.();
    this.websockets.clear();
    if (this.ownsStore) this.store.close();
  }
}

function payloadFromEvents(events) {
  const event = events.find((item) => item.event === "created");
  return objectValue(event?.data?.payload, {});
}

function websocketEvent(event) {
  const type = event.event === "output" ? "output"
    : event.event === "exit" ? "exit"
      : event.event === "error" || event.event === "failed" ? "error"
        : event.event === "cancelled" ? "exit" : "system";
  return {
    type,
    event: event.event,
    seq: event.seq,
    session_id: event.session_id,
    stream: event.stream,
    ...(type === "output" ? { data: String(event.data?.data || event.data?.content || "") } : {}),
    ...(type === "exit" ? { exit_code: event.data?.exit_code ?? null, signal: event.data?.signal || "", status: event.data?.status || "cancelled" } : {}),
    ...(type === "error" ? { error: event.data?.error || { code: event.data?.status || "terminal_error" }, detail: event.data?.reason || "terminal process failed" } : {}),
    ...(type === "system" ? { data: redactTerminal(event.data) } : {}),
  };
}
