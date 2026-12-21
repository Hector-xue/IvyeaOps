import { createHash, randomBytes } from "node:crypto";
import { openDatabase, transaction } from "./sqlite.mjs";
import { redactValue } from "./business-store.mjs";
import { NATIVE_EXPORT_FORMATS, DELEGATED_EXPORT_FORMATS } from "./media-exports.mjs";

export const RESULT_ARCHIVE_DB_FILENAME = "result_archive.sqlite3";
export const RESULT_ARCHIVE_SCHEMA_VERSION = 1;
export const RESULT_ARCHIVE_RUN_KIND = "fixture.result.archive";
export const RESULT_ARCHIVE_INLINE_CHARS = 16_000;
export const RESULT_ARCHIVE_PAGE_CHARS = 16_000;
export const RESULT_ARCHIVE_TTL_MS = 3 * 24 * 60 * 60 * 1000;
export const RESULT_ARCHIVE_MAX_BYTES = 20 * 1024 * 1024;
export const RESULT_ARCHIVE_MAX_REQUEST_BYTES = 21 * 1024 * 1024;
export const RESULT_ARCHIVE_MAX_PAGE = 5_000;
export const RESULT_ARCHIVE_MAX_RESULTS = 500;
export const RESULT_ARCHIVE_MAX_EVENTS = 2_000;
export const RESULT_ARCHIVE_SOURCE = "node_phase24_fixture";

const RESULT_ID_RE = /^[0-9a-f]{24}$/;
const SAFE_IDEMPOTENCY_RE = /^[A-Za-z0-9_.:-]{1,200}$/;
const SESSION_RE = /^(?:|[A-Za-z0-9_-]{1,160})$/;
const TERMINAL = new Set(["succeeded", "failed", "cancelled", "timed_out", "skipped", "orphaned", "delegated"]);
const STATUSES = new Set(["queued", "running", ...TERMINAL]);
const SENSITIVE_QUERY_RE = /(token|secret|password|cookie|authorization|api[_-]?key|localstorage|sessionstorage)/i;

function isObject(value) { return Boolean(value) && typeof value === "object" && !Array.isArray(value); }
function text(value, max = 600) { return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max); }
function dump(value) {
  try { return JSON.stringify(value, (_key, item) => typeof item === "bigint" ? String(item) : item); } catch { return ""; }
}
function bytes(value) { return Buffer.byteLength(dump(value) || "", "utf8"); }
function nowValue(clock) { const value = typeof clock === "function" ? clock() : Date.now(); return Number.isFinite(Number(value)) ? Number(value) : Date.now(); }
function newResultId() { return randomBytes(12).toString("hex"); }
function hash(value) { return createHash("sha256").update(dump(value) || "", "utf8").digest("hex"); }
function json(value, fallback = {}) { try { return value === null || value === undefined || value === "" ? fallback : JSON.parse(String(value)); } catch { return fallback; } }
function safeId(value) { const id = String(value ?? "").trim(); return RESULT_ID_RE.test(id) ? id : ""; }
function clamp(value, min, max, fallback) { const n = Number(value); return Number.isFinite(n) ? Math.max(min, Math.min(max, Math.trunc(n))) : fallback; }
function readPaging(offset, limit) {
  const parsedOffset = Number(offset);
  const parsedLimit = Number(limit);
  if (!Number.isInteger(parsedOffset) || parsedOffset < 0 || parsedOffset > 500_000) throw new ResultArchiveError(422, "offset is invalid", "invalid_paging");
  if (!Number.isInteger(parsedLimit) || parsedLimit < 0 || parsedLimit > RESULT_ARCHIVE_MAX_PAGE) throw new ResultArchiveError(422, "limit is invalid", "invalid_paging");
  return { offset: parsedOffset, limit: parsedLimit };
}
function iso(value) { return Number.isFinite(Number(value)) && Number(value) > 0 ? new Date(Number(value)).toISOString() : null; }

function provenance() {
  return { fixture: true, external_transport: false, source: RESULT_ARCHIVE_SOURCE };
}
function dataGap() {
  return { code: "fixture_only", detail: "Result values came from an explicit local fixture; no external provider or report transport was called." };
}
function fixtureMeta() { return { fixture_only: true, provenance: provenance(), data_gap: dataGap() }; }

export class ResultArchiveError extends Error {
  constructor(status, detail, code = "result_archive_error", options = {}) {
    super(detail, options);
    this.name = "ResultArchiveError";
    this.status = status;
    this.detail = detail;
    this.code = code;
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

function typeName(value) {
  if (value === null) return "NoneType";
  if (Array.isArray(value)) return "list";
  if (typeof value === "string") return "str";
  if (typeof value === "number") return "int";
  if (typeof value === "boolean") return "bool";
  if (typeof value === "object") return "dict";
  return typeof value;
}

function valueSize(value) { return Array.from(dump(value) || "").length; }

function fitRows(rows, budget = RESULT_ARCHIVE_PAGE_CHARS) {
  const output = [];
  let used = 2;
  for (const row of rows) {
    let candidate = row;
    let length = valueSize(candidate) + 2;
    if (used + length > budget && output.length) break;
    if (length > budget) {
      const raw = dump(candidate) || "";
      candidate = `${Array.from(raw).slice(0, Math.max(200, budget - 200)).join("")}…（单行过长，已截短）`;
      length = valueSize(candidate);
    }
    output.push(candidate);
    used += length;
  }
  return output;
}

function clip(value, limit) {
  if (typeof value === "string") return value.length <= limit ? value : `${value.slice(0, limit)}…（共 ${value.length} 字，已截短）`;
  if (Array.isArray(value)) return value.map((item) => clip(item, limit));
  if (isObject(value)) return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, clip(item, limit)]));
  return value;
}

function largestList(value, path = "") {
  let best = ["", 0];
  if (Array.isArray(value)) return [path, valueSize(value)];
  if (isObject(value) && path.split(".").filter(Boolean).length < 4) {
    for (const [key, child] of Object.entries(value)) {
      const candidate = largestList(child, path ? `${path}.${key}` : key);
      if (candidate[1] > best[1]) best = candidate;
    }
  }
  return best;
}

function resolvePath(value, path = "") {
  const raw = String(path || "");
  if (raw.length > 300 || raw.includes("\\") || raw.includes("/") || raw.split(".").some((part) => part === "." || part === "..")) {
    throw new ResultArchiveError(400, "结果路径不合法", "invalid_result_path");
  }
  let current = value;
  for (const part of raw.split(".").filter(Boolean)) {
    if (isObject(current) && Object.hasOwn(current, part)) current = current[part];
    else if (Array.isArray(current) && /^\d+$/.test(part) && Number(part) < current.length) current = current[Number(part)];
    else throw new ResultArchiveError(400, `结果里没有这个路径：${raw}`, "result_path_not_found");
  }
  return current;
}

function previewValue(value, resultId, budget = RESULT_ARCHIVE_INLINE_CHARS) {
  if (valueSize(value) <= budget) return { value, more: null };
  const note = "结果太大，只给了一部分。要看其余部分用 /v1/results/:id/read。不要把这一部分当成全部来下结论。";
  if (typeof value === "string") {
    const shown = Array.from(value).slice(0, budget).join("");
    return { value: shown, more: { result_id: resultId, note, total_chars: Array.from(value).length, shown_chars: Array.from(shown).length } };
  }
  const [path] = largestList(value);
  const rows = Array.isArray(value) ? value : path ? resolvePath(value, path) : null;
  if (Array.isArray(rows)) {
    const kept = fitRows(rows, budget);
    if (Array.isArray(value)) return { value: kept, more: { result_id: resultId, note, path: "", total_rows: rows.length, shown_rows: kept.length } };
    const shell = JSON.parse(dump(value));
    let node = shell;
    const parts = path.split(".");
    for (const part of parts.slice(0, -1)) node = node[part];
    node[parts.at(-1)] = [];
    const rest = valueSize(shell);
    if (rest < budget * 0.6) {
      const fitted = fitRows(rows, budget - rest);
      node[parts.at(-1)] = fitted;
      return { value: shell, more: { result_id: resultId, note, path, total_rows: rows.length, shown_rows: fitted.length } };
    }
  }
  for (const limit of [2_000, 500, 120]) {
    const clipped = clip(value, limit);
    if (valueSize(clipped) <= budget) return { value: clipped, more: { result_id: resultId, note } };
  }
  return { value: { preview: Array.from(dump(value) || "").slice(0, budget).join("") }, more: { result_id: resultId, note } };
}

function cleanRow(row) {
  if (!row) return null;
  return {
    result_id: String(row.id), id: String(row.id), job_id: String(row.job_id || ""),
    kind: String(row.kind || "result"), title: String(row.title || row.kind || "Result"),
    status: String(row.status || "queued"), progress: Number(row.progress || 0), message: String(row.message || ""),
    error: json(row.error_json, null), created_at: Number(row.created_at || 0), started_at: Number(row.started_at || 0) || null,
    finished_at: Number(row.finished_at || 0) || null, expires_at: Number(row.expires_at || 0) || null,
    total_bytes: Number(row.value_bytes || 0), session_id: String(row.session_id || ""),
    metadata: json(row.metadata_json, {}), ...fixtureMeta(),
  };
}

function normalizeScope(scope = {}) {
  const owner = text(scope.owner || "anonymous", 180) || "anonymous";
  const tenantId = text(scope.tenantId || scope.tenant_id || "", 180);
  const sessionId = text(scope.sessionId || scope.session_id || "", 160);
  if (!SESSION_RE.test(sessionId)) throw new ResultArchiveError(422, "invalid session_id", "invalid_session_id");
  return { owner, tenantId, sessionId, admin: scope.admin === true };
}

function parsePaging(url) {
  const offset = clamp(url.searchParams.get("offset"), 0, 500_000, 0);
  const limit = clamp(url.searchParams.get("limit"), 0, RESULT_ARCHIVE_MAX_RESULTS, 100);
  const query = String(url.searchParams.get("query") || "").trim();
  if (query.length > 200) throw new ResultArchiveError(422, "query is too long", "invalid_query");
  return { offset, limit: limit || 100, query };
}

export class ResultArchiveService {
  constructor({ dataDir, jobs, media, fixtures = {}, clock = Date.now, audit } = {}) {
    if (!jobs || typeof jobs.registerAdapter !== "function") throw new TypeError("result archive service requires BackgroundJobService");
    this.dataDir = dataDir;
    this.jobs = jobs;
    this.media = media;
    this.clock = clock;
    this.audit = typeof audit === "function" ? audit : null;
    this.filename = RESULT_ARCHIVE_DB_FILENAME;
    this.db = null;
    this.closed = false;
    this.fixtures = fixtures;
    this.enabled = fixtures !== undefined;
    this.jobs.registerAdapter(RESULT_ARCHIVE_RUN_KIND, (payload, context) => this._run(payload, context), { fixture: true });
    this._initialize();
  }

  now() { return nowValue(this.clock); }

  _database() {
    if (this.db) return this.db;
    const db = openDatabase({ dataDir: this.dataDir, filename: this.filename });
    const current = Number(db.prepare("PRAGMA user_version").get()?.user_version || 0);
    if (current > RESULT_ARCHIVE_SCHEMA_VERSION) {
      db.close();
      throw new ResultArchiveError(503, "result archive schema is newer than this runtime", "result_store_schema_unsupported");
    }
    db.exec(`
      CREATE TABLE IF NOT EXISTS result_archive_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS result_archives (
        id TEXT PRIMARY KEY, job_id TEXT NOT NULL DEFAULT '', owner TEXT NOT NULL DEFAULT '', tenant_id TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL DEFAULT 'result', title TEXT NOT NULL DEFAULT '', value_json TEXT NOT NULL, value_bytes INTEGER NOT NULL DEFAULT 0,
        input_sha256 TEXT NOT NULL DEFAULT '', metadata_json TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'queued', progress INTEGER NOT NULL DEFAULT 0,
        message TEXT NOT NULL DEFAULT '', error_json TEXT, created_at INTEGER NOT NULL, started_at INTEGER, finished_at INTEGER, expires_at INTEGER NOT NULL,
        idempotency_key TEXT NOT NULL DEFAULT ''
      );
      CREATE UNIQUE INDEX IF NOT EXISTS result_archive_idempotency_idx ON result_archives(owner, tenant_id, session_id, idempotency_key) WHERE idempotency_key <> '';
      CREATE INDEX IF NOT EXISTS result_archive_scope_idx ON result_archives(owner, tenant_id, session_id, created_at DESC);
      CREATE INDEX IF NOT EXISTS result_archive_status_idx ON result_archives(status, created_at DESC);
    `);
    db.prepare("INSERT OR REPLACE INTO result_archive_meta (key,value) VALUES ('schema_version',?)").run(String(RESULT_ARCHIVE_SCHEMA_VERSION));
    db.exec(`PRAGMA user_version = ${RESULT_ARCHIVE_SCHEMA_VERSION}`);
    this.db = db;
    return db;
  }

  _initialize() {
    this._database();
    this._prune();
    if (Array.isArray(this.fixtures) || Array.isArray(this.fixtures?.results)) this.seed();
  }

  _prune() {
    const cutoff = this.now();
    this._database().prepare("DELETE FROM result_archives WHERE expires_at<=? AND status NOT IN ('queued','running')").run(cutoff);
  }

  _audit(action, row, detail = {}) {
    try {
      this.audit?.({ action: `result.${action}`, target: row?.id || "", principal: { owner: row?.owner || "" }, status: "ok", detail: redactValue(detail) });
    } catch {}
    try {
      if (row?.job_id) this.jobs.recordAudit({ runId: row.job_id, owner: row.owner, tenantId: row.tenant_id, sessionId: row.session_id, action: `result_${action}`, detail });
    } catch {}
  }

  _find(id, scope = {}, { sync = true } = {}) {
    const rid = safeId(id);
    if (!rid) throw new ResultArchiveError(400, "result_id 不对", "invalid_result_id");
    const row = this._database().prepare("SELECT * FROM result_archives WHERE id=?").get(rid);
    if (!row || Number(row.expires_at || 0) <= this.now()) throw new ResultArchiveError(404, "这份结果不存在或已过期（保留 3 天），请重新调用一次", "result_not_found");
    const normalized = normalizeScope(scope);
    if (!normalized.admin && (String(row.owner) !== normalized.owner || String(row.tenant_id || "") !== normalized.tenantId || String(row.session_id || "") !== normalized.sessionId)) {
      throw new ResultArchiveError(404, "result not found", "result_not_found");
    }
    if (sync) return this._sync(row);
    return row;
  }

  _sync(row) {
    if (!row?.job_id) return row;
    const run = this.jobs.getRun(row.job_id);
    if (!run) return row;
    const status = STATUSES.has(String(run.status)) ? String(run.status) : "failed";
    const errorJson = run.error ? dump(redactValue(run.error)) : null;
    const changed = String(row.status) !== status || Number(row.progress || 0) !== Number(run.progress || 0) || String(row.message || "") !== String(run.message || "") || (errorJson || "") !== (String(row.error_json || ""));
    if (!changed && (run.finished_at || null) === (row.finished_at || null)) return row;
    const db = this._database();
    db.prepare("UPDATE result_archives SET status=?,progress=?,message=?,error_json=?,started_at=COALESCE(started_at,?),finished_at=?,value_bytes=?,expires_at=? WHERE id=?")
      .run(status, Number(run.progress || 0), text(run.message, 500), errorJson, run.started_at || null, run.finished_at || null, Number(row.value_bytes || 0), Number(row.expires_at || 0), row.id);
    return db.prepare("SELECT * FROM result_archives WHERE id=?").get(row.id) || row;
  }

  _value(row) {
    let value;
    try { value = JSON.parse(String(row.value_json)); } catch { throw new ResultArchiveError(503, "result archive is corrupt", "result_store_corrupt"); }
    return value;
  }

  _metadata(row, { preview = true } = {}) {
    const current = this._sync(row);
    const output = cleanRow(current);
    if (preview) {
      const shaped = previewValue(this._value(current), current.id);
      output.preview = shaped.value;
      if (shaped.more) output.more = shaped.more;
    }
    return output;
  }

  _validateValue(value) {
    if (value === undefined) throw new ResultArchiveError(422, "value is required", "missing_result_value");
    const redacted = redactValue(value);
    const encoded = dump(redacted);
    if (encoded === undefined || !encoded) throw new ResultArchiveError(422, "value must be valid JSON", "invalid_result_value");
    const size = Buffer.byteLength(encoded, "utf8");
    if (size > RESULT_ARCHIVE_MAX_BYTES) throw new ResultArchiveError(413, "result value is too large", "result_payload_too_large");
    return { value: redacted, encoded, size };
  }

  _normalizeExecution(body) {
    const raw = isObject(body.execution) ? body.execution : {};
    const fail = raw.fail === true || body.fail === true;
    const delayMs = clamp(raw.delay_ms ?? raw.delayMs ?? body.delay_ms, 0, 10_000, 0);
    const message = text(raw.message || body.error_message || "fixture result failure", 500);
    return { delay_ms: delayMs, fail, message, retriable: raw.retriable === true || body.retriable === true };
  }

  create({ body = {}, scope = {}, idempotencyKey = "" } = {}) {
    if (!isObject(body)) throw new ResultArchiveError(422, "request body must be an object", "invalid_body");
    const normalized = normalizeScope(scope);
    const valueSource = Object.hasOwn(body, "value") ? body.value : Object.hasOwn(body, "result") ? body.result : body.data;
    const encodedValue = this._validateValue(valueSource);
    const kind = text(body.kind || "result", 160).trim() || "result";
    if (!/^[A-Za-z0-9_.:-]{1,160}$/.test(kind)) throw new ResultArchiveError(422, "kind is invalid", "invalid_result_kind");
    const title = text(body.title || kind, 300).trim() || kind;
    const metadata = redactValue(isObject(body.metadata) ? body.metadata : {});
    if (bytes(metadata) > 64 * 1024) throw new ResultArchiveError(413, "metadata is too large", "result_metadata_too_large");
    const execution = this._normalizeExecution(body);
    const key = text(idempotencyKey || body.idempotency_key || "", 200).trim();
    if (key && !SAFE_IDEMPOTENCY_RE.test(key)) throw new ResultArchiveError(422, "idempotency_key is invalid", "invalid_idempotency_key");
    const inputHash = hash({ kind, title, value: encodedValue.value, metadata, execution });
    this._prune();
    if (key) {
      const existing = this._database().prepare("SELECT * FROM result_archives WHERE owner=? AND tenant_id=? AND session_id=? AND idempotency_key=? ORDER BY created_at DESC LIMIT 1").get(normalized.owner, normalized.tenantId, normalized.sessionId, key);
      if (existing) {
        if (String(existing.input_sha256) !== inputHash) throw new ResultArchiveError(409, "idempotency key conflicts with an existing result", "idempotency_conflict");
        const synced = this._sync(existing);
        return { result: this._metadata(synced), run: this.jobs.getRun(synced.job_id), replayed: true };
      }
    }
    const resultId = newResultId();
    const createdAt = this.now();
    const expiresAt = createdAt + RESULT_ARCHIVE_TTL_MS;
    let row;
    const db = this._database();
    transaction(db, () => {
      db.prepare(`INSERT INTO result_archives
        (id,job_id,owner,tenant_id,session_id,kind,title,value_json,value_bytes,input_sha256,metadata_json,status,progress,message,created_at,expires_at,idempotency_key)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`).run(
        resultId, "", normalized.owner, normalized.tenantId, normalized.sessionId, kind, title, encodedValue.encoded, encodedValue.size, inputHash,
        dump(metadata) || "{}", "queued", 0, "queued", createdAt, expiresAt, key,
      );
      row = db.prepare("SELECT * FROM result_archives WHERE id=?").get(resultId);
    });
    try {
      const created = this.jobs.createRun({
        owner: normalized.owner, tenantId: normalized.tenantId, sessionId: normalized.sessionId, kind: RESULT_ARCHIVE_RUN_KIND,
        payload: { result_id: resultId, execution }, idempotencyKey: key,
        maxAttempts: body.max_attempts, retriable: execution.retriable, retryBackoffMs: body.retry_backoff_ms,
        timeoutMs: body.timeout_ms,
      });
      this._database().prepare("UPDATE result_archives SET job_id=? WHERE id=?").run(created.run.id, resultId);
      row = this._database().prepare("SELECT * FROM result_archives WHERE id=?").get(resultId);
      this._audit("created", row, { replayed: false, kind, bytes: encodedValue.size });
      return { result: this._metadata(row), run: created.run, replayed: Boolean(created.replayed) };
    } catch (error) {
      this._database().prepare("DELETE FROM result_archives WHERE id=?").run(resultId);
      throw error;
    }
  }

  seed() {
    const values = Array.isArray(this.fixtures) ? this.fixtures : Array.isArray(this.fixtures?.results) ? this.fixtures.results : [];
    const created = [];
    for (const fixture of values.slice(0, 100)) {
      if (!isObject(fixture)) continue;
      try {
        const scope = normalizeScope({ owner: fixture.owner || "fixture", tenantId: fixture.tenant_id || fixture.tenantId || "", sessionId: fixture.session_id || fixture.sessionId || "" });
        const body = { ...fixture, value: Object.hasOwn(fixture, "value") ? fixture.value : fixture.result };
        const result = this.create({ body, scope, idempotencyKey: fixture.idempotency_key || `seed-${hash(body).slice(0, 32)}` });
        created.push(result.result);
      } catch {}
    }
    return created;
  }

  list({ scope = {}, offset = 0, limit = 100, query = "", status = "" } = {}) {
    const normalized = normalizeScope(scope);
    this._prune();
    const clauses = [];
    const values = [];
    if (!normalized.admin) { clauses.push("owner=?", "tenant_id=?", "session_id=?"); values.push(normalized.owner, normalized.tenantId, normalized.sessionId); }
    if (status) { if (!STATUSES.has(status)) throw new ResultArchiveError(422, "status is invalid", "invalid_status"); clauses.push("status=?"); values.push(status); }
    const where = clauses.length ? ` WHERE ${clauses.join(" AND ")}` : "";
    const rows = this._database().prepare(`SELECT * FROM result_archives${where} ORDER BY created_at DESC LIMIT 500`).all(...values).map((row) => this._sync(row));
    const q = String(query || "").toLowerCase();
    const filtered = q ? rows.filter((row) => (dump({ id: row.id, kind: row.kind, title: row.title, metadata: json(row.metadata_json, {}) }) || "").toLowerCase().includes(q)) : rows;
    const start = Math.max(0, Number(offset) || 0);
    const pageSize = Math.max(1, Math.min(RESULT_ARCHIVE_MAX_RESULTS, Number(limit) || 100));
    const selected = filtered.slice(start, start + pageSize).map((row) => this._metadata(row, { preview: false }));
    return { ...fixtureMeta(), results: selected, items: selected, total: filtered.length, offset: start, limit: pageSize, next_offset: start + selected.length < filtered.length ? start + selected.length : null, owner_scoped: !normalized.admin };
  }

  get(id, scope = {}) { return this._metadata(this._find(id, scope)); }

  read(id, scope = {}, { path = "", offset = 0, limit = 0, query = "" } = {}) {
    const row = this._find(id, scope);
    const node = resolvePath(this._value(row), path);
    const paging = readPaging(offset, limit);
    const normalizedOffset = paging.offset;
    const rawQuery = String(query || "").trim();
    if (rawQuery.length > 200) throw new ResultArchiveError(422, "query is too long", "invalid_query");
    if (node && typeof node === "string") {
      const chars = Array.from(node);
      const end = Math.min(chars.length, normalizedOffset + RESULT_ARCHIVE_PAGE_CHARS);
      return { result_id: row.id, path: String(path || ""), text: chars.slice(normalizedOffset, end).join(""), total_chars: chars.length, next_offset: end < chars.length ? end : null, ...fixtureMeta() };
    }
    if (Array.isArray(node)) {
      const q = rawQuery.toLowerCase();
      const rows = q ? node.filter((item) => (dump(item) || "").toLowerCase().includes(q)) : node;
      const requested = paging.limit > 0 ? rows.slice(normalizedOffset, normalizedOffset + paging.limit) : rows.slice(normalizedOffset);
      const kept = fitRows(requested, RESULT_ARCHIVE_PAGE_CHARS);
      const end = normalizedOffset + kept.length;
      return { result_id: row.id, path: String(path || ""), rows: kept, total_rows: rows.length, offset: normalizedOffset, next_offset: end < rows.length ? end : null, ...fixtureMeta() };
    }
    if (valueSize(node) <= RESULT_ARCHIVE_PAGE_CHARS) return { result_id: row.id, path: String(path || ""), value: node, ...fixtureMeta() };
    if (isObject(node)) {
      const keys = {};
      for (const [key, value] of Object.entries(node).slice(0, 200)) keys[key] = `${typeName(value)}，${valueSize(value)} 字符`;
      return { result_id: row.id, path: String(path || ""), keys, note: "这一层太大，用 path 往下取。", ...fixtureMeta() };
    }
    return { result_id: row.id, path: String(path || ""), value: clip(node, 2_000), ...fixtureMeta() };
  }

  async _run(payload, context) {
    const resultId = safeId(payload?.result_id);
    if (!resultId) throw new ResultArchiveError(422, "result_id 不对", "invalid_result_id");
    const row = this._database().prepare("SELECT * FROM result_archives WHERE id=?").get(resultId);
    if (!row) throw new ResultArchiveError(404, "result not found", "result_not_found");
    const execution = isObject(payload?.execution) ? payload.execution : {};
    context.progress(5, "result archive started", { result_id: resultId, fixture: true });
    context.audit("result_archive_started", { result_id: resultId, fixture: true });
    if (Number(execution.delay_ms) > 0) await waitWithSignal(Number(execution.delay_ms), context.signal);
    if (execution.fail === true) {
      const error = new Error(text(execution.message || "fixture result failure", 500));
      error.code = "fixture_result_failure";
      error.retriable = execution.retriable === true;
      throw error;
    }
    context.progress(70, "result archive validated", { result_id: resultId, fixture: true });
    context.audit("result_archive_completed", { result_id: resultId, bytes: Number(row.value_bytes || 0), fixture: true });
    context.progress(100, "result archive complete", { result_id: resultId, fixture: true });
    return { result_id: resultId, total_bytes: Number(row.value_bytes || 0), ...fixtureMeta() };
  }

  cancel(id, scope = {}) {
    const row = this._find(id, scope);
    const run = this.jobs.getRun(row.job_id);
    if (!run) throw new ResultArchiveError(404, "result job not found", "result_job_not_found");
    if (!TERMINAL.has(run.status)) this.jobs.cancelRun(run.id, "api_cancel");
    this._audit("cancel_requested", row, { job_id: run.id });
    return this._metadata(this._find(id, scope));
  }

  resume(id, scope = {}) {
    const row = this._find(id, scope);
    const run = this.jobs.resumeRun(row.job_id);
    if (!run) throw new ResultArchiveError(404, "result job not found", "result_job_not_found");
    this._audit("resumed", row, { job_id: row.job_id });
    return this._metadata(this._find(id, scope));
  }

  delete(id, scope = {}) {
    const row = this._find(id, scope);
    const run = this.jobs.getRun(row.job_id);
    if (run && !TERMINAL.has(run.status)) throw new ResultArchiveError(409, "active results must be cancelled before deletion", "result_active");
    if (run) this.jobs.deleteRun(run.id, normalizeScope(scope));
    this._database().prepare("DELETE FROM result_archives WHERE id=?").run(row.id);
    this._audit("deleted", row, { job_id: row.job_id });
    return { ok: true, result_id: row.id };
  }

  export(id, scope = {}, { format = "json", page = 1, pageSize = 100, name = "", artifactId = "" } = {}) {
    const row = this._find(id, scope);
    const normalized = String(format || "json").toLowerCase().replace(/^\./, "");
    if (DELEGATED_EXPORT_FORMATS.includes(normalized)) {
      if (!artifactId) throw new ResultArchiveError(503, `${normalized} export requires an explicit FastAPI sidecar artifact`, "sidecar_required");
      if (!this.media) throw new ResultArchiveError(503, `${normalized} export requires the FastAPI sidecar`, "sidecar_required");
      return { delegated: true, artifact_id: artifactId };
    }
    if (!NATIVE_EXPORT_FORMATS.includes(normalized)) throw new ResultArchiveError(400, "format must be csv, json, md, markdown, html, xlsx, pdf, pptx or psd", "invalid_export_format");
    if (!this.media) throw new ResultArchiveError(503, "native result export is unavailable", "sidecar_required");
    const value = this._value(row);
    const rows = Array.isArray(value) ? value : [value];
    const rendered = this.media.createExportArtifact({
      owner: row.owner, tenantId: row.tenant_id, sessionId: row.session_id,
      payload: { format: normalized, rows, page, page_size: pageSize, name: text(name || `${row.title || row.id}`, 160) },
      progress: () => {},
    });
    this._audit("exported", row, { format: normalized, artifact_id: rendered.artifact.id });
    return { ...rendered, delegated: false };
  }

  status(id, scope = {}) { return this._metadata(this._find(id, scope)); }

  capabilities() {
    return {
      runtime: "node-native", fixture_only: true, storage: RESULT_ARCHIVE_DB_FILENAME,
      id_pattern: RESULT_ID_RE.source, ttl_ms: RESULT_ARCHIVE_TTL_MS, max_bytes: RESULT_ARCHIVE_MAX_BYTES,
      inline_chars: RESULT_ARCHIVE_INLINE_CHARS, page_chars: RESULT_ARCHIVE_PAGE_CHARS, max_page: RESULT_ARCHIVE_MAX_PAGE,
      native_exports: [...NATIVE_EXPORT_FORMATS], delegated_exports: [...DELEGATED_EXPORT_FORMATS],
      external_transport: false, external_network: false, child_process: false,
    };
  }

  close() { if (this.closed) return; this.closed = true; this.db?.close(); this.db = null; }
}

export function resultIdIsValid(value) { return RESULT_ID_RE.test(String(value || "")); }
export function resultScope({ principal, sessionId = "" } = {}) {
  return { owner: String(principal?.email || principal?.id || "anonymous"), tenantId: String(principal?.tenant_id || principal?.tenant || principal?.organization_id || ""), sessionId: String(sessionId || ""), admin: String(principal?.role || "").toLowerCase() === "admin" };
}
export function resultFixtureHeaders({ owner = "", tenantId = "", sessionId = "", action = "result" } = {}) {
  const queryId = createHash("sha256").update(JSON.stringify({ action, owner, tenantId, sessionId })).digest("hex");
  return {
    "x-ivyea-query-id": queryId,
    "x-ivyea-runtime": "node-native",
    "x-ivyea-provenance": JSON.stringify({ runtime: "node-native", ...fixtureMeta(), query_id: queryId, scope: { owner, tenant_id: tenantId, session_id: sessionId } }),
  };
}
