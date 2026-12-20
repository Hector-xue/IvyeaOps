import { randomUUID } from "node:crypto";
import { chmodSync } from "node:fs";
import { join } from "node:path";
import { openDatabase, transaction } from "./sqlite.mjs";

export const KNOWLEDGE_DB_FILENAME = "ivyea_knowledge.sqlite3";
export const KNOWLEDGE_SCHEMA_VERSION = 1;
export const KNOWLEDGE_MAX_ENTRIES = 10_000;
export const KNOWLEDGE_MAX_BODY = 50_000;
export const KNOWLEDGE_MAX_MEMORY = 5_000;
export const KNOWLEDGE_MAX_MEMORY_BODY = 20_000;
export const KNOWLEDGE_MAX_PATH = 1_000;

export const DEFAULT_MIGRATION_MARKER = "node-local-knowledge-v1";
const TOKEN_RE = /[\p{L}\p{N}_-]+/gu;
const SECRET_RE = /(bearer\s+|(?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|password|secret|cookie|session[_-]?id)\s*[:=]\s*)([^\s,;]+)/giu;
const JWT_RE = /\beyJ[a-zA-Z0-9_-]{8,}\.[a-zA-Z0-9_-]{8,}\.[a-zA-Z0-9_-]{8,}\b/g;
const KEY_RE = /\b(?:sk|AKIA)[A-Za-z0-9_-]{12,}\b/g;

export const LOCAL_RETRIEVAL_CAPABILITY = Object.freeze({
  backend: "node-sqlite-lexical",
  ranking: "deterministic_lexical",
  semantic: false,
  embeddings: false,
  vector_index: false,
  explainable: true,
  sidecar_required: ["semantic_search", "document_parser", "vector_index", "knowledge_governance"],
});

export class KnowledgeStoreError extends Error {
  constructor(message, code = "knowledge_store_unavailable", options = {}) {
    super(message, options);
    this.name = "KnowledgeStoreError";
    this.code = code;
    this.status = 503;
    this.detail = message;
  }
}

export class KnowledgeStoreCorruptionError extends KnowledgeStoreError {
  constructor(message, options = {}) {
    super(message, "knowledge_store_corrupt", options);
    this.name = "KnowledgeStoreCorruptionError";
  }
}

export class KnowledgeStoreSchemaError extends KnowledgeStoreError {
  constructor(message, options = {}) {
    super(message, "knowledge_store_schema_unsupported", options);
    this.name = "KnowledgeStoreSchemaError";
  }
}

export class KnowledgeStoreValidationError extends KnowledgeStoreError {
  constructor(message, code = "invalid_knowledge_request") {
    super(message, code);
    this.name = "KnowledgeStoreValidationError";
    this.status = 422;
  }
}

function text(value, max = Infinity) {
  return String(value ?? "").slice(0, max);
}

function json(value, fallback, field) {
  if (value === null || value === undefined || String(value) === "") return fallback;
  try {
    const parsed = JSON.parse(String(value));
    if (parsed === null || typeof parsed !== "object") throw new Error("not an object");
    return parsed;
  } catch (error) {
    throw new KnowledgeStoreCorruptionError(`invalid ${field}`, { cause: error });
  }
}

function jsonString(value, fallback, field) {
  try {
    const encoded = JSON.stringify(value ?? fallback);
    if (!encoded) throw new Error("empty JSON");
    return encoded;
  } catch (error) {
    throw new KnowledgeStoreCorruptionError(`unable to serialize ${field}`, { cause: error });
  }
}

function safeLimit(value, fallback, maximum) {
  const parsed = Number.parseInt(value, 10);
  return Math.max(1, Math.min(Number.isInteger(parsed) ? parsed : fallback, maximum));
}

function safeId(value, fallback = "") {
  const id = text(value).trim();
  if (!id || id.length > 240 || /[\u0000\s/\\]/u.test(id)) return fallback;
  return id;
}

export function redactText(value) {
  return text(value)
    .replace(SECRET_RE, "$1[redacted]")
    .replace(JWT_RE, "[redacted-jwt]")
    .replace(KEY_RE, "[redacted-key]");
}

export function tokenize(value) {
  return [...new Set((text(value).toLocaleLowerCase().match(TOKEN_RE) || []).filter((item) => item.length > 1))];
}

export function safeRelativePath(value) {
  const raw = text(value).trim();
  if (!raw || raw.length > KNOWLEDGE_MAX_PATH || raw.includes("\u0000")) {
    throw new KnowledgeStoreValidationError("knowledge path is invalid", "invalid_knowledge_path");
  }
  if (/^(?:[A-Za-z]:[\\/]|[\\/])/.test(raw)) {
    throw new KnowledgeStoreValidationError("knowledge path must be relative", "knowledge_path_traversal");
  }
  const parts = raw.replaceAll("\\", "/").split("/");
  if (parts.some((part) => part === ".." || part === "." || part === "")) {
    throw new KnowledgeStoreValidationError("knowledge path traversal is not allowed", "knowledge_path_traversal");
  }
  return parts.join("/");
}

function parseTags(value) {
  const parsed = json(value, [], "knowledge_entries.tags_json");
  if (!Array.isArray(parsed) || parsed.some((item) => typeof item !== "string")) {
    throw new KnowledgeStoreCorruptionError("invalid knowledge_entries.tags_json");
  }
  return parsed.map((item) => text(item, 120));
}

function entryView(row) {
  if (!row) return null;
  return {
    id: text(row.id),
    title: text(row.title),
    body: text(row.body),
    path: text(row.path),
    tags: parseTags(row.tags_json),
    source_type: text(row.source_type || "user"),
    source_url: text(row.source_url),
    confidence: text(row.confidence),
    license: text(row.license || "user_supplied"),
    version: Number(row.version || 1),
    review_status: text(row.review_status || "pending"),
    published: Boolean(row.published),
    migration_marker: text(row.migration_marker || DEFAULT_MIGRATION_MARKER),
    created_at: Number(row.created_at || 0),
    updated_at: Number(row.updated_at || 0),
  };
}

function memoryView(row, historyCount = 0) {
  if (!row) return null;
  const validFrom = text(row.valid_from);
  const validUntil = text(row.valid_until);
  const startsAt = !validFrom || (Number.isFinite(Date.parse(validFrom)) && Date.parse(validFrom) <= Date.now());
  const valid = Boolean(row.valid) && startsAt && (!validUntil || Date.parse(validUntil) > Date.now());
  return {
    name: text(row.name),
    category: text(row.category),
    description: text(row.description),
    keywords: text(row.keywords),
    links: text(row.links),
    created: new Date(Number(row.created_at || 0)).toISOString(),
    updated: new Date(Number(row.updated_at || 0)).toISOString(),
    body: text(row.body),
    scope: text(row.scope || "user"),
    session_id: text(row.session_id),
    valid,
    valid_from: text(row.valid_from),
    valid_until: validUntil,
    source: text(row.source || "user"),
    confidence: Number(row.confidence ?? 1),
    evidence: text(row.evidence),
    uncertain: Boolean(row.uncertain),
    decay: { score: 1, in_index: valid },
    history_count: Number(historyCount || 0),
    backlinks: [],
    sightings: 0,
    promote_after: 0,
  };
}

function coreView(row) {
  if (!row) return null;
  return {
    block: text(row.block),
    file: `node-local:${text(row.block)}`,
    hint: "Node-local core memory; full IvyeaAgent reflection remains on the FastAPI sidecar",
    text: text(row.body),
    updated: Number(row.updated_at || 0),
  };
}

function scoreRow(queryTokens, row) {
  const title = text(row.title);
  const body = text(row.body);
  const tags = parseTags(row.tags_json).join(" ");
  const haystack = `${title} ${body} ${tags}`.toLocaleLowerCase();
  let matched = 0;
  let hits = 0;
  for (const token of queryTokens) {
    const count = haystack.split(token).length - 1;
    if (count > 0) matched += 1;
    hits += Math.min(count, 5);
  }
  if (!matched) return 0;
  const coverage = matched / Math.max(1, queryTokens.length);
  const frequency = Math.min(1, hits / Math.max(1, queryTokens.length * 3));
  const titleBoost = queryTokens.some((token) => title.toLocaleLowerCase().includes(token)) ? 0.15 : 0;
  return Number(Math.min(1, coverage * 0.7 + frequency * 0.15 + titleBoost).toFixed(4));
}

function retrievalResult(row, score, source = "knowledge") {
  const entry = entryView(row);
  return {
    id: entry.id,
    title: entry.title,
    snippet: redactText(entry.body).slice(0, 500),
    path: entry.path,
    source,
    source_url: entry.source_url,
    provenance: {
      store: KNOWLEDGE_DB_FILENAME,
      source_type: entry.source_type,
      version: entry.version,
      review_status: entry.review_status,
      published: entry.published,
      migration_marker: entry.migration_marker,
    },
    score,
    capability: LOCAL_RETRIEVAL_CAPABILITY,
  };
}

function memoryRetrievalResult(row, score, historyCount = 0) {
  const entry = memoryView(row, historyCount);
  return {
    id: `${text(row.owner)}:${text(row.session_id)}:${text(row.category)}:${text(row.name)}`,
    title: entry.name,
    snippet: redactText(entry.body).slice(0, 500),
    source: "memory",
    source_url: "",
    provenance: {
      store: KNOWLEDGE_DB_FILENAME,
      owner_scope: text(row.session_id) ? "session" : "user",
      category: entry.category,
      source_type: entry.source,
      version: Number(row.version || 1),
      migration_marker: DEFAULT_MIGRATION_MARKER,
    },
    score,
    capability: { ...LOCAL_RETRIEVAL_CAPABILITY, source: "memory" },
  };
}

export class KnowledgeStore {
  constructor({ dataDir, filename = KNOWLEDGE_DB_FILENAME } = {}) {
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
        throw new KnowledgeStoreCorruptionError("knowledge database integrity check failed");
      }
      const userVersion = Number(db.prepare("PRAGMA user_version").get()?.user_version || 0);
      if (userVersion > KNOWLEDGE_SCHEMA_VERSION) {
        throw new KnowledgeStoreSchemaError(`knowledge database schema ${userVersion} is newer than ${KNOWLEDGE_SCHEMA_VERSION}`);
      }
      db.exec(`
        CREATE TABLE IF NOT EXISTS knowledge_meta (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS knowledge_entries (
          id TEXT PRIMARY KEY,
          title TEXT NOT NULL,
          body TEXT NOT NULL,
          path TEXT NOT NULL UNIQUE,
          source_url TEXT NOT NULL DEFAULT '',
          source_type TEXT NOT NULL DEFAULT 'user',
          confidence TEXT NOT NULL DEFAULT '',
          license TEXT NOT NULL DEFAULT 'user_supplied',
          tags_json TEXT NOT NULL DEFAULT '[]',
          version INTEGER NOT NULL DEFAULT 1,
          review_status TEXT NOT NULL DEFAULT 'pending',
          published INTEGER NOT NULL DEFAULT 0,
          migration_marker TEXT NOT NULL DEFAULT '${DEFAULT_MIGRATION_MARKER}',
          created_at INTEGER NOT NULL,
          updated_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS knowledge_versions (
          id TEXT PRIMARY KEY,
          entry_id TEXT NOT NULL,
          version INTEGER NOT NULL,
          title TEXT NOT NULL,
          body TEXT NOT NULL,
          path TEXT NOT NULL,
          source_url TEXT NOT NULL DEFAULT '',
          source_type TEXT NOT NULL DEFAULT 'user',
          confidence TEXT NOT NULL DEFAULT '',
          license TEXT NOT NULL DEFAULT 'user_supplied',
          tags_json TEXT NOT NULL DEFAULT '[]',
          review_status TEXT NOT NULL DEFAULT 'pending',
          published INTEGER NOT NULL DEFAULT 0,
          migration_marker TEXT NOT NULL DEFAULT '${DEFAULT_MIGRATION_MARKER}',
          created_at INTEGER NOT NULL,
          UNIQUE(entry_id, version)
        );
        CREATE TABLE IF NOT EXISTS memory_entries (
          id TEXT PRIMARY KEY,
          owner TEXT NOT NULL,
          session_id TEXT NOT NULL DEFAULT '',
          name TEXT NOT NULL,
          category TEXT NOT NULL DEFAULT '',
          description TEXT NOT NULL DEFAULT '',
          keywords TEXT NOT NULL DEFAULT '',
          links TEXT NOT NULL DEFAULT '',
          body TEXT NOT NULL,
          scope TEXT NOT NULL DEFAULT 'user',
          valid_from TEXT NOT NULL DEFAULT '',
          valid_until TEXT NOT NULL DEFAULT '',
          valid INTEGER NOT NULL DEFAULT 1,
          source TEXT NOT NULL DEFAULT 'user',
          confidence REAL NOT NULL DEFAULT 1,
          evidence TEXT NOT NULL DEFAULT '',
          uncertain INTEGER NOT NULL DEFAULT 0,
          version INTEGER NOT NULL DEFAULT 1,
          created_at INTEGER NOT NULL,
          updated_at INTEGER NOT NULL,
          UNIQUE(owner, session_id, name, category)
        );
        CREATE TABLE IF NOT EXISTS memory_versions (
          id TEXT PRIMARY KEY,
          memory_id TEXT NOT NULL,
          owner TEXT NOT NULL,
          session_id TEXT NOT NULL DEFAULT '',
          name TEXT NOT NULL,
          category TEXT NOT NULL DEFAULT '',
          body TEXT NOT NULL,
          version INTEGER NOT NULL,
          operation TEXT NOT NULL,
          created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS memory_core (
          owner TEXT NOT NULL,
          block TEXT NOT NULL,
          body TEXT NOT NULL DEFAULT '',
          updated_at INTEGER NOT NULL,
          PRIMARY KEY(owner, block)
        );
        CREATE INDEX IF NOT EXISTS knowledge_entries_updated_idx ON knowledge_entries(updated_at DESC);
        CREATE INDEX IF NOT EXISTS memory_entries_owner_idx ON memory_entries(owner, updated_at DESC);
        CREATE INDEX IF NOT EXISTS memory_entries_session_idx ON memory_entries(owner, session_id, updated_at DESC);
        CREATE INDEX IF NOT EXISTS memory_versions_lookup_idx ON memory_versions(owner, name, category, created_at DESC);
      `);
      const schema = Number(db.prepare("SELECT value FROM knowledge_meta WHERE key='schema_version'").get()?.value || 0);
      if (schema > KNOWLEDGE_SCHEMA_VERSION) {
        throw new KnowledgeStoreSchemaError(`knowledge database schema ${schema} is newer than ${KNOWLEDGE_SCHEMA_VERSION}`);
      }
      db.prepare("INSERT OR REPLACE INTO knowledge_meta (key, value) VALUES ('schema_version', ?)").run(String(KNOWLEDGE_SCHEMA_VERSION));
      db.exec(`PRAGMA user_version = ${KNOWLEDGE_SCHEMA_VERSION}`);
      // Validate persisted JSON before exposing any rows. A malformed tag index is
      // corruption, not an empty result and never gets silently discarded.
      for (const row of db.prepare("SELECT tags_json FROM knowledge_entries").all()) parseTags(row.tags_json);
      this.db = db;
      return db;
    } catch (error) {
      try { db?.close(); } catch {}
      if (error instanceof KnowledgeStoreError) throw error;
      throw new KnowledgeStoreCorruptionError("unable to open knowledge database", { cause: error });
    }
  }

  close() {
    if (this.db) {
      this.db.close();
      this.db = null;
    }
  }

  _count(table) {
    return Number(this._database().prepare(`SELECT COUNT(*) AS count FROM ${table}`).get()?.count || 0);
  }

  status() {
    const db = this._database();
    const cards = Number(db.prepare("SELECT COUNT(*) AS count FROM knowledge_entries").get()?.count || 0);
    const memories = Number(db.prepare("SELECT COUNT(*) AS count FROM memory_entries WHERE valid=1").get()?.count || 0);
    return {
      ok: true,
      index: {
        enabled: true,
        backend: LOCAL_RETRIEVAL_CAPABILITY.backend,
        chunks: cards + memories,
        knowledge_cards: cards,
        memory_chunks: memories,
        needs_rebuild: false,
        semantic_enabled: false,
        vector_index: false,
      },
      capability: LOCAL_RETRIEVAL_CAPABILITY,
      store: { filename: this.filename, schema_version: KNOWLEDGE_SCHEMA_VERSION, migration_marker: DEFAULT_MIGRATION_MARKER },
    };
  }

  embeddings() {
    this._database();
    return {
      ok: true,
      embeddings: {
        configured_backend: "disabled",
        active_backend: LOCAL_RETRIEVAL_CAPABILITY.ranking,
        semantic_enabled: false,
        vector_kind: "none",
        model: "",
        package_available: false,
        offline_model_available: false,
        fallback_reason: "Node slice uses deterministic lexical ranking; semantic/vector index remains on FastAPI sidecar",
      },
      capability: LOCAL_RETRIEVAL_CAPABILITY,
    };
  }

  listKnowledge(limit = 500) {
    const rows = this._database().prepare("SELECT * FROM knowledge_entries ORDER BY updated_at DESC LIMIT ?").all(safeLimit(limit, 500, 1000));
    return rows.map(entryView);
  }

  getKnowledge(id) {
    const safe = safeId(id);
    if (!safe) return null;
    return entryView(this._database().prepare("SELECT * FROM knowledge_entries WHERE id=?").get(safe));
  }

  getKnowledgeByPath(path) {
    const safe = safeRelativePath(path);
    return entryView(this._database().prepare("SELECT * FROM knowledge_entries WHERE path=?").get(safe));
  }

  listFiles(limit = 500) {
    return this.listKnowledge(limit).map((entry) => ({
      path: entry.path,
      name: entry.path.split("/").at(-1) || `${entry.id}.md`,
      size: Buffer.byteLength(entry.body, "utf8"),
      kind: "knowledge-card",
      mtime: entry.updated_at,
    }));
  }

  searchKnowledge(query, limit = 8) {
    const queryTokens = tokenize(query);
    if (!queryTokens.length) return [];
    const rows = this._database().prepare("SELECT * FROM knowledge_entries ORDER BY updated_at DESC LIMIT ?").all(KNOWLEDGE_MAX_ENTRIES);
    return rows.map((row) => ({ row, score: scoreRow(queryTokens, row) }))
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score || Number(b.row.updated_at || 0) - Number(a.row.updated_at || 0))
      .slice(0, safeLimit(limit, 8, 50))
      .map((item) => retrievalResult(item.row, item.score));
  }

  searchMemory(query, { owner, sessionId = "", limit = 8 } = {}) {
    const queryTokens = tokenize(query);
    if (!queryTokens.length || !owner) return [];
    const db = this._database();
    const rows = sessionId
      ? db.prepare("SELECT * FROM memory_entries WHERE owner=? AND (session_id='' OR session_id=?) AND valid=1 ORDER BY updated_at DESC LIMIT ?").all(text(owner, 240), text(sessionId, 240), KNOWLEDGE_MAX_MEMORY)
      : db.prepare("SELECT * FROM memory_entries WHERE owner=? AND valid=1 ORDER BY updated_at DESC LIMIT ?").all(text(owner, 240), KNOWLEDGE_MAX_MEMORY);
    return rows.map((row) => {
      const searchable = { ...row, title: `${row.name} ${row.category}`, tags_json: jsonString([row.keywords, row.description], [], "memory search") };
      return { row, score: scoreRow(queryTokens, searchable) };
    }).filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score || Number(b.row.updated_at || 0) - Number(a.row.updated_at || 0))
      .slice(0, safeLimit(limit, 8, 50))
      .map((item) => memoryRetrievalResult(item.row, item.score, this._historyCount(item.row)));
  }

  search(query, { owner = "", sessionId = "", limit = 8, includeMemory = true } = {}) {
    const knowledge = this.searchKnowledge(query, limit);
    const memory = includeMemory ? this.searchMemory(query, { owner, sessionId, limit }) : [];
    return [...knowledge, ...memory].sort((a, b) => b.score - a.score).slice(0, safeLimit(limit, 8, 50));
  }

  knowledgeVersions(id, limit = 100) {
    const safe = safeId(id);
    if (!safe) return [];
    const rows = this._database().prepare("SELECT * FROM knowledge_versions WHERE entry_id=? ORDER BY version DESC LIMIT ?").all(safe, safeLimit(limit, 100, 1000));
    return rows.map((row) => ({
      id: text(row.id), entry_id: text(row.entry_id), version: Number(row.version || 1), title: text(row.title), body: text(row.body),
      path: text(row.path), source_url: text(row.source_url), source_type: text(row.source_type), confidence: text(row.confidence),
      license: text(row.license), tags: parseTags(row.tags_json), review_status: text(row.review_status), published: Boolean(row.published),
      migration_marker: text(row.migration_marker), created_at: Number(row.created_at || 0),
    }));
  }

  upsertKnowledge(input = {}) {
    const id = safeId(input.id) || `card-${randomUUID()}`;
    const title = text(input.title || id, 500).trim();
    const rawBody = String(input.body ?? "");
    if (rawBody.length > KNOWLEDGE_MAX_BODY) throw new KnowledgeStoreValidationError("knowledge body exceeds the local limit", "knowledge_size_limit");
    const body = rawBody;
    if (!title || !body) throw new KnowledgeStoreValidationError("knowledge title and body are required", "invalid_knowledge_content");
    const path = safeRelativePath(input.path || `cards/${id}.md`);
    const tags = Array.isArray(input.tags) ? input.tags.map((item) => text(item, 120)).filter(Boolean).slice(0, 100) : [];
    const now = Date.now();
    const db = this._database();
    return transaction(db, () => {
      const existing = db.prepare("SELECT * FROM knowledge_entries WHERE id=?").get(id);
      if (!existing && this._count("knowledge_entries") >= KNOWLEDGE_MAX_ENTRIES) {
        throw new KnowledgeStoreValidationError("knowledge entry count limit reached", "knowledge_count_limit");
      }
      const version = Number(existing?.version || 0) + 1;
      const reviewStatus = text(input.review_status || "approved", 40);
      const published = input.published === undefined ? 1 : (input.published ? 1 : 0);
      const values = [id, title, body, path, text(input.source_url, 2000), text(input.source_type || "user", 80),
        text(input.confidence, 80), text(input.license || "user_supplied", 200), jsonString(tags, [], "knowledge_entries.tags_json"),
        version, reviewStatus, published, DEFAULT_MIGRATION_MARKER, existing ? Number(existing.created_at || now) : now, now];
      if (existing) {
        db.prepare(`UPDATE knowledge_entries SET title=?, body=?, path=?, source_url=?, source_type=?, confidence=?, license=?, tags_json=?, version=?, review_status=?, published=?, migration_marker=?, updated_at=? WHERE id=?`)
          .run(title, body, path, values[4], values[5], values[6], values[7], values[8], version, reviewStatus, published, DEFAULT_MIGRATION_MARKER, now, id);
      } else {
        db.prepare(`INSERT INTO knowledge_entries (id,title,body,path,source_url,source_type,confidence,license,tags_json,version,review_status,published,migration_marker,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`).run(...values);
      }
      db.prepare(`INSERT INTO knowledge_versions (id,entry_id,version,title,body,path,source_url,source_type,confidence,license,tags_json,review_status,published,migration_marker,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`)
        .run(randomUUID(), id, version, title, body, path, values[4], values[5], values[6], values[7], values[8], reviewStatus, published, DEFAULT_MIGRATION_MARKER, now);
      return this.getKnowledge(id);
    });
  }

  deleteKnowledge(path) {
    const safe = safeRelativePath(path);
    const db = this._database();
    return transaction(db, () => Number(db.prepare("DELETE FROM knowledge_entries WHERE path=?").run(safe).changes || 0) > 0);
  }

  _historyCount(row) {
    return Number(this._database().prepare("SELECT COUNT(*) AS count FROM memory_versions WHERE memory_id=?").get(row.id)?.count || 0);
  }

  _memoryRows(owner, { sessionId = "", includeExpired = false, scope = "" } = {}) {
    const db = this._database();
    const ownerText = text(owner, 240);
    let rows;
    if (sessionId) rows = db.prepare("SELECT * FROM memory_entries WHERE owner=? AND (session_id='' OR session_id=?) ORDER BY updated_at DESC").all(ownerText, text(sessionId, 240));
    else rows = db.prepare("SELECT * FROM memory_entries WHERE owner=? ORDER BY updated_at DESC").all(ownerText);
    return rows.filter((row) => (!scope || text(row.scope) === scope) && (includeExpired || memoryView(row).valid));
  }

  listMemory(owner, options = {}) {
    return this._memoryRows(owner, options).map((row) => memoryView(row, this._historyCount(row)));
  }

  getMemory(owner, name, category = "", sessionId = "") {
    const rows = this._memoryRows(owner, { sessionId, includeExpired: true });
    const found = rows.find((row) => text(row.name) === text(name) && (!category || text(row.category) === text(category)));
    return found ? memoryView(found, this._historyCount(found)) : null;
  }

  memoryHistory(owner, name, category = "", sessionId = "") {
    const current = this.getMemory(owner, name, category, sessionId);
    if (!current) return [];
    const rows = this._database().prepare("SELECT * FROM memory_versions WHERE owner=? AND name=? AND category=? ORDER BY created_at DESC").all(text(owner, 240), text(name, 240), text(category));
    return rows.map((row) => ({
      ...current, body: text(row.body), version: Number(row.version || 1), operation: text(row.operation),
      updated: new Date(Number(row.created_at || 0)).toISOString(),
    }));
  }

  writeMemory(owner, input = {}, { sessionId = "" } = {}) {
    const operation = text(input.operation || "add", 20).toLowerCase();
    const name = text(input.name, 240).trim();
    const category = text(input.category, 120).trim();
    if (!name) throw new KnowledgeStoreValidationError("memory name is required", "invalid_memory_name");
    if (!['add', 'update', 'delete'].includes(operation)) throw new KnowledgeStoreValidationError("memory operation is invalid", "invalid_memory_operation");
    const rawBody = String(input.content ?? input.body ?? "");
    if (rawBody.length > KNOWLEDGE_MAX_MEMORY_BODY) throw new KnowledgeStoreValidationError("memory body exceeds the local limit", "memory_size_limit");
    const body = rawBody;
    const ownerText = text(owner, 240);
    const session = text(sessionId || input.session_id, 240);
    const now = Date.now();
    const db = this._database();
    return transaction(db, () => {
      const existing = db.prepare("SELECT * FROM memory_entries WHERE owner=? AND session_id=? AND name=? AND category=?").get(ownerText, session, name, category);
      if (operation === "delete") {
        if (!existing) return { ok: true, deleted: false, message: "memory not found" };
        db.prepare("INSERT INTO memory_versions (id,memory_id,owner,session_id,name,category,body,version,operation,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)")
          .run(randomUUID(), existing.id, ownerText, session, name, category, text(existing.body), Number(existing.version || 1), operation, now);
        db.prepare("DELETE FROM memory_entries WHERE id=?").run(existing.id);
        return { ok: true, deleted: true, name, category };
      }
      if (!existing && Number(db.prepare("SELECT COUNT(*) AS count FROM memory_entries WHERE owner=?").get(ownerText)?.count || 0) >= KNOWLEDGE_MAX_MEMORY) {
        throw new KnowledgeStoreValidationError("memory entry count limit reached", "memory_count_limit");
      }
      const version = Number(existing?.version || 0) + 1;
      const validFrom = text(input.valid_from, 80);
      const validUntil = text(input.valid_until, 80);
      const startsAt = !validFrom || !Number.isNaN(Date.parse(validFrom)) && Date.parse(validFrom) <= now;
      const valid = startsAt && (!validUntil || !Number.isNaN(Date.parse(validUntil)) && Date.parse(validUntil) > now) ? 1 : 0;
      const values = [ownerText, session, name, category, text(input.description, 1000), text(input.keywords, 2000), text(input.links, 2000), body,
        text(input.scope || (session ? "session" : "user"), 40), text(input.valid_from, 80), validUntil, valid,
        "user", 1, text(input.evidence, 4000), 0, version, existing ? Number(existing.created_at || now) : now, now];
      if (existing) {
        db.prepare(`UPDATE memory_entries SET description=?,keywords=?,links=?,body=?,scope=?,valid_from=?,valid_until=?,valid=?,source=?,confidence=?,evidence=?,uncertain=?,version=?,updated_at=? WHERE id=?`)
          .run(values[4], values[5], values[6], values[7], values[8], values[9], values[10], values[11], values[12], values[13], values[14], values[15], version, now, existing.id);
      } else {
        db.prepare(`INSERT INTO memory_entries (id,owner,session_id,name,category,description,keywords,links,body,scope,valid_from,valid_until,valid,source,confidence,evidence,uncertain,version,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`)
          .run(randomUUID(), ...values);
      }
      const current = db.prepare("SELECT * FROM memory_entries WHERE owner=? AND session_id=? AND name=? AND category=?").get(ownerText, session, name, category);
      db.prepare("INSERT INTO memory_versions (id,memory_id,owner,session_id,name,category,body,version,operation,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)")
        .run(randomUUID(), current.id, ownerText, session, name, category, body, version, operation, now);
      return { ok: true, entry: memoryView(current, this._historyCount(current)) };
    });
  }

  decideMemory(owner, name, category = "", action = "confirm", sessionId = "") {
    const current = this.getMemory(owner, name, category, sessionId);
    if (!current) return { ok: false, message: "memory not found" };
    const db = this._database();
    const now = Date.now();
    if (action === "confirm") {
      db.prepare("UPDATE memory_entries SET confidence=1, uncertain=0, source='user_confirmed', updated_at=? WHERE owner=? AND name=? AND category=? AND (session_id='' OR session_id=?)")
        .run(now, text(owner, 240), text(name, 240), text(category), text(sessionId, 240));
    } else {
      db.prepare("UPDATE memory_entries SET valid=0, uncertain=1, source='user_rejected', updated_at=? WHERE owner=? AND name=? AND category=? AND (session_id='' OR session_id=?)")
        .run(now, text(owner, 240), text(name, 240), text(category), text(sessionId, 240));
    }
    return { ok: true, entry: this.getMemory(owner, name, category, sessionId) };
  }

  irrelevantMemory(owner, key, sessionId = "") {
    const [category, ...nameParts] = text(key, 500).split("/");
    return this.decideMemory(owner, nameParts.join("/"), category, "reject", sessionId);
  }

  pendingMemory(owner, sessionId = "") {
    return this._memoryRows(owner, { sessionId, includeExpired: true }).filter((row) => Boolean(row.uncertain)).map((row) => memoryView(row, this._historyCount(row)));
  }

  memoryStats(owner, sessionId = "") {
    const rows = this._memoryRows(owner, { sessionId, includeExpired: true });
    const byCategory = {};
    let indexChars = 0;
    for (const row of rows) {
      const category = text(row.category || "");
      byCategory[category] = (byCategory[category] || 0) + 1;
      indexChars += text(row.body).length;
    }
    const core = this.listCore(owner);
    const coreSummary = {};
    for (const row of core) coreSummary[row.block] = { file: row.file, exists: Boolean(row.text), chars: row.text.length, limit: 8_000, crowded: row.text.length > 7_200 };
    return {
      ok: true,
      store: { total: rows.length, by_category: byCategory, dir: `sqlite:${this.filename}`, index_chars: indexChars },
      core: coreSummary,
      reflect: { auto: false, last_reflect: "", pending_episodes: 0, threshold: 0, ready: false },
      episodes: { indexed: 0, tokenized: 0, db: this.filename },
      running: false,
      capability: { ...LOCAL_RETRIEVAL_CAPABILITY, reflection: false },
    };
  }

  listCore(owner, block = "") {
    const db = this._database();
    const rows = block
      ? db.prepare("SELECT * FROM memory_core WHERE owner=? AND block=?").all(text(owner, 240), text(block, 120))
      : db.prepare("SELECT * FROM memory_core WHERE owner=? ORDER BY block").all(text(owner, 240));
    return rows.map(coreView);
  }

  writeCore(owner, input = {}) {
    const block = text(input.block, 120).trim();
    if (!block) throw new KnowledgeStoreValidationError("core memory block is required", "invalid_memory_core");
    const operation = text(input.operation || "append", 20).toLowerCase();
    const content = text(input.content, 8_000);
    const db = this._database();
    return transaction(db, () => {
      const current = db.prepare("SELECT * FROM memory_core WHERE owner=? AND block=?").get(text(owner, 240), block);
      let body = content;
      if (operation === "append") body = `${text(current?.body)}${text(current?.body) && content ? "\\n" : ""}${content}`.slice(0, 8_000);
      else if (!["replace", "set", "clear"].includes(operation)) throw new KnowledgeStoreValidationError("core memory operation is invalid", "invalid_memory_core_operation");
      if (operation === "clear") body = "";
      db.prepare(`INSERT INTO memory_core (owner,block,body,updated_at) VALUES (?,?,?,?) ON CONFLICT(owner,block) DO UPDATE SET body=excluded.body, updated_at=excluded.updated_at`)
        .run(text(owner, 240), block, body, Date.now());
      return { ok: true, block: coreView(db.prepare("SELECT * FROM memory_core WHERE owner=? AND block=?").get(text(owner, 240), block)) };
    });
  }
}

export { entryView, memoryView, scoreRow };
