import { chmodSync } from "node:fs";
import { createHash, randomUUID } from "node:crypto";
import { join } from "node:path";
import { openDatabase, transaction } from "./sqlite.mjs";

export const BUSINESS_DB_FILENAME = "ivyea_business.sqlite3";
export const BUSINESS_SCHEMA_VERSION = 1;
const MAX_JSON_BYTES = 512 * 1024;
const SENSITIVE_KEY_RE = /(authorization|bearer|cookie|localstorage|sessionstorage|password|secret|token|api[_-]?key)/i;

function now() {
  return Date.now();
}

function text(value, max = 500) {
  return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max);
}

function parseJson(value, fallback = {}, field = "business json") {
  if (value === null || value === undefined || String(value) === "") return fallback;
  try {
    const parsed = JSON.parse(String(value));
    if (parsed === null || typeof parsed !== "object") throw new Error("not an object");
    return parsed;
  } catch (error) {
    throw new BusinessStoreCorruptionError(`invalid ${field}`, { cause: error });
  }
}

function stringify(value, field = "business json") {
  let encoded;
  try {
    encoded = JSON.stringify(redactValue(value));
  } catch (error) {
    throw new BusinessStoreCorruptionError(`unable to serialize ${field}`, { cause: error });
  }
  if (!encoded || Buffer.byteLength(encoded, "utf8") > MAX_JSON_BYTES) {
    throw new BusinessStoreError(`${field} is too large`, "business_payload_too_large", 413);
  }
  return encoded;
}

/** Remove browser credentials and secret-shaped fields before persistence or response. */
export function redactValue(value, key = "") {
  if (SENSITIVE_KEY_RE.test(String(key))) return "[redacted]";
  if (Array.isArray(value)) return value.slice(0, 1000).map((item) => redactValue(item));
  if (value && typeof value === "object") {
    const output = {};
    for (const [childKey, childValue] of Object.entries(value)) {
      if (SENSITIVE_KEY_RE.test(childKey)) continue;
      output[text(childKey, 120)] = redactValue(childValue, childKey);
    }
    return output;
  }
  if (typeof value === "string") {
    return value
      .replace(/Bearer\s+[A-Za-z0-9._~+/=-]+/gi, "Bearer [redacted]")
      .replace(/(cookie|localStorage|sessionStorage|authorization|password|secret)\s*[:=]\s*[^\s,;]+/gi, "$1=[redacted]")
      .slice(0, 200_000);
  }
  return value;
}

export function tokenHash(token) {
  return createHash("sha256").update(String(token || ""), "utf8").digest("hex");
}

export class BusinessStoreError extends Error {
  constructor(message, code = "business_store_error", status = 503, options = {}) {
    super(message, options);
    this.name = "BusinessStoreError";
    this.code = code;
    this.status = status;
  }
}

export class BusinessStoreCorruptionError extends BusinessStoreError {
  constructor(message, options = {}) {
    super(message, "business_store_corrupt", 503, options);
    this.name = "BusinessStoreCorruptionError";
  }
}

export class BusinessStoreSchemaError extends BusinessStoreError {
  constructor(message, options = {}) {
    super(message, "business_store_schema_unsupported", 503, options);
    this.name = "BusinessStoreSchemaError";
  }
}

function identity(owner, sessionId = "") {
  return { owner: text(owner, 180), sessionId: text(sessionId, 160) };
}

function pairingView(row) {
  if (!row) return null;
  return {
    pairing_id: String(row.id),
    pairing_code: String(row.pairing_code || ""),
    pairing_token: String(row.pairing_token || ""),
    expires_at: Number(row.expires_at || 0),
    mode: String(row.mode || ""),
    query: String(row.query || ""),
    marketplace: String(row.marketplace || ""),
    device_label: String(row.device_label || ""),
  };
}

function importView(row) {
  if (!row) return null;
  return {
    import_id: String(row.id),
    mode: String(row.mode || ""),
    query: String(row.query || ""),
    marketplace: String(row.marketplace || ""),
    source: String(row.source || ""),
    page: { title: String(row.page_title || ""), url: String(row.page_url || "") },
    rows: parseJson(row.rows_json, [], "sellersprite_imports.rows_json"),
    row_count: Number(row.row_count || 0),
    text: "",
    filename: row.filename ? String(row.filename) : undefined,
  };
}

function queryView(row) {
  if (!row) return null;
  return {
    query_id: String(row.id),
    kind: String(row.kind || ""),
    request: parseJson(row.request_json, {}, "listing_queries.request_json"),
    payload: parseJson(row.payload_json, {}, "listing_queries.payload_json"),
    provenance: parseJson(row.provenance_json, {}, "listing_queries.provenance_json"),
    created_at: Number(row.created_at || 0),
  };
}

export class BusinessStore {
  constructor({ dataDir, filename = BUSINESS_DB_FILENAME } = {}) {
    this.dataDir = dataDir;
    this.filename = filename;
    this.db = null;
  }

  _database() {
    if (this.db) return this.db;
    let db;
    try {
      db = openDatabase({ dataDir: this.dataDir, filename: this.filename });
      try { chmodSync(join(this.dataDir, this.filename), 0o600); } catch {}
      const integrity = db.prepare("PRAGMA integrity_check").get();
      if (String(integrity?.integrity_check || "").toLowerCase() !== "ok") {
        throw new BusinessStoreCorruptionError("business database integrity check failed");
      }
      const userVersion = Number(db.prepare("PRAGMA user_version").get()?.user_version || 0);
      if (userVersion > BUSINESS_SCHEMA_VERSION) {
        throw new BusinessStoreSchemaError(`business database schema ${userVersion} is newer than ${BUSINESS_SCHEMA_VERSION}`);
      }
      db.exec(`
        CREATE TABLE IF NOT EXISTS business_meta (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sellersprite_pairings (
          id TEXT PRIMARY KEY,
          token_hash TEXT NOT NULL UNIQUE,
          pairing_code TEXT NOT NULL,
          owner TEXT NOT NULL,
          owner_email TEXT NOT NULL DEFAULT '',
          session_id TEXT NOT NULL DEFAULT '',
          mode TEXT NOT NULL,
          query TEXT NOT NULL,
          marketplace TEXT NOT NULL,
          device_label TEXT NOT NULL,
          created_at INTEGER NOT NULL,
          expires_at INTEGER NOT NULL,
          used_at INTEGER,
          revoked_at INTEGER,
          result_id TEXT
        );
        CREATE TABLE IF NOT EXISTS sellersprite_imports (
          id TEXT PRIMARY KEY,
          pairing_id TEXT,
          owner TEXT NOT NULL,
          owner_email TEXT NOT NULL DEFAULT '',
          session_id TEXT NOT NULL DEFAULT '',
          mode TEXT NOT NULL,
          query TEXT NOT NULL,
          marketplace TEXT NOT NULL,
          source TEXT NOT NULL,
          filename TEXT NOT NULL DEFAULT '',
          page_title TEXT NOT NULL,
          page_url TEXT NOT NULL,
          rows_json TEXT NOT NULL,
          row_count INTEGER NOT NULL,
          created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS listing_queries (
          id TEXT PRIMARY KEY,
          owner TEXT NOT NULL,
          session_id TEXT NOT NULL DEFAULT '',
          kind TEXT NOT NULL,
          request_json TEXT NOT NULL,
          payload_json TEXT NOT NULL,
          provenance_json TEXT NOT NULL,
          created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS business_audit (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          owner TEXT NOT NULL,
          session_id TEXT NOT NULL DEFAULT '',
          action TEXT NOT NULL,
          target TEXT NOT NULL DEFAULT '',
          detail_json TEXT NOT NULL DEFAULT '{}',
          created_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS sellersprite_pairings_owner_idx ON sellersprite_pairings(owner, session_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS sellersprite_imports_owner_idx ON sellersprite_imports(owner, session_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS listing_queries_owner_idx ON listing_queries(owner, session_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS business_audit_owner_idx ON business_audit(owner, session_id, created_at DESC);
      `);
      const storedVersion = Number(db.prepare("SELECT value FROM business_meta WHERE key='schema_version'").get()?.value || 0);
      if (storedVersion > BUSINESS_SCHEMA_VERSION) {
        throw new BusinessStoreSchemaError(`business database schema ${storedVersion} is newer than ${BUSINESS_SCHEMA_VERSION}`);
      }
      db.prepare("INSERT OR REPLACE INTO business_meta (key, value) VALUES ('schema_version', ?)").run(String(BUSINESS_SCHEMA_VERSION));
      db.exec(`PRAGMA user_version = ${BUSINESS_SCHEMA_VERSION}`);
      this.db = db;
      return db;
    } catch (error) {
      try { db?.close(); } catch {}
      if (error instanceof BusinessStoreError) throw error;
      throw new BusinessStoreCorruptionError("unable to open business database", { cause: error });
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
      schema_version: Number(db.prepare("PRAGMA user_version").get()?.user_version || BUSINESS_SCHEMA_VERSION),
      sellersprite_pairings: Number(db.prepare("SELECT COUNT(*) AS count FROM sellersprite_pairings").get()?.count || 0),
      sellersprite_imports: Number(db.prepare("SELECT COUNT(*) AS count FROM sellersprite_imports").get()?.count || 0),
      listing_queries: Number(db.prepare("SELECT COUNT(*) AS count FROM listing_queries").get()?.count || 0),
    };
  }

  createPairing({ owner, ownerEmail = "", sessionId = "", mode, query, marketplace, deviceLabel, pairingId, pairingCode, token, expiresAt }) {
    const identityValue = identity(owner, sessionId);
    const db = this._database();
    const id = text(pairingId || randomUUID(), 160);
    const rawToken = text(token || randomUUID(), 200);
    const code = text(pairingCode || "", 32);
    const created = now();
    transaction(db, () => {
      db.prepare(`INSERT INTO sellersprite_pairings
        (id,token_hash,pairing_code,owner,owner_email,session_id,mode,query,marketplace,device_label,created_at,expires_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)`).run(
        id, tokenHash(rawToken), code, identityValue.owner, text(ownerEmail, 320), identityValue.sessionId,
        text(mode, 20), text(query, 120), text(marketplace, 12), text(deviceLabel || "浏览器", 80),
        created, Number(expiresAt || created + 5 * 60_000),
      );
    });
    return pairingView({ id, pairing_code: code, pairing_token: rawToken, expires_at: Number(expiresAt || created + 5 * 60_000), mode, query, marketplace, device_label: deviceLabel || "浏览器" });
  }

  pairingForToken(token) {
    const row = this._database().prepare("SELECT * FROM sellersprite_pairings WHERE token_hash=?").get(tokenHash(token));
    if (!row) throw new BusinessStoreError("pairing token is invalid", "pairing_invalid", 401);
    const current = now();
    if (row.revoked_at) throw new BusinessStoreError("pairing token was revoked", "pairing_revoked", 401);
    if (row.used_at) throw new BusinessStoreError("pairing token was already used", "pairing_used", 409);
    if (Number(row.expires_at) <= current) throw new BusinessStoreError("pairing token expired", "pairing_expired", 401);
    return row;
  }

  countImports(owner, sessionId = "", since = now() - 60_000) {
    const identityValue = identity(owner, sessionId);
    const db = this._database();
    const row = identityValue.sessionId
      ? db.prepare("SELECT COUNT(*) AS count FROM sellersprite_imports WHERE owner=? AND session_id=? AND created_at>=?").get(identityValue.owner, identityValue.sessionId, since)
      : db.prepare("SELECT COUNT(*) AS count FROM sellersprite_imports WHERE owner=? AND created_at>=?").get(identityValue.owner, since);
    return Number(row?.count || 0);
  }

  storePairImport({ pairingId, owner, ownerEmail = "", sessionId = "", result, filename = "" }) {
    const identityValue = identity(owner, sessionId);
    const db = this._database();
    const importId = randomUUID();
    const created = now();
    const page = result?.page && typeof result.page === "object" ? result.page : {};
    const rows = Array.isArray(result?.rows) ? result.rows : [];
    const safeRows = redactValue(rows);
    let row;
    transaction(db, () => {
      const changed = db.prepare(`UPDATE sellersprite_pairings SET used_at=?, result_id=?
        WHERE id=? AND owner=? AND used_at IS NULL AND revoked_at IS NULL AND expires_at>?`).run(created, importId, pairingId, identityValue.owner, created);
      if (Number(changed?.changes || 0) !== 1) {
        const current = db.prepare("SELECT used_at,revoked_at,expires_at FROM sellersprite_pairings WHERE id=?").get(pairingId);
        if (current?.revoked_at) throw new BusinessStoreError("pairing token was revoked", "pairing_revoked", 401);
        if (current?.used_at) throw new BusinessStoreError("pairing token was already used", "pairing_used", 409);
        if (current && Number(current.expires_at) <= created) throw new BusinessStoreError("pairing token expired", "pairing_expired", 401);
        throw new BusinessStoreError("pairing token is invalid", "pairing_invalid", 401);
      }
      db.prepare(`INSERT INTO sellersprite_imports
        (id,pairing_id,owner,owner_email,session_id,mode,query,marketplace,source,filename,page_title,page_url,rows_json,row_count,created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`).run(
        importId, pairingId, identityValue.owner, text(ownerEmail, 320), identityValue.sessionId,
        text(result?.mode, 20), text(result?.query, 120), text(result?.marketplace, 12), text(result?.source, 30), text(filename, 255),
        text(page.title, 500), text(page.url, 2_000), stringify(safeRows, "sellersprite rows"), Math.min(rows.length, 1000), created,
      );
    });
    return importView(this._database().prepare("SELECT * FROM sellersprite_imports WHERE id=?").get(importId));
  }

  storeImport({ owner, ownerEmail = "", sessionId = "", result, filename = "" }) {
    const identityValue = identity(owner, sessionId);
    const db = this._database();
    const importId = randomUUID();
    const created = now();
    const page = result?.page && typeof result.page === "object" ? result.page : {};
    const rows = Array.isArray(result?.rows) ? result.rows : [];
    transaction(db, () => {
      db.prepare(`INSERT INTO sellersprite_imports
        (id,pairing_id,owner,owner_email,session_id,mode,query,marketplace,source,filename,page_title,page_url,rows_json,row_count,created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`).run(
        importId, null, identityValue.owner, text(ownerEmail, 320), identityValue.sessionId,
        text(result?.mode, 20), text(result?.query, 120), text(result?.marketplace, 12), text(result?.source, 30), text(filename, 255),
        text(page.title, 500), text(page.url, 2_000), stringify(rows, "sellersprite rows"), Math.min(rows.length, 1000), created,
      );
    });
    return importView(this._database().prepare("SELECT * FROM sellersprite_imports WHERE id=?").get(importId));
  }

  listImports({ owner, sessionId = "", limit = 20 }) {
    const identityValue = identity(owner, sessionId);
    const n = Math.max(1, Math.min(Number.parseInt(limit, 10) || 20, 100));
    const rows = identityValue.sessionId
      ? this._database().prepare("SELECT * FROM sellersprite_imports WHERE owner=? AND session_id=? ORDER BY created_at DESC LIMIT ?").all(identityValue.owner, identityValue.sessionId, n)
      : this._database().prepare("SELECT * FROM sellersprite_imports WHERE owner=? ORDER BY created_at DESC LIMIT ?").all(identityValue.owner, n);
    return rows.map(importView);
  }

  getImport({ owner, sessionId = "", importId }) {
    const identityValue = identity(owner, sessionId);
    const row = identityValue.sessionId
      ? this._database().prepare("SELECT * FROM sellersprite_imports WHERE id=? AND owner=? AND session_id=?").get(text(importId, 160), identityValue.owner, identityValue.sessionId)
      : this._database().prepare("SELECT * FROM sellersprite_imports WHERE id=? AND owner=?").get(text(importId, 160), identityValue.owner);
    if (!row) throw new BusinessStoreError("import not found", "import_not_found", 404);
    return importView(row);
  }

  revokePairing({ owner, sessionId = "", pairingId }) {
    const identityValue = identity(owner, sessionId);
    const db = this._database();
    const result = identityValue.sessionId
      ? db.prepare("UPDATE sellersprite_pairings SET revoked_at=? WHERE id=? AND owner=? AND session_id=? AND revoked_at IS NULL AND used_at IS NULL").run(now(), text(pairingId, 160), identityValue.owner, identityValue.sessionId)
      : db.prepare("UPDATE sellersprite_pairings SET revoked_at=? WHERE id=? AND owner=? AND revoked_at IS NULL AND used_at IS NULL").run(now(), text(pairingId, 160), identityValue.owner);
    if (Number(result?.changes || 0) !== 1) throw new BusinessStoreError("pairing not found", "pairing_not_found", 404);
    return { ok: true };
  }

  saveListingQuery({ owner, sessionId = "", kind, request, payload, provenance }) {
    const id = randomUUID();
    const db = this._database();
    transaction(db, () => {
      db.prepare(`INSERT INTO listing_queries
        (id,owner,session_id,kind,request_json,payload_json,provenance_json,created_at) VALUES (?,?,?,?,?,?,?,?)`).run(
        id, text(owner, 180), text(sessionId, 160), text(kind, 60), stringify(request, "listing request"),
        stringify(payload, "listing payload"), stringify(provenance, "listing provenance"), now(),
      );
    });
    return id;
  }

  getListingQuery({ owner, sessionId = "", queryId }) {
    const ownerValue = text(owner, 180);
    const sessionValue = text(sessionId, 160);
    const row = sessionValue
      ? this._database().prepare("SELECT * FROM listing_queries WHERE id=? AND owner=? AND session_id=?").get(text(queryId, 160), ownerValue, sessionValue)
      : this._database().prepare("SELECT * FROM listing_queries WHERE id=? AND owner=?").get(text(queryId, 160), ownerValue);
    return queryView(row);
  }

  audit({ owner, sessionId = "", action, target = "", detail = {} }) {
    const db = this._database();
    db.prepare("INSERT INTO business_audit (owner,session_id,action,target,detail_json,created_at) VALUES (?,?,?,?,?,?)").run(
      text(owner, 180), text(sessionId, 160), text(action, 120), text(target, 160), stringify(detail, "audit detail"), now(),
    );
  }
}
