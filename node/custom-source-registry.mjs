import { getSetting, decrypt, encrypt, saveSettings } from "./config.mjs";
import { resolveDataDir } from "./sqlite.mjs";

export const PREFIX = "custom:";
export const SETTING_KEY = "custom_data_sources";
export const SURFACES = Object.freeze(["home", "market", "playbook"]);
export const TRANSPORTS = Object.freeze(["http", "sse"]);
export const AUTH_MODES = Object.freeze(["auto", "none", "query", "header", "bearer", "oauth"]);
export const CAPABILITIES = Object.freeze([
  "keyword_pipeline",
  "asin_pipeline",
  "home_asin_pulse",
  "home_keyword_pulse",
  "home_keyword_extends",
  "home_keyword_purchase_evidence",
  "home_category",
  "home_market_metrics",
  "home_keyword_trend_series",
  "home_product_trend_series",
  "home_market_sales_series",
]);
export const CAPABILITY_LABELS = Object.freeze({
  keyword_pipeline: "关键词采集",
  asin_pipeline: "ASIN 采集",
  home_asin_pulse: "ASIN 监控卡片",
  home_keyword_pulse: "关键词监控卡片",
  home_keyword_extends: "拓展词",
  home_keyword_purchase_evidence: "关键词购买佐证",
  home_category: "类目大盘",
  home_market_metrics: "大盘指标",
  home_keyword_trend_series: "关键词趋势",
  home_product_trend_series: "ASIN 销量趋势",
  home_market_sales_series: "市场销量走势",
});
export const SURFACE_REQUIRES = Object.freeze({
  home: ["home_asin_pulse"],
  market: ["keyword_pipeline"],
  playbook: ["keyword_pipeline"],
});

const SLUG_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/;

export class RegistryError extends Error {
  constructor(detail, status = 400) {
    super(detail);
    this.name = "RegistryError";
    this.status = status;
    this.detail = detail;
  }
}

function text(value) {
  return value === null || value === undefined ? "" : String(value);
}

export function stripPrefix(value) {
  const item = text(value).trim();
  return item.startsWith(PREFIX) ? item.slice(PREFIX.length) : item;
}

export function fullId(slug) {
  return `${PREFIX}${slug}`;
}

export function capLabel(capability) {
  return CAPABILITY_LABELS[capability] || capability;
}

function deriveSurfaces(capabilities) {
  return SURFACES.filter((surface) => (SURFACE_REQUIRES[surface] || []).every((capability) => (
    Object.hasOwn(capabilities, capability)
  )));
}

function cryptSecrets(item, fn, options) {
  const result = { ...item };
  const auth = item.auth && typeof item.auth === "object" && !Array.isArray(item.auth)
    ? { ...item.auth } : {};
  if (typeof auth.value === "string") auth.value = fn(auth.value, options);
  result.auth = auth;
  if (item.headers && typeof item.headers === "object" && !Array.isArray(item.headers)) {
    result.headers = Object.fromEntries(Object.entries(item.headers).map(([key, value]) => [
      key, typeof value === "string" ? fn(value, options) : value,
    ]));
  }
  return result;
}

function readRaw(dataDir) {
  const stored = getSetting(SETTING_KEY, { dataDir });
  let parsed = stored;
  if (typeof stored === "string") {
    if (!stored.trim()) return [];
    try { parsed = JSON.parse(stored); } catch { return []; }
  }
  if (!Array.isArray(parsed)) return [];
  return parsed
    .filter((item) => item && typeof item === "object" && !Array.isArray(item))
    .map((item) => cryptSecrets(item, decrypt, { dataDir }));
}

function writeRaw(sources, dataDir) {
  const onDisk = sources.map((item) => cryptSecrets(item, encrypt, { dataDir }));
  // saveSettings owns the known-key filter and hub_settings.json.tmp -> rename
  // boundary. Nested credentials are already encrypted before entering it.
  saveSettings({ [SETTING_KEY]: JSON.stringify(onDisk) }, { dataDir });
}

function restoreSecrets(incoming, previous) {
  const result = { ...incoming };
  if (!previous) return result;
  const auth = result.auth && typeof result.auth === "object" && !Array.isArray(result.auth)
    ? { ...result.auth } : {};
  if (!text(auth.value).trim()) auth.value = text(previous.auth?.value);
  result.auth = auth;
  const headers = result.headers && typeof result.headers === "object" && !Array.isArray(result.headers)
    ? { ...result.headers } : {};
  const oldHeaders = previous.headers && typeof previous.headers === "object" ? previous.headers : {};
  for (const [key, value] of Object.entries(headers)) {
    if (!text(value).trim() && text(oldHeaders[key]).trim()) headers[key] = oldHeaders[key];
  }
  result.headers = headers;
  return result;
}

function requireValue(condition, detail) {
  if (!condition) throw new RegistryError(detail);
}

function cleanCapability(name, raw) {
  requireValue(raw && typeof raw === "object" && !Array.isArray(raw), `「${capLabel(name)}」的配置必须是对象`);
  const spec = { ...raw };
  if (name === "keyword_pipeline" || name === "asin_pipeline") {
    requireValue(Array.isArray(spec.steps) && spec.steps.length, `「${capLabel(name)}」至少要配 1 个采集步骤`);
    const steps = spec.steps.map((step, index) => {
      requireValue(step && typeof step === "object" && !Array.isArray(step), `「${capLabel(name)}」第 ${index + 1} 步必须是对象`);
      const tool = text(step.tool).trim();
      requireValue(tool, `「${capLabel(name)}」第 ${index + 1} 步没填工具名`);
      return {
        label: text(step.label || tool).trim(),
        tool,
        args: step.args && typeof step.args === "object" && !Array.isArray(step.args) ? step.args : {},
      };
    });
    return { steps };
  }
  const tool = text(spec.tool).trim();
  requireValue(tool, `「${capLabel(name)}」没填工具名`);
  const output = {
    tool,
    args: spec.args && typeof spec.args === "object" && !Array.isArray(spec.args) ? spec.args : {},
  };
  for (const key of ["record", "rows", "fields", "row_fields", "extra_tool", "extra_args", "summary_fields", "also", "totals"]) {
    if (spec[key] !== undefined && spec[key] !== null && spec[key] !== "" && !(typeof spec[key] === "object" && !Object.keys(spec[key]).length)) {
      output[key] = spec[key];
    }
  }
  return output;
}

export function validate(source) {
  requireValue(source && typeof source === "object" && !Array.isArray(source), "配置必须是对象");
  const slug = stripPrefix(text(source.id).trim().toLowerCase());
  requireValue(SLUG_RE.test(slug), "标识 id 只能用小写字母、数字、下划线和短横线，1-32 位");
  const name = text(source.name).trim() || slug;
  const transport = text(source.transport || "http").trim().toLowerCase();
  requireValue(TRANSPORTS.includes(transport), `transport 只支持 ${TRANSPORTS.join("/")}`);
  const url = text(source.url).trim();
  let parsed;
  try { parsed = new URL(url); } catch { parsed = null; }
  requireValue(parsed && (parsed.protocol === "http:" || parsed.protocol === "https:"), "MCP 端点要填完整地址，以 https:// 开头");
  const inputAuth = source.auth && typeof source.auth === "object" && !Array.isArray(source.auth)
    ? source.auth : {};
  const mode = text(inputAuth.mode || "auto").trim().toLowerCase();
  requireValue(AUTH_MODES.includes(mode), "鉴权方式不认识");
  const authName = text(inputAuth.name).trim();
  if (mode === "query") requireValue(authName, "URL 参数鉴权要填参数名（如 key）");
  if (mode === "header") requireValue(authName, "Header 鉴权要填 Header 名");
  if (mode === "oauth") requireValue(parsed.protocol === "https:", "登录授权（OAuth）只支持 https 端点");

  const headers = source.headers && typeof source.headers === "object" && !Array.isArray(source.headers)
    ? Object.fromEntries(Object.entries(source.headers)
      .map(([key, value]) => [text(key).trim(), text(value)])
      .filter(([key]) => key)) : {};
  const inputCapabilities = source.capabilities && typeof source.capabilities === "object" && !Array.isArray(source.capabilities)
    ? source.capabilities : {};
  const capabilities = {};
  for (const [capability, spec] of Object.entries(inputCapabilities)) {
    if (!CAPABILITIES.includes(capability) || !spec) continue;
    capabilities[capability] = cleanCapability(capability, spec);
  }
  let timeout;
  try { timeout = source.timeout ? Number(source.timeout) : 40; } catch { timeout = 40; }
  if (!Number.isFinite(timeout)) timeout = 40;
  return {
    id: slug,
    name,
    enabled: source.enabled !== false,
    transport,
    url,
    auth: { mode, name: authName, value: text(inputAuth.value) },
    headers,
    handshake: source.handshake !== false,
    envelope: text(source.envelope).trim(),
    timeout: Math.max(5, Math.min(timeout, 300)),
    surfaces: deriveSurfaces(capabilities),
    capabilities,
    note: text(source.note).trim(),
  };
}

export function redact(source) {
  const result = { ...source };
  const auth = source.auth && typeof source.auth === "object" ? { ...source.auth } : {};
  result.auth = { ...auth, value: "", value_set: Boolean(text(auth.value).trim()) };
  const headers = source.headers && typeof source.headers === "object" && !Array.isArray(source.headers)
    ? source.headers : {};
  result.headers = Object.fromEntries(Object.keys(headers).map((key) => [key, ""]));
  result.headers_set = Object.keys(headers).filter((key) => Boolean(text(headers[key]).trim())).sort();
  return result;
}

export function list({ dataDir = resolveDataDir() } = {}) {
  return readRaw(dataDir).map((source) => redact(source));
}

export function get(sourceId, { dataDir = resolveDataDir(), includeDisabled = false } = {}) {
  const slug = stripPrefix(sourceId);
  return readRaw(dataDir).find((source) => source.id === slug && (includeDisabled || source.enabled !== false)) || null;
}

export function hydrate(source, { dataDir = resolveDataDir() } = {}) {
  const slug = stripPrefix(text(source?.id).trim().toLowerCase());
  const previous = readRaw(dataDir).find((item) => item.id === slug) || null;
  return validate(restoreSecrets({ ...(source || {}) }, previous));
}

export function save(source, { dataDir = resolveDataDir() } = {}) {
  const slug = stripPrefix(text(source?.id).trim().toLowerCase());
  const previous = readRaw(dataDir).find((item) => item.id === slug) || null;
  const cleaned = validate(restoreSecrets({ ...(source || {}) }, previous));
  const sources = readRaw(dataDir).filter((item) => item.id !== cleaned.id);
  sources.push(cleaned);
  sources.sort((a, b) => text(a.name || a.id).localeCompare(text(b.name || b.id)));
  writeRaw(sources, dataDir);
  return redact(cleaned);
}

export function remove(sourceId, { dataDir = resolveDataDir() } = {}) {
  const slug = stripPrefix(sourceId);
  const sources = readRaw(dataDir);
  const kept = sources.filter((source) => source.id !== slug);
  if (kept.length === sources.length) return false;
  writeRaw(kept, dataDir);
  return true;
}
