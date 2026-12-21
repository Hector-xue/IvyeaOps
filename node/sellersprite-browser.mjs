import { randomBytes } from "node:crypto";
import { inflateRawSync } from "node:zlib";
import { BusinessStoreError } from "./business-store.mjs";

export const MODES = ["asin", "category", "keyword"];
export const MAX_QUERY_LENGTH = 120;
export const MAX_TEXT_LENGTH = 200_000;
export const MAX_ROWS = 1_000;
export const MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024;
export const MAX_INGEST_BYTES = 2 * 1024 * 1024;
export const PAIRING_TTL_SECONDS = 5 * 60;
export const IMPORT_RATE_WINDOW_SECONDS = 60;
export const IMPORT_RATE_LIMIT = 10;
export const MAX_UPLOAD_BODY_BYTES = MAX_DOWNLOAD_BYTES + 1024 * 1024;
const CONTROL_RE = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g;
const SENSITIVE_FIELD_RE = /(authorization|bearer|cookie|localstorage|sessionstorage|password|secret|token|api[_-]?key)/i;
const SELLERSPRITE_HOST_RE = /(?:^|\.)sellersprite\.com\.?$/i;
const ASIN_RE = /^[A-Z0-9]{10}$/i;
const MODE_HINTS = {
  asin: ["asin", "competitor", "竞品", "竞争对手", "产品对比"],
  category: ["category", "类目", "market analysis", "市场分析", "类目分析"],
  keyword: ["keyword", "关键词", "search volume", "搜索量", "keyword research", "关键词挖掘"],
};
const ZIP_EOCD = 0x06054b50;
const ZIP_CENTRAL = 0x02014b50;
const ZIP_LOCAL = 0x04034b50;
const MAX_ZIP_ENTRIES = 128;
const MAX_ZIP_UNCOMPRESSED = 64 * 1024 * 1024;

export class SellerSpriteError extends Error {
  constructor(code, detail, status = 422) {
    super(detail);
    this.name = "SellerSpriteError";
    this.code = code;
    this.status = status;
    this.detail = detail;
  }
}

function clean(value, limit = MAX_TEXT_LENGTH) {
  return String(value ?? "").replace(CONTROL_RE, "").trim().slice(0, limit);
}

function sensitiveField(key) {
  return SENSITIVE_FIELD_RE.test(String(key || ""));
}

function cleanCell(value, limit = 2_000) {
  if (value === null || value === undefined) return "";
  if (typeof value === "object") return clean(JSON.stringify(value), limit);
  return clean(value, limit);
}

export function validateRequest(mode = "keyword", query, marketplace = "US") {
  const normalizedMode = clean(mode, 20).toLowerCase();
  const normalizedQuery = clean(query, MAX_QUERY_LENGTH);
  const normalizedMarketplace = clean(marketplace || "US", 12).toUpperCase();
  if (!MODES.includes(normalizedMode)) throw new SellerSpriteError("INVALID_MODE", "mode 必须是 asin、category 或 keyword", 400);
  if (!normalizedQuery) throw new SellerSpriteError("EMPTY_QUERY", "查询内容不能为空", 400);
  if (String(query || "").length > MAX_QUERY_LENGTH) throw new SellerSpriteError("QUERY_TOO_LONG", "查询内容太长了", 400);
  if (normalizedMode === "asin" && !ASIN_RE.test(normalizedQuery)) {
    throw new SellerSpriteError("INVALID_ASIN", "ASIN 应为 10 位字母或数字", 400);
  }
  if (!/^[A-Z0-9-]{2,12}$/.test(normalizedMarketplace)) {
    throw new SellerSpriteError("INVALID_MARKETPLACE", "站点代码格式不正确", 400);
  }
  return { mode: normalizedMode, query: normalizedQuery, marketplace: normalizedMarketplace };
}

function sellerSpriteUrl(value) {
  let parsed;
  try { parsed = new URL(String(value || "")); } catch { return false; }
  return parsed.protocol === "https:" && !parsed.username && !parsed.password && !parsed.search && !parsed.hash && SELLERSPRITE_HOST_RE.test(parsed.hostname || "");
}

export function isAllowedBookmarkletOrigin(origin) {
  let parsed;
  try { parsed = new URL(String(origin || "")); } catch { return false; }
  return parsed.protocol === "https:" && !parsed.username && !parsed.password && !parsed.search && !parsed.hash && SELLERSPRITE_HOST_RE.test(parsed.hostname || "");
}

function normalizeRows(tables) {
  if (!Array.isArray(tables)) return [];
  const output = [];
  for (const table of tables) {
    if (!table || typeof table !== "object" || Array.isArray(table)) continue;
    const rawHeaders = Array.isArray(table.headers) ? table.headers : [];
    const headers = rawHeaders.map((item) => clean(item, 100));
    if (headers.some((key) => sensitiveField(key))) throw new SellerSpriteError("SENSITIVE_FIELD", "页面导入不能包含 Cookie、浏览器存储或 token 字段", 422);
    const rawRows = Array.isArray(table.rows) ? table.rows : [];
    if (output.length + rawRows.length > MAX_ROWS) throw new SellerSpriteError("ROWS_TOO_LARGE", "页面导入超过 1000 行限制", 413);
    for (const raw of rawRows) {
      if (output.length >= MAX_ROWS) return output;
      let row = {};
      if (raw && typeof raw === "object" && !Array.isArray(raw)) {
        for (const [key, value] of Object.entries(raw)) {
          const name = clean(key, 100);
          if (!name) continue;
          if (sensitiveField(name)) throw new SellerSpriteError("SENSITIVE_FIELD", "页面导入不能包含 Cookie、浏览器存储或 token 字段", 422);
          row[name] = cleanCell(value);
        }
      } else if (Array.isArray(raw)) {
        raw.forEach((value, index) => {
          const name = headers[index] || `column_${index + 1}`;
          if (sensitiveField(name)) throw new SellerSpriteError("SENSITIVE_FIELD", "页面导入不能包含 Cookie、浏览器存储或 token 字段", 422);
          row[name] = cleanCell(value);
        });
      } else {
        row.text = cleanCell(raw);
      }
      if (Object.values(row).some(Boolean)) output.push(row);
    }
  }
  return output;
}

function rowsFromVisibleText(value) {
  const lines = String(value || "").split(/\r?\n/).map((line) => clean(line, 2_000)).filter(Boolean);
  if (!lines.length) return [];
  const tabular = lines.filter((line) => line.includes("\t")).map((line) => line.split("\t"));
  if (tabular.length >= 2) {
    if (tabular.length - 1 > MAX_ROWS) throw new SellerSpriteError("ROWS_TOO_LARGE", "页面导入超过 1000 行限制", 413);
    const headers = tabular[0];
    if (headers.some((key) => sensitiveField(key))) throw new SellerSpriteError("SENSITIVE_FIELD", "页面导入不能包含 Cookie、浏览器存储或 token 字段", 422);
    return tabular.slice(1).map((cells) => Object.fromEntries(cells.map((cell, index) => [headers[index] || `column_${index + 1}`, cell])));
  }
  const keyValues = {};
  for (const line of lines) {
    const match = line.match(/^([^:：]{1,80})[:：]\s*(.{1,2000})$/);
    if (match) {
      if (sensitiveField(match[1])) throw new SellerSpriteError("SENSITIVE_FIELD", "页面导入不能包含 Cookie、浏览器存储或 token 字段", 422);
      keyValues[clean(match[1], 100)] = clean(match[2], 2_000);
    }
  }
  if (Object.keys(keyValues).length) {
    if (Object.keys(keyValues).length > MAX_ROWS) throw new SellerSpriteError("ROWS_TOO_LARGE", "页面导入超过 1000 行限制", 413);
    return [keyValues];
  }
  if (lines.length > MAX_ROWS) throw new SellerSpriteError("ROWS_TOO_LARGE", "页面导入超过 1000 行限制", 413);
  return lines.map((line) => ({ text: line }));
}

function structuredResult({ mode, query, marketplace, title, url, text, tables, source }) {
  if (String(text || "").length > MAX_TEXT_LENGTH) throw new SellerSpriteError("TEXT_TOO_LARGE", "页面可见文本超过 200000 字符限制", 413);
  const visibleText = clean(text, MAX_TEXT_LENGTH);
  if (!visibleText) throw new SellerSpriteError("DOM_EMPTY", "当前 SellerSprite 页面没有可见内容", 422);
  const rows = normalizeRows(tables);
  const normalizedRows = rows.length ? rows : rowsFromVisibleText(visibleText);
  if (!normalizedRows.length) throw new SellerSpriteError("DOM_EMPTY", "当前页面没有可解析的可见数据", 422);
  const haystack = `${title}\n${visibleText}`.toLowerCase();
  if (["visible_dom", "bookmarklet"].includes(source) && !MODE_HINTS[mode].some((hint) => haystack.includes(hint.toLowerCase()))) {
    const labels = { asin: "ASIN 竞品", category: "类目市场", keyword: "关键词" };
    throw new SellerSpriteError("DOM_MISMATCH", `当前 SellerSprite 页面不像${labels[mode]}结果页；请先在浏览器中打开对应结果。`, 422);
  }
  return {
    mode, query, marketplace, source,
    page: { title: clean(title, 500), url: clean(url, 2_000) },
    rows: normalizedRows.slice(0, MAX_ROWS),
    row_count: Math.min(normalizedRows.length, MAX_ROWS),
    text: visibleText,
  };
}

export function parseVisibleSnapshot(snapshot, mode, query, marketplace = "US", { source = "visible_dom" } = {}) {
  const request = validateRequest(mode, query, marketplace);
  if (!snapshot || typeof snapshot !== "object" || Array.isArray(snapshot)) throw new SellerSpriteError("DOM_INVALID", "浏览器没有返回可解析的页面快照", 422);
  const allowed = new Set(["title", "url", "text", "tables"]);
  if (Object.keys(snapshot).some((key) => !allowed.has(key))) {
    throw new SellerSpriteError("DOM_INVALID", "页面导入只接受标题、地址、可见文本和表格", 422);
  }
  if (snapshot.title !== undefined && typeof snapshot.title !== "string") throw new SellerSpriteError("DOM_INVALID", "页面标题格式不正确", 422);
  if (snapshot.url !== undefined && typeof snapshot.url !== "string") throw new SellerSpriteError("DOM_INVALID", "页面地址格式不正确", 422);
  if (snapshot.text !== undefined && typeof snapshot.text !== "string") throw new SellerSpriteError("DOM_INVALID", "页面可见文本格式不正确", 422);
  if (snapshot.tables !== undefined && !Array.isArray(snapshot.tables)) throw new SellerSpriteError("DOM_INVALID", "页面表格格式不正确", 422);
  const url = clean(snapshot.url, 2_000);
  if (!sellerSpriteUrl(url)) throw new SellerSpriteError("NOT_SELLERSPRITE", "当前页面不是 SellerSprite，请先打开 SellerSprite 页面", 422);
  return structuredResult({ ...request, title: clean(snapshot.title, 500), url, text: snapshot.text, tables: snapshot.tables, source });
}

function parseCsv(data) {
  const source = Buffer.from(data).toString("utf8").replace(/^\uFEFF/, "");
  const rows = [];
  let current = "";
  let row = [];
  let quoted = false;
  for (let index = 0; index <= source.length; index += 1) {
    const char = source[index] || "\n";
    if (quoted) {
      if (char === '"' && source[index + 1] === '"') { current += '"'; index += 1; }
      else if (char === '"') quoted = false;
      else current += char;
      continue;
    }
    if (char === '"' && current === "") { quoted = true; continue; }
    if (char === ",") { row.push(current); current = ""; continue; }
    if (char === "\n") {
      if (row.length || current) row.push(current);
      if (row.length) rows.push(row.map((item) => clean(item, 2_000)));
      row = []; current = ""; continue;
    }
    if (char === "\r") continue;
    current += char;
  }
  if (quoted) throw new SellerSpriteError("EXPORT_INVALID", "CSV 引号不完整，无法读取", 422);
  if (!rows.length || !rows[0].length || !rows[0].some(Boolean)) throw new SellerSpriteError("EXPORT_INVALID", "CSV 没有表头，无法识别导出数据", 422);
  const headers = rows[0].map((item, index) => item || `column_${index + 1}`);
  if (headers.some((key) => sensitiveField(key))) throw new SellerSpriteError("SENSITIVE_FIELD", "导入文件不能包含 Cookie、浏览器存储或 token 字段", 422);
  if (rows.length - 1 > MAX_ROWS) throw new SellerSpriteError("ROWS_TOO_LARGE", "导入文件超过 1000 行限制", 413);
  const output = [];
  for (const values of rows.slice(1)) {
    const object = {};
    headers.forEach((key, index) => { object[key] = values[index] || ""; });
    if (Object.values(object).some(Boolean)) output.push(object);
  }
  return { title: "SellerSprite export", rows: output };
}

function xmlText(value) {
  return String(value || "")
    .replace(/<[^>]*>/g, "")
    .replaceAll("&amp;", "&").replaceAll("&lt;", "<").replaceAll("&gt;", ">")
    .replaceAll("&quot;", '"').replaceAll("&apos;", "'")
    .replace(/&#(\d+);/g, (_match, code) => String.fromCodePoint(Number(code)))
    .replace(/&#x([0-9a-f]+);/gi, (_match, code) => String.fromCodePoint(Number.parseInt(code, 16)));
}

function zipEntries(data) {
  const buffer = Buffer.from(data);
  const start = Math.max(0, buffer.length - 65_557);
  let eocd = -1;
  for (let index = buffer.length - 22; index >= start; index -= 1) {
    if (buffer.readUInt32LE(index) === ZIP_EOCD) { eocd = index; break; }
  }
  if (eocd < 0) throw new SellerSpriteError("EXPORT_INVALID", "XLSX 不是有效的 ZIP 工作簿", 422);
  const count = buffer.readUInt16LE(eocd + 10);
  const directorySize = buffer.readUInt32LE(eocd + 12);
  const directoryOffset = buffer.readUInt32LE(eocd + 16);
  if (count > MAX_ZIP_ENTRIES || directoryOffset + directorySize > buffer.length) throw new SellerSpriteError("EXPORT_INVALID", "XLSX 目录不安全", 422);
  const output = new Map();
  let offset = directoryOffset;
  let total = 0;
  for (let index = 0; index < count; index += 1) {
    if (offset + 46 > buffer.length || buffer.readUInt32LE(offset) !== ZIP_CENTRAL) throw new SellerSpriteError("EXPORT_INVALID", "XLSX 目录损坏", 422);
    const method = buffer.readUInt16LE(offset + 10);
    const compressedSize = buffer.readUInt32LE(offset + 20);
    const uncompressedSize = buffer.readUInt32LE(offset + 24);
    const nameLength = buffer.readUInt16LE(offset + 28);
    const extraLength = buffer.readUInt16LE(offset + 30);
    const commentLength = buffer.readUInt16LE(offset + 32);
    const localOffset = buffer.readUInt32LE(offset + 42);
    const name = buffer.subarray(offset + 46, offset + 46 + nameLength).toString("utf8");
    offset += 46 + nameLength + extraLength + commentLength;
    if (name.includes("..") || name.startsWith("/") || name.length > 500) throw new SellerSpriteError("EXPORT_INVALID", "XLSX 路径不安全", 422);
    total += uncompressedSize;
    if (total > MAX_ZIP_UNCOMPRESSED) throw new SellerSpriteError("EXPORT_TOO_LARGE", "XLSX 解压内容超过限制", 413);
    if (localOffset + 30 > buffer.length || buffer.readUInt32LE(localOffset) !== ZIP_LOCAL) throw new SellerSpriteError("EXPORT_INVALID", "XLSX 数据损坏", 422);
    const localNameLength = buffer.readUInt16LE(localOffset + 26);
    const localExtraLength = buffer.readUInt16LE(localOffset + 28);
    const dataStart = localOffset + 30 + localNameLength + localExtraLength;
    const compressed = buffer.subarray(dataStart, dataStart + compressedSize);
    let content;
    try { content = method === 0 ? compressed : method === 8 ? inflateRawSync(compressed) : null; } catch { content = null; }
    if (!content || content.length > MAX_ZIP_UNCOMPRESSED) throw new SellerSpriteError("EXPORT_INVALID", "XLSX 压缩数据无法读取", 422);
    output.set(name, content);
  }
  return output;
}

function parseXlsx(data) {
  const files = zipEntries(data);
  const sheetName = [...files.keys()].find((name) => /^xl\/worksheets\/sheet\d+\.xml$/i.test(name));
  if (!sheetName) throw new SellerSpriteError("EXPORT_INVALID", "XLSX 没有工作表", 422);
  const shared = [];
  const sharedData = files.get("xl/sharedStrings.xml");
  if (sharedData) {
    const xml = sharedData.toString("utf8");
    for (const match of xml.matchAll(/<si\b[^>]*>([\s\S]*?)<\/si>/gi)) shared.push(xmlText(match[1]));
  }
  const sheet = files.get(sheetName).toString("utf8");
  const rows = [];
  for (const rowMatch of sheet.matchAll(/<row\b[^>]*>([\s\S]*?)<\/row>/gi)) {
    const values = {};
    for (const cellMatch of rowMatch[1].matchAll(/<c\b([^>]*)>([\s\S]*?)<\/c>/gi)) {
      const attrs = cellMatch[1];
      const ref = attrs.match(/\br="([A-Z]+)\d+"/i)?.[1] || "";
      if (!ref) continue;
      let column = 0;
      for (const character of ref.toUpperCase()) column = column * 26 + character.charCodeAt(0) - 64;
      const type = attrs.match(/\bt="([^"]+)"/i)?.[1] || "";
      const inner = cellMatch[2];
      const inline = inner.match(/<is\b[^>]*>([\s\S]*?)<\/is>/i);
      const valueMatch = inner.match(/<v\b[^>]*>([\s\S]*?)<\/v>/i);
      let value = inline ? xmlText(inline[1]) : valueMatch ? xmlText(valueMatch[1]) : "";
      if (type === "s") value = shared[Number(value)] || "";
      if (type === "inlineStr" && inline) value = xmlText(inline[1]);
      values[column] = clean(value, 2_000);
    }
    if (Object.keys(values).length) rows.push(values);
    if (rows.length > MAX_ROWS + 1) throw new SellerSpriteError("ROWS_TOO_LARGE", "导入文件超过 1000 行限制", 413);
  }
  if (!rows.length) throw new SellerSpriteError("EXPORT_EMPTY", "XLSX 导出文件没有数据行", 422);
  const maxColumn = Math.max(...rows.map((row) => Math.max(...Object.keys(row).map(Number), 1)));
  const headers = Array.from({ length: maxColumn }, (_item, index) => rows[0][index + 1] || `column_${index + 1}`);
  if (headers.some((key) => sensitiveField(key))) throw new SellerSpriteError("SENSITIVE_FIELD", "导入文件不能包含 Cookie、浏览器存储或 token 字段", 422);
  const output = rows.slice(1, MAX_ROWS + 1).map((row) => Object.fromEntries(headers.map((key, index) => [key, row[index + 1] || ""])));
  return { title: "SellerSprite export", rows: output.filter((row) => Object.values(row).some(Boolean)) };
}

export function validateExportName(filename) {
  const name = clean(filename, 255);
  if (!name || name !== name.split(/[\\/]/).at(-1) || name === "." || name === "..") {
    throw new SellerSpriteError("INVALID_DOWNLOAD_PATH", "只能填写导出文件名，不能带目录", 400);
  }
  if (!/\.(csv|json|xlsx)$/i.test(name)) throw new SellerSpriteError("UNSUPPORTED_DOWNLOAD", "只支持 CSV、JSON 或 XLSX 导出文件", 415);
  return name;
}

function rowsFromJson(value) {
  let payload;
  try { payload = JSON.parse(Buffer.from(value).toString("utf8")); } catch { throw new SellerSpriteError("EXPORT_INVALID", "JSON 导出文件无法读取或格式不正确", 422); }
  const records = payload && typeof payload === "object" && !Array.isArray(payload)
    ? payload.rows ?? payload.data ?? payload.items ?? payload
    : payload;
  const list = Array.isArray(records) ? records : [records];
  if (!list.length || !list[0] || typeof list[0] !== "object") throw new SellerSpriteError("EXPORT_INVALID", "JSON 导出中没有表格行", 422);
  if (list.length > MAX_ROWS) throw new SellerSpriteError("ROWS_TOO_LARGE", "导入文件超过 1000 行限制", 413);
  const rows = [];
  for (const item of list) {
    const row = {};
    if (item && typeof item === "object" && !Array.isArray(item)) {
      for (const [key, raw] of Object.entries(item)) {
        if (sensitiveField(key)) throw new SellerSpriteError("SENSITIVE_FIELD", "导入文件不能包含 Cookie、浏览器存储或 token 字段", 422);
        row[clean(key, 100)] = cleanCell(raw);
      }
    } else row.text = cleanCell(item);
    if (Object.values(row).some(Boolean)) rows.push(row);
  }
  return { title: clean(payload?.title || payload?.name || "SellerSprite export", 500), rows };
}

export function parseExportBytes(filename, data, mode, query, marketplace = "US") {
  const request = validateRequest(mode, query, marketplace);
  const name = validateExportName(filename);
  const bytes = Buffer.from(data || []);
  if (bytes.length > MAX_DOWNLOAD_BYTES) throw new SellerSpriteError("EXPORT_TOO_LARGE", "导出文件超过 20 MB，已拒绝读取", 413);
  if (!bytes.length) throw new SellerSpriteError("EXPORT_EMPTY", "导出文件为空", 422);
  let parsed;
  if (/\.csv$/i.test(name)) parsed = parseCsv(bytes);
  else if (/\.json$/i.test(name)) parsed = rowsFromJson(bytes);
  else parsed = parseXlsx(bytes);
  if (!parsed.rows.length) throw new SellerSpriteError("EXPORT_EMPTY", "导出文件没有可解析的数据行", 422);
  return {
    ...request,
    source: "upload",
    page: { title: parsed.title || "SellerSprite export", url: "" },
    rows: parsed.rows.slice(0, MAX_ROWS),
    row_count: Math.min(parsed.rows.length, MAX_ROWS),
    text: "",
    filename: name,
  };
}

export function parseMultipartBody(raw, contentType) {
  const match = String(contentType || "").match(/^multipart\/form-data\s*;\s*boundary=(?:"([^"]+)"|([^;]+))/i);
  if (!match) throw new SellerSpriteError("IMPORT_INVALID", "upload 必须使用 multipart/form-data", 422);
  const boundary = Buffer.from(`--${(match[1] || match[2] || "").trim()}`);
  const body = Buffer.from(raw || []);
  if (body.length > MAX_UPLOAD_BODY_BYTES) throw new SellerSpriteError("EXPORT_TOO_LARGE", "上传请求超过 20 MB 限制", 413);
  const parts = [];
  let cursor = 0;
  while (cursor < body.length) {
    const start = body.indexOf(boundary, cursor);
    if (start < 0) break;
    const contentStart = start + boundary.length;
    if (body.subarray(contentStart, contentStart + 2).toString() === "--") break;
    const headerStart = contentStart + (body.subarray(contentStart, contentStart + 2).toString() === "\r\n" ? 2 : 0);
    const headerEnd = body.indexOf(Buffer.from("\r\n\r\n"), headerStart);
    if (headerEnd < 0) throw new SellerSpriteError("IMPORT_INVALID", "multipart 字段格式不正确", 422);
    const headerText = body.subarray(headerStart, headerEnd).toString("latin1");
    const dataStart = headerEnd + 4;
    const dataEnd = body.indexOf(boundary, dataStart);
    if (dataEnd < 0) throw new SellerSpriteError("IMPORT_INVALID", "multipart 文件边界不正确", 422);
    const contentEnd = Math.max(dataStart, dataEnd - 2);
    const disposition = headerText.match(/content-disposition:\s*form-data;\s*([^\r\n]+)/i)?.[1] || "";
    const name = disposition.match(/(?:^|;)\s*name="([^"]*)"/i)?.[1] || "";
    const filename = disposition.match(/(?:^|;)\s*filename="([^"]*)"/i)?.[1] || "";
    if (!name) throw new SellerSpriteError("IMPORT_INVALID", "multipart 字段缺少 name", 422);
    parts.push({ name, filename, data: body.subarray(dataStart, contentEnd) });
    cursor = dataEnd;
  }
  const fields = {};
  let file = null;
  for (const part of parts) {
    if (part.name === "file") file = part;
    else if (["mode", "query", "marketplace"].includes(part.name)) fields[part.name] = part.data.toString("utf8");
    else throw new SellerSpriteError("IMPORT_INVALID", "upload 只接受 mode、query、marketplace 和 file", 422);
  }
  if (!file || !file.filename) throw new SellerSpriteError("IMPORT_INVALID", "upload 缺少 file", 422);
  return { fields, file };
}

export function createPairing(store, { owner, email, sessionId, mode, query, marketplace, deviceLabel }) {
  const request = validateRequest(mode, query, marketplace);
  const token = randomBytes(32).toString("base64url");
  const pairingCode = randomBytes(4).toString("hex").toUpperCase();
  const expiresAt = Date.now() + PAIRING_TTL_SECONDS * 1000;
  return store.createPairing({ ...request, owner, ownerEmail: email, sessionId, deviceLabel: clean(deviceLabel || "浏览器", 80) || "浏览器", token, pairingCode, expiresAt });
}

function businessError(error) {
  if (error instanceof SellerSpriteError) return error;
  if (error instanceof BusinessStoreError) return new SellerSpriteError(error.code, error.message, error.status);
  return new SellerSpriteError("IMPORT_FAILED", "SellerSprite 导入失败", 503);
}

export function ingestBookmarklet(store, { pairingToken, snapshot, origin }) {
  if (!isAllowedBookmarkletOrigin(origin)) throw new SellerSpriteError("ORIGIN_NOT_ALLOWED", "只接受来自 HTTPS SellerSprite 页面的一次性导入", 403);
  const pairing = store.pairingForToken(pairingToken);
  if (store.countImports(pairing.owner, pairing.session_id) >= IMPORT_RATE_LIMIT) throw new SellerSpriteError("IMPORT_RATE_LIMIT", "导入过于频繁，请稍后再试", 429);
  const result = parseVisibleSnapshot(snapshot, pairing.mode, pairing.query, pairing.marketplace, { source: "bookmarklet" });
  try {
    const stored = store.storePairImport({ pairingId: pairing.id, owner: pairing.owner, ownerEmail: pairing.owner_email, sessionId: pairing.session_id, result });
    store.audit({ owner: pairing.owner, sessionId: pairing.session_id, action: "sellersprite_import", target: stored.import_id, detail: { source: "bookmarklet", mode: stored.mode, marketplace: stored.marketplace, row_count: stored.row_count, page_url: stored.page.url } });
    return { ...result, ...stored, text: result.text || "", source: "bookmarklet" };
  } catch (error) { throw businessError(error); }
}

export function persistUpload(store, { owner, email, sessionId, result }) {
  if (store.countImports(owner, sessionId) >= IMPORT_RATE_LIMIT) throw new SellerSpriteError("IMPORT_RATE_LIMIT", "导入过于频繁，请稍后再试", 429);
  try {
    const stored = store.storeImport({ owner, ownerEmail: email, sessionId, result, filename: result.filename || "" });
    store.audit({ owner, sessionId, action: "sellersprite_import", target: stored.import_id, detail: { source: "upload", mode: stored.mode, marketplace: stored.marketplace, row_count: stored.row_count, page_url: "" } });
    return { ...result, ...stored, source: "upload" };
  } catch (error) { throw businessError(error); }
}

export function status(enabled) {
  return {
    enabled: Boolean(enabled), platform: "Darwin", supported_platform: "Darwin", central_service: true,
    bookmarklet_supported: true, upload_supported: true, manual_trigger_only: true, read_only: true,
    loopback_only: false, local_helper_legacy: false, local_helper_loopback_only: true,
    credential_access: false, network_api: false, pairing_ttl_seconds: PAIRING_TTL_SECONDS,
    downloads_scope: "浏览器端主动选择文件（服务器不读取远程电脑 Downloads）",
  };
}

export function uploadBodyLimit() { return MAX_UPLOAD_BODY_BYTES; }

export function normalizeError(error) { return businessError(error); }
