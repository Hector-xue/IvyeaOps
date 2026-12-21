import { randomUUID } from "node:crypto";
import { openDatabase, transaction } from "./sqlite.mjs";
import { redactValue } from "./business-store.mjs";
import { encodeSse } from "./runtime-stream.mjs";

export const BACKGROUND_DB_FILENAME = "background_jobs.sqlite3";
export const BACKGROUND_SCHEMA_VERSION = 1;
export const DEFAULT_JOB_LEASE_MS = 30_000;
export const DEFAULT_JOB_TICK_MS = 250;
export const DEFAULT_JOB_TIMEOUT_MS = 5 * 60_000;
export const DEFAULT_JOB_RETENTION_MS = 7 * 24 * 60 * 60_000;
export const MAX_JOB_PAYLOAD_BYTES = 128 * 1024;
export const MAX_JOB_RESULT_BYTES = 512 * 1024;
export const JOB_STATUSES = Object.freeze([
  "queued", "running", "succeeded", "failed", "cancelled", "timed_out",
  "skipped", "orphaned", "delegated",
]);
export const TERMINAL_JOB_STATUSES = new Set(["succeeded", "failed", "cancelled", "timed_out", "skipped", "orphaned", "delegated"]);
export const ACTIVE_JOB_STATUSES = new Set(["queued", "running"]);

const MAX_ID_LENGTH = 160;
const MAX_TEXT_LENGTH = 600;
const MAX_EVENT_COUNT = 2_000;
const JOB_KIND_RE = /^[A-Za-z0-9_.:-]{1,160}$/;
const SENSITIVE_ERROR_RE = /(token|secret|password|cookie|authorization|api[_-]?key|localstorage|sessionstorage)/i;

function asText(value, max = MAX_TEXT_LENGTH) {
  return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max);
}

function safeId(value, fallback = "") {
  const id = String(value ?? "").trim();
  return id && id.length <= MAX_ID_LENGTH ? id : fallback;
}

function objectValue(value, fallback = {}) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : fallback;
}

function serialize(value, fallback = {}, field = "job json", maxBytes = MAX_JOB_RESULT_BYTES) {
  const normalized = value === null || value === undefined ? fallback : redactValue(value);
  let encoded;
  try {
    encoded = JSON.stringify(normalized);
  } catch (error) {
    throw new BackgroundJobStoreError(`unable to serialize ${field}`, "job_json_invalid", 422, { cause: error });
  }
  if (!encoded || Buffer.byteLength(encoded, "utf8") > maxBytes) {
    throw new BackgroundJobStoreError(`${field} is too large`, "job_payload_too_large", 413);
  }
  return encoded;
}

function parse(value, fallback = {}, field = "job json") {
  if (value === null || value === undefined || String(value) === "") return fallback;
  try {
    const parsed = JSON.parse(String(value));
    return parsed === null ? fallback : parsed;
  } catch (error) {
    throw new BackgroundJobStoreError(`invalid ${field}`, "job_store_corrupt", 503, { cause: error });
  }
}

function numberOrNull(value) {
  return value === null || value === undefined ? null : Number(value);
}

function nowValue(clock) {
  const value = typeof clock === "function" ? clock() : Date.now();
  return Number.isFinite(Number(value)) ? Number(value) : Date.now();
}

function clampProgress(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return 0;
  return Math.max(0, Math.min(100, Math.round(number)));
}

function stableJson(value) {
  return JSON.stringify(redactValue(value));
}

function redactError(error) {
  if (!error) return null;
  const code = asText(error.code || error.name || "job_error", 120);
  const message = asText(error.detail || error.message || error, 600);
  return {
    code: SENSITIVE_ERROR_RE.test(code) ? "job_error" : code,
    detail: redactValue(message),
    retriable: error.retriable === true,
  };
}

function validateKind(kind) {
  const value = String(kind || "").trim();
  if (!JOB_KIND_RE.test(value)) throw new BackgroundJobStoreError("kind is invalid", "invalid_job_kind", 422);
  return value;
}

function validateIdempotency(value) {
  const key = asText(value, 200).trim();
  if (key && !/^[A-Za-z0-9_.:-]{1,200}$/.test(key)) {
    throw new BackgroundJobStoreError("idempotency_key is invalid", "invalid_idempotency_key", 422);
  }
  return key;
}

function normalizePolicy(value) {
  const policy = String(value || "queue").trim().toLowerCase();
  return ["queue", "skip", "allow"].includes(policy) ? policy : "queue";
}

function normalizeTrigger(trigger = {}) {
  const value = objectValue(trigger);
  const type = String(value.type || "manual").trim().toLowerCase();
  if (!["manual", "interval", "cron", "scheduled", "record", "event", "webhook"].includes(type)) {
    throw new BackgroundJobStoreError("trigger type is invalid", "invalid_trigger", 422);
  }
  const out = { ...redactValue(value), type };
  if (type === "interval") {
    const every = Number(value.every_ms ?? value.interval_ms);
    if (!Number.isInteger(every) || every < 100 || every > 366 * 24 * 60 * 60_000) {
      throw new BackgroundJobStoreError("interval trigger requires every_ms between 100 and 31622400000", "invalid_trigger", 422);
    }
    out.every_ms = every;
  }
  if (type === "cron" || type === "scheduled") {
    out.type = type;
    out.cron = asText(value.cron, 120).trim();
    parseCron(out.cron);
  }
  if (["record", "event", "webhook"].includes(type)) {
    out.event = asText(value.event || value.event_type || "", 160);
    if (type !== "webhook" && !out.event) throw new BackgroundJobStoreError("event trigger requires event", "invalid_trigger", 422);
  }
  if (value.misfire_policy !== undefined) {
    const misfire = String(value.misfire_policy).toLowerCase();
    out.misfire_policy = ["fire_once", "skip", "catch_up"].includes(misfire) ? misfire : "fire_once";
  } else out.misfire_policy = "fire_once";
  return out;
}

const CRON_RANGES = [[0, 59], [0, 23], [1, 31], [1, 12], [0, 6]];

function parseCronField(spec, low, high) {
  const output = new Set();
  for (const rawPart of String(spec || "").split(",")) {
    let part = rawPart.trim();
    if (!part) throw new BackgroundJobStoreError("cron field is empty", "invalid_cron", 422);
    let step = 1;
    if (part.includes("/")) {
      const pieces = part.split("/");
      if (pieces.length !== 2 || !/^\d+$/.test(pieces[1]) || Number(pieces[1]) < 1) throw new BackgroundJobStoreError("cron step is invalid", "invalid_cron", 422);
      step = Number(pieces[1]);
      part = pieces[0] || "*";
    }
    let start;
    let end;
    if (part === "*") {
      start = low; end = high;
    } else if (/^\d+-\d+$/.test(part)) {
      [start, end] = part.split("-").map(Number);
    } else if (/^\d+$/.test(part)) {
      start = Number(part); end = start;
    } else throw new BackgroundJobStoreError("cron field is invalid", "invalid_cron", 422);
    if (start < low || end > high || start > end) throw new BackgroundJobStoreError("cron field is out of range", "invalid_cron", 422);
    for (let value = start; value <= end; value += step) output.add(value);
  }
  if (!output.size) throw new BackgroundJobStoreError("cron field has no values", "invalid_cron", 422);
  return output;
}

export function parseCron(expr) {
  const fields = String(expr || "").trim().split(/\s+/);
  if (fields.length !== 5) throw new BackgroundJobStoreError("cron requires five fields", "invalid_cron", 422);
  return fields.map((field, index) => parseCronField(field, ...CRON_RANGES[index]));
}

export function nextCronFire(expr, after = Date.now()) {
  const [minute, hour, day, month, weekday] = parseCron(expr);
  const fields = String(expr).trim().split(/\s+/);
  const dayStar = fields[2] === "*";
  const weekdayStar = fields[4] === "*";
  const start = new Date(Number(after));
  start.setSeconds(0, 0);
  start.setMinutes(start.getMinutes() + 1);
  const limit = start.getTime() + 366 * 24 * 60 * 60_000;
  for (let current = start; current.getTime() <= limit; current.setMinutes(current.getMinutes() + 1)) {
    if (!minute.has(current.getMinutes()) || !hour.has(current.getHours()) || !month.has(current.getMonth() + 1)) continue;
    const dayMatch = day.has(current.getDate());
    const weekdayMatch = weekday.has((current.getDay()) % 7);
    const matches = dayStar && weekdayStar
      ? true
      : dayStar ? weekdayMatch
        : weekdayStar ? dayMatch
          : dayMatch || weekdayMatch;
    if (matches) return current.getTime();
  }
  throw new BackgroundJobStoreError("cron has no fire time within one year", "invalid_cron", 422);
}

function nextTriggerRun(trigger, after, now = after) {
  const type = String(trigger?.type || "manual");
  if (type === "interval") return Math.max(Number(now) + 1, Number(after) + Number(trigger.every_ms));
  if (type === "cron" || type === "scheduled") return nextCronFire(trigger.cron, Math.max(Number(after), Number(now)));
  return 0;
}

function definitionView(row) {
  if (!row) return null;
  return {
    id: String(row.id),
    owner: String(row.owner || ""),
    tenant_id: String(row.tenant_id || ""),
    session_id: String(row.session_id || ""),
    name: String(row.name || ""),
    kind: String(row.kind || ""),
    payload: parse(row.payload_json, {}, "job_definitions.payload_json"),
    trigger: parse(row.trigger_json, { type: "manual" }, "job_definitions.trigger_json"),
    status: String(row.status || "disabled"),
    enabled: Boolean(row.enabled),
    concurrency_policy: normalizePolicy(row.concurrency_policy),
    max_concurrent: Number(row.max_concurrent || 1),
    max_attempts: Number(row.max_attempts || 1),
    retriable: Boolean(row.retriable),
    retry_backoff_ms: Number(row.retry_backoff_ms || 250),
    timeout_ms: Number(row.timeout_ms || DEFAULT_JOB_TIMEOUT_MS),
    retention_ms: Number(row.retention_ms || DEFAULT_JOB_RETENTION_MS),
    created_at: Number(row.created_at || 0),
    updated_at: Number(row.updated_at || 0),
    next_run_at: Number(row.next_run_at || 0),
    last_run_at: numberOrNull(row.last_run_at),
    idempotency_key: String(row.idempotency_key || ""),
    approval_required: Boolean(row.approval_required),
    policy: parse(row.policy_json, {}, "job_definitions.policy_json"),
  };
}

function runView(row) {
  if (!row) return null;
  return {
    id: String(row.id),
    definition_id: row.definition_id ? String(row.definition_id) : null,
    owner: String(row.owner || ""),
    tenant_id: String(row.tenant_id || ""),
    session_id: String(row.session_id || ""),
    kind: String(row.kind || ""),
    trigger: String(row.trigger || "manual"),
    status: String(row.status || "queued"),
    payload: parse(row.payload_json, {}, "job_runs.payload_json"),
    progress: clampProgress(row.progress),
    message: String(row.message || ""),
    result: parse(row.result_json, null, "job_runs.result_json"),
    error: parse(row.error_json, null, "job_runs.error_json"),
    created_at: Number(row.created_at || 0),
    started_at: numberOrNull(row.started_at),
    finished_at: numberOrNull(row.finished_at),
    attempt: Number(row.attempt || 0),
    max_attempts: Number(row.max_attempts || 1),
    retriable: Boolean(row.retriable),
    retry_backoff_ms: Number(row.retry_backoff_ms || 250),
    timeout_ms: Number(row.timeout_ms || DEFAULT_JOB_TIMEOUT_MS),
    lease_owner: String(row.lease_owner || ""),
    lease_until: numberOrNull(row.lease_until),
    lease_expired: row.lease_until !== null && row.lease_until !== undefined && Number(row.lease_until) <= Date.now(),
    cancel_requested: Boolean(row.cancel_requested),
    next_attempt_at: Number(row.next_attempt_at || 0),
    idempotency_key: String(row.idempotency_key || ""),
    parent_run_id: row.parent_run_id ? String(row.parent_run_id) : null,
  };
}

function eventView(row) {
  if (!row) return null;
  return {
    id: Number(row.id),
    run_id: String(row.run_id),
    seq: Number(row.seq || 0),
    event: String(row.event || "message"),
    data: parse(row.data_json, {}, "job_events.data_json"),
    created_at: Number(row.created_at || 0),
    terminal: Boolean(row.terminal),
  };
}

export class BackgroundJobStoreError extends Error {
  constructor(message, code = "background_job_error", status = 503, options = {}) {
    super(message, options);
    this.name = "BackgroundJobStoreError";
    this.code = code;
    this.status = status;
  }
}

export class BackgroundJobPolicyError extends BackgroundJobStoreError {
  constructor(message, code = "job_policy_denied", status = 409, options = {}) {
    super(message, code, status, options);
    this.name = "BackgroundJobPolicyError";
  }
}

export class BackgroundJobStore {
  constructor({ dataDir, filename = BACKGROUND_DB_FILENAME, clock = Date.now } = {}) {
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
      if (String(integrity?.integrity_check || "").toLowerCase() !== "ok") throw new BackgroundJobStoreError("background job database integrity check failed", "job_store_corrupt", 503);
      const currentVersion = Number(db.prepare("PRAGMA user_version").get()?.user_version || 0);
      if (currentVersion > BACKGROUND_SCHEMA_VERSION) throw new BackgroundJobStoreError(`background job schema ${currentVersion} is newer than ${BACKGROUND_SCHEMA_VERSION}`, "job_store_schema_unsupported", 503);
      db.exec(`
        CREATE TABLE IF NOT EXISTS background_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS job_definitions (
          id TEXT PRIMARY KEY, owner TEXT NOT NULL DEFAULT '', tenant_id TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '',
          name TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL, payload_json TEXT NOT NULL DEFAULT '{}', trigger_json TEXT NOT NULL DEFAULT '{"type":"manual"}',
          status TEXT NOT NULL DEFAULT 'enabled', enabled INTEGER NOT NULL DEFAULT 1,
          concurrency_policy TEXT NOT NULL DEFAULT 'queue', max_concurrent INTEGER NOT NULL DEFAULT 1,
          max_attempts INTEGER NOT NULL DEFAULT 1, retriable INTEGER NOT NULL DEFAULT 0, retry_backoff_ms INTEGER NOT NULL DEFAULT 250,
          timeout_ms INTEGER NOT NULL DEFAULT ${DEFAULT_JOB_TIMEOUT_MS}, retention_ms INTEGER NOT NULL DEFAULT ${DEFAULT_JOB_RETENTION_MS},
          created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, next_run_at INTEGER NOT NULL DEFAULT 0, last_run_at INTEGER,
          idempotency_key TEXT NOT NULL DEFAULT '', approval_required INTEGER NOT NULL DEFAULT 0,
          policy_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE TABLE IF NOT EXISTS job_runs (
          id TEXT PRIMARY KEY, definition_id TEXT, owner TEXT NOT NULL DEFAULT '', tenant_id TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '',
          kind TEXT NOT NULL, trigger TEXT NOT NULL DEFAULT 'manual', status TEXT NOT NULL DEFAULT 'queued', payload_json TEXT NOT NULL DEFAULT '{}',
          progress INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '', result_json TEXT, error_json TEXT,
          created_at INTEGER NOT NULL, started_at INTEGER, finished_at INTEGER, attempt INTEGER NOT NULL DEFAULT 0,
          max_attempts INTEGER NOT NULL DEFAULT 1, retriable INTEGER NOT NULL DEFAULT 0, retry_backoff_ms INTEGER NOT NULL DEFAULT 250,
          timeout_ms INTEGER NOT NULL DEFAULT ${DEFAULT_JOB_TIMEOUT_MS}, lease_owner TEXT NOT NULL DEFAULT '', lease_until INTEGER,
          cancel_requested INTEGER NOT NULL DEFAULT 0, next_attempt_at INTEGER NOT NULL DEFAULT 0, idempotency_key TEXT NOT NULL DEFAULT '',
          parent_run_id TEXT
        );
        CREATE TABLE IF NOT EXISTS job_attempts (
          id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, attempt INTEGER NOT NULL, status TEXT NOT NULL,
          started_at INTEGER NOT NULL, finished_at INTEGER, error_json TEXT, UNIQUE(run_id, attempt)
        );
        CREATE TABLE IF NOT EXISTS job_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, seq INTEGER NOT NULL, event TEXT NOT NULL,
          data_json TEXT NOT NULL DEFAULT '{}', created_at INTEGER NOT NULL, terminal INTEGER NOT NULL DEFAULT 0,
          UNIQUE(run_id, seq)
        );
        CREATE TABLE IF NOT EXISTS job_audit (
          id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL DEFAULT '', definition_id TEXT NOT NULL DEFAULT '',
          owner TEXT NOT NULL DEFAULT '', tenant_id TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '',
          action TEXT NOT NULL, detail_json TEXT NOT NULL DEFAULT '{}', created_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS job_definitions_due_idx ON job_definitions(enabled, status, next_run_at);
        CREATE INDEX IF NOT EXISTS job_runs_status_idx ON job_runs(status, next_attempt_at, created_at);
        CREATE INDEX IF NOT EXISTS job_runs_scope_idx ON job_runs(owner, tenant_id, session_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS job_runs_definition_idx ON job_runs(definition_id, status, created_at DESC);
        CREATE INDEX IF NOT EXISTS job_runs_idempotency_idx ON job_runs(owner, tenant_id, session_id, idempotency_key);
        CREATE INDEX IF NOT EXISTS job_events_run_idx ON job_events(run_id, seq);
        CREATE INDEX IF NOT EXISTS job_audit_run_idx ON job_audit(run_id, created_at DESC);
      `);
      db.prepare("INSERT OR REPLACE INTO background_meta (key, value) VALUES ('schema_version', ?)").run(String(BACKGROUND_SCHEMA_VERSION));
      db.exec(`PRAGMA user_version = ${BACKGROUND_SCHEMA_VERSION}`);
      this.db = db;
      return db;
    } catch (error) {
      try { db?.close(); } catch {}
      if (error instanceof BackgroundJobStoreError) throw error;
      throw new BackgroundJobStoreError("unable to open background job database", "job_store_corrupt", 503, { cause: error });
    }
  }

  close() {
    this.listeners.clear();
    if (this.db) { this.db.close(); this.db = null; }
  }

  _notify(event) {
    if (!event) return;
    for (const listener of [...(this.listeners.get(event.run_id) || [])]) {
      try { listener(event); } catch {}
    }
  }

  onEvent(runId, listener) {
    const id = safeId(runId);
    if (!id || typeof listener !== "function") return () => {};
    const bucket = this.listeners.get(id) || new Set();
    bucket.add(listener); this.listeners.set(id, bucket);
    return () => { bucket.delete(listener); if (!bucket.size) this.listeners.delete(id); };
  }

  _eventDb(db, runId, event, data, terminal, createdAt = this.now()) {
    const last = db.prepare("SELECT COALESCE(MAX(seq), 0) AS seq FROM job_events WHERE run_id=?").get(String(runId));
    const seq = Number(last?.seq || 0) + 1;
    const result = db.prepare("INSERT INTO job_events (run_id, seq, event, data_json, created_at, terminal) VALUES (?, ?, ?, ?, ?, ?)")
      .run(String(runId), seq, asText(event, 120), serialize(data, {}, "job_events.data_json"), createdAt, terminal ? 1 : 0);
    const row = eventView(db.prepare("SELECT * FROM job_events WHERE id=?").get(result.lastInsertRowid));
    const count = Number(db.prepare("SELECT COUNT(*) AS count FROM job_events WHERE run_id=?").get(String(runId))?.count || 0);
    if (count > MAX_EVENT_COUNT) db.prepare("DELETE FROM job_events WHERE run_id=? AND id NOT IN (SELECT id FROM job_events WHERE run_id=? ORDER BY seq DESC LIMIT ?)").run(String(runId), String(runId), MAX_EVENT_COUNT);
    return row;
  }

  _auditDb(db, { runId = "", definitionId = "", owner = "", tenantId = "", sessionId = "", action, detail = {}, createdAt = this.now() } = {}) {
    db.prepare("INSERT INTO job_audit (run_id, definition_id, owner, tenant_id, session_id, action, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
      .run(safeId(runId), safeId(definitionId), asText(owner, 180), asText(tenantId, 180), asText(sessionId, 180), asText(action, 120), serialize(detail, {}, "job_audit.detail_json"), createdAt);
  }

  createDefinition({ id = randomUUID(), owner = "", tenantId = "", sessionId = "", name = "", kind, payload = {}, trigger = {}, enabled = true, concurrencyPolicy = "queue", maxConcurrent = 1, maxAttempts = 1, retriable = false, retryBackoffMs = 250, timeoutMs = DEFAULT_JOB_TIMEOUT_MS, retentionMs = DEFAULT_JOB_RETENTION_MS, idempotencyKey = "", approvalRequired = false, policy = {} } = {}) {
    const definitionId = safeId(id);
    if (!definitionId) throw new BackgroundJobStoreError("invalid definition id", "invalid_job_id", 422);
    const normalizedKind = validateKind(kind);
    const normalizedTrigger = normalizeTrigger(trigger);
    const normalizedKey = validateIdempotency(idempotencyKey);
    const normalizedPayload = objectValue(payload);
    const encodedPayload = serialize(normalizedPayload, {}, "job_definitions.payload_json", MAX_JOB_PAYLOAD_BYTES);
    const normalizedPolicy = objectValue(policy);
    const now = this.now();
    const safeMaxConcurrent = Math.max(1, Math.min(32, Number(maxConcurrent) || 1));
    const safeMaxAttempts = Math.max(1, Math.min(10, Number(maxAttempts) || 1));
    const safeTimeout = Math.max(50, Math.min(15 * 60_000, Number(timeoutMs) || DEFAULT_JOB_TIMEOUT_MS));
    const nextRun = enabled ? nextTriggerRun(normalizedTrigger, now, now) : 0;
    const db = this._database();
    const definition = transaction(db, () => {
      db.prepare(`INSERT INTO job_definitions
        (id, owner, tenant_id, session_id, name, kind, payload_json, trigger_json, status, enabled, concurrency_policy, max_concurrent,
         max_attempts, retriable, retry_backoff_ms, timeout_ms, retention_ms, created_at, updated_at, next_run_at, idempotency_key, approval_required, policy_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`)
        .run(definitionId, asText(owner, 180), asText(tenantId, 180), asText(sessionId, 160), asText(name || normalizedKind, 200), normalizedKind,
          encodedPayload, serialize(normalizedTrigger, { type: "manual" }, "job_definitions.trigger_json"), enabled ? "enabled" : "disabled", enabled ? 1 : 0,
          normalizePolicy(concurrencyPolicy), safeMaxConcurrent, safeMaxAttempts, retriable ? 1 : 0, Math.max(0, Math.min(60_000, Number(retryBackoffMs) || 250)),
          safeTimeout, Math.max(60_000, Number(retentionMs) || DEFAULT_JOB_RETENTION_MS), now, now, nextRun, normalizedKey, approvalRequired ? 1 : 0,
          serialize(normalizedPolicy, {}, "job_definitions.policy_json"));
      this._auditDb(db, { definitionId, owner, tenantId, sessionId, action: "definition_created", detail: { kind: normalizedKind, trigger: normalizedTrigger }, createdAt: now });
      return definitionView(db.prepare("SELECT * FROM job_definitions WHERE id=?").get(definitionId));
    });
    return definition;
  }

  getDefinition(id) {
    const definitionId = safeId(id);
    if (!definitionId) return null;
    return definitionView(this._database().prepare("SELECT * FROM job_definitions WHERE id=?").get(definitionId));
  }

  listDefinitions({ owner = "", tenantId = "", sessionId = "", status = "", limit = 100 } = {}) {
    const clauses = [];
    const values = [];
    if (owner) { clauses.push("owner=?"); values.push(String(owner)); }
    if (tenantId) { clauses.push("tenant_id=?"); values.push(String(tenantId)); }
    if (sessionId) { clauses.push("session_id=?"); values.push(String(sessionId)); }
    if (status) { clauses.push("status=?"); values.push(String(status)); }
    values.push(Math.max(1, Math.min(500, Number(limit) || 100)));
    const where = clauses.length ? ` WHERE ${clauses.join(" AND ")}` : "";
    return this._database().prepare(`SELECT * FROM job_definitions${where} ORDER BY updated_at DESC LIMIT ?`).all(...values).map(definitionView);
  }

  updateDefinition(id, patch = {}) {
    const definitionId = safeId(id);
    const current = this.getDefinition(definitionId);
    if (!current) return null;
    const trigger = patch.trigger === undefined ? current.trigger : normalizeTrigger(patch.trigger);
    const payload = patch.payload === undefined ? current.payload : objectValue(patch.payload);
    const enabled = patch.enabled === undefined ? current.enabled : Boolean(patch.enabled);
    const status = patch.status === undefined ? (enabled ? "enabled" : "disabled") : String(patch.status);
    if (!["enabled", "disabled", "paused"].includes(status)) throw new BackgroundJobStoreError("definition status is invalid", "invalid_definition_status", 422);
    const now = this.now();
    const nextRun = enabled && status === "enabled"
      ? (patch.nextRunAt === undefined ? nextTriggerRun(trigger, now, now) : Math.max(0, Number(patch.nextRunAt) || 0))
      : 0;
    const db = this._database();
    const result = transaction(db, () => {
      db.prepare(`UPDATE job_definitions SET name=?, payload_json=?, trigger_json=?, status=?, enabled=?, concurrency_policy=?, max_concurrent=?, max_attempts=?, retriable=?, retry_backoff_ms=?, timeout_ms=?, retention_ms=?, updated_at=?, next_run_at=?, approval_required=?, policy_json=? WHERE id=?`)
        .run(asText(patch.name === undefined ? current.name : patch.name, 200), serialize(payload, {}, "job_definitions.payload_json", MAX_JOB_PAYLOAD_BYTES), serialize(trigger, { type: "manual" }, "job_definitions.trigger_json"), status, enabled ? 1 : 0,
          normalizePolicy(patch.concurrencyPolicy === undefined ? current.concurrency_policy : patch.concurrencyPolicy),
          Math.max(1, Math.min(32, Number(patch.maxConcurrent === undefined ? current.max_concurrent : patch.maxConcurrent) || 1)),
          Math.max(1, Math.min(10, Number(patch.maxAttempts === undefined ? current.max_attempts : patch.maxAttempts) || 1)),
          patch.retriable === undefined ? (current.retriable ? 1 : 0) : (patch.retriable ? 1 : 0),
          Math.max(0, Math.min(60_000, Number(patch.retryBackoffMs === undefined ? current.retry_backoff_ms : patch.retryBackoffMs) || 250)),
          Math.max(50, Math.min(15 * 60_000, Number(patch.timeoutMs === undefined ? current.timeout_ms : patch.timeoutMs) || DEFAULT_JOB_TIMEOUT_MS)),
          Math.max(60_000, Number(patch.retentionMs === undefined ? current.retention_ms : patch.retentionMs) || DEFAULT_JOB_RETENTION_MS), now, nextRun,
          patch.approvalRequired === undefined ? (current.approval_required ? 1 : 0) : (patch.approvalRequired ? 1 : 0),
          serialize(patch.policy === undefined ? current.policy : objectValue(patch.policy), {}, "job_definitions.policy_json"), definitionId);
      this._auditDb(db, { definitionId, owner: current.owner, tenantId: current.tenant_id, sessionId: current.session_id, action: "definition_updated", detail: { status, trigger }, createdAt: now });
      return definitionView(db.prepare("SELECT * FROM job_definitions WHERE id=?").get(definitionId));
    });
    return result;
  }

  createRun({ id = randomUUID(), definitionId = "", owner = "", tenantId = "", sessionId = "", kind, trigger = "manual", payload = {}, maxAttempts = 1, retriable = false, retryBackoffMs = 250, timeoutMs = DEFAULT_JOB_TIMEOUT_MS, idempotencyKey = "", parentRunId = "" } = {}) {
    const runId = safeId(id);
    if (!runId) throw new BackgroundJobStoreError("invalid run id", "invalid_job_id", 422);
    const normalizedKind = validateKind(kind);
    const normalizedKey = validateIdempotency(idempotencyKey);
    const encodedPayload = serialize(objectValue(payload), {}, "job_runs.payload_json", MAX_JOB_PAYLOAD_BYTES);
    const safeMaxAttempts = Math.max(1, Math.min(10, Number(maxAttempts) || 1));
    const safeTimeout = Math.max(50, Math.min(15 * 60_000, Number(timeoutMs) || DEFAULT_JOB_TIMEOUT_MS));
    const db = this._database();
    const now = this.now();
    let replayed = false;
    const output = transaction(db, () => {
      if (normalizedKey) {
        const existing = db.prepare("SELECT * FROM job_runs WHERE owner=? AND tenant_id=? AND session_id=? AND idempotency_key=? ORDER BY created_at DESC LIMIT 1")
          .get(asText(owner, 180), asText(tenantId, 180), asText(sessionId, 160), normalizedKey);
        if (existing) {
          if (String(existing.kind) !== normalizedKind || String(existing.payload_json) !== encodedPayload) throw new BackgroundJobStoreError("idempotency key conflicts with an existing job", "idempotency_conflict", 409);
          replayed = true;
          return runView(existing);
        }
      }
      db.prepare(`INSERT INTO job_runs
        (id, definition_id, owner, tenant_id, session_id, kind, trigger, status, payload_json, progress, message, created_at, attempt, max_attempts, retriable, retry_backoff_ms, timeout_ms, lease_owner, cancel_requested, next_attempt_at, idempotency_key, parent_run_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?, 0, 'queued', ?, 0, ?, ?, ?, ?, '', 0, ?, ?, ?)`)
        .run(runId, safeId(definitionId) || null, asText(owner, 180), asText(tenantId, 180), asText(sessionId, 160), normalizedKind, asText(trigger, 80), encodedPayload, now,
          safeMaxAttempts, retriable ? 1 : 0, Math.max(0, Math.min(60_000, Number(retryBackoffMs) || 250)), safeTimeout, now, normalizedKey, safeId(parentRunId) || null);
      const event = this._eventDb(db, runId, "queued", { status: "queued", trigger: asText(trigger, 80) }, false, now);
      this._auditDb(db, { runId, definitionId, owner, tenantId, sessionId, action: "run_created", detail: { kind: normalizedKind, trigger }, createdAt: now });
      return { run: runView(db.prepare("SELECT * FROM job_runs WHERE id=?").get(runId)), event };
    });
    if (replayed) return { run: output, replayed: true };
    this._notify(output.event);
    return { run: output.run, replayed: false };
  }

  getRun(id) {
    const runId = safeId(id);
    if (!runId) return null;
    return runView(this._database().prepare("SELECT * FROM job_runs WHERE id=?").get(runId));
  }

  deleteRun(id, { owner = "", tenantId = "", sessionId = "", admin = false } = {}) {
    const runId = safeId(id);
    if (!runId) return false;
    const current = this.getRun(runId);
    if (!current) return false;
    if (!admin && ((owner && current.owner !== String(owner)) || (tenantId && current.tenant_id !== String(tenantId)) || (sessionId && current.session_id !== String(sessionId)))) {
      return false;
    }
    if (ACTIVE_JOB_STATUSES.has(current.status)) {
      throw new BackgroundJobPolicyError("active jobs must be cancelled before deletion", "job_active", 409);
    }
    const db = this._database();
    const deleted = transaction(db, () => {
      db.prepare("DELETE FROM job_attempts WHERE run_id=?").run(runId);
      db.prepare("DELETE FROM job_events WHERE run_id=?").run(runId);
      const result = db.prepare("DELETE FROM job_runs WHERE id=?").run(runId);
      if (Number(result.changes || 0) > 0) {
        this._auditDb(db, {
          runId,
          definitionId: current.definition_id || "",
          owner: current.owner,
          tenantId: current.tenant_id,
          sessionId: current.session_id,
          action: "run_deleted",
          detail: { status: current.status },
          createdAt: this.now(),
        });
      }
      return Number(result.changes || 0) > 0;
    });
    this.listeners.delete(runId);
    return deleted;
  }

  listRuns({ owner = "", tenantId = "", sessionId = "", definitionId = "", status = "", limit = 100 } = {}) {
    const clauses = [];
    const values = [];
    if (owner) { clauses.push("owner=?"); values.push(String(owner)); }
    if (tenantId) { clauses.push("tenant_id=?"); values.push(String(tenantId)); }
    if (sessionId) { clauses.push("session_id=?"); values.push(String(sessionId)); }
    if (definitionId) { clauses.push("definition_id=?"); values.push(String(definitionId)); }
    if (status) { clauses.push("status=?"); values.push(String(status)); }
    values.push(Math.max(1, Math.min(500, Number(limit) || 100)));
    const where = clauses.length ? ` WHERE ${clauses.join(" AND ")}` : "";
    return this._database().prepare(`SELECT * FROM job_runs${where} ORDER BY created_at DESC LIMIT ?`).all(...values).map(runView);
  }

  listEvents(runId, { from = 0, limit = 2000 } = {}) {
    const id = safeId(runId);
    if (!id) return [];
    return this._database().prepare("SELECT * FROM job_events WHERE run_id=? AND seq>? ORDER BY seq ASC LIMIT ?").all(id, Math.max(0, Number(from) || 0), Math.max(1, Math.min(MAX_EVENT_COUNT, Number(limit) || MAX_EVENT_COUNT))).map(eventView);
  }

  recordAudit({ runId = "", definitionId = "", owner = "", tenantId = "", sessionId = "", action = "adapter_audit", detail = {} } = {}) {
    const db = this._database();
    this._auditDb(db, { runId, definitionId, owner, tenantId, sessionId, action, detail, createdAt: this.now() });
    return true;
  }

  auditLog({ runId = "", definitionId = "", owner = "", tenantId = "", limit = 100 } = {}) {
    const clauses = [];
    const values = [];
    if (runId) { clauses.push("run_id=?"); values.push(String(runId)); }
    if (definitionId) { clauses.push("definition_id=?"); values.push(String(definitionId)); }
    if (owner) { clauses.push("owner=?"); values.push(String(owner)); }
    if (tenantId) { clauses.push("tenant_id=?"); values.push(String(tenantId)); }
    values.push(Math.max(1, Math.min(500, Number(limit) || 100)));
    const where = clauses.length ? ` WHERE ${clauses.join(" AND ")}` : "";
    return this._database().prepare(`SELECT * FROM job_audit${where} ORDER BY created_at DESC LIMIT ?`).all(...values).map((row) => ({
      id: Number(row.id), run_id: String(row.run_id || ""), definition_id: String(row.definition_id || ""), owner: String(row.owner || ""), tenant_id: String(row.tenant_id || ""), session_id: String(row.session_id || ""), action: String(row.action || ""), detail: parse(row.detail_json, {}, "job_audit.detail_json"), created_at: Number(row.created_at || 0),
    }));
  }

  claimRun(id, { workerId, leaseMs = DEFAULT_JOB_LEASE_MS } = {}) {
    const runId = safeId(id);
    const worker = safeId(workerId);
    if (!runId || !worker) return { state: "invalid", run: null };
    const db = this._database();
    const now = this.now();
    let event = null;
    const result = transaction(db, () => {
      const row = db.prepare("SELECT * FROM job_runs WHERE id=?").get(runId);
      if (!row) return { state: "missing", run: null };
      const current = runView(row);
      if (TERMINAL_JOB_STATUSES.has(current.status)) return { state: "terminal", run: current };
      if (current.status !== "queued") return { state: "not_ready", run: current };
      if (current.next_attempt_at > now) return { state: "not_ready", run: current };
      if (current.lease_until && current.lease_until > now && current.lease_owner !== worker) return { state: "busy", run: current };
      if (current.cancel_requested) {
        db.prepare("UPDATE job_runs SET status='cancelled', finished_at=?, message='cancelled', lease_owner='', lease_until=NULL WHERE id=?").run(now, runId);
        event = this._eventDb(db, runId, "cancelled", { status: "cancelled", reason: "cancel_requested" }, true, now);
        this._auditDb(db, { runId, owner: current.owner, tenantId: current.tenant_id, sessionId: current.session_id, action: "run_cancelled", detail: { reason: "queued_cancel" }, createdAt: now });
        return { state: "cancelled", run: runView(db.prepare("SELECT * FROM job_runs WHERE id=?").get(runId)) };
      }
      if (current.definition_id) {
        const definition = definitionView(db.prepare("SELECT * FROM job_definitions WHERE id=?").get(current.definition_id));
        if (definition && (!definition.enabled || definition.status !== "enabled")) return { state: "definition_paused", run: current };
        if (definition && definition.concurrency_policy !== "allow") {
          const active = Number(db.prepare("SELECT COUNT(*) AS count FROM job_runs WHERE definition_id=? AND status='running' AND lease_until>? AND id!=?").get(current.definition_id, now, runId)?.count || 0);
          if (active >= definition.max_concurrent) {
            if (definition.concurrency_policy === "skip") {
              db.prepare("UPDATE job_runs SET status='skipped', finished_at=?, message='skipped by concurrency policy', lease_owner='', lease_until=NULL WHERE id=?").run(now, runId);
              event = this._eventDb(db, runId, "skipped", { status: "skipped", reason: "concurrency_limit" }, true, now);
              this._auditDb(db, { runId, definitionId: current.definition_id, owner: current.owner, tenantId: current.tenant_id, sessionId: current.session_id, action: "run_skipped", detail: { reason: "concurrency_limit" }, createdAt: now });
              return { state: "skipped", run: runView(db.prepare("SELECT * FROM job_runs WHERE id=?").get(runId)) };
            }
            return { state: "definition_busy", run: current };
          }
        }
      }
      const lease = now + Math.max(1_000, Number(leaseMs) || DEFAULT_JOB_LEASE_MS);
      const attempt = current.attempt + 1;
      db.prepare("UPDATE job_runs SET status='running', started_at=COALESCE(started_at, ?), attempt=?, lease_owner=?, lease_until=?, message='running' WHERE id=?")
        .run(now, attempt, worker, lease, runId);
      db.prepare("INSERT INTO job_attempts (run_id, attempt, status, started_at) VALUES (?, ?, 'running', ?)").run(runId, attempt, now);
      event = this._eventDb(db, runId, "started", { status: "running", attempt, lease_until: lease }, false, now);
      this._auditDb(db, { runId, definitionId: current.definition_id, owner: current.owner, tenantId: current.tenant_id, sessionId: current.session_id, action: "run_claimed", detail: { worker, attempt }, createdAt: now });
      return { state: "claimed", run: runView(db.prepare("SELECT * FROM job_runs WHERE id=?").get(runId)) };
    });
    this._notify(event);
    return result;
  }

  heartbeatRun(id, { workerId, leaseMs = DEFAULT_JOB_LEASE_MS } = {}) {
    const runId = safeId(id); const worker = safeId(workerId);
    if (!runId || !worker) return null;
    const lease = this.now() + Math.max(1_000, Number(leaseMs) || DEFAULT_JOB_LEASE_MS);
    this._database().prepare("UPDATE job_runs SET lease_until=? WHERE id=? AND status='running' AND lease_owner=?").run(lease, runId, worker);
    return this.getRun(runId);
  }

  progressRun(id, progress, message = "", detail = {}) {
    const runId = safeId(id);
    if (!runId) return null;
    const current = this.getRun(runId);
    if (!current || current.status !== "running") return current;
    const value = clampProgress(progress);
    const db = this._database();
    const now = this.now();
    const output = transaction(db, () => {
      db.prepare("UPDATE job_runs SET progress=?, message=? WHERE id=? AND status='running'").run(value, asText(message, 500), runId);
      const event = this._eventDb(db, runId, "progress", { progress: value, message: asText(message, 500), ...objectValue(detail) }, false, now);
      this._auditDb(db, { runId, owner: current.owner, tenantId: current.tenant_id, sessionId: current.session_id, action: "run_progress", detail: { progress: value, message: asText(message, 500) }, createdAt: now });
      return { run: runView(db.prepare("SELECT * FROM job_runs WHERE id=?").get(runId)), event };
    });
    this._notify(output.event);
    return output.run;
  }

  finishRun(id, { result = {}, status = "succeeded", message = "completed" } = {}) {
    const runId = safeId(id);
    if (!runId) return null;
    const current = this.getRun(runId);
    if (!current || TERMINAL_JOB_STATUSES.has(current.status)) return current;
    const finalStatus = ["succeeded", "delegated"].includes(status) ? status : "succeeded";
    const now = this.now();
    const db = this._database();
    const output = transaction(db, () => {
      const safeResult = redactValue(result);
      db.prepare("UPDATE job_runs SET status=?, result_json=?, progress=?, message=?, finished_at=?, lease_owner='', lease_until=NULL WHERE id=?")
        .run(finalStatus, serialize(safeResult, {}, "job_runs.result_json"), finalStatus === "succeeded" ? 100 : current.progress, asText(message, 500), now, runId);
      db.prepare("UPDATE job_attempts SET status=?, finished_at=? WHERE run_id=? AND attempt=? AND status='running'").run(finalStatus, now, runId, current.attempt);
      const event = this._eventDb(db, runId, finalStatus === "delegated" ? "delegated" : "final", { status: finalStatus, result: safeResult, progress: finalStatus === "succeeded" ? 100 : current.progress }, true, now);
      this._auditDb(db, { runId, definitionId: current.definition_id, owner: current.owner, tenantId: current.tenant_id, sessionId: current.session_id, action: finalStatus === "delegated" ? "run_delegated" : "run_succeeded", detail: { status: finalStatus }, createdAt: now });
      if (current.definition_id) db.prepare("UPDATE job_definitions SET last_run_at=?, updated_at=? WHERE id=?").run(now, now, current.definition_id);
      return { run: runView(db.prepare("SELECT * FROM job_runs WHERE id=?").get(runId)), event };
    });
    this._notify(output.event);
    return output.run;
  }

  failRun(id, error, { terminalStatus = "failed", allowRetry = true } = {}) {
    const runId = safeId(id);
    if (!runId) return null;
    const current = this.getRun(runId);
    if (!current || TERMINAL_JOB_STATUSES.has(current.status)) return current;
    const normalized = redactError(error);
    const now = this.now();
    const canRetry = allowRetry && current.retriable && current.attempt < current.max_attempts && !current.cancel_requested;
    const db = this._database();
    const output = transaction(db, () => {
      db.prepare("UPDATE job_attempts SET status='failed', finished_at=?, error_json=? WHERE run_id=? AND attempt=? AND status='running'")
        .run(now, serialize(normalized, {}, "job_attempts.error_json"), runId, current.attempt);
      if (canRetry) {
        const delay = Math.min(60_000, Math.max(0, current.retry_backoff_ms) * (2 ** Math.max(0, current.attempt - 1)));
        const next = now + delay;
        db.prepare("UPDATE job_runs SET status='queued', error_json=?, message=?, next_attempt_at=?, lease_owner='', lease_until=NULL WHERE id=?")
          .run(serialize(normalized, {}, "job_runs.error_json"), `retry scheduled in ${delay}ms`, next, runId);
        const event = this._eventDb(db, runId, "retry", { status: "queued", attempt: current.attempt, next_attempt_at: next, error: normalized }, false, now);
        this._auditDb(db, { runId, definitionId: current.definition_id, owner: current.owner, tenantId: current.tenant_id, sessionId: current.session_id, action: "run_retry_scheduled", detail: { attempt: current.attempt, next_attempt_at: next }, createdAt: now });
        return { run: runView(db.prepare("SELECT * FROM job_runs WHERE id=?").get(runId)), event };
      }
      const status = JOB_STATUSES.includes(terminalStatus) && TERMINAL_JOB_STATUSES.has(terminalStatus) ? terminalStatus : "failed";
      db.prepare("UPDATE job_runs SET status=?, error_json=?, message=?, finished_at=?, lease_owner='', lease_until=NULL WHERE id=?")
        .run(status, serialize(normalized, {}, "job_runs.error_json"), asText(normalized?.detail || "job failed", 500), now, runId);
      const event = this._eventDb(db, runId, status === "orphaned" ? "orphaned" : status === "timed_out" ? "timeout" : "error", { status, error: normalized }, true, now);
      this._auditDb(db, { runId, definitionId: current.definition_id, owner: current.owner, tenantId: current.tenant_id, sessionId: current.session_id, action: `run_${status}`, detail: { error: normalized }, createdAt: now });
      return { run: runView(db.prepare("SELECT * FROM job_runs WHERE id=?").get(runId)), event };
    });
    this._notify(output.event);
    return output.run;
  }

  cancelRun(id, reason = "user_cancel", { force = false } = {}) {
    const runId = safeId(id); if (!runId) return null;
    const current = this.getRun(runId); if (!current || TERMINAL_JOB_STATUSES.has(current.status)) return current;
    const now = this.now(); const db = this._database(); let event = null;
    const skipped = String(reason) === "misfire_skip";
    const run = transaction(db, () => {
      if (current.status === "queued" || force) {
        const status = skipped ? "skipped" : "cancelled";
        db.prepare("UPDATE job_runs SET status=?, cancel_requested=1, finished_at=?, message=?, lease_owner='', lease_until=NULL WHERE id=?").run(status, now, skipped ? "skipped by misfire policy" : "cancelled", runId);
        event = this._eventDb(db, runId, status, { status, reason: asText(reason, 120) }, true, now);
        this._auditDb(db, { runId, definitionId: current.definition_id, owner: current.owner, tenantId: current.tenant_id, sessionId: current.session_id, action: skipped ? "run_skipped" : "run_cancelled", detail: { reason }, createdAt: now });
      } else {
        db.prepare("UPDATE job_runs SET cancel_requested=1, message='cancellation requested' WHERE id=? AND status='running'").run(runId);
        event = this._eventDb(db, runId, "cancel_requested", { status: "running", reason: asText(reason, 120) }, false, now);
        this._auditDb(db, { runId, definitionId: current.definition_id, owner: current.owner, tenantId: current.tenant_id, sessionId: current.session_id, action: "run_cancel_requested", detail: { reason }, createdAt: now });
      }
      return runView(db.prepare("SELECT * FROM job_runs WHERE id=?").get(runId));
    });
    this._notify(event);
    return run;
  }

  resumeRun(id) {
    const runId = safeId(id); if (!runId) return null;
    const current = this.getRun(runId); if (!current) return null;
    if (!["failed", "cancelled", "timed_out", "orphaned", "skipped"].includes(current.status)) return current;
    const now = this.now(); const db = this._database();
    const output = transaction(db, () => {
      db.prepare("UPDATE job_runs SET status='queued', cancel_requested=0, finished_at=NULL, error_json=NULL, message='resumed', next_attempt_at=?, lease_owner='', lease_until=NULL WHERE id=?").run(now, runId);
      const event = this._eventDb(db, runId, "resumed", { status: "queued" }, false, now);
      this._auditDb(db, { runId, definitionId: current.definition_id, owner: current.owner, tenantId: current.tenant_id, sessionId: current.session_id, action: "run_resumed", detail: {}, createdAt: now });
      return { run: runView(db.prepare("SELECT * FROM job_runs WHERE id=?").get(runId)), event };
    });
    this._notify(output.event);
    return output.run;
  }

  recoverStaleRuns({ now = this.now(), leaseMs = DEFAULT_JOB_LEASE_MS } = {}) {
    const db = this._database(); const events = []; const recovered = [];
    const rows = db.prepare("SELECT * FROM job_runs WHERE status='running' AND lease_until IS NOT NULL AND lease_until<=?").all(Number(now));
    for (const row of rows) {
      const current = runView(row);
      const canRetry = current.retriable && current.attempt < current.max_attempts && !current.cancel_requested;
      const output = transaction(db, () => {
        const fresh = runView(db.prepare("SELECT * FROM job_runs WHERE id=?").get(current.id));
        if (!fresh || fresh.status !== "running" || !fresh.lease_until || fresh.lease_until > now) return null;
        const status = canRetry ? "queued" : "orphaned";
        db.prepare("UPDATE job_attempts SET status='orphaned', finished_at=? WHERE run_id=? AND attempt=? AND status='running'").run(now, fresh.id, fresh.attempt);
        if (canRetry) {
          db.prepare("UPDATE job_runs SET status='queued', message='recovered after worker lease expired', next_attempt_at=?, lease_owner='', lease_until=NULL WHERE id=?").run(now + Math.max(0, fresh.retry_backoff_ms), fresh.id);
        } else {
          db.prepare("UPDATE job_runs SET status='orphaned', message='worker lease expired', finished_at=?, lease_owner='', lease_until=NULL WHERE id=?").run(now, fresh.id);
        }
        const event = this._eventDb(db, fresh.id, "recovered", { status, previous_status: "running", worker: fresh.lease_owner }, !canRetry, now);
        this._auditDb(db, { runId: fresh.id, definitionId: fresh.definition_id, owner: fresh.owner, tenantId: fresh.tenant_id, sessionId: fresh.session_id, action: "run_recovered", detail: { status }, createdAt: now });
        return { run: runView(db.prepare("SELECT * FROM job_runs WHERE id=?").get(fresh.id)), event };
      });
      if (output) { recovered.push(output.run); events.push(output.event); }
    }
    for (const event of events) this._notify(event);
    return recovered;
  }

  dueDefinitions(now = this.now()) {
    return this._database().prepare("SELECT * FROM job_definitions WHERE enabled=1 AND status='enabled' AND next_run_at>0 AND next_run_at<=? ORDER BY next_run_at ASC LIMIT 500").all(Number(now)).map(definitionView);
  }

  advanceDefinition(id, expectedNextRun, nextRunAt) {
    const definitionId = safeId(id); if (!definitionId) return null;
    const db = this._database();
    const result = db.prepare("UPDATE job_definitions SET next_run_at=?, updated_at=? WHERE id=? AND enabled=1 AND status='enabled' AND next_run_at=?")
      .run(Math.max(0, Number(nextRunAt) || 0), this.now(), definitionId, Number(expectedNextRun) || 0);
    return Number(result.changes || 0) > 0 ? this.getDefinition(definitionId) : null;
  }

  deleteDefinition(id) {
    const definitionId = safeId(id); if (!definitionId) return false;
    const db = this._database();
    return transaction(db, () => {
      const definition = this.getDefinition(definitionId);
      if (!definition) return false;
      db.prepare("DELETE FROM job_definitions WHERE id=?").run(definitionId);
      this._auditDb(db, { definitionId, owner: definition.owner, tenantId: definition.tenant_id, sessionId: definition.session_id, action: "definition_deleted", detail: {}, createdAt: this.now() });
      return true;
    });
  }

  cleanup({ now = this.now(), before = null, limit = 500 } = {}) {
    const db = this._database();
    const candidates = db.prepare(`SELECT r.id, r.definition_id, r.finished_at, COALESCE(d.retention_ms, ?) AS retention_ms
      FROM job_runs r LEFT JOIN job_definitions d ON d.id=r.definition_id
      WHERE r.status IN (${[...TERMINAL_JOB_STATUSES].map(() => "?").join(",")}) AND r.finished_at IS NOT NULL ORDER BY r.finished_at ASC LIMIT ?`)
      .all(DEFAULT_JOB_RETENTION_MS, ...TERMINAL_JOB_STATUSES, Math.max(1, Math.min(5000, Number(limit) || 500)));
    const cutoff = before === null || before === undefined ? Number(now) : Number(before);
    let removed = 0;
    transaction(db, () => {
      for (const row of candidates) {
        if (Number(row.finished_at) > Math.min(cutoff, Number(now) - Math.max(60_000, Number(row.retention_ms) || DEFAULT_JOB_RETENTION_MS))) continue;
        db.prepare("DELETE FROM job_attempts WHERE run_id=?").run(row.id);
        db.prepare("DELETE FROM job_events WHERE run_id=?").run(row.id);
        db.prepare("DELETE FROM job_audit WHERE run_id=?").run(row.id);
        const result = db.prepare("DELETE FROM job_runs WHERE id=?").run(row.id);
        removed += Number(result.changes || 0);
      }
    });
    return removed;
  }
}

function waitWithSignal(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) { reject(Object.assign(new Error("aborted"), { name: "AbortError", code: "cancelled" })); return; }
    const timer = setTimeout(resolve, Math.max(0, Number(ms) || 0));
    const abort = () => { clearTimeout(timer); reject(Object.assign(new Error("aborted"), { name: "AbortError", code: "cancelled" })); };
    signal?.addEventListener("abort", abort, { once: true });
  });
}

function blockedJobResult(kind) {
  const lower = String(kind || "").toLowerCase();
  if (lower.startsWith("sellersprite")) {
    return { error: "browser_bridge_disabled", data_gap: { code: "sidecar_required", detail: "SellerSprite visible-DOM evidence remains on the FastAPI sidecar" }, sellersprite_browser_enabled: false, credential_access: false, api_proxy: false, provenance: { fixture: true, sidecar_required: true } };
  }
  if (lower === "listing.publish" || lower.startsWith("product.publish")) {
    return { error: "listing_publish_disabled", candidate_only_preview: true, execution_enabled: false, data_gap: { code: "sidecar_required", detail: "Listing publish execution is disabled" }, provenance: { fixture: true, sidecar_required: true } };
  }
  if (/^(amazon|lingxing|erp|feishu|sif|mcp|report|insight)(\.|$)/i.test(lower)) {
    return { error: "sidecar_required", data_gap: { code: "sidecar_required", detail: "This external transport or report capability remains on the FastAPI sidecar" }, provenance: { fixture: true, sidecar_required: true } };
  }
  return null;
}

export class BackgroundJobService {
  constructor({ dataDir, store, clock = Date.now, workerId = `job-worker-${randomUUID()}`, tickMs = DEFAULT_JOB_TICK_MS, leaseMs = DEFAULT_JOB_LEASE_MS, maxConcurrent = 4, externalEnabled = false, autoStart = true, adapters = {} } = {}) {
    this.clock = clock;
    this.store = store || new BackgroundJobStore({ dataDir, clock });
    this.workerId = safeId(workerId, `job-worker-${randomUUID()}`);
    this.tickMs = Math.max(20, Number(tickMs) || DEFAULT_JOB_TICK_MS);
    this.leaseMs = Math.max(1_000, Number(leaseMs) || DEFAULT_JOB_LEASE_MS);
    this.maxConcurrent = Math.max(1, Math.min(32, Number(maxConcurrent) || 4));
    this.externalEnabled = Boolean(externalEnabled);
    this.adapters = new Map();
    this.running = new Map();
    this.closed = false;
    this.tickTimer = null;
    this.tickInFlight = false;
    this.registerAdapter("fixture.echo", async (payload, context) => { context.progress(100, "fixture echo complete"); return { echo: redactValue(payload), fixture: true }; }, { fixture: true });
    this.registerAdapter("fixture.progress", async (payload, context) => {
      const steps = Math.max(1, Math.min(100, Number(payload?.steps) || 3));
      const delay = Math.max(0, Math.min(1_000, Number(payload?.delay_ms) || 0));
      for (let index = 1; index <= steps; index += 1) { await waitWithSignal(delay, context.signal); context.progress(Math.round(index * 100 / steps), `fixture step ${index}/${steps}`); }
      return { steps, fixture: true };
    }, { fixture: true });
    this.registerAdapter("fixture.fail", async (payload) => { const error = new Error(asText(payload?.message || "fixture failure", 300)); error.retriable = payload?.retriable === true; throw error; }, { fixture: true });
    this.registerAdapter("fixture.sleep", async (payload, context) => { await waitWithSignal(Math.min(10_000, Number(payload?.ms) || 100), context.signal); context.progress(100, "fixture sleep complete"); return { slept: true, fixture: true }; }, { fixture: true });
    this.registerAdapter("fixture.redact", async (_payload, context) => { context.progress(100, "fixture redaction complete"); return { token: "Bearer fixture-secret", password: "fixture-password", nested: { authorization: "secret" }, fixture: true }; }, { fixture: true });
    for (const [kind, value] of Object.entries(adapters || {})) {
      if (typeof value === "function") this.registerAdapter(kind, value, { fixture: true });
      else if (value && typeof value.handler === "function") this.registerAdapter(kind, value.handler, value);
    }
    if (autoStart) this.start();
  }

  now() { return nowValue(this.clock); }

  start() {
    if (this.closed || this.tickTimer) return;
    this.store.recoverStaleRuns({ now: this.now(), leaseMs: this.leaseMs });
    this.tickTimer = setInterval(() => { void this._tick(); }, this.tickMs);
    this.tickTimer.unref?.();
    void this._tick();
  }

  async stop() {
    if (this.tickTimer) { clearInterval(this.tickTimer); this.tickTimer = null; }
    for (const state of this.running.values()) state.controller.abort();
    await Promise.allSettled([...this.running.values()].map((state) => state.promise));
  }

  close() {
    if (this.closed) return;
    this.closed = true;
    if (this.tickTimer) clearInterval(this.tickTimer);
    this.tickTimer = null;
    for (const state of this.running.values()) state.controller.abort();
    this.running.clear();
    this.store.close();
  }

  registerAdapter(kind, handler, { fixture = false, external = false, approvalRequired = false } = {}) {
    const normalized = validateKind(kind);
    if (typeof handler !== "function") throw new TypeError("job adapter must be a function");
    this.adapters.set(normalized, { handler, fixture: Boolean(fixture), external: Boolean(external), approvalRequired: Boolean(approvalRequired) });
    return this;
  }

  createDefinition(options = {}) { return this.store.createDefinition(options); }
  getDefinition(id) { return this.store.getDefinition(id); }
  listDefinitions(options = {}) { return this.store.listDefinitions(options); }
  updateDefinition(id, patch = {}) { return this.store.updateDefinition(id, patch); }
  deleteDefinition(id) { return this.store.deleteDefinition(id); }
  getRun(id) { return this.store.getRun(id); }
  listRuns(options = {}) { return this.store.listRuns(options); }
  auditLog(options = {}) { return this.store.auditLog(options); }
  listEvents(id, options = {}) { return this.store.listEvents(id, options); }
  deleteRun(id, options = {}) { return this.store.deleteRun(id, options); }

  createRun({ definitionId = "", owner = "", tenantId = "", sessionId = "", kind, trigger = "manual", payload = {}, idempotencyKey = "", parentRunId = "", ...options } = {}) {
    let definition = definitionId ? this.store.getDefinition(definitionId) : null;
    if (definitionId && !definition) throw new BackgroundJobStoreError("automation definition not found", "definition_not_found", 404);
    const normalized = definition ? {
      ...options, kind: definition.kind, owner: definition.owner, tenantId: definition.tenant_id, sessionId: definition.session_id,
      payload: { ...definition.payload, ...objectValue(payload) }, maxAttempts: definition.max_attempts, retriable: definition.retriable,
      retryBackoffMs: definition.retry_backoff_ms, timeoutMs: definition.timeout_ms,
    } : { ...options, kind, owner, tenantId, sessionId, payload };
    return this.store.createRun({ definitionId, trigger, idempotencyKey, parentRunId, ...normalized });
  }

  triggerAutomation(definitionId, { trigger = "manual", payload = {}, idempotencyKey = "" } = {}) {
    const definition = this.store.getDefinition(definitionId);
    if (!definition) throw new BackgroundJobStoreError("automation definition not found", "definition_not_found", 404);
    if (!definition.enabled || definition.status !== "enabled") throw new BackgroundJobPolicyError("automation is disabled", "automation_disabled", 409);
    return this.createRun({ definitionId, owner: definition.owner, tenantId: definition.tenant_id, sessionId: definition.session_id, kind: definition.kind, trigger, payload, idempotencyKey });
  }

  cancelRun(id, reason = "user_cancel") {
    const result = this.store.cancelRun(id, reason);
    const state = this.running.get(String(id));
    if (state) state.controller.abort();
    return result;
  }

  resumeRun(id) { return this.store.resumeRun(id); }

  pauseAutomation(id) { return this.store.updateDefinition(id, { status: "paused", enabled: false, nextRunAt: 0 }); }
  resumeAutomation(id) { return this.store.updateDefinition(id, { status: "enabled", enabled: true }); }
  enableAutomation(id, enabled = true) { return enabled ? this.resumeAutomation(id) : this.pauseAutomation(id); }

  subscribe(runId, response, { from = 0, headers = {}, encodeEvent = null } = {}) {
    const id = safeId(runId);
    if (!id || !this.store.getRun(id)) return false;
    response.writeHead(200, { "cache-control": "no-cache, no-store", connection: "keep-alive", "content-type": "text/event-stream; charset=utf-8", "x-accel-buffering": "no", ...headers });
    response.write(": connected\n\n");
    let cursor = Math.max(0, Number(from) || 0);
    let closed = false;
    let heartbeat;
    let unsubscribe = () => {};
    const finish = () => { if (closed) return; closed = true; if (heartbeat) clearInterval(heartbeat); if (!response.writableEnded) response.end(); unsubscribe(); };
    const send = (event) => {
      if (closed || !event || event.seq <= cursor) return;
      cursor = event.seq;
      try {
        const frame = typeof encodeEvent === "function"
          ? encodeEvent(event, id)
          : encodeSse(event.event, { ...event.data, run_id: id, seq: event.seq });
        if (frame) response.write(frame);
      } catch { finish(); return; }
      if (event.terminal) finish();
    };
    for (const event of this.store.listEvents(id, { from: cursor })) send(event);
    unsubscribe = this.store.onEvent(id, send);
    if (closed) { unsubscribe(); unsubscribe = () => {}; }
    heartbeat = setInterval(() => { if (closed || response.writableEnded || response.destroyed) finish(); else { try { response.write(": heartbeat\n\n"); } catch { finish(); } } }, 15_000);
    heartbeat.unref?.();
    response.once?.("close", finish); response.once?.("error", finish);
    const current = this.store.getRun(id);
    if (current && TERMINAL_JOB_STATUSES.has(current.status)) finish();
    return true;
  }

  async _tick() {
    if (this.closed || this.tickInFlight) return;
    this.tickInFlight = true;
    try {
      const now = this.now();
      this.store.recoverStaleRuns({ now, leaseMs: this.leaseMs });
      for (const definition of this.store.dueDefinitions(now)) {
        const trigger = definition.trigger;
        const nextRun = nextTriggerRun(trigger, now, now);
        const advanced = this.store.advanceDefinition(definition.id, definition.next_run_at, nextRun);
        if (!advanced) continue;
        const misfire = trigger.misfire_policy || "fire_once";
        if (misfire === "skip") {
          const skipped = this.store.createRun({ definitionId: definition.id, owner: definition.owner, tenantId: definition.tenant_id, sessionId: definition.session_id, kind: definition.kind, trigger: "scheduled", payload: definition.payload, maxAttempts: definition.max_attempts, retriable: false, timeoutMs: definition.timeout_ms });
          this.store.cancelRun(skipped.run.id, "misfire_skip");
        } else {
          this.createRun({ definitionId: definition.id, trigger: "scheduled", payload: definition.payload });
        }
      }
      while (this.running.size < this.maxConcurrent) {
        const queued = this.store.listRuns({ status: "queued", limit: this.maxConcurrent * 4 }).find((candidate) => candidate.next_attempt_at <= now);
        if (!queued) break;
        const claimed = this.store.claimRun(queued.id, { workerId: this.workerId, leaseMs: this.leaseMs });
        if (claimed.state !== "claimed") {
          if (["skipped", "cancelled"].includes(claimed.state)) continue;
          break;
        }
        this._spawn(claimed.run);
      }
    } finally { this.tickInFlight = false; }
  }

  _spawn(run) {
    const controller = new AbortController();
    const state = { controller, promise: null };
    state.promise = this._execute(run, controller).finally(() => { this.running.delete(run.id); });
    this.running.set(run.id, state);
    void state.promise;
  }

  _adapterFor(run) {
    const blocked = blockedJobResult(run.kind);
    if (blocked) return { blocked };
    const adapter = this.adapters.get(run.kind);
    if (!adapter) throw new BackgroundJobPolicyError("job adapter is not registered", "job_adapter_unavailable", 503);
    if (adapter.external && !this.externalEnabled) throw new BackgroundJobPolicyError("external job transport is disabled", "external_job_disabled", 503);
    if (adapter.external && (adapter.approvalRequired || run.approval_required) !== true) throw new BackgroundJobPolicyError("external job transport requires approval", "approval_required", 409);
    if (!adapter.fixture && !this.externalEnabled) throw new BackgroundJobPolicyError("non-fixture job adapter is disabled", "external_job_disabled", 503);
    return { adapter };
  }

  async _execute(run, controller) {
    if (this.closed) return;
    const current = this.store.getRun(run.id);
    if (!current || current.status !== "running") return;
    const timer = Math.max(50, Number(current.timeout_ms) || DEFAULT_JOB_TIMEOUT_MS);
    let timedOut = false;
    const timeout = setTimeout(() => { timedOut = true; controller.abort(); }, timer);
    timeout.unref?.();
    const heartbeat = setInterval(() => { if (!this.closed) this.store.heartbeatRun(run.id, { workerId: this.workerId, leaseMs: this.leaseMs }); }, Math.max(250, Math.floor(this.leaseMs / 2)));
    heartbeat.unref?.();
    const progress = (value, message, detail = {}) => { if (!this.closed) this.store.progressRun(run.id, value, message, detail); };
    try {
      const selected = this._adapterFor(current);
      if (selected.blocked) {
        this.store.finishRun(run.id, { status: "delegated", result: selected.blocked, message: "delegated to FastAPI sidecar" });
        return;
      }
      const result = await selected.adapter.handler(redactValue(current.payload), {
        signal: controller.signal,
        run: redactValue(current),
        progress,
        audit: (action, detail = {}) => this.store.recordAudit({ runId: run.id, definitionId: current.definition_id || "", owner: current.owner, tenantId: current.tenant_id, sessionId: current.session_id, action, detail }),
      });
      if (controller.signal.aborted || this.store.getRun(run.id)?.cancel_requested) {
        if (timedOut) this.store.failRun(run.id, Object.assign(new Error("job timed out"), { code: "job_timeout" }), { terminalStatus: "timed_out" });
        else this.store.cancelRun(run.id, "user_cancel", { force: true });
        return;
      }
      this.store.finishRun(run.id, { result: redactValue(result), message: "completed" });
    } catch (error) {
      if (this.closed) return;
      if (timedOut) {
        this.store.failRun(run.id, Object.assign(new Error("job timed out"), { code: "job_timeout", retriable: error?.retriable === true }), { terminalStatus: "timed_out" });
      } else if (controller.signal.aborted || error?.name === "AbortError" || this.store.getRun(run.id)?.cancel_requested) {
        this.store.cancelRun(run.id, "user_cancel", { force: true });
      } else if (error instanceof BackgroundJobPolicyError && error.code === "sidecar_required") {
        const delegated = error.delegationResult && typeof error.delegationResult === "object"
          ? redactValue(error.delegationResult)
          : {
            error: error.code,
            detail: redactValue(error.message),
            delegation: "fastapi_sidecar",
            boundary: "fastapi_sidecar",
            data_gap: { code: "sidecar_required", detail: redactValue(error.message) },
            provenance: { fixture: true, external_transport: false, source: "node_background_job" },
          };
        this.store.finishRun(run.id, { status: "delegated", result: delegated, message: "delegated to FastAPI sidecar" });
      } else {
        this.store.failRun(run.id, error, { terminalStatus: error?.code === "job_timeout" ? "timed_out" : "failed" });
      }
    } finally {
      clearTimeout(timeout); clearInterval(heartbeat);
    }
  }
}

export function jobScopeMatches(run, { owner = "", tenantId = "", sessionId = "", admin = false } = {}) {
  if (!run) return false;
  if (admin) return true;
  if (owner && String(run.owner) !== String(owner)) return false;
  if (tenantId && String(run.tenant_id) !== String(tenantId)) return false;
  if (sessionId && String(run.session_id || "") !== String(sessionId)) return false;
  return true;
}

export function automationScopeMatches(definition, { owner = "", tenantId = "", sessionId = "", admin = false } = {}) {
  if (!definition) return false;
  if (admin) return true;
  if (owner && String(definition.owner) !== String(owner)) return false;
  if (tenantId && String(definition.tenant_id) !== String(tenantId)) return false;
  if (sessionId && String(definition.session_id || "") !== String(sessionId)) return false;
  return true;
}

export { definitionView, eventView, runView, normalizeTrigger, nextTriggerRun };
