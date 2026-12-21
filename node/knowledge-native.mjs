import { createHash, randomUUID } from "node:crypto";
import {
  chmodSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { basename, extname, join, relative, resolve } from "node:path";
import { inflateRawSync } from "node:zlib";
import { transaction } from "./sqlite.mjs";
import {
  DEFAULT_MIGRATION_MARKER,
  KNOWLEDGE_MAX_BODY,
  KNOWLEDGE_MAX_MEMORY_BODY,
  KnowledgeStoreValidationError,
  LOCAL_RETRIEVAL_CAPABILITY,
  redactText,
  safeRelativePath,
  tokenize,
} from "./knowledge-store.mjs";

export const NATIVE_PARSER_VERSION = "node-native-parser-v1";
export const NATIVE_MAX_BYTES = 25 * 1024 * 1024;
export const NATIVE_MAX_CHUNK_CHARS = 1_200;
export const NATIVE_CHUNK_OVERLAP = 120;
export const NATIVE_VECTOR_DIMENSIONS = 32;

export const NATIVE_RETRIEVAL_CAPABILITY = Object.freeze({
  ...LOCAL_RETRIEVAL_CAPABILITY,
  backend: "node-sqlite-hybrid",
  ranking: "deterministic_lexical",
  semantic: true,
  embeddings: true,
  vector_index: true,
  ranking_mode: "hybrid_lexical_semantic",
  embedding_backend: "deterministic-local-fixture",
  external_embeddings: false,
  sidecar_required: ["remote_embedding_provider", "pdf_parser", "legacy_office_parser", "full_ivyea_governance"],
});

const CODE_EXTENSIONS = new Set([
  "js", "mjs", "cjs", "ts", "tsx", "jsx", "py", "go", "rs", "java", "kt", "kts", "c", "h", "cpp", "cc",
  "cs", "php", "rb", "swift", "sql", "sh", "bash", "zsh", "fish", "yaml", "yml", "toml", "ini", "css", "scss",
  "vue", "svelte", "jsonl", "graphql", "proto", "dockerfile", "makefile", "env.example",
]);
const TEXT_EXTENSIONS = new Set(["txt", "text", "log", "rst", "tex", "xml", "properties", "conf", "cfg"]);
const SUPPORTED_EXTENSIONS = new Set([
  "md", "markdown", "mdown", "mkd", "json", "jsonl", "csv", "tsv", "html", "htm", "txt", "text", "rst", "xml",
  ...CODE_EXTENSIONS,
  "docx", "xlsx", "pptx",
]);
const UNSUPPORTED_OFFICE = new Set(["pdf", "doc", "xls", "ppt", "odt", "ods", "odp", "rtf"]);
const SENSITIVE_RE = /(cookie|authorization|bearer|api[_-]?key|access[_-]?token|refresh[_-]?token|password|secret|session[_-]?id)/i;

function stringValue(value, max = Infinity) {
  return String(value ?? "").slice(0, max);
}

function jsonString(value, fallback = {}) {
  return JSON.stringify(value ?? fallback);
}

function jsonValue(value, fallback = {}) {
  try {
    const parsed = JSON.parse(String(value || ""));
    return parsed ?? fallback;
  } catch {
    return fallback;
  }
}

function now() {
  return Date.now();
}

function hash(value) {
  return createHash("sha256").update(value).digest("hex");
}

function ownerKey(owner, tenantId = "", sessionId = "") {
  return hash(`${owner}\u0000${tenantId}\u0000${sessionId}`);
}

export function memoryStorageOwner(owner, tenantId = "") {
  const ownerText = stringValue(owner, 180);
  const tenantText = stringValue(tenantId, 240);
  return tenantText ? `tenant:${hash(`${ownerText}\u0000${tenantText}`).slice(0, 32)}:${ownerText}` : ownerText;
}

function decodeEntities(value) {
  return String(value || "")
    .replace(/&#x([0-9a-f]+);/gi, (_m, code) => String.fromCodePoint(Number.parseInt(code, 16)))
    .replace(/&#(\d+);/g, (_m, code) => String.fromCodePoint(Number.parseInt(code, 10)))
    .replace(/&nbsp;/gi, " ")
    .replace(/&quot;/gi, '"')
    .replace(/&apos;/gi, "'")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&amp;/gi, "&");
}

function xmlText(value) {
  return decodeEntities(String(value || "")
    .replace(/<w:tab\s*\/?>(?=.)/gi, "\t")
    .replace(/<w:br\s*\/?>(?=.)/gi, "\n")
    .replace(/<a:br\s*\/?>(?=.)/gi, "\n")
    .replace(/<\/w:p>/gi, "\n")
    .replace(/<\/a:p>/gi, "\n")
    .replace(/<[^>]+>/g, " "))
    .replace(/[ \t]+\n/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function htmlText(value) {
  return decodeEntities(String(value || "")
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, " ")
    .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, " ")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<\/(?:p|div|li|h[1-6]|tr|section|article|pre|blockquote)>/gi, "\n")
    .replace(/<[^>]+>/g, " "))
    .replace(/[ \t]+\n/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .replace(/[ \t]{2,}/g, " ")
    .trim();
}

function csvRows(value, separator = ",") {
  const source = String(value || "").replace(/^\uFEFF/, "");
  const rows = [];
  let row = [];
  let cell = "";
  let quoted = false;
  for (let i = 0; i <= source.length; i += 1) {
    const char = source[i] || "\n";
    if (quoted) {
      if (char === '"' && source[i + 1] === '"') { cell += '"'; i += 1; }
      else if (char === '"') quoted = false;
      else cell += char;
      continue;
    }
    if (char === '"' && cell === "") { quoted = true; continue; }
    if (char === separator) { row.push(cell); cell = ""; continue; }
    if (char === "\n" || char === "\r") {
      if (char === "\r" && source[i + 1] === "\n") i += 1;
      if (row.length || cell) row.push(cell);
      if (row.length) rows.push(row.map((item) => item.trim()));
      row = []; cell = "";
      continue;
    }
    cell += char;
  }
  if (quoted) throw new NativeKnowledgeError("CSV has an unterminated quoted field", "parser_corrupt", 422);
  return rows;
}

function zipEntries(buffer) {
  const entries = new Map();
  let offset = 0;
  while (offset + 30 <= buffer.length) {
    const signature = buffer.readUInt32LE(offset);
    if (signature !== 0x04034b50) break;
    const flags = buffer.readUInt16LE(offset + 6);
    const method = buffer.readUInt16LE(offset + 8);
    const compressedSize = buffer.readUInt32LE(offset + 18);
    const uncompressedSize = buffer.readUInt32LE(offset + 22);
    const nameSize = buffer.readUInt16LE(offset + 26);
    const extraSize = buffer.readUInt16LE(offset + 28);
    if ((flags & 0x08) || offset + 30 + nameSize + extraSize + compressedSize > buffer.length) {
      throw new NativeKnowledgeError("office document ZIP entry is malformed", "parser_corrupt", 422);
    }
    const nameStart = offset + 30;
    const name = buffer.subarray(nameStart, nameStart + nameSize).toString("utf8");
    const dataStart = nameStart + nameSize + extraSize;
    const compressed = buffer.subarray(dataStart, dataStart + compressedSize);
    let data;
    try {
      data = method === 0 ? Buffer.from(compressed) : method === 8 ? inflateRawSync(compressed) : null;
    } catch (error) {
      throw new NativeKnowledgeError("office document ZIP entry cannot be inflated", "parser_corrupt", 422, { cause: error });
    }
    if (!data || data.length !== uncompressedSize) throw new NativeKnowledgeError("office document ZIP entry is unsupported or corrupt", "parser_corrupt", 422);
    entries.set(name, data);
    offset = dataStart + compressedSize;
  }
  if (!entries.size) throw new NativeKnowledgeError("office document is not a readable ZIP package", "parser_corrupt", 422);
  return entries;
}

function officeText(buffer, format) {
  const entries = zipEntries(buffer);
  const names = [...entries.keys()];
  if (format === "docx") {
    const xml = names.filter((name) => /^word\/(?:document|header\d+|footer\d+)\.xml$/i.test(name))
      .map((name) => entries.get(name).toString("utf8"));
    if (!xml.length) throw new NativeKnowledgeError("DOCX has no document XML", "parser_corrupt", 422);
    return { text: xml.map(xmlText).join("\n\n"), metadata: { office_parts: xml.length } };
  }
  if (format === "xlsx") {
    const shared = entries.get("xl/sharedStrings.xml");
    const sharedValues = shared ? [...shared.toString("utf8").matchAll(/<t[^>]*>([\s\S]*?)<\/t>/gi)].map((m) => decodeEntities(m[1])) : [];
    const sheets = names.filter((name) => /^xl\/worksheets\/sheet\d+\.xml$/i.test(name));
    if (!sheets.length) throw new NativeKnowledgeError("XLSX has no worksheet XML", "parser_corrupt", 422);
    const lines = [];
    for (const name of sheets) {
      const xml = entries.get(name).toString("utf8");
      for (const row of xml.matchAll(/<row\b[^>]*>([\s\S]*?)<\/row>/gi)) {
        const cells = [...row[1].matchAll(/<c\b([^>]*)>([\s\S]*?)<\/c>/gi)].map((cell) => {
          const value = cell[2].match(/<t[^>]*>([\s\S]*?)<\/t>/i)?.[1]
            ?? cell[2].match(/<v[^>]*>([\s\S]*?)<\/v>/i)?.[1]
            ?? "";
          const isShared = /\bt="s"/.test(cell[1]);
          return decodeEntities(isShared ? sharedValues[Number(value)] || "" : value);
        });
        if (cells.length) lines.push(cells.join(" | "));
      }
    }
    return { text: lines.join("\n"), metadata: { office_parts: sheets.length, rows: lines.length } };
  }
  if (format === "pptx") {
    const slides = names.filter((name) => /^ppt\/slides\/slide\d+\.xml$/i.test(name));
    if (!slides.length) throw new NativeKnowledgeError("PPTX has no slide XML", "parser_corrupt", 422);
    return { text: slides.map((name) => xmlText(entries.get(name).toString("utf8"))).join("\n\n"), metadata: { office_parts: slides.length } };
  }
  throw new NativeKnowledgeError(`office format ${format} is unsupported`, "unsupported_format", 415);
}

function inferFormat(filename, mimeType = "") {
  const lower = stringValue(filename).toLowerCase();
  const ext = extname(lower).replace(/^\./, "");
  if (ext) return ext === "md" || ext === "mdown" || ext === "mkd" ? "markdown" : ext;
  const mime = stringValue(mimeType).toLowerCase();
  if (mime.includes("markdown")) return "markdown";
  if (mime.includes("json")) return "json";
  if (mime.includes("csv")) return "csv";
  if (mime.includes("html")) return "html";
  if (mime.startsWith("text/")) return "text";
  return "unknown";
}

export function parseDocument(data, filename = "document.txt", mimeType = "") {
  const buffer = Buffer.isBuffer(data) ? data : Buffer.from(String(data ?? ""), "utf8");
  if (!buffer.length) throw new NativeKnowledgeError("document is empty", "parser_empty", 422);
  if (buffer.length > NATIVE_MAX_BYTES) throw new NativeKnowledgeError("document exceeds the local parser limit", "parser_size_limit", 413);
  const format = inferFormat(filename, mimeType);
  if (UNSUPPORTED_OFFICE.has(format)) {
    return { ok: false, status: "unsupported", format, parser_status: "unsupported", delegation: "fastapi_sidecar", warnings: [`${format} requires the FastAPI document parser`] };
  }
  if (!SUPPORTED_EXTENSIONS.has(format) && format !== "text") {
    return { ok: false, status: "unsupported", format, parser_status: "unsupported", delegation: "fastapi_sidecar", warnings: ["file format is not in the deterministic Node parser allowlist"] };
  }
  let text;
  let metadata = {};
  if (["docx", "xlsx", "pptx"].includes(format)) ({ text, metadata } = officeText(buffer, format));
  else {
    const source = buffer.toString("utf8");
    if (format === "json" || format === "jsonl") {
      if (format === "jsonl") {
        let lines;
        try { lines = source.split(/\r?\n/).filter(Boolean).map((line) => JSON.parse(line)); }
        catch (error) { throw new NativeKnowledgeError("JSONL document is malformed", "parser_corrupt", 422, { cause: error }); }
        text = lines.map((item) => JSON.stringify(item)).join("\n");
        metadata = { records: lines.length };
      } else {
        try { text = JSON.stringify(JSON.parse(source), null, 2); }
        catch (error) { throw new NativeKnowledgeError("JSON document is malformed", "parser_corrupt", 422, { cause: error }); }
      }
    } else if (format === "csv" || format === "tsv") {
      const rows = csvRows(source, format === "tsv" ? "\t" : ",");
      if (!rows.length) throw new NativeKnowledgeError("CSV document has no rows", "parser_empty", 422);
      const headers = rows[0];
      const objects = rows.slice(1).map((row) => Object.fromEntries(headers.map((header, index) => [header || `column_${index + 1}`, row[index] || ""])));
      text = objects.map((row) => Object.entries(row).map(([key, value]) => `${key}: ${value}`).join(" | ")).join("\n");
      metadata = { columns: headers, rows: objects.length };
    } else if (format === "html" || format === "htm") text = htmlText(source);
    else text = source.replace(/^\uFEFF/, "");
  }
  text = String(text || "").replace(/\u0000/g, "").trim();
  if (!text) throw new NativeKnowledgeError("document has no extractable text", "parser_empty", 422);
  if (text.length > KNOWLEDGE_MAX_BODY * 20) throw new NativeKnowledgeError("extracted document exceeds the local text limit", "parser_text_limit", 413);
  const title = format === "markdown" ? text.match(/^#\s+(.+)$/m)?.[1]?.trim() || "" : "";
  return {
    ok: true,
    status: "parsed",
    format,
    parser_status: "parsed",
    text,
    title,
    text_chars: text.length,
    content_hash: hash(text),
    metadata,
    warnings: [],
  };
}

export function chunkText(value, maxChars = NATIVE_MAX_CHUNK_CHARS, overlap = NATIVE_CHUNK_OVERLAP) {
  const source = String(value || "").trim();
  if (!source) return [];
  const chunks = [];
  let start = 0;
  while (start < source.length) {
    let end = Math.min(source.length, start + maxChars);
    if (end < source.length) {
      const breakAt = source.lastIndexOf("\n", end);
      const sentenceAt = source.lastIndexOf(". ", end);
      if (breakAt > start + Math.floor(maxChars * 0.55)) end = breakAt;
      else if (sentenceAt > start + Math.floor(maxChars * 0.55)) end = sentenceAt + 1;
    }
    const text = source.slice(start, end).trim();
    if (text) chunks.push({ index: chunks.length, text, start, end });
    if (end >= source.length) break;
    start = Math.max(start + 1, end - overlap);
  }
  return chunks;
}

export function embedText(value) {
  const vector = Array(NATIVE_VECTOR_DIMENSIONS).fill(0);
  for (const token of tokenize(value)) {
    const digest = createHash("sha256").update(token).digest();
    const index = digest.readUInt32LE(0) % NATIVE_VECTOR_DIMENSIONS;
    vector[index] += digest[4] % 2 ? 1 : -1;
  }
  const norm = Math.sqrt(vector.reduce((sum, item) => sum + item * item, 0)) || 1;
  return vector.map((item) => Number((item / norm).toFixed(8)));
}

function cosine(a, b) {
  if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return 0;
  return Number(Math.max(0, a.reduce((sum, item, index) => sum + Number(item || 0) * Number(b[index] || 0), 0)).toFixed(6));
}

function lexicalScore(queryTokens, value) {
  const haystack = String(value || "").toLocaleLowerCase();
  if (!queryTokens.length) return 0;
  let matched = 0;
  let hits = 0;
  for (const token of queryTokens) {
    const count = haystack.split(token).length - 1;
    if (count > 0) matched += 1;
    hits += Math.min(5, count);
  }
  if (!matched) return 0;
  return Number(Math.min(1, (matched / queryTokens.length) * 0.75 + (Math.min(1, hits / (queryTokens.length * 3)) * 0.25)).toFixed(6));
}

export class NativeKnowledgeError extends Error {
  constructor(message, code = "native_knowledge_error", status = 422, options = {}) {
    super(message, options);
    this.name = "NativeKnowledgeError";
    this.code = code;
    this.status = status;
    this.detail = message;
  }
}

function tagsArray(value) {
  if (Array.isArray(value)) return value.map((item) => stringValue(item, 120)).filter(Boolean).slice(0, 100);
  return stringValue(value).split(/[\s,]+/).map((item) => item.trim()).filter(Boolean).slice(0, 100);
}

function safeFilename(value) {
  const name = basename(stringValue(value).replaceAll("\\", "/")).replace(/[\u0000-\u001f]/g, "").trim();
  if (!name || name === "." || name === ".." || name.length > 240) throw new NativeKnowledgeError("filename is invalid", "invalid_filename", 422);
  return name;
}

function shortJson(value) {
  return JSON.stringify(value, (_key, item) => typeof item === "string" ? redactText(item).slice(0, 1000) : item).slice(0, 10_000);
}

function documentView(row) {
  if (!row) return null;
  return {
    id: stringValue(row.id),
    card_id: stringValue(row.card_id),
    owner: stringValue(row.owner),
    tenant_id: stringValue(row.tenant_id),
    session_id: stringValue(row.session_id),
    path: stringValue(row.path),
    filename: stringValue(row.filename),
    title: stringValue(row.title),
    format: stringValue(row.format),
    mime_type: stringValue(row.mime_type),
    parser_status: stringValue(row.parser_status),
    review_status: stringValue(row.review_status),
    published: Boolean(row.published),
    deleted: Boolean(row.deleted),
    source_url: stringValue(row.source_url),
    source_type: stringValue(row.source_type),
    license: stringValue(row.license),
    tags: tagsArray(jsonValue(row.tags_json, [])),
    content_hash: stringValue(row.content_hash),
    raw_size: Number(row.raw_size || 0),
    text_chars: Number(row.text_chars || 0),
    version: Number(row.version || 1),
    warnings: jsonValue(row.warning_json, []),
    metadata: jsonValue(row.metadata_json, {}),
    indexed_at: Number(row.indexed_at || 0),
    created_at: Number(row.created_at || 0),
    updated_at: Number(row.updated_at || 0),
  };
}

function uploadView(row) {
  if (!row) return null;
  return {
    id: stringValue(row.id),
    filename: stringValue(row.filename),
    title: stringValue(row.title),
    raw_path: stringValue(row.raw_path),
    extracted_path: stringValue(row.extracted_path),
    size: Number(row.size || 0),
    created_at: new Date(Number(row.created_at || 0)).toISOString(),
    source_url: stringValue(row.source_url),
    source_type: stringValue(row.source_type),
    tags: tagsArray(jsonValue(row.tags_json, [])),
    card_id: stringValue(row.card_id),
    warnings: jsonValue(row.warning_json, []),
    text_chars: Number(row.text_chars || 0),
    import_status: stringValue(row.import_status),
    parser_status: stringValue(row.parser_status),
  };
}

export class NativeKnowledgeService {
  constructor({ dataDir, store } = {}) {
    this.dataDir = resolve(String(dataDir || process.cwd()));
    this.store = store;
    this._ensureSchema();
  }

  _db() {
    const db = this.store?._database?.();
    if (!db) throw new NativeKnowledgeError("knowledge store is unavailable", "knowledge_store_unavailable", 503);
    return db;
  }

  _ensureSchema() {
    const db = this._db();
    db.exec(`
      CREATE TABLE IF NOT EXISTS native_documents (
        id TEXT PRIMARY KEY, card_id TEXT NOT NULL, owner TEXT NOT NULL DEFAULT '', tenant_id TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '',
        path TEXT NOT NULL, filename TEXT NOT NULL, title TEXT NOT NULL, format TEXT NOT NULL, mime_type TEXT NOT NULL DEFAULT '',
        parser_status TEXT NOT NULL, review_status TEXT NOT NULL DEFAULT 'pending', published INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0,
        source_url TEXT NOT NULL DEFAULT '', source_type TEXT NOT NULL DEFAULT 'user', license TEXT NOT NULL DEFAULT 'user_supplied', tags_json TEXT NOT NULL DEFAULT '[]',
        content_hash TEXT NOT NULL, raw_size INTEGER NOT NULL DEFAULT 0, text_chars INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1,
        warning_json TEXT NOT NULL DEFAULT '[]', metadata_json TEXT NOT NULL DEFAULT '{}', idempotency_key TEXT NOT NULL DEFAULT '',
        indexed_at INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
      );
      CREATE UNIQUE INDEX IF NOT EXISTS native_documents_scope_path_idx ON native_documents(owner, tenant_id, path);
      CREATE UNIQUE INDEX IF NOT EXISTS native_documents_idempotency_idx ON native_documents(owner, tenant_id, idempotency_key) WHERE idempotency_key <> '';
      CREATE INDEX IF NOT EXISTS native_documents_card_idx ON native_documents(card_id, updated_at DESC);
      CREATE INDEX IF NOT EXISTS native_documents_scope_idx ON native_documents(owner, tenant_id, session_id, updated_at DESC);
      CREATE TABLE IF NOT EXISTS native_chunks (
        id TEXT PRIMARY KEY, document_id TEXT NOT NULL, card_id TEXT NOT NULL, chunk_index INTEGER NOT NULL, chunk_start INTEGER NOT NULL DEFAULT 0,
        chunk_end INTEGER NOT NULL DEFAULT 0, text TEXT NOT NULL, text_hash TEXT NOT NULL, embedding_json TEXT NOT NULL, created_at INTEGER NOT NULL,
        UNIQUE(document_id, chunk_index)
      );
      CREATE INDEX IF NOT EXISTS native_chunks_document_idx ON native_chunks(document_id, chunk_index);
      CREATE TABLE IF NOT EXISTS native_uploads (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL DEFAULT '', tenant_id TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '', filename TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '', raw_path TEXT NOT NULL DEFAULT '', extracted_path TEXT NOT NULL DEFAULT '', content BLOB NOT NULL, size INTEGER NOT NULL,
        source_url TEXT NOT NULL DEFAULT '', source_type TEXT NOT NULL DEFAULT 'user', license TEXT NOT NULL DEFAULT 'user_supplied', tags_json TEXT NOT NULL DEFAULT '[]',
        card_id TEXT NOT NULL DEFAULT '', warning_json TEXT NOT NULL DEFAULT '[]', text_chars INTEGER NOT NULL DEFAULT 0, parser_status TEXT NOT NULL,
        import_status TEXT NOT NULL, created_at INTEGER NOT NULL
      );
      CREATE INDEX IF NOT EXISTS native_uploads_scope_idx ON native_uploads(owner, tenant_id, created_at DESC);
      CREATE TABLE IF NOT EXISTS native_governance_events (
        event_id TEXT PRIMARY KEY, document_id TEXT NOT NULL DEFAULT '', card_id TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL, status TEXT NOT NULL,
        actor TEXT NOT NULL DEFAULT '', reviewer TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', payload_json TEXT NOT NULL DEFAULT '{}', created_at INTEGER NOT NULL
      );
      CREATE INDEX IF NOT EXISTS native_governance_status_idx ON native_governance_events(status, created_at DESC);
      CREATE TABLE IF NOT EXISTS native_audit_events (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL DEFAULT '', tenant_id TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '', action TEXT NOT NULL,
        resource_id TEXT NOT NULL DEFAULT '', outcome TEXT NOT NULL, detail_json TEXT NOT NULL DEFAULT '{}', created_at INTEGER NOT NULL
      );
      CREATE INDEX IF NOT EXISTS native_audit_scope_idx ON native_audit_events(owner, tenant_id, created_at DESC);
      CREATE TABLE IF NOT EXISTS native_memory_meta (
        memory_key TEXT PRIMARY KEY, owner TEXT NOT NULL, tenant_id TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '', name TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'fact', conflict_key TEXT NOT NULL DEFAULT '', summary TEXT NOT NULL DEFAULT '',
        updated_at INTEGER NOT NULL
      );
      CREATE INDEX IF NOT EXISTS native_memory_scope_idx ON native_memory_meta(owner, tenant_id, session_id, updated_at DESC);
      CREATE TABLE IF NOT EXISTS native_memory_events (
        id TEXT PRIMARY KEY, memory_key TEXT NOT NULL, owner TEXT NOT NULL, tenant_id TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL
      );
      CREATE INDEX IF NOT EXISTS native_memory_events_scope_idx ON native_memory_events(owner, tenant_id, session_id, created_at DESC);
    `);
    try { chmodSync(join(this.dataDir, "ivyea_knowledge.sqlite3"), 0o600); } catch {}
  }

  close() {}

  capability() {
    return NATIVE_RETRIEVAL_CAPABILITY;
  }

  status() {
    const db = this._db();
    const documents = Number(db.prepare("SELECT COUNT(*) AS count FROM native_documents WHERE deleted=0 AND parser_status='parsed'").get()?.count || 0);
    const chunks = Number(db.prepare("SELECT COUNT(*) AS count FROM native_chunks c JOIN native_documents d ON d.id=c.document_id WHERE d.deleted=0 AND d.parser_status='parsed'").get()?.count || 0);
    const pending = Number(db.prepare("SELECT COUNT(*) AS count FROM native_documents WHERE deleted=0 AND review_status='pending'").get()?.count || 0);
    return {
      ok: true,
      index: { enabled: true, backend: "node-sqlite-hybrid", documents, chunks, pending_reviews: pending, needs_rebuild: false, semantic_enabled: true, vector_index: true },
      capability: NATIVE_RETRIEVAL_CAPABILITY,
      embedding: { backend: "deterministic-local-fixture", dimensions: NATIVE_VECTOR_DIMENSIONS, external_enabled: false },
      store: { filename: this.store?.filename || "ivyea_knowledge.sqlite3", parser_version: NATIVE_PARSER_VERSION },
    };
  }

  embeddings() {
    this._db();
    return {
      ok: true,
      embeddings: {
        configured_backend: "deterministic-local-fixture",
        active_backend: "deterministic-local-fixture",
        semantic_enabled: true,
        vector_kind: "sqlite-json",
        model: "fixture-hash-32",
        dimensions: NATIVE_VECTOR_DIMENSIONS,
        package_available: true,
        offline_model_available: true,
        external_enabled: false,
        fallback_reason: "External embedding/provider calls are disabled unless a future explicit opt-in is added",
      },
      capability: NATIVE_RETRIEVAL_CAPABILITY,
    };
  }

  _audit({ owner = "", tenantId = "", sessionId = "", action, resourceId = "", outcome = "ok", detail = {} } = {}) {
    this._db().prepare("INSERT INTO native_audit_events (id,owner,tenant_id,session_id,action,resource_id,outcome,detail_json,created_at) VALUES (?,?,?,?,?,?,?,?,?)")
      .run(randomUUID(), stringValue(owner, 240), stringValue(tenantId, 240), stringValue(sessionId, 240), stringValue(action, 120), stringValue(resourceId, 240), stringValue(outcome, 40), shortJson(detail), now());
  }

  _event({ documentId = "", cardId = "", kind, status, actor = "", reviewer = "", note = "", payload = {} } = {}) {
    const eventId = `native-${randomUUID()}`;
    this._db().prepare("INSERT INTO native_governance_events (event_id,document_id,card_id,kind,status,actor,reviewer,note,payload_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)")
      .run(eventId, stringValue(documentId, 240), stringValue(cardId, 240), stringValue(kind, 80), stringValue(status, 40), stringValue(actor, 120), stringValue(reviewer, 120), stringValue(note, 1000), shortJson(payload), now());
    return eventId;
  }

  _chunks(documentId) {
    return this._db().prepare("SELECT * FROM native_chunks WHERE document_id=? ORDER BY chunk_index").all(documentId);
  }

  _indexChunks(documentId, cardId, body) {
    const db = this._db();
    db.prepare("DELETE FROM native_chunks WHERE document_id=?").run(documentId);
    const chunks = chunkText(body);
    const insert = db.prepare("INSERT INTO native_chunks (id,document_id,card_id,chunk_index,chunk_start,chunk_end,text,text_hash,embedding_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)");
    for (const chunk of chunks) insert.run(randomUUID(), documentId, cardId, chunk.index, chunk.start, chunk.end, chunk.text, hash(chunk.text), jsonString(embedText(chunk.text)), now());
    return chunks.length;
  }

  _documentByUploadOrPath({ owner = "", tenantId = "", path = "", cardId = "" } = {}) {
    const db = this._db();
    if (cardId) {
      const byCard = db.prepare("SELECT * FROM native_documents WHERE owner=? AND tenant_id=? AND card_id=? AND deleted=0 ORDER BY updated_at DESC LIMIT 1").get(stringValue(owner, 240), stringValue(tenantId, 240), stringValue(cardId, 240));
      if (byCard) return byCard;
    }
    if (path) return db.prepare("SELECT * FROM native_documents WHERE owner=? AND tenant_id=? AND path=? AND deleted=0").get(stringValue(owner, 240), stringValue(tenantId, 240), stringValue(path, 1000));
    return null;
  }

  _draft({ cardId, title, sourceType, sourceUrl, contentHash, reviewRequired = true, warnings = [] } = {}) {
    return {
      ok: true,
      action: cardId ? "update" : "create",
      card_id: cardId || "",
      title: stringValue(title, 500),
      source_type: stringValue(sourceType || "user", 80),
      source_url: stringValue(sourceUrl, 2000),
      old_hash: "",
      new_hash: contentHash || "",
      review_required: reviewRequired,
      warnings,
      capability: NATIVE_RETRIEVAL_CAPABILITY,
    };
  }

  indexCard(card, { owner = "", tenantId = "", sessionId = "", actor = "local-admin" } = {}) {
    if (!card?.id || !card.body) return null;
    const format = inferFormat(card.path, "text/markdown");
    const path = safeRelativePath(card.path || `cards/${card.id}.md`);
    const body = stringValue(card.body, KNOWLEDGE_MAX_BODY);
    const contentHash = hash(body);
    const db = this._db();
    const existing = this._documentByUploadOrPath({ owner, tenantId, cardId: card.id });
    const timestamp = now();
    let documentId = existing?.id || `doc-${card.id}`;
    const version = Number(existing?.version || 0) + (existing?.content_hash === contentHash ? 0 : 1);
    const values = [documentId, card.id, stringValue(owner, 240), stringValue(tenantId, 240), stringValue(sessionId, 240), path,
      basename(path), stringValue(card.title || card.id, 500), format, "text/markdown", "parsed", stringValue(card.review_status || "approved", 40), card.published ? 1 : 0,
      0, stringValue(card.source_url, 2000), stringValue(card.source_type || "user", 80), stringValue(card.license || "user_supplied", 200), jsonString(tagsArray(card.tags), []), contentHash,
      Buffer.byteLength(body), body.length, Math.max(1, version), "[]", "{}", "", timestamp, existing ? Number(existing.created_at || timestamp) : timestamp, timestamp];
    transaction(db, () => {
      if (existing) db.prepare(`UPDATE native_documents SET card_id=?,path=?,filename=?,title=?,format=?,mime_type=?,parser_status=?,review_status=?,published=?,deleted=?,source_url=?,source_type=?,license=?,tags_json=?,content_hash=?,raw_size=?,text_chars=?,version=?,warning_json=?,metadata_json=?,indexed_at=?,updated_at=? WHERE id=?`)
        .run(card.id, path, basename(path), values[7], format, "text/markdown", "parsed", values[11], values[12], 0, values[14], values[15], values[16], values[17], contentHash, values[19], values[20], values[21], "[]", "{}", timestamp, timestamp, documentId);
      else db.prepare("INSERT INTO native_documents (id,card_id,owner,tenant_id,session_id,path,filename,title,format,mime_type,parser_status,review_status,published,deleted,source_url,source_type,license,tags_json,content_hash,raw_size,text_chars,version,warning_json,metadata_json,idempotency_key,indexed_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)")
        .run(...values.slice(0, 25), timestamp, values[26], values[27]);
      this._indexChunks(documentId, card.id, body);
    });
    if (!existing || existing.content_hash !== contentHash) this._event({ documentId, cardId: card.id, kind: "index", status: card.review_status || "approved", actor });
    this._audit({ owner, tenantId, sessionId, action: "knowledge.index", resourceId: card.id, detail: { format, chunks: this._chunks(documentId).length } });
    return documentView(db.prepare("SELECT * FROM native_documents WHERE id=?").get(documentId));
  }

  ingest({ data, content, filename = "document.txt", mimeType = "", title = "", cardId = "", id = "", path = "", sourceUrl = "", sourceType = "user", license = "user_supplied", tags = [], owner = "", tenantId = "", sessionId = "", actor = "local-admin", confirm = false, idempotencyKey = "", namespace = "uploads" } = {}) {
    const fileName = safeFilename(filename);
    const buffer = Buffer.isBuffer(data) ? data : Buffer.from(content === undefined ? "" : String(content), "utf8");
    const parsed = parseDocument(buffer, fileName, mimeType);
    if (!parsed.ok) return { ...parsed, filename: fileName, capability: NATIVE_RETRIEVAL_CAPABILITY };
    const defaultPath = `${namespace}/${hash(stringValue(owner, 240)).slice(0, 8)}/${fileName}`;
    const targetPath = safeRelativePath(path || defaultPath);
    const card = stringValue(cardId || id, 240).trim() || `doc-${hash(`${owner}\\u0000${tenantId}\\u0000${targetPath}`).slice(0, 16)}`;
    const db = this._db();
    const existingByKey = idempotencyKey ? db.prepare("SELECT * FROM native_documents WHERE owner=? AND tenant_id=? AND idempotency_key=?").get(stringValue(owner, 240), stringValue(tenantId, 240), stringValue(idempotencyKey, 240)) : null;
    if (existingByKey && existingByKey.content_hash === parsed.content_hash) return { ok: true, idempotent: true, document: documentView(existingByKey), chunks: this._chunks(existingByKey.id).length, capability: NATIVE_RETRIEVAL_CAPABILITY };
    const existing = this._documentByUploadOrPath({ owner, tenantId, path: targetPath, cardId: card });
    if (existing && existing.content_hash === parsed.content_hash && confirm) return { ok: true, applied: true, idempotent: true, document: documentView(existing), chunks: this._chunks(existing.id).length, capability: NATIVE_RETRIEVAL_CAPABILITY };
    if (!confirm) return { ...this._draft({ cardId: existing?.card_id || card, title: title || parsed.title || fileName, sourceType, sourceUrl, contentHash: parsed.content_hash, warnings: parsed.warnings }), parsed, document: existing ? documentView(existing) : null, capability: NATIVE_RETRIEVAL_CAPABILITY };
    if (parsed.text.length > KNOWLEDGE_MAX_BODY) throw new NativeKnowledgeError("extracted knowledge body exceeds the local card limit", "knowledge_size_limit", 422);
    const cardRecord = this.store.upsertKnowledge({ id: card, title: title || parsed.title || fileName, body: parsed.text, path: targetPath, source_url: sourceUrl, source_type: sourceType, license, tags, review_status: "approved", published: true });
    const timestamp = now();
    const documentId = existing?.id || `doc-${cardRecord.id}`;
    const version = existing ? Number(existing.version || 0) + (existing.content_hash === parsed.content_hash ? 0 : 1) : 1;
    const values = [documentId, cardRecord.id, stringValue(owner, 240), stringValue(tenantId, 240), stringValue(sessionId, 240), targetPath, fileName,
      stringValue(title || parsed.title || fileName, 500), parsed.format, stringValue(mimeType, 160), parsed.parser_status, "approved", 1, 0,
      stringValue(sourceUrl, 2000), stringValue(sourceType || "user", 80), stringValue(license || "user_supplied", 200), jsonString(tagsArray(tags), []), parsed.content_hash,
      buffer.length, parsed.text_chars, Math.max(1, version), jsonString(parsed.warnings, []), jsonString(parsed.metadata, {}), stringValue(idempotencyKey, 240), timestamp,
      existing ? Number(existing.created_at || timestamp) : timestamp, timestamp];
    transaction(db, () => {
      if (existing) db.prepare(`UPDATE native_documents SET card_id=?,path=?,filename=?,title=?,format=?,mime_type=?,parser_status=?,review_status=?,published=?,deleted=?,source_url=?,source_type=?,license=?,tags_json=?,content_hash=?,raw_size=?,text_chars=?,version=?,warning_json=?,metadata_json=?,idempotency_key=?,indexed_at=?,updated_at=? WHERE id=?`)
        .run(cardRecord.id, targetPath, fileName, values[7], values[8], values[9], values[10], values[11], values[12], 0, values[14], values[15], values[16], values[17], values[18], values[19], values[20], values[21], values[22], values[23], values[24], timestamp, timestamp, documentId);
      else db.prepare("INSERT INTO native_documents (id,card_id,owner,tenant_id,session_id,path,filename,title,format,mime_type,parser_status,review_status,published,deleted,source_url,source_type,license,tags_json,content_hash,raw_size,text_chars,version,warning_json,metadata_json,idempotency_key,indexed_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)")
        .run(...values);
      this._indexChunks(documentId, cardRecord.id, parsed.text);
    });
    const eventId = this._event({ documentId, cardId: cardRecord.id, kind: existing ? "update" : "ingest", status: "approved", actor, payload: { format: parsed.format, version, content_hash: parsed.content_hash } });
    this._audit({ owner, tenantId, sessionId, action: existing ? "knowledge.update" : "knowledge.ingest", resourceId: cardRecord.id, detail: { event_id: eventId, format: parsed.format, chunks: this._chunks(documentId).length } });
    return { ok: true, applied: true, event_id: eventId, document: documentView(db.prepare("SELECT * FROM native_documents WHERE id=?").get(documentId)), card: cardRecord, chunks: this._chunks(documentId).length, capability: NATIVE_RETRIEVAL_CAPABILITY };
  }

  upload({ data, filename, owner = "", tenantId = "", sessionId = "", title = "", cardId = "", sourceUrl = "", sourceType = "user", license = "user_supplied", tags = [], confirm = false, actor = "local-admin" } = {}) {
    const fileName = safeFilename(filename);
    const buffer = Buffer.isBuffer(data) ? data : Buffer.from(String(data || ""), "utf8");
    const parsed = parseDocument(buffer, fileName, "");
    const uploadId = `upload-${randomUUID()}`;
    const uploadDir = join(this.dataDir, "knowledge-uploads");
    mkdirSync(uploadDir, { recursive: true });
    const rawPath = join(uploadDir, `${uploadId}-${fileName}`.replace(/[^A-Za-z0-9._-]/g, "_"));
    writeFileSync(rawPath, buffer, { mode: 0o600 });
    try { chmodSync(rawPath, 0o600); } catch {}
    const db = this._db();
    const status = parsed.ok ? "ready" : "unsupported";
    db.prepare("INSERT INTO native_uploads (id,owner,tenant_id,session_id,filename,title,raw_path,extracted_path,content,size,source_url,source_type,license,tags_json,card_id,warning_json,text_chars,parser_status,import_status,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)")
      .run(uploadId, stringValue(owner, 240), stringValue(tenantId, 240), stringValue(sessionId, 240), fileName, stringValue(title, 500), rawPath, "", buffer, buffer.length,
        stringValue(sourceUrl, 2000), stringValue(sourceType || "user", 80), stringValue(license || "user_supplied", 200), jsonString(tagsArray(tags), []), stringValue(cardId, 240), jsonString(parsed.warnings || [], []), Number(parsed.text_chars || 0), stringValue(parsed.parser_status), status, now());
    const upload = uploadView(db.prepare("SELECT * FROM native_uploads WHERE id=?").get(uploadId));
    if (!parsed.ok) return { ok: false, upload, extraction: { text_chars: 0, warnings: parsed.warnings || [], preview: "" }, delegation: parsed.delegation, capability: NATIVE_RETRIEVAL_CAPABILITY };
    const draft = this._draft({ cardId, title: title || parsed.title || fileName, sourceType, sourceUrl, contentHash: parsed.content_hash, warnings: parsed.warnings });
    const result = { ok: true, upload, extraction: { text_chars: parsed.text_chars, warnings: parsed.warnings, preview: redactText(parsed.text).slice(0, 500) }, draft, capability: NATIVE_RETRIEVAL_CAPABILITY };
    if (confirm) return { ...result, apply: this.applyUpload(uploadId, { confirm: true, actor }) };
    return result;
  }

  applyUpload(uploadId, { confirm = false, actor = "local-admin" } = {}) {
    const row = this._db().prepare("SELECT * FROM native_uploads WHERE id=?").get(stringValue(uploadId, 240));
    if (!row) throw new NativeKnowledgeError("knowledge upload not found", "upload_not_found", 404);
    if (!confirm) return { ok: true, draft: true, upload: uploadView(row), capability: NATIVE_RETRIEVAL_CAPABILITY };
    const result = this.ingest({ data: Buffer.from(row.content), filename: row.filename, title: row.title, cardId: row.card_id, sourceUrl: row.source_url, sourceType: row.source_type, license: row.license, tags: jsonValue(row.tags_json, []), owner: row.owner, tenantId: row.tenant_id, sessionId: row.session_id, actor, confirm: true, namespace: "uploads" });
    this._db().prepare("UPDATE native_uploads SET import_status=?,card_id=?,extracted_path=?,text_chars=? WHERE id=?").run(result.ok ? "applied" : "unsupported", result.card?.id || result.document?.card_id || "", result.document?.path || "", result.document?.text_chars || 0, row.id);
    return { ...result, upload: uploadView(this._db().prepare("SELECT * FROM native_uploads WHERE id=?").get(row.id)) };
  }

  importDirectory({ root, namespace = "gbrain", owner = "", tenantId = "", sessionId = "", confirm = false, maxFiles = 1000, maxFileBytes = 5 * 1024 * 1024, actor = "local-admin" } = {}) {
    const rootPath = resolve(stringValue(root));
    if (!root || !statSync(rootPath, { throwIfNoEntry: false })?.isDirectory()) throw new NativeKnowledgeError("knowledge import root is not a directory", "invalid_import_root", 422);
    const safeNamespace = stringValue(namespace || "gbrain", 80).replace(/[^A-Za-z0-9_.-]/g, "_") || "gbrain";
    const files = [];
    const visit = (directory) => {
      if (files.length >= Math.max(1, Math.min(Number(maxFiles) || 1000, 5000))) return;
      for (const entry of readdirSync(directory, { withFileTypes: true })) {
        if (files.length >= Math.max(1, Math.min(Number(maxFiles) || 1000, 5000))) break;
        const absolute = join(directory, entry.name);
        if (entry.isDirectory()) visit(absolute);
        else if (entry.isFile()) files.push(absolute);
      }
    };
    visit(rootPath);
    const candidates = [];
    let skipped = 0;
    let imported = 0;
    for (const absolute of files) {
      const relativePath = relative(rootPath, absolute).replaceAll("\\\\", "/");
      const filename = basename(relativePath);
      const size = statSync(absolute).size;
      let parsed;
      if (size > Math.max(1024, Number(maxFileBytes) || 5 * 1024 * 1024)) {
        skipped += 1;
        candidates.push({ source_path: absolute, target_path: "", action: "skipped", reason: "file_size_limit", size });
        continue;
      }
      try { parsed = parseDocument(readFileSync(absolute), filename, ""); }
      catch (error) {
        skipped += 1;
        candidates.push({ source_path: absolute, target_path: "", action: "skipped", reason: error.code || "parser_error", size, warnings: [error.message] });
        continue;
      }
      if (!parsed.ok) {
        skipped += 1;
        candidates.push({ source_path: absolute, target_path: "", action: "unsupported", reason: parsed.format, size, warnings: parsed.warnings });
        continue;
      }
      let targetPath;
      try { targetPath = safeRelativePath(`${safeNamespace}/${relativePath}`); }
      catch { skipped += 1; candidates.push({ source_path: absolute, target_path: "", action: "skipped", reason: "invalid_path", size }); continue; }
      const cardId = `doc-${hash(`${owner}\\u0000${tenantId}\\u0000${safeNamespace}/${relativePath}`).slice(0, 16)}`;
      const existing = this._documentByUploadOrPath({ owner, tenantId, path: targetPath, cardId });
      const action = existing ? (existing.content_hash === parsed.content_hash ? "noop" : "update") : "create";
      const candidate = { source_path: absolute, target_path: targetPath, action, card_id: cardId, title: parsed.title || filename, size, text_chars: parsed.text_chars, warnings: parsed.warnings };
      candidates.push(candidate);
      if (confirm && action !== "noop") {
        const result = this.ingest({ data: readFileSync(absolute), filename, title: parsed.title || filename, cardId, path: targetPath, owner, tenantId, sessionId, actor, confirm: true, namespace: safeNamespace });
        if (result.ok && result.applied) imported += 1;
      }
    }
    const summary = {
      candidate_files: candidates.filter((item) => ["create", "update", "noop"].includes(item.action)).length,
      skipped_files: skipped,
      create: candidates.filter((item) => item.action === "create").length,
      update: candidates.filter((item) => item.action === "update").length,
      noop: candidates.filter((item) => item.action === "noop").length,
      imported,
      unchanged: candidates.filter((item) => item.action === "noop").length,
      limit_reached: files.length >= Math.max(1, Math.min(Number(maxFiles) || 1000, 5000)),
    };
    this._audit({ owner, tenantId, sessionId, action: "knowledge.import_directory", detail: { root: rootPath, namespace: safeNamespace, confirm, summary } });
    return { ok: true, root: rootPath, namespace: safeNamespace, confirm: Boolean(confirm), scanned_files: files.length, candidates, summary, capability: NATIVE_RETRIEVAL_CAPABILITY };
  }

  listUploads({ owner = "", tenantId = "", limit = 50 } = {}) {
    const rows = this._db().prepare("SELECT * FROM native_uploads WHERE owner=? AND tenant_id=? ORDER BY created_at DESC LIMIT ?").all(stringValue(owner, 240), stringValue(tenantId, 240), Math.max(1, Math.min(Number(limit) || 50, 200)));
    return rows.map(uploadView);
  }

  listFiles({ owner = "", tenantId = "", limit = 500 } = {}) {
    const rows = this._db().prepare("SELECT * FROM native_documents WHERE owner=? AND tenant_id=? AND deleted=0 ORDER BY updated_at DESC LIMIT ?").all(stringValue(owner, 240), stringValue(tenantId, 240), Math.max(1, Math.min(Number(limit) || 500, 1000)));
    return rows.map((row) => ({ path: row.path, name: row.filename, size: Number(row.raw_size || 0), kind: "knowledge-document", mtime: Number(row.updated_at || 0), parser_status: row.parser_status, document_id: row.id }));
  }

  legacyCardIdsOutsideScope({ owner = "", tenantId = "" } = {}) {
    const rows = this._db().prepare("SELECT DISTINCT card_id FROM native_documents WHERE deleted=0 AND NOT (owner=? AND tenant_id=?)").all(stringValue(owner, 240), stringValue(tenantId, 240));
    return new Set(rows.map((row) => stringValue(row.card_id, 240)).filter(Boolean));
  }

  file(path, { owner = "", tenantId = "" } = {}) {
    const safe = safeRelativePath(path);
    const row = this._db().prepare("SELECT * FROM native_documents WHERE path=? AND owner=? AND tenant_id=? AND deleted=0").get(safe, stringValue(owner, 240), stringValue(tenantId, 240));
    if (!row) return null;
    const card = this.store.getKnowledge(row.card_id);
    return { path: row.path, name: row.filename, size: Number(row.raw_size || 0), mtime: Number(row.updated_at || 0), content: card?.body || "", document: documentView(row) };
  }

  deleteFile(path, { owner = "", tenantId = "", sessionId = "", actor = "local-admin" } = {}) {
    const safe = safeRelativePath(path);
    const db = this._db();
    const row = db.prepare("SELECT * FROM native_documents WHERE path=? AND owner=? AND tenant_id=? AND deleted=0").get(safe, stringValue(owner, 240), stringValue(tenantId, 240));
    if (!row) return { ok: true, deleted: false, capability: NATIVE_RETRIEVAL_CAPABILITY };
    transaction(db, () => {
      db.prepare("UPDATE native_documents SET deleted=1,published=0,updated_at=? WHERE id=?").run(now(), row.id);
      db.prepare("DELETE FROM native_chunks WHERE document_id=?").run(row.id);
      db.prepare("UPDATE knowledge_entries SET published=0,review_status='superseded',updated_at=? WHERE id=?").run(now(), row.card_id);
    });
    const eventId = this._event({ documentId: row.id, cardId: row.card_id, kind: "delete", status: "superseded", actor });
    this._audit({ owner, tenantId, sessionId, action: "knowledge.delete", resourceId: row.id, detail: { event_id: eventId, path: safe } });
    return { ok: true, deleted: true, event_id: eventId, path: safe, capability: NATIVE_RETRIEVAL_CAPABILITY };
  }

  search(query, { owner = "", tenantId = "", sessionId = "", limit = 8, filters = {}, includeUnpublished = false } = {}) {
    const queryTokens = tokenize(query);
    if (!queryTokens.length) return [];
    const db = this._db();
    const rows = db.prepare(`SELECT d.*, c.id AS chunk_id, c.chunk_index, c.chunk_start, c.chunk_end, c.text AS chunk_text, c.embedding_json
      FROM native_documents d JOIN native_chunks c ON c.document_id=d.id
      WHERE d.owner=? AND d.tenant_id=? AND d.deleted=0 AND d.parser_status='parsed' AND (?=1 OR d.published=1)
      ORDER BY d.updated_at DESC, c.chunk_index ASC`).all(stringValue(owner, 240), stringValue(tenantId, 240), includeUnpublished ? 1 : 0);
    const wantedTags = tagsArray(filters.tags || filters.tag || []);
    const scored = [];
    const queryVector = embedText(query);
    for (const row of rows) {
      if (sessionId && row.session_id && row.session_id !== stringValue(sessionId, 240)) continue;
      if (filters.format && row.format !== stringValue(filters.format)) continue;
      if (filters.source_type && row.source_type !== stringValue(filters.source_type)) continue;
      if (wantedTags.length && !wantedTags.every((tag) => tagsArray(jsonValue(row.tags_json, [])).includes(tag))) continue;
      const searchable = `${row.title}\n${row.chunk_text}\n${row.tags_json}`.toLocaleLowerCase();
      const lexical = lexicalScore(queryTokens, searchable);
      const semantic = cosine(queryVector, jsonValue(row.embedding_json, []));
      const allTermsMatch = queryTokens.every((token) => searchable.includes(token));
      // Preserve semantic-only recall for strong matches, but do not let a
      // partial lexical hit outrank a query containing a missing required term.
      if (queryTokens.length > 1 && lexical > 0 && !allTermsMatch && semantic < 0.75) continue;
      const score = Number((lexical * 0.65 + semantic * 0.35).toFixed(6));
      if (!score) continue;
      scored.push({ row, score, lexical, semantic });
    }
    return scored.sort((a, b) => b.score - a.score || Number(b.row.updated_at || 0) - Number(a.row.updated_at || 0) || Number(a.row.chunk_index || 0) - Number(b.row.chunk_index || 0))
      .slice(0, Math.max(1, Math.min(Number(limit) || 8, 50)))
      .map(({ row, score, lexical, semantic }) => ({
        id: `${row.card_id}#${row.chunk_index}`,
        title: stringValue(row.title),
        snippet: redactText(row.chunk_text).slice(0, 500),
        path: stringValue(row.path),
        source: "knowledge",
        source_url: stringValue(row.source_url),
        score,
        lexical_score: lexical,
        semantic_score: semantic,
        provenance: {
          store: this.store?.filename || "ivyea_knowledge.sqlite3",
          document_id: stringValue(row.id),
          chunk_id: stringValue(row.chunk_id),
          chunk_index: Number(row.chunk_index || 0),
          parser: stringValue(row.format),
          parser_version: NATIVE_PARSER_VERSION,
          source_type: stringValue(row.source_type),
          version: Number(row.version || 1),
          review_status: stringValue(row.review_status),
          published: Boolean(row.published),
          ranking: "hybrid_lexical_semantic",
          embedding_backend: "deterministic-local-fixture",
          migration_marker: DEFAULT_MIGRATION_MARKER,
        },
        capability: NATIVE_RETRIEVAL_CAPABILITY,
      }));
  }

  reindex({ owner = "", tenantId = "", actor = "local-admin" } = {}) {
    const db = this._db();
    const rows = owner || tenantId
      ? db.prepare("SELECT * FROM native_documents WHERE owner=? AND tenant_id=? AND deleted=0 AND parser_status='parsed'").all(stringValue(owner, 240), stringValue(tenantId, 240))
      : db.prepare("SELECT * FROM native_documents WHERE deleted=0 AND parser_status='parsed'").all();
    let chunks = 0;
    transaction(db, () => {
      for (const row of rows) {
        const card = this.store.getKnowledge(row.card_id);
        if (!card) continue;
        chunks += this._indexChunks(row.id, row.card_id, card.body);
        db.prepare("UPDATE native_documents SET indexed_at=?,updated_at=? WHERE id=?").run(now(), now(), row.id);
      }
    });
    const eventId = this._event({ kind: "reindex", status: "complete", actor, payload: { documents: rows.length, chunks } });
    return { ok: true, reindexed: rows.length, chunks, event_id: eventId, status: "complete", capability: NATIVE_RETRIEVAL_CAPABILITY };
  }

  governance({ owner = "", tenantId = "" } = {}) {
    const db = this._db();
    const scope = owner || tenantId;
    const where = scope ? "WHERE owner=? AND tenant_id=?" : "";
    const args = scope ? [stringValue(owner, 240), stringValue(tenantId, 240)] : [];
    const documentWhere = scope ? "WHERE owner=? AND tenant_id=? AND deleted=0" : "WHERE deleted=0";
    const docs = db.prepare(`SELECT * FROM native_documents ${documentWhere}`).all(...args);
    const events = db.prepare("SELECT * FROM native_governance_events ORDER BY created_at DESC LIMIT 500").all();
    const reviews = events.filter((row) => row.kind === "review");
    const pending = docs.filter((row) => row.review_status === "pending").length;
    const approved = docs.filter((row) => row.published && row.review_status === "approved").length;
    return {
      ok: true,
      healthy: true,
      summary: { pending_reviews: pending, approved_not_published: docs.filter((row) => row.review_status === "approved" && !row.published).length, published_changes: approved, coverage_gaps: 0, stale_cards: 0, monitor_errors: 0, monitor_overdue: 0, conflicts: 0, unverified_approved: 0 },
      reviews: { summary: reviews.reduce((out, row) => { out[row.status] = (out[row.status] || 0) + 1; return out; }, {}), changes: events.map((row) => ({ event_id: row.event_id, id: row.card_id, review_status: row.status, reviewer: row.reviewer, review_note: row.note, kind: row.kind, checked_at: new Date(Number(row.created_at || 0)).toISOString() })) },
      coverage: { summary: { documents: docs.length, chunks: Number(db.prepare(`SELECT COUNT(*) AS count FROM native_chunks c JOIN native_documents d ON d.id=c.document_id ${scope ? "WHERE d.owner=? AND d.tenant_id=? AND d.deleted=0" : "WHERE d.deleted=0"}`).get(...args)?.count || 0) }, requirements: [], policy: "Node-native governance reports local documents only; remote IvyeaAgent watchlists remain sidecar-owned" },
      freshness: { summary: { cards: docs.length, card_freshness: {}, monitor_sources: 0, monitor_status: {} }, cards_requiring_review: [], sources: [] },
      conflicts: [],
      capability: NATIVE_RETRIEVAL_CAPABILITY,
    };
  }

  changes({ status = "", limit = 100 } = {}) {
    const rows = status ? this._db().prepare("SELECT * FROM native_governance_events WHERE status=? ORDER BY created_at DESC LIMIT ?").all(stringValue(status, 40), Math.max(1, Math.min(Number(limit) || 100, 500))) : this._db().prepare("SELECT * FROM native_governance_events ORDER BY created_at DESC LIMIT ?").all(Math.max(1, Math.min(Number(limit) || 100, 500)));
    return { ok: true, summary: rows.reduce((out, row) => { out[row.status] = (out[row.status] || 0) + 1; return out; }, {}), changes: rows.map((row) => ({ event_id: row.event_id, id: row.card_id, card_id: row.card_id, title: this.store.getKnowledge(row.card_id)?.title || "", review_status: row.status, kind: row.kind, reviewer: row.reviewer, review_note: row.note, checked_at: new Date(Number(row.created_at || 0)).toISOString() })), review_required: rows.some((row) => row.status === "pending"), capability: NATIVE_RETRIEVAL_CAPABILITY };
  }

  reviews({ eventId = "", limit = 100 } = {}) {
    const rows = eventId ? this._db().prepare("SELECT * FROM native_governance_events WHERE event_id=? ORDER BY created_at DESC").all(stringValue(eventId, 120)) : this._db().prepare("SELECT * FROM native_governance_events WHERE kind='review' ORDER BY created_at DESC LIMIT ?").all(Math.max(1, Math.min(Number(limit) || 100, 500)));
    return { ok: true, summary: { total: rows.length }, reviews: rows.map((row) => ({ event_id: row.event_id, decision: row.status, reviewer: row.reviewer, note: row.note, created_at: new Date(Number(row.created_at || 0)).toISOString() })), capability: NATIVE_RETRIEVAL_CAPABILITY };
  }

  review({ eventId, decision, reviewer = "local-operator", note = "", confirm = false, actor = reviewer } = {}) {
    const row = this._db().prepare("SELECT * FROM native_governance_events WHERE event_id=?").get(stringValue(eventId, 120));
    if (!row) throw new NativeKnowledgeError("governance event not found", "event_not_found", 404);
    if (!["approved", "rejected", "superseded"].includes(decision)) throw new NativeKnowledgeError("review decision is invalid", "invalid_review_decision", 422);
    if (!confirm) return { ok: true, review_required: true, event_id: eventId, decision, capability: NATIVE_RETRIEVAL_CAPABILITY };
    const db = this._db();
    const published = decision === "approved" ? 1 : 0;
    transaction(db, () => {
      if (row.document_id) db.prepare("UPDATE native_documents SET review_status=?,published=?,updated_at=? WHERE id=?").run(decision, published, now(), row.document_id);
      if (row.card_id) db.prepare("UPDATE knowledge_entries SET review_status=?,published=?,updated_at=? WHERE id=?").run(decision, published, now(), row.card_id);
    });
    const reviewEvent = this._event({ documentId: row.document_id, cardId: row.card_id, kind: "review", status: decision, actor, reviewer, note, payload: { reviewed_event_id: eventId } });
    this._audit({ action: "knowledge.review", resourceId: row.document_id || row.card_id, outcome: decision, detail: { event_id: eventId, review_event_id: reviewEvent } });
    return { ok: true, applied: true, event_id: eventId, review_event_id: reviewEvent, decision, published: Boolean(published), capability: NATIVE_RETRIEVAL_CAPABILITY };
  }

  rollback({ cardId, versionId, owner = "", tenantId = "", sessionId = "", confirm = false, actor = "local-admin" } = {}) {
    const db = this._db();
    const row = db.prepare("SELECT * FROM knowledge_versions WHERE id=? OR (entry_id=? AND CAST(version AS TEXT)=?) ORDER BY version DESC LIMIT 1").get(stringValue(versionId, 120), stringValue(cardId, 240), stringValue(versionId, 120));
    if (!row) throw new NativeKnowledgeError("knowledge version not found", "version_not_found", 404);
    if (!confirm) return { ok: true, review_required: true, card_id: cardId, version_id: versionId, target_version: Number(row.version || 1), capability: NATIVE_RETRIEVAL_CAPABILITY };

    // Legacy knowledge_versions predates tenant-aware native documents. Resolve an
    // unscoped call only when the card has one native owner; scoped callers always
    // provide the principal fields and can never fall through to another owner.
    let resolvedOwner = stringValue(owner, 240);
    let resolvedTenantId = stringValue(tenantId, 240);
    let resolvedSessionId = stringValue(sessionId, 240);
    if (!resolvedOwner) {
      const candidates = db.prepare("SELECT owner,tenant_id,session_id FROM native_documents WHERE card_id=? AND deleted=0 ORDER BY updated_at DESC LIMIT 2").all(stringValue(row.entry_id, 240));
      if (candidates.length > 1) throw new NativeKnowledgeError("rollback requires an owner and tenant scope", "rollback_scope_required", 422);
      if (candidates.length === 1) {
        resolvedOwner = stringValue(candidates[0].owner, 240);
        resolvedTenantId = stringValue(candidates[0].tenant_id, 240);
        resolvedSessionId = stringValue(candidates[0].session_id, 240);
      }
    }
    const card = this.store.upsertKnowledge({ id: row.entry_id, title: row.title, body: row.body, path: row.path, source_url: row.source_url, source_type: row.source_type, confidence: row.confidence, license: row.license, tags: jsonValue(row.tags_json, []), review_status: "approved", published: true });
    const indexed = this.indexCard(card, { owner: resolvedOwner, tenantId: resolvedTenantId, sessionId: resolvedSessionId, actor });
    const eventId = this._event({ documentId: indexed?.id || "", cardId: row.entry_id, kind: "rollback", status: "approved", actor, payload: { version_id: versionId, target_version: Number(row.version || 1), owner: resolvedOwner, tenant_id: resolvedTenantId } });
    this._audit({ owner: resolvedOwner, tenantId: resolvedTenantId, sessionId: resolvedSessionId, action: "knowledge.rollback", resourceId: row.entry_id, detail: { event_id: eventId, version: Number(row.version || 1) } });
    return { ok: true, applied: true, event_id: eventId, card, document: indexed, version: Number(row.version || 1), capability: NATIVE_RETRIEVAL_CAPABILITY };
  }

  memoryWrite({ owner, tenantId = "", sessionId = "", input = {}, actor = "local-admin" } = {}) {
    const name = stringValue(input.name, 240).trim();
    const category = stringValue(input.category, 120).trim();
    const body = String(input.content ?? input.body ?? "");
    if (body.length > KNOWLEDGE_MAX_MEMORY_BODY) throw new NativeKnowledgeError("memory body exceeds the local limit", "memory_size_limit", 422);
    const storageOwner = memoryStorageOwner(owner, tenantId);
    const existing = name ? this.store.getMemory(storageOwner, name, category, sessionId) : null;
    const conflict = Boolean(existing && body && existing.body !== body && stringValue(input.operation || "add") !== "delete");
    const result = this.store.writeMemory(storageOwner, input, { sessionId });
    const key = ownerKey(owner, tenantId, sessionId);
    const memoryKey = hash(`${key}\u0000${name}\u0000${category}`);
    const kind = ["fact", "preference", "summary", "episode"].includes(stringValue(input.kind)) ? stringValue(input.kind) : (category || "fact");
    const db = this._db();
    if (stringValue(input.operation || "add") === "delete") {
      db.prepare("DELETE FROM native_memory_meta WHERE memory_key=?").run(memoryKey);
    } else {
      db.prepare("INSERT INTO native_memory_meta (memory_key,owner,tenant_id,session_id,name,category,kind,conflict_key,summary,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(memory_key) DO UPDATE SET kind=excluded.kind,conflict_key=excluded.conflict_key,summary=excluded.summary,updated_at=excluded.updated_at")
        .run(memoryKey, stringValue(owner, 240), stringValue(tenantId, 240), stringValue(sessionId, 240), name, category, kind, stringValue(input.conflict_key || `${category}/${name}`, 300), redactText(body).slice(0, 500), now());
    }
    db.prepare("INSERT INTO native_memory_events (id,memory_key,owner,tenant_id,session_id,kind,body,created_at) VALUES (?,?,?,?,?,?,?,?)")
      .run(randomUUID(), memoryKey, stringValue(owner, 240), stringValue(tenantId, 240), stringValue(sessionId, 240), stringValue(input.operation || "add"), redactText(`${category}/${name}: ${body}`).slice(0, 2_000), now());
    if (conflict && result.entry) {
      db.prepare("UPDATE memory_entries SET uncertain=1,confidence=MIN(confidence,0.5),source='conflict' WHERE owner=? AND session_id=? AND name=? AND category=?")
        .run(storageOwner, stringValue(sessionId, 240), name, category);
      result.entry = this.store.getMemory(storageOwner, name, category, sessionId);
    }
    this._audit({ owner, tenantId, sessionId, action: `memory.${stringValue(input.operation || "add")}`, resourceId: memoryKey, outcome: conflict ? "conflict" : "ok", detail: { kind, conflict } });
    return { ...result, conflict, memory_kind: kind, capability: NATIVE_RETRIEVAL_CAPABILITY };
  }

  memoryEpisodes({ owner, tenantId = "", sessionId = "", query = "", limit = 30 } = {}) {
    const rows = this._db().prepare("SELECT * FROM native_memory_events WHERE owner=? AND tenant_id=? AND (session_id='' OR session_id=?) ORDER BY created_at DESC LIMIT ?").all(stringValue(owner, 240), stringValue(tenantId, 240), stringValue(sessionId, 240), Math.max(1, Math.min(Number(limit) || 30, 100)));
    const tokens = tokenize(query);
    return rows.filter((row) => !tokens.length || tokens.every((token) => `${row.kind} ${row.body}`.toLocaleLowerCase().includes(token))).map((row) => ({ id: row.id, text: redactText(row.body), kind: row.kind, ts: Number(row.created_at || 0), session_id: row.session_id, capability: NATIVE_RETRIEVAL_CAPABILITY }));
  }

  memoryReflect({ owner, tenantId = "", sessionId = "", actor = "local-admin" } = {}) {
    const episodes = this.memoryEpisodes({ owner, tenantId, sessionId, limit: 100 });
    const categories = {};
    for (const episode of episodes) categories[episode.kind] = (categories[episode.kind] || 0) + 1;
    this._audit({ owner, tenantId, sessionId, action: "memory.reflect", detail: { episodes: episodes.length, categories } });
    return { ok: true, started: false, reflected: episodes.length, summary: { episodes: episodes.length, categories }, local: true, sidecar_required: false, capability: NATIVE_RETRIEVAL_CAPABILITY };
  }

  memoryPrune({ owner, tenantId = "", sessionId = "", days = 0, dryRun = true, actor = "local-admin" } = {}) {
    const currentTime = now();
    const cutoff = Number(days) > 0 ? currentTime - Number(days) * 86_400_000 : currentTime;
    const db = this._db();
    const storageOwner = memoryStorageOwner(owner, tenantId);
    const rows = db.prepare("SELECT * FROM memory_entries WHERE owner=? AND (session_id='' OR session_id=?)").all(storageOwner, stringValue(sessionId, 240)).filter((row) => {
      const validFrom = row.valid_from ? Date.parse(row.valid_from) : NaN;
      const validUntil = row.valid_until ? Date.parse(row.valid_until) : NaN;
      const future = Number.isFinite(validFrom) && validFrom > currentTime;
      const expired = Number.isFinite(validUntil) && validUntil <= currentTime;
      const stale = Number(days) > 0 && Number(row.updated_at || 0) < cutoff;
      return future || expired || stale;
    });
    if (!dryRun) {
      for (const row of rows) this.store.writeMemory(storageOwner, { operation: "delete", name: row.name, category: row.category }, { sessionId: row.session_id });
      this._audit({ owner, tenantId, sessionId, action: "memory.prune", detail: { count: rows.length, days } });
    }
    return { ok: true, dry_run: Boolean(dryRun), candidates: rows.map((row) => ({ name: row.name, category: row.category, valid_until: row.valid_until, updated_at: row.updated_at })), pruned: dryRun ? 0 : rows.length, cutoff, capability: NATIVE_RETRIEVAL_CAPABILITY };
  }

  memoryStats({ owner, tenantId = "", sessionId = "" } = {}) {
    const rows = this._db().prepare("SELECT * FROM native_memory_meta WHERE owner=? AND tenant_id=? AND (session_id='' OR session_id=?)").all(stringValue(owner, 240), stringValue(tenantId, 240), stringValue(sessionId, 240));
    const kinds = {};
    for (const row of rows) kinds[row.kind] = (kinds[row.kind] || 0) + 1;
    const storageOwner = memoryStorageOwner(owner, tenantId);
    return { advanced: { total: rows.length, by_kind: kinds, episodes: this.memoryEpisodes({ owner, tenantId, sessionId, limit: 100 }).length, conflicts: Number(this._db().prepare("SELECT COUNT(*) AS count FROM memory_entries WHERE owner=? AND uncertain=1").get(storageOwner)?.count || 0) }, capability: NATIVE_RETRIEVAL_CAPABILITY };
  }
}

export { cosine, inferFormat, lexicalScore, xmlText };
