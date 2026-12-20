import { createHash, randomUUID } from "node:crypto";
import {
  chmodSync,
  closeSync,
  createReadStream,
  existsSync,
  lstatSync,
  mkdirSync,
  openSync,
  readFileSync,
  realpathSync,
  renameSync,
  statSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import { extname, join, relative, resolve } from "node:path";
import { openDatabase, transaction } from "./sqlite.mjs";
import { BackgroundJobPolicyError } from "./runtime-jobs.mjs";

export const MEDIA_EXPORT_DB_FILENAME = "media_exports.sqlite3";
export const MEDIA_EXPORT_SCHEMA_VERSION = 1;
export const MAX_MEDIA_FILE_BYTES = 10 * 1024 * 1024;
export const MAX_MEDIA_REQUEST_BYTES = 16 * 1024 * 1024;
export const MAX_MEDIA_TEXT_BYTES = 512 * 1024;
export const MAX_MEDIA_ROWS = 5_000;
export const MAX_MEDIA_COLUMNS = 100;
export const MAX_EXPORT_ROWS = 5_000;
export const MAX_EXPORT_COLUMNS = 100;
export const MAX_EXPORT_BYTES = 10 * 1024 * 1024;
export const MAX_OWNER_BYTES = 64 * 1024 * 1024;
export const MAX_TOTAL_BYTES = 512 * 1024 * 1024;
export const MAX_OWNER_FILES = 100;
export const MAX_UPLOADS_PER_MINUTE = 30;
export const MEDIA_FILE_TTL_MS = 7 * 24 * 60 * 60 * 1000;
export const MEDIA_PROCESS_RUN_KIND = "media.file.process";
export const MAX_MEDIA_PROCESS_PREVIEW_BYTES = 64 * 1024;
export const MAX_MEDIA_PROCESS_DELAY_MS = 10_000;
export const MEDIA_PROCESS_OPERATIONS = Object.freeze(["inspect"]);
export const NATIVE_EXPORT_FORMATS = Object.freeze(["csv", "json", "md", "markdown", "html"]);
export const DELEGATED_EXPORT_FORMATS = Object.freeze(["xlsx", "pdf", "pptx", "psd", "deliverable", "brief"]);

const ID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SESSION_RE = /^(?:|[A-Za-z0-9_-]{1,160})$/;
const SAFE_IDEMPOTENCY_RE = /^[A-Za-z0-9._:-]{1,200}$/;
const SENSITIVE_NAME_RE = /(?:^|[._-])(env|secret|token|password|passwd|credential|cookie|session|master|private|apikey|api-key)(?:$|[._-])/i;
const SENSITIVE_KEYS_RE = /(token|secret|password|passwd|credential|cookie|authorization|api[_-]?key|localstorage|sessionstorage|private[_-]?key)/i;
const TEXT_EXTENSIONS = new Set([".txt", ".md", ".markdown", ".json", ".jsonl", ".csv", ".tsv", ".html", ".htm", ".log"]);
const IMAGE_EXTENSIONS = new Set([".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"]);
const AUDIO_EXTENSIONS = new Set([".mp3", ".wav", ".m4a", ".ogg", ".oga", ".aac", ".flac"]);
const VIDEO_EXTENSIONS = new Set([".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".3gp", ".ogv", ".flv", ".wmv", ".mpeg", ".mpg"]);
const OFFICE_EXTENSIONS = new Set([".pdf", ".docx", ".xlsx", ".xlsm", ".pptx", ".odt", ".ods", ".odp", ".rtf", ".psd"]);
const ALLOWED_EXTENSIONS = new Set([...TEXT_EXTENSIONS, ...IMAGE_EXTENSIONS, ...AUDIO_EXTENSIONS, ...VIDEO_EXTENSIONS, ...OFFICE_EXTENSIONS, ".bin"]);
const MIME_BY_EXT = Object.freeze({
  ".txt": "text/plain", ".md": "text/markdown", ".markdown": "text/markdown", ".json": "application/json", ".jsonl": "application/jsonl",
  ".csv": "text/csv", ".tsv": "text/tab-separated-values", ".html": "text/html", ".htm": "text/html", ".log": "text/plain",
  ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
  ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".aac": "audio/aac", ".flac": "audio/flac",
  ".mp4": "video/mp4", ".mov": "video/quicktime", ".m4v": "video/mp4", ".webm": "video/webm", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo",
  ".3gp": "video/3gpp", ".ogv": "video/ogg", ".flv": "video/x-flv", ".wmv": "video/x-ms-wmv", ".mpeg": "video/mpeg", ".mpg": "video/mpeg",
  ".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".xlsm": "application/vnd.ms-excel.sheet.macroenabled.12", ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation", ".odt": "application/vnd.oasis.opendocument.text",
  ".ods": "application/vnd.oasis.opendocument.spreadsheet", ".odp": "application/vnd.oasis.opendocument.presentation", ".rtf": "application/rtf", ".psd": "image/vnd.adobe.photoshop", ".bin": "application/octet-stream",
});
const MIME_ALIASES = new Map([["application/octet-stream", "application/octet-stream"], ["binary/octet-stream", "application/octet-stream"]]);
const ZIP_BOMB_MAX_ENTRIES = 1_000;
const ZIP_BOMB_MAX_UNCOMPRESSED = 100 * 1024 * 1024;
const ZIP_BOMB_MAX_RATIO = 1_000;
const CONTENT_DISPOSITION_RE = /[^A-Za-z0-9._-]/g;

export class MediaExportError extends Error {
  constructor(status, detail, code = "media_export_error", options = {}) {
    super(detail, options);
    this.name = "MediaExportError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

function isObject(value) { return Boolean(value) && typeof value === "object" && !Array.isArray(value); }
function asText(value, max = 600) { return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max); }
function safeId(value) { const id = String(value ?? "").trim(); return ID_RE.test(id) ? id : ""; }
function ownerHash(owner, tenantId = "") { return createHash("sha256").update(`${tenantId}\0${owner}`).digest("hex").slice(0, 32); }
function nowValue(clock) { const value = typeof clock === "function" ? clock() : Date.now(); return Number.isFinite(Number(value)) ? Number(value) : Date.now(); }
function json(value, fallback = {}) { try { return value === undefined ? fallback : JSON.parse(String(value)); } catch { return fallback; } }
function encode(value) { try { return JSON.stringify(value); } catch { return "{}"; } }
function clamp(value, min, max, fallback) { const number = Number(value); return Number.isFinite(number) ? Math.max(min, Math.min(max, number)) : fallback; }

function safeFilename(value, fallback = "download") {
  const source = asText(value, 180).trim();
  if (!source || source === "." || source === ".." || source.includes("/") || source.includes("\\")) throw new MediaExportError(422, "filename is invalid", "invalid_filename");
  if (SENSITIVE_NAME_RE.test(source.toLowerCase())) throw new MediaExportError(422, "sensitive filenames cannot be uploaded", "sensitive_filename");
  return source || fallback;
}

function extensionOf(filename) { return extname(filename).toLowerCase(); }
function expectedMime(extension) { return MIME_BY_EXT[extension] || "application/octet-stream"; }
function normalizeMime(value) { return asText(value, 160).toLowerCase().split(";", 1)[0].trim(); }
function isText(extension) { return TEXT_EXTENSIONS.has(extension); }
function isZip(extension) { return [".docx", ".xlsx", ".xlsm", ".pptx", ".odt", ".ods", ".odp"].includes(extension); }

function waitWithSignal(ms, signal) {
  return new Promise((resolvePromise, reject) => {
    if (signal?.aborted) {
      reject(Object.assign(new Error("aborted"), { name: "AbortError", code: "cancelled" }));
      return;
    }
    const abort = () => {
      clearTimeout(timer);
      reject(Object.assign(new Error("aborted"), { name: "AbortError", code: "cancelled" }));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener?.("abort", abort);
      resolvePromise();
    }, Math.max(0, Number(ms) || 0));
    signal?.addEventListener?.("abort", abort, { once: true });
  });
}

function redactTextPreview(value) {
  let text = String(value ?? "").replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, "");
  text = text.replace(/\bBearer\s+[^\s"'`;,]+/gi, "Bearer [redacted]");
  text = text.replace(/((?:["']?)(?:password|passwd|token|secret|cookie|authorization|api[_-]?key|private[_-]?key)(?:["']?\s*[:=]\s*))(?:(?:"[^"]*")|(?:'[^']*')|[^\s,;}\]]+)/gi, "$1[redacted]");
  return text.slice(0, MAX_MEDIA_PROCESS_PREVIEW_BYTES);
}

function assertMime(extension, supplied) {
  const expected = expectedMime(extension);
  const requested = normalizeMime(supplied);
  if (!requested || MIME_ALIASES.has(requested)) return expected;
  if (requested === expected) return expected;
  if (isText(extension) && requested.startsWith("text/")) return expected;
  if (IMAGE_EXTENSIONS.has(extension) && requested.startsWith("image/")) return expected;
  if (VIDEO_EXTENSIONS.has(extension) && requested.startsWith("video/")) return expected;
  if (AUDIO_EXTENSIONS.has(extension) && requested.startsWith("audio/")) return expected;
  throw new MediaExportError(415, "content type does not match filename", "content_type_mismatch");
}

function parseFilename(value, { allowBinary = false } = {}) {
  const filename = safeFilename(value);
  const extension = extensionOf(filename);
  if (!ALLOWED_EXTENSIONS.has(extension) && !(allowBinary && !extension)) throw new MediaExportError(415, "file type is not allowed", "unsupported_file_type");
  return { filename, extension: extension || ".bin" };
}

function decodeBase64(value) {
  const encoded = String(value || "").trim();
  if (!encoded || encoded.length > Math.ceil(MAX_MEDIA_REQUEST_BYTES * 1.5)) throw new MediaExportError(413, "file payload is too large", "file_too_large");
  if (!/^[A-Za-z0-9+/_=-]+$/.test(encoded)) throw new MediaExportError(422, "content_base64 is invalid", "invalid_base64");
  const normalized = encoded.replaceAll("-", "+").replaceAll("_", "/");
  if (!/^[A-Za-z0-9+/]*={0,2}$/.test(normalized) || normalized.replace(/=+$/, "").length % 4 === 1) throw new MediaExportError(422, "content_base64 is invalid", "invalid_base64");
  try {
    const valueBuffer = Buffer.from(normalized, "base64");
    if (!valueBuffer.length) throw new Error("empty");
    return valueBuffer;
  } catch { throw new MediaExportError(422, "content_base64 is invalid", "invalid_base64"); }
}

function parseMultipart(raw, contentType) {
  const match = String(contentType || "").match(/^multipart\/form-data\s*;\s*boundary=(?:"([^"]+)"|([^;]+))/i);
  if (!match) throw new MediaExportError(422, "multipart boundary is invalid", "invalid_multipart");
  const boundary = Buffer.from(`--${(match[1] || match[2] || "").trim()}`);
  const separator = Buffer.from([13, 10, 13, 10]);
  const crlf = Buffer.from([13, 10]);
  const parts = [];
  let cursor = 0;
  while (cursor < raw.length) {
    const start = raw.indexOf(boundary, cursor);
    if (start < 0) break;
    const after = start + boundary.length;
    if (raw.subarray(after, after + 2).toString() === "--") break;
    const headerStart = after + (raw.subarray(after, after + 2).equals(crlf) ? 2 : 0);
    const headerEnd = raw.indexOf(separator, headerStart);
    if (headerEnd < 0) throw new MediaExportError(422, "multipart headers are invalid", "invalid_multipart");
    const dataStart = headerEnd + separator.length;
    const dataEnd = raw.indexOf(boundary, dataStart);
    if (dataEnd < 0) throw new MediaExportError(422, "multipart boundary is invalid", "invalid_multipart");
    const headers = raw.subarray(headerStart, headerEnd).toString("latin1").split("\r\n");
    const disposition = headers.find((line) => /^content-disposition:/i.test(line)) || "";
    const name = disposition.match(/(?:^|;)[ \t]*name="([^"]*)"/i)?.[1] || "";
    const filename = disposition.match(/(?:^|;)[ \t]*filename="([^"]*)"/i)?.[1] || "";
    const partType = headers.find((line) => /^content-type:/i.test(line))?.split(":", 2)[1]?.trim() || "";
    if (!name) throw new MediaExportError(422, "multipart field has no name", "invalid_multipart");
    parts.push({ name, filename, contentType: partType, data: raw.subarray(dataStart, Math.max(dataStart, dataEnd - 2)) });
    cursor = dataEnd;
  }
  const file = parts.find((part) => part.name === "file" || part.name === "upload") || parts.find((part) => part.filename);
  if (!file || !file.filename) throw new MediaExportError(422, "multipart upload is missing file", "missing_file");
  return { filename: file.filename, mimeType: file.contentType, bytes: file.data, fields: Object.fromEntries(parts.filter((part) => part !== file).map((part) => [part.name, part.data.toString("utf8")])) };
}

export function parseMediaUpload(raw, contentType = "", headers = {}) {
  const source = Buffer.from(raw || []);
  if (!source.length) throw new MediaExportError(400, "file is empty", "empty_file");
  const lower = String(contentType || "").toLowerCase();
  if (lower.startsWith("multipart/form-data")) return parseMultipart(source, contentType);
  if (lower.includes("application/json") || !lower) {
    let body;
    try { body = JSON.parse(source.toString("utf8")); } catch { throw new MediaExportError(422, "request body must be valid JSON", "invalid_body"); }
    if (!isObject(body)) throw new MediaExportError(422, "request body must be an object", "invalid_body");
    const encoded = body.content_base64 ?? body.data_base64 ?? body.base64;
    const bytes = encoded !== undefined
      ? decodeBase64(encoded)
      : body.content !== undefined
        ? Buffer.from(String(body.content), "utf8")
        : body.data !== undefined
          ? body.encoding === "base64" ? decodeBase64(body.data) : Buffer.from(String(body.data), "utf8")
          : Buffer.alloc(0);
    return { filename: body.filename || body.name || headers["x-file-name"] || headers["x-filename"], mimeType: body.mime_type || body.content_type || "", bytes, fields: body };
  }
  return { filename: headers["x-file-name"] || headers["x-filename"], mimeType: lower, bytes: source, fields: {} };
}

function hasPrefix(bytes, prefix, offset = 0) { return bytes.length >= offset + prefix.length && bytes.subarray(offset, offset + prefix.length).equals(Buffer.from(prefix)); }

function zipSummary(bytes) {
  if (!hasPrefix(bytes, "PK")) return { valid: false, error: "invalid_archive" };
  const minimum = Math.max(0, bytes.length - 65_557);
  let eocd = -1;
  for (let index = bytes.length - 22; index >= minimum; index -= 1) {
    if (hasPrefix(bytes, Buffer.from([0x50, 0x4b, 0x05, 0x06]), index)) { eocd = index; break; }
  }
  if (eocd < 0 || eocd + 22 > bytes.length) return { valid: false, error: "invalid_archive" };
  const entries = bytes.readUInt16LE(eocd + 10);
  const centralSize = bytes.readUInt32LE(eocd + 12);
  const centralOffset = bytes.readUInt32LE(eocd + 16);
  if (entries > ZIP_BOMB_MAX_ENTRIES || centralOffset + centralSize > bytes.length) throw new MediaExportError(413, "archive resource limits exceeded", "zip_bomb");
  let offset = centralOffset;
  let totalUncompressed = 0;
  let maxRatio = 0;
  for (let index = 0; index < entries; index += 1) {
    if (!hasPrefix(bytes, Buffer.from([0x50, 0x4b, 0x01, 0x02]), offset) || offset + 46 > bytes.length) return { valid: false, error: "invalid_archive" };
    const compressed = bytes.readUInt32LE(offset + 20);
    const uncompressed = bytes.readUInt32LE(offset + 24);
    const nameLength = bytes.readUInt16LE(offset + 28);
    const extraLength = bytes.readUInt16LE(offset + 30);
    const commentLength = bytes.readUInt16LE(offset + 32);
    const end = offset + 46 + nameLength + extraLength + commentLength;
    if (end > bytes.length) return { valid: false, error: "invalid_archive" };
    const name = bytes.subarray(offset + 46, offset + 46 + nameLength).toString("utf8");
    const parts = name.replaceAll("\\", "/").split("/");
    if (name.includes("\0") || name.startsWith("/") || parts.includes("..")) throw new MediaExportError(422, "archive contains an unsafe path", "archive_path_escape");
    totalUncompressed += uncompressed;
    const ratio = compressed ? uncompressed / compressed : uncompressed ? Infinity : 0;
    maxRatio = Math.max(maxRatio, ratio);
    if (totalUncompressed > ZIP_BOMB_MAX_UNCOMPRESSED || ratio > ZIP_BOMB_MAX_RATIO) throw new MediaExportError(413, "archive compression ratio exceeds the safety limit", "zip_bomb");
    offset = end;
  }
  return { valid: true, entries, uncompressed_bytes: totalUncompressed, max_ratio: Number.isFinite(maxRatio) ? Math.round(maxRatio * 100) / 100 : null };
}

function imageMetadata(extension, bytes) {
  if (extension === ".png" && hasPrefix(bytes, Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) && bytes.length >= 24) return { width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20), magic_verified: true };
  if ((extension === ".jpg" || extension === ".jpeg") && hasPrefix(bytes, Buffer.from([0xff, 0xd8, 0xff]))) return { width: null, height: null, magic_verified: true };
  if ((extension === ".gif") && (hasPrefix(bytes, "GIF87a") || hasPrefix(bytes, "GIF89a")) && bytes.length >= 10) return { width: bytes.readUInt16LE(6), height: bytes.readUInt16LE(8), magic_verified: true };
  if (extension === ".webp" && hasPrefix(bytes, "RIFF") && hasPrefix(bytes, "WEBP", 8)) return { width: null, height: null, magic_verified: true };
  if (extension === ".bmp" && hasPrefix(bytes, "BM")) return { width: bytes.length >= 26 ? bytes.readUInt32LE(18) : null, height: bytes.length >= 26 ? bytes.readUInt32LE(22) : null, magic_verified: true };
  return { width: null, height: null, magic_verified: false };
}

function analyzeBytes(filename, extension, mime, bytes, sourceKind = "upload") {
  if (!bytes.length) throw new MediaExportError(400, "file is empty", "empty_file");
  if (bytes.length > (sourceKind === "export" ? MAX_EXPORT_BYTES : MAX_MEDIA_FILE_BYTES)) throw new MediaExportError(413, "file is too large", "file_too_large");
  if (isText(extension)) {
    if (bytes.subarray(0, Math.min(bytes.length, MAX_MEDIA_TEXT_BYTES)).includes(0)) throw new MediaExportError(415, "binary content does not match a text file", "binary_text_mismatch");
    const text = bytes.subarray(0, MAX_MEDIA_TEXT_BYTES).toString("utf8");
    const metadata = { preview_bytes: Math.min(bytes.length, MAX_MEDIA_TEXT_BYTES), truncated: bytes.length > MAX_MEDIA_TEXT_BYTES };
    if (extension === ".json") {
      try { JSON.parse(text); metadata.json_valid = true; } catch { metadata.json_valid = false; return { parse_status: "invalid", parser: "node-text-v2", error: "invalid_json", metadata }; }
    }
    if (extension === ".csv" || extension === ".tsv") {
      const lines = text.split(/\r?\n/);
      const rows = lines.length > 1 && lines.at(-1) === "" ? lines.length - 1 : lines.length;
      const columns = Math.max(0, ...lines.slice(0, Math.min(rows, MAX_MEDIA_ROWS + 1)).map((line) => line.split(extension === ".tsv" ? "\t" : ",").length));
      if (rows > MAX_MEDIA_ROWS || columns > MAX_MEDIA_COLUMNS) throw new MediaExportError(413, "tabular file exceeds row or column limits", "tabular_limit");
      metadata.rows = rows; metadata.columns = columns;
    }
    return { parse_status: "ready", parser: "node-text-v2", error: "", metadata };
  }
  if (IMAGE_EXTENSIONS.has(extension)) {
    const metadata = imageMetadata(extension, bytes);
    return { parse_status: metadata.magic_verified ? "ready" : "invalid", parser: "node-image-header-v1", error: metadata.magic_verified ? "" : "invalid_image_magic", metadata };
  }
  if (extension === ".pdf") return hasPrefix(bytes, "%PDF-")
    ? { parse_status: "sidecar_required", parser: "", error: "", delegation: "fastapi_sidecar", metadata: { processing: "pdf_parser" } }
    : { parse_status: "invalid", parser: "", error: "invalid_pdf_magic", delegation: "fastapi_sidecar", metadata: {} };
  if (extension === ".psd") return hasPrefix(bytes, "8BPS")
    ? { parse_status: "sidecar_required", parser: "", error: "", delegation: "fastapi_sidecar", metadata: { processing: "psd_export" } }
    : { parse_status: "invalid", parser: "", error: "invalid_psd_magic", delegation: "fastapi_sidecar", metadata: {} };
  if (isZip(extension)) {
    const archive = zipSummary(bytes);
    return archive.valid
      ? { parse_status: "sidecar_required", parser: "", error: "", delegation: "fastapi_sidecar", metadata: { processing: "office_parser", archive } }
      : { parse_status: "invalid", parser: "", error: archive.error, delegation: "fastapi_sidecar", metadata: { archive } };
  }
  if (AUDIO_EXTENSIONS.has(extension) || VIDEO_EXTENSIONS.has(extension)) {
    return { parse_status: "sidecar_required", parser: "", error: "", delegation: "fastapi_sidecar", metadata: { processing: VIDEO_EXTENSIONS.has(extension) ? "ffmpeg_video_digest" : "audio_parser", magic_verified: false } };
  }
  if (extension === ".rtf") return { parse_status: "sidecar_required", parser: "", error: "", delegation: "fastapi_sidecar", metadata: { processing: "office_parser" } };
  return { parse_status: "unsupported", parser: "", error: "unsupported_media_type", delegation: "fastapi_sidecar", metadata: {} };
}

function cleanFile(row) {
  if (!row) return null;
  const metadata = json(row.metadata_json, {});
  return {
    id: String(row.id), filename: String(row.filename), mime_type: String(row.mime_type), extension: String(row.extension),
    media_kind: String(row.media_kind), size: Number(row.size || 0), sha256: String(row.sha256),
    parse_status: String(row.parse_status), parser: String(row.parser || ""), error: String(row.error || ""),
    delegation: row.delegation ? String(row.delegation) : null, metadata, session_id: String(row.session_id || ""),
    created_at: Number(row.created_at || 0), updated_at: Number(row.updated_at || 0), expires_at: Number(row.expires_at || 0),
    download_url: `/v1/media/files/${encodeURIComponent(String(row.id))}/download`,
    read_url: `/v1/media/files/${encodeURIComponent(String(row.id))}/read`,
    status_url: `/v1/media/files/${encodeURIComponent(String(row.id))}/status`,
  };
}

function redact(value, key = "") {
  if (SENSITIVE_KEYS_RE.test(String(key))) return "[redacted]";
  if (Array.isArray(value)) return value.slice(0, MAX_EXPORT_ROWS).map((item) => redact(item, key));
  if (isObject(value)) return Object.fromEntries(Object.entries(value).slice(0, MAX_EXPORT_COLUMNS).map(([name, item]) => [String(name).slice(0, 160), redact(item, name)]));
  if (typeof value === "string") return value.slice(0, 20_000);
  if (value === null || ["string", "number", "boolean"].includes(typeof value)) return value;
  return String(value).slice(0, 500);
}

function scalar(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "object") return JSON.stringify(redact(value));
  return String(value);
}
function htmlEscape(value) { return scalar(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#39;"); }
function csvEscape(value) { const text = scalar(value); return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text; }
function markdownEscape(value) { return scalar(value).replaceAll("|", "\\|").replaceAll("\r", "").replaceAll("\n", "<br>"); }
function contentDisposition(filename) { return `attachment; filename="${String(filename).replace(CONTENT_DISPOSITION_RE, "_").slice(0, 140) || "download"}"`; }

function normalizeColumns(rows, columns) {
  if (Array.isArray(columns) && columns.length) return columns.slice(0, MAX_EXPORT_COLUMNS).map((column, index) => {
    if (isObject(column)) return { key: asText(column.key ?? column.name ?? index, 160), label: asText(column.label ?? column.name ?? column.key ?? index, 160) };
    return { key: asText(column, 160) || String(index), label: asText(column, 160) || String(index) };
  });
  const first = rows[0];
  if (Array.isArray(first)) return first.slice(0, MAX_EXPORT_COLUMNS).map((_value, index) => ({ key: String(index), label: String(index + 1) }));
  if (isObject(first)) return Object.keys(first).slice(0, MAX_EXPORT_COLUMNS).map((key) => ({ key, label: key }));
  return [{ key: "value", label: "value" }];
}
function rowValues(row, columns) {
  if (Array.isArray(row)) return columns.map((column) => row[Number(column.key)] ?? "");
  if (isObject(row)) return columns.map((column) => row[column.key] ?? "");
  return columns.map(() => row);
}

function normalizeRows(payload) {
  const source = payload?.rows ?? payload?.data?.rows ?? payload?.result?.rows ?? payload?.data ?? payload?.result;
  if (Array.isArray(source)) return source.slice(0, MAX_EXPORT_ROWS);
  if (source === undefined || source === null) return [];
  return [source];
}

export class MediaExportService {
  constructor({ dataDir, filename = MEDIA_EXPORT_DB_FILENAME, clock = Date.now, audit } = {}) {
    this.dataDir = resolve(String(dataDir || join(process.cwd(), "data")));
    this.root = join(this.dataDir, "media-export-files");
    mkdirSync(this.root, { recursive: true, mode: 0o700 });
    chmodSync(this.root, 0o700);
    this.filename = filename;
    this.clock = clock;
    this.auditCallback = typeof audit === "function" ? audit : null;
    this.db = openDatabase({ dataDir: this.dataDir, filename });
    this.rates = new Map();
    this.closed = false;
    this._initialize();
  }

  now() { return nowValue(this.clock); }
  _database() { if (this.closed) throw new MediaExportError(503, "media storage is closed", "media_store_closed"); return this.db; }
  _initialize() {
    const db = this.db;
    db.exec(`
      CREATE TABLE IF NOT EXISTS media_export_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS media_files (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, tenant_id TEXT NOT NULL DEFAULT '', session_id TEXT NOT NULL DEFAULT '',
        filename TEXT NOT NULL, mime_type TEXT NOT NULL, extension TEXT NOT NULL, media_kind TEXT NOT NULL,
        size INTEGER NOT NULL, sha256 TEXT NOT NULL, storage_name TEXT NOT NULL, parse_status TEXT NOT NULL,
        parser TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', delegation TEXT NOT NULL DEFAULT '', metadata_json TEXT NOT NULL DEFAULT '{}',
        idempotency_key TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, expires_at INTEGER NOT NULL
      );
      CREATE TABLE IF NOT EXISTS media_export_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT, file_id TEXT NOT NULL DEFAULT '', owner_hash TEXT NOT NULL DEFAULT '', action TEXT NOT NULL,
        detail_json TEXT NOT NULL DEFAULT '{}', created_at INTEGER NOT NULL
      );
      CREATE INDEX IF NOT EXISTS media_files_scope_idx ON media_files(owner, tenant_id, session_id, created_at DESC);
      CREATE INDEX IF NOT EXISTS media_files_expiry_idx ON media_files(expires_at);
      CREATE INDEX IF NOT EXISTS media_files_idempotency_idx ON media_files(owner, tenant_id, session_id, idempotency_key);
    `);
    db.prepare("INSERT OR REPLACE INTO media_export_meta (key,value) VALUES ('schema_version',?)").run(String(MEDIA_EXPORT_SCHEMA_VERSION));
    db.exec(`PRAGMA user_version = ${MEDIA_EXPORT_SCHEMA_VERSION}`);
  }

  _audit({ owner = "", tenantId = "", fileId = "", action, detail = {} } = {}) {
    const safeDetail = redact(detail);
    this._database().prepare("INSERT INTO media_export_audit (file_id,owner_hash,action,detail_json,created_at) VALUES (?,?,?,?,?)")
      .run(safeId(fileId), ownerHash(owner, tenantId), asText(action, 100), encode(safeDetail), this.now());
    try { this.auditCallback?.({ owner, tenantId, action, target: safeId(fileId), detail: safeDetail }); } catch {}
  }

  _ownerDirectory(owner, tenantId) {
    const directory = join(this.root, ownerHash(owner, tenantId));
    this._assertNoSymlink(this.root, directory);
    if (!existsSync(directory)) mkdirSync(directory, { recursive: true, mode: 0o700 });
    chmodSync(directory, 0o700);
    return directory;
  }

  _assertNoSymlink(root, candidate) {
    const rootPath = resolve(root);
    const target = resolve(candidate);
    const rel = relative(rootPath, target);
    if (rel && (rel === ".." || rel.startsWith("../") || rel.startsWith("..\\") || rel.startsWith("/"))) throw new MediaExportError(500, "media storage path escaped its root", "storage_path_escape");
    let current = target;
    while (current === rootPath || current.startsWith(`${rootPath}/`)) {
      if (existsSync(current) && lstatSync(current).isSymbolicLink()) throw new MediaExportError(409, "symbolic links are not allowed", "symlink_not_allowed");
      if (current === rootPath) break;
      const parent = resolve(current, "..");
      if (parent === current) break;
      current = parent;
    }
    if (!existsSync(rootPath)) mkdirSync(rootPath, { recursive: true, mode: 0o700 });
    const realRoot = realpathSync(rootPath);
    const parent = resolve(target, "..");
    if (existsSync(parent)) {
      const realParent = realpathSync(parent);
      if (realParent !== realRoot && !realParent.startsWith(`${realRoot}/`)) throw new MediaExportError(409, "media storage path escaped its root", "storage_path_escape");
    }
    return target;
  }

  _filePath(row) {
    const directory = this._ownerDirectory(String(row.owner), String(row.tenant_id || ""));
    const target = this._assertNoSymlink(directory, join(directory, String(row.storage_name)));
    return target;
  }

  _rateLimit(owner, tenantId) {
    const key = ownerHash(owner, tenantId);
    const now = this.now();
    const stamps = (this.rates.get(key) || []).filter((stamp) => now - stamp < 60_000);
    if (stamps.length >= MAX_UPLOADS_PER_MINUTE) throw new MediaExportError(429, "media upload rate limit exceeded", "upload_rate_limited");
    stamps.push(now); this.rates.set(key, stamps);
  }

  _checkQuota(owner, tenantId, size) {
    const db = this._database();
    const ownerBytes = Number(db.prepare("SELECT COALESCE(SUM(size),0) AS bytes FROM media_files WHERE owner=? AND tenant_id=?").get(owner, tenantId)?.bytes || 0);
    const ownerFiles = Number(db.prepare("SELECT COUNT(*) AS count FROM media_files WHERE owner=? AND tenant_id=?").get(owner, tenantId)?.count || 0);
    const totalBytes = Number(db.prepare("SELECT COALESCE(SUM(size),0) AS bytes FROM media_files").get()?.bytes || 0);
    if (ownerFiles >= MAX_OWNER_FILES || ownerBytes + size > MAX_OWNER_BYTES || totalBytes + size > MAX_TOTAL_BYTES) throw new MediaExportError(507, "media storage quota exceeded", "disk_quota");
  }

  _persist(owner, tenantId, id, bytes) {
    const directory = this._ownerDirectory(owner, tenantId);
    const storageName = `${id}.bin`;
    const target = this._assertNoSymlink(directory, join(directory, storageName));
    const temporary = this._assertNoSymlink(directory, join(directory, `.${id}.${randomUUID()}.tmp`));
    let fd;
    try {
      fd = openSync(temporary, "wx", 0o600);
      writeFileSync(fd, bytes);
      closeSync(fd); fd = undefined;
      chmodSync(temporary, 0o600);
      renameSync(temporary, target);
      chmodSync(target, 0o600);
      return { storageName, target };
    } catch (error) {
      if (fd !== undefined) { try { closeSync(fd); } catch {} }
      try { unlinkSync(temporary); } catch {}
      throw error;
    }
  }

  _mediaKind(extension) {
    if (TEXT_EXTENSIONS.has(extension)) return "text";
    if (IMAGE_EXTENSIONS.has(extension)) return "image";
    if (AUDIO_EXTENSIONS.has(extension)) return "audio";
    if (VIDEO_EXTENSIONS.has(extension)) return "video";
    if (OFFICE_EXTENSIONS.has(extension)) return extension === ".psd" ? "psd" : extension === ".pdf" ? "pdf" : "office";
    return "binary";
  }

  _store({ owner, tenantId = "", sessionId = "", filename, mimeType = "", bytes, sourceKind = "upload", idempotencyKey = "" } = {}) {
    const parsed = parseFilename(filename, { allowBinary: sourceKind === "export" });
    const actual = Buffer.from(bytes || []);
    const mime = assertMime(parsed.extension, mimeType);
    const analysis = analyzeBytes(parsed.filename, parsed.extension, mime, actual, sourceKind);
    this._checkQuota(owner, tenantId, actual.length);
    const id = randomUUID();
    const sha256 = createHash("sha256").update(actual).digest("hex");
    const persisted = this._persist(owner, tenantId, id, actual);
    const now = this.now();
    const row = {
      id, owner, tenant_id: tenantId, session_id: sessionId, filename: parsed.filename, mime_type: mime, extension: parsed.extension,
      media_kind: this._mediaKind(parsed.extension), size: actual.length, sha256, storage_name: persisted.storageName,
      parse_status: analysis.parse_status, parser: analysis.parser || "", error: analysis.error || "", delegation: analysis.delegation || "",
      metadata_json: encode({ ...analysis.metadata, source: sourceKind, original_bytes: actual.length }), idempotency_key: idempotencyKey,
      created_at: now, updated_at: now, expires_at: now + MEDIA_FILE_TTL_MS,
    };
    try {
      this._database().prepare(`INSERT INTO media_files (id,owner,tenant_id,session_id,filename,mime_type,extension,media_kind,size,sha256,storage_name,parse_status,parser,error,delegation,metadata_json,idempotency_key,created_at,updated_at,expires_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`).run(row.id, row.owner, row.tenant_id, row.session_id, row.filename, row.mime_type, row.extension, row.media_kind, row.size, row.sha256, row.storage_name, row.parse_status, row.parser, row.error, row.delegation, row.metadata_json, row.idempotency_key, row.created_at, row.updated_at, row.expires_at);
    } catch (error) {
      try { unlinkSync(persisted.target); } catch {}
      throw error;
    }
    this._audit({ owner, tenantId, fileId: id, action: sourceKind === "export" ? "export_create" : "media_upload", detail: { extension: parsed.extension, media_kind: row.media_kind, size: row.size, parse_status: row.parse_status } });
    return cleanFile(row);
  }

  upload({ owner, tenantId = "", sessionId = "", filename, mimeType, bytes, fields = {} } = {}) {
    if (!owner) throw new MediaExportError(401, "not authenticated", "not_authenticated");
    const actual = Buffer.from(bytes || []);
    if (!actual.length) throw new MediaExportError(400, "file is empty", "empty_file");
    if (actual.length > MAX_MEDIA_FILE_BYTES) throw new MediaExportError(413, "file is too large", "file_too_large");
    const idempotencyKey = asText(fields.idempotency_key || "", 200).trim();
    if (idempotencyKey && !SAFE_IDEMPOTENCY_RE.test(idempotencyKey)) throw new MediaExportError(422, "idempotency_key is invalid", "invalid_idempotency_key");
    if (idempotencyKey) {
      const existing = this._database().prepare("SELECT * FROM media_files WHERE owner=? AND tenant_id=? AND session_id=? AND idempotency_key=?").get(owner, tenantId, sessionId, idempotencyKey);
      if (existing) {
        const sha256 = createHash("sha256").update(actual).digest("hex");
        if (String(existing.sha256) !== sha256) throw new MediaExportError(409, "idempotency key conflicts with another file", "idempotency_conflict");
        return { file: cleanFile(existing), replayed: true };
      }
    }
    this._rateLimit(owner, tenantId);
    return { file: this._store({ owner, tenantId, sessionId, filename, mimeType, bytes: actual, idempotencyKey }), replayed: false };
  }

  _find(id, { owner = "", tenantId = "", sessionId = "", admin = false } = {}) {
    const value = safeId(id);
    if (!value) throw new MediaExportError(400, "invalid file id", "invalid_file_id");
    const row = this._database().prepare("SELECT * FROM media_files WHERE id=?").get(value);
    if (!row || (!admin && (String(row.owner) !== String(owner) || String(row.tenant_id || "") !== String(tenantId))) || (String(row.session_id || "") && String(row.session_id) !== String(sessionId) && (!admin || sessionId))) throw new MediaExportError(404, "file not found", "file_not_found");
    return row;
  }

  get(id, scope = {}) { return cleanFile(this._find(id, scope)); }
  status(id, scope = {}) { const row = this._find(id, scope); return { file: cleanFile(row), sidecar_required: row.parse_status === "sidecar_required", unsupported: row.parse_status === "unsupported" }; }

  read(id, scope = {}) {
    const row = this._find(id, scope);
    if (row.parse_status !== "ready") throw new MediaExportError(501, "this file format is not available for Node text/media parsing", row.delegation ? "sidecar_required" : "unsupported_file_processing");
    const path = this._filePath(row);
    if (!existsSync(path) || !statSync(path).isFile()) throw new MediaExportError(404, "file content not found", "file_content_not_found");
    const bytes = readFileSync(path);
    const limit = row.media_kind === "text" ? MAX_MEDIA_TEXT_BYTES : MAX_MEDIA_FILE_BYTES;
    return { file: cleanFile(row), text: row.media_kind === "text" ? bytes.subarray(0, limit).toString("utf8") : undefined, truncated: bytes.length > limit, bytes: row.media_kind === "text" ? undefined : bytes };
  }

  _processDelegation(row) {
    const detail = row.media_kind === "pdf"
      ? "PDF parsing/rendering remains FastAPI sidecar-owned"
      : row.media_kind === "psd"
        ? "PSD layer parsing remains FastAPI sidecar-owned"
        : row.media_kind === "office"
          ? "Office document parsing remains FastAPI sidecar-owned"
          : "Audio/video processing remains FastAPI sidecar-owned";
    const error = new BackgroundJobPolicyError(detail, "sidecar_required", 503);
    error.delegationResult = {
      error: "sidecar_required",
      detail,
      delegation: "fastapi_sidecar",
      boundary: "fastapi_sidecar",
      data_gap: { code: "sidecar_required", detail },
      provenance: { fixture: true, external_transport: false, source: "node_phase25_file_processing" },
      file_id: String(row.id),
      format: String(row.extension),
    };
    throw error;
  }

  _processBytes(row, { operation = "inspect" } = {}) {
    const normalizedOperation = String(operation || "inspect").trim().toLowerCase();
    if (!MEDIA_PROCESS_OPERATIONS.includes(normalizedOperation)) throw new MediaExportError(422, "operation must be inspect", "invalid_media_operation");
    if (row.parse_status === "sidecar_required") this._processDelegation(row);
    if (row.parse_status === "unsupported") throw new MediaExportError(501, "this file format is not supported by the Node processing slice", "unsupported_file_processing");
    const path = this._filePath(row);
    if (!existsSync(path) || !statSync(path).isFile()) throw new MediaExportError(404, "file content not found", "file_content_not_found");
    const info = statSync(path);
    if (info.size > MAX_MEDIA_FILE_BYTES) throw new MediaExportError(413, "file is too large", "file_too_large");
    const bytes = readFileSync(path);
    if (bytes.length !== Number(row.size || 0)) throw new MediaExportError(409, "file integrity changed", "file_integrity_mismatch");
    const file = cleanFile(row);
    const processing = {
      status: row.parse_status,
      parser: row.parser || "",
      error: row.error || "",
      delegation: row.delegation || null,
      metadata: redact(json(row.metadata_json, {})),
    };
    const output = {
      runtime: "node-native",
      fixture_only: true,
      operation: normalizedOperation,
      file_id: file.id,
      file: {
        id: file.id,
        media_kind: file.media_kind,
        extension: file.extension,
        mime_type: file.mime_type,
        size: file.size,
        sha256: file.sha256,
        session_id: file.session_id,
      },
      processing,
      provenance: { fixture: true, external_transport: false, source: "node_phase25_file_processing" },
      data_gap: { code: "fixture_only", detail: "bounded local file inspection only" },
    };
    if (row.parse_status === "invalid" && !["text", "image"].includes(row.media_kind)) return output;
    if (row.media_kind === "text") {
      const bounded = bytes.subarray(0, MAX_MEDIA_TEXT_BYTES);
      if (bounded.includes(0)) throw new MediaExportError(415, "binary content does not match a text file", "binary_text_mismatch");
      output.preview = { text: redactTextPreview(bounded.toString("utf8")), truncated: bytes.length > MAX_MEDIA_PROCESS_PREVIEW_BYTES };
    } else if (row.media_kind === "image") {
      output.preview = { metadata: imageMetadata(row.extension, bytes), raw_available: false };
    } else {
      throw new MediaExportError(501, "this file format is not supported by the Node processing slice", "unsupported_file_processing");
    }
    return output;
  }

  processFile(id, scope = {}, options = {}) {
    const row = this._find(id, scope);
    return this._processBytes(row, options);
  }

  async processJob(payload, context = {}) {
    const fileId = safeId(payload?.file_id);
    if (!fileId) throw new MediaExportError(422, "file_id is required and must be an opaque media id", "invalid_file_id");
    const scope = {
      owner: String(context.run?.owner || ""),
      tenantId: String(context.run?.tenant_id || ""),
      sessionId: String(context.run?.session_id || ""),
      admin: false,
    };
    const row = this._find(fileId, scope);
    const operation = String(payload?.operation || "inspect").trim().toLowerCase();
    const delayMs = clamp(payload?.delay_ms ?? payload?.processing_delay_ms, 0, MAX_MEDIA_PROCESS_DELAY_MS, 0);
    context.progress?.(5, "media processing started", { file_id: fileId, operation });
    context.audit?.("media_process_started", { file_id: fileId, operation, format: row.extension, size: Number(row.size || 0) });
    if (delayMs > 0) await waitWithSignal(delayMs, context.signal);
    context.progress?.(35, "media file validated", { file_id: fileId });
    const result = this._processBytes(row, { operation });
    context.progress?.(75, "media inspection complete", { file_id: fileId, status: result.processing.status });
    let archived = null;
    if (context.resultArchive && ["ready", "invalid"].includes(String(result.processing.status))) {
      const archivedResult = context.resultArchive.create({
        body: {
          kind: "media.file.process",
          title: `media inspection ${fileId}`,
          value: result,
          metadata: { file_id: fileId, operation, source: "node_phase25_file_processing" },
          idempotency_key: `media-process-${String(context.run?.id || fileId)}`,
        },
        scope,
        idempotencyKey: `media-process-${String(context.run?.id || fileId)}`,
      });
      archived = archivedResult.result;
      result.result_id = archived.result_id;
      result.result_status = archived.status;
    }
    context.audit?.("media_process_completed", { file_id: fileId, operation, status: result.processing.status, result_id: result.result_id || "" });
    context.progress?.(100, "media processing complete", { file_id: fileId, status: result.processing.status, result_id: result.result_id || "" });
    return result;
  }

  stream(id, scope, request, response) {
    const row = this._find(id, scope);
    const path = this._filePath(row);
    if (!existsSync(path) || !statSync(path).isFile()) throw new MediaExportError(404, "file content not found", "file_content_not_found");
    const size = statSync(path).size;
    let start = 0; let end = size - 1; let status = 200;
    const range = String(request?.headers?.range || "");
    if (range) {
      const match = range.match(/^bytes=(\d*)-(\d*)$/);
      if (!match) throw new MediaExportError(416, "invalid byte range", "invalid_range");
      if (match[1]) start = Number(match[1]);
      if (match[2]) end = Number(match[2]); else end = size - 1;
      if (!match[1] && match[2]) start = Math.max(0, size - Number(match[2]));
      if (start < 0 || end < start || start >= size) throw new MediaExportError(416, "requested range is not satisfiable", "invalid_range");
      end = Math.min(end, size - 1); status = 206;
    }
    const safeName = String(row.filename).replace(CONTENT_DISPOSITION_RE, "_").slice(0, 140) || "download.bin";
    const headers = { "cache-control": "no-store", "content-type": "application/octet-stream", "content-length": end - start + 1, "content-disposition": contentDisposition(safeName), "x-content-type-options": "nosniff", "accept-ranges": "bytes" };
    if (status === 206) headers["content-range"] = `bytes ${start}-${end}/${size}`;
    response.writeHead(status, headers);
    const stream = createReadStream(path, { start, end });
    stream.on("error", (error) => { if (!response.headersSent) response.destroy(error); else response.destroy(error); });
    stream.pipe(response);
    this._audit({ owner: scope.owner, tenantId: scope.tenantId, fileId: row.id, action: "file_download", detail: { size: end - start + 1, range: status === 206 } });
    return true;
  }

  delete(id, scope = {}) {
    const row = this._find(id, scope);
    const path = this._filePath(row);
    try { if (existsSync(path)) unlinkSync(path); } catch { throw new MediaExportError(503, "file cleanup failed", "file_cleanup_failed"); }
    this._database().prepare("DELETE FROM media_files WHERE id=?").run(row.id);
    this._audit({ owner: scope.owner, tenantId: scope.tenantId, fileId: row.id, action: "file_delete", detail: {} });
    return { ok: true, deleted: row.id };
  }

  cleanup({ owner = "", tenantId = "", sessionId = "", admin = false, before = this.now(), all = false } = {}) {
    if (all && !admin) throw new MediaExportError(403, "administrator permission is required", "admin_required");
    const db = this._database();
    const rows = all && admin
      ? db.prepare("SELECT * FROM media_files WHERE expires_at<=? OR created_at<=?").all(Number(before), Number(before))
      : db.prepare("SELECT * FROM media_files WHERE owner=? AND tenant_id=? AND (?='' OR session_id=?) AND (expires_at<=? OR created_at<=?)").all(owner, tenantId, sessionId, sessionId, Number(before), Number(before));
    let removed = 0;
    transaction(db, () => {
      for (const row of rows) {
        try { const path = this._filePath(row); if (existsSync(path)) unlinkSync(path); } catch {}
        db.prepare("DELETE FROM media_files WHERE id=?").run(row.id); removed += 1;
      }
    });
    this._audit({ owner, tenantId, action: "file_cleanup", detail: { removed, session_id: sessionId } });
    return { ok: true, removed, ids: rows.map((row) => String(row.id)) };
  }

  list(scope = {}, limit = 100) {
    const n = Math.max(1, Math.min(500, Number(limit) || 100));
    const rows = scope.admin
      ? this._database().prepare("SELECT * FROM media_files ORDER BY created_at DESC LIMIT ?").all(n)
      : this._database().prepare("SELECT * FROM media_files WHERE owner=? AND tenant_id=? AND (?='' OR session_id=?) ORDER BY created_at DESC LIMIT ?").all(scope.owner, scope.tenantId || "", scope.sessionId || "", scope.sessionId || "", n);
    return rows.map(cleanFile);
  }

  capabilities() {
    return {
      runtime: "node-native", fixture_only: true, storage: MEDIA_EXPORT_DB_FILENAME, root: "opaque-id-only", max_file_bytes: MAX_MEDIA_FILE_BYTES,
      max_request_bytes: MAX_MEDIA_REQUEST_BYTES, max_text_bytes: MAX_MEDIA_TEXT_BYTES, max_rows: MAX_MEDIA_ROWS, max_columns: MAX_MEDIA_COLUMNS,
      quota: { owner_bytes: MAX_OWNER_BYTES, total_bytes: MAX_TOTAL_BYTES, owner_files: MAX_OWNER_FILES }, rate_limit: { uploads_per_minute: MAX_UPLOADS_PER_MINUTE },
      native_media: ["metadata", "bounded_text_preview", "range_download", "delete", "cleanup", "image_header_metadata"],
      file_processing: {
        run_kind: MEDIA_PROCESS_RUN_KIND,
        operations: [...MEDIA_PROCESS_OPERATIONS],
        native: ["text_inspection", "image_header_metadata"],
        max_preview_bytes: MAX_MEDIA_PROCESS_PREVIEW_BYTES,
        max_delay_ms: MAX_MEDIA_PROCESS_DELAY_MS,
        max_concurrent: 4,
        input: "scoped_opaque_file_id_only",
        result_archive: "enabled_when_resultFixtures_is_injected",
      },
      native_exports: [...NATIVE_EXPORT_FORMATS], delegated_media: ["video_ffmpeg", "audio_processing", "pdf_preview", "office_parse", "psd_layers", "thumbnail_conversion"],
      delegated_exports: [...DELEGATED_EXPORT_FORMATS], child_process: false, external_network: false,
    };
  }

  exportFormats() { return { native: [...NATIVE_EXPORT_FORMATS], delegated: [...DELEGATED_EXPORT_FORMATS], complete: false, sidecar_required: true }; }

  _exportRows(payload) {
    const rows = normalizeRows(payload);
    if (rows.length > MAX_EXPORT_ROWS) throw new MediaExportError(413, "export row limit exceeded", "export_row_limit");
    const columns = normalizeColumns(rows, payload?.columns);
    if (columns.length > MAX_EXPORT_COLUMNS) throw new MediaExportError(413, "export column limit exceeded", "export_column_limit");
    return { rows, columns };
  }

  _render(payload, { signal, progress } = {}) {
    const format = String(payload?.format || "json").toLowerCase().replace(/^\./, "");
    if (DELEGATED_EXPORT_FORMATS.includes(format)) throw new MediaExportError(503, `${format} export requires the FastAPI sidecar`, "sidecar_required");
    if (!NATIVE_EXPORT_FORMATS.includes(format)) throw new MediaExportError(400, "format must be csv, json, md, markdown, html, xlsx, pdf, pptx or psd", "invalid_export_format");
    const { rows, columns } = this._exportRows(payload);
    const page = Math.max(1, Math.min(10_000, Number(payload?.page) || 1));
    const pageSize = Math.max(1, Math.min(500, Number(payload?.page_size ?? payload?.pageSize) || 100));
    const redactedRows = rows.map((row, index) => { if (signal?.aborted) throw Object.assign(new Error("aborted"), { name: "AbortError" }); progress?.(Math.round((index + 1) * 60 / Math.max(1, rows.length)), `redacting row ${index + 1}/${rows.length}`); return redact(row); });
    const start = (page - 1) * pageSize;
    const selected = redactedRows.slice(start, start + pageSize);
    const values = selected.map((row) => rowValues(row, columns));
    const header = columns.map((column) => column.label);
    let output;
    let mime;
    let extension = format === "markdown" ? "md" : format;
    if (format === "csv") { output = [header.map(csvEscape).join(","), ...values.map((row) => row.map(csvEscape).join(","))].join("\r\n") + "\r\n"; mime = "text/csv; charset=utf-8"; }
    else if (format === "json") { output = JSON.stringify({ columns, rows: selected, page, page_size: pageSize, total_rows: redactedRows.length, total_pages: Math.ceil(redactedRows.length / pageSize) }, null, 2); mime = "application/json; charset=utf-8"; }
    else if (format === "html") { output = `<!doctype html><meta charset="utf-8"><title>Ivyea export</title><table><thead><tr>${header.map((value) => `<th>${htmlEscape(value)}</th>`).join("")}</tr></thead><tbody>${values.map((row) => `<tr>${row.map((value) => `<td>${htmlEscape(value)}</td>`).join("")}</tr>`).join("")}</tbody></table>`; mime = "text/html; charset=utf-8"; }
    else { output = [`| ${header.map(markdownEscape).join(" | ")} |`, `| ${header.map(() => "---").join(" | ")} |`, ...values.map((row) => `| ${row.map(markdownEscape).join(" | ")} |`)].join("\n") + "\n"; mime = "text/markdown; charset=utf-8"; }
    let bytes = Buffer.from(output, "utf8");
    if (payload?.bom === true || String(payload?.encoding || "").toLowerCase() === "utf-8-bom") bytes = Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), bytes]);
    if (bytes.length > MAX_EXPORT_BYTES) throw new MediaExportError(413, "export output is too large", "export_too_large");
    progress?.(100, "export rendered");
    const base = safeFilename(payload?.name || `ivyea-export-${Date.now()}`).replace(/\.[A-Za-z0-9]{1,8}$/, "") || "ivyea-export";
    return { bytes, mime, extension, filename: `${base}.${extension}`, columns, rows: selected, page, page_size: pageSize, total_rows: redactedRows.length, total_pages: Math.ceil(redactedRows.length / pageSize) };
  }

  renderExport(payload, context = {}) { return this._render(payload, context); }

  createExportArtifact({ owner, tenantId = "", sessionId = "", payload, signal, progress } = {}) {
    const rendered = this._render(payload, { signal, progress });
    const file = this._store({ owner, tenantId, sessionId, filename: rendered.filename, mimeType: rendered.mime, bytes: rendered.bytes, sourceKind: "export" });
    return { artifact: file, format: String(payload?.format || "json").toLowerCase(), page: rendered.page, page_size: rendered.page_size, total_rows: rendered.total_rows, total_pages: rendered.total_pages };
  }

  async exportJob(payload, context = {}) {
    const result = this.createExportArtifact({ owner: context.run?.owner || "", tenantId: context.run?.tenant_id || "", sessionId: context.run?.session_id || "", payload, signal: context.signal, progress: context.progress });
    context.audit?.("export_artifact_created", { artifact_id: result.artifact.id, format: result.format, rows: result.total_rows });
    return { ...result, fixture_only: true };
  }

  close() { if (this.closed) return; this.closed = true; this.db.close(); }
}

export function mediaScope({ principal, sessionId = "" } = {}) {
  const owner = String(principal?.email || principal?.id || "anonymous");
  const tenantId = String(principal?.tenant_id || principal?.tenant || principal?.organization_id || "");
  return { owner, tenantId, sessionId, admin: String(principal?.role || "").toLowerCase() === "admin" };
}

export function mediaContentDisposition(filename) { return contentDisposition(filename); }
