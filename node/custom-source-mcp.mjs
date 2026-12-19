import { oauthAccessToken } from "./mcp-oauth.mjs";

const ACCEPT = "application/json, text/event-stream";
const META_KEYS = new Set([
  "doc", "code", "message", "msg", "success", "status", "total", "count", "page", "size", "pages",
  "errno", "error_code", "request_id", "requestid", "traceid", "trace_id", "timestamp", "cost", "state",
]);
const DATA_KEYS = ["data", "items", "results", "list", "rows", "records", "top100_products", "analysis_results"];
const NON_DATA_MARKERS = [
  "please specify", "please provide", "not found", "no data", "invalid", "unauthorized", "forbidden",
  "quota", "rate limit", "请指定", "请提供", "未找到", "无数据", "无效", "未授权", "额度",
];

export class CustomSourceError extends Error {
  constructor(detail) {
    super(detail);
    this.name = "CustomSourceError";
  }
}

function text(value) {
  return value === null || value === undefined ? "" : String(value);
}

function timeoutSignal(seconds) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), Math.max(1, Number(seconds) || 40) * 1000);
  return { signal: controller.signal, clear: () => clearTimeout(timer) };
}

function endpoint(config) {
  const url = new URL(text(config.url));
  const auth = config.auth && typeof config.auth === "object" ? config.auth : {};
  if (["query", "auto"].includes(text(auth.mode)) && text(auth.value)) {
    url.searchParams.set(text(auth.name || "key"), text(auth.value));
  }
  return url;
}

function headers(config) {
  const out = { "content-type": "application/json", accept: ACCEPT };
  const configured = config.headers && typeof config.headers === "object" ? config.headers : {};
  for (const [key, value] of Object.entries(configured)) if (text(value).trim()) out[key] = text(value);
  const auth = config.auth && typeof config.auth === "object" ? config.auth : {};
  const value = text(auth.value);
  if (value && auth.mode === "header") out[text(auth.name || "Authorization")] = value;
  if (value && auth.mode === "bearer") out.authorization = `Bearer ${value}`;
  return out;
}

export function parseBody(raw) {
  const source = text(raw);
  for (const line of source.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed.startsWith("data:")) continue;
    const value = trimmed.slice(5).trim();
    if (!value || value === "[DONE]") continue;
    try {
      const parsed = JSON.parse(value);
      if (parsed && typeof parsed === "object") return parsed;
    } catch {
      // An SSE stream can contain a non-JSON frame before the JSON-RPC frame.
    }
  }
  try {
    const parsed = JSON.parse(source);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

function isNonDataText(value) {
  const low = text(value).trim().toLowerCase();
  return Boolean(low) && low.length <= 400 && NON_DATA_MARKERS.some((marker) => low.includes(marker));
}

export function unwrap(payload, envelope = "") {
  let node = payload;
  if (envelope) {
    for (const part of envelope.split(".")) {
      const key = part.trim();
      if (!key) continue;
      if (node && typeof node === "object" && !Array.isArray(node)) node = node[key];
      else if (Array.isArray(node) && /^\d+$/.test(key)) node = node[Number(key)];
      else return null;
    }
    return node;
  }
  if (node && typeof node === "object" && !Array.isArray(node) && Object.hasOwn(node, "data")) {
    const others = Object.keys(node).filter((key) => key !== "data");
    if (others.every((key) => META_KEYS.has(key.toLowerCase()))) return node.data;
  }
  return node;
}

function resolveSingle(node, path) {
  if (!path) return undefined;
  let current = node;
  for (const rawPart of path.split(".")) {
    const match = /^(.*)\[(\d+)\]$/.exec(rawPart.trim());
    const part = match ? match[1] : rawPart.trim();
    if (part) {
      if (!current || typeof current !== "object" || Array.isArray(current)) return undefined;
      current = current[part];
    }
    if (match) current = Array.isArray(current) ? current[Number(match[2])] : undefined;
  }
  return current;
}

export function resolvePath(node, path) {
  for (const candidate of text(path).split("||")) {
    const value = resolveSingle(node, candidate.trim());
    if (value !== undefined && value !== null && value !== "") return value;
  }
  return undefined;
}

export function rows(payload, envelope = "") {
  const node = unwrap(payload, envelope);
  if (Array.isArray(node)) return node.filter((item) => item && typeof item === "object" && !Array.isArray(item));
  if (!node || typeof node !== "object") return [];
  for (const key of DATA_KEYS) {
    if (Array.isArray(node[key])) return node[key].filter((item) => item && typeof item === "object");
  }
  for (const value of Object.values(node)) {
    if (Array.isArray(value)) return value.filter((item) => item && typeof item === "object");
  }
  return Object.keys(node).length ? [node] : [];
}

export function record(payload, envelope = "") {
  const node = unwrap(payload, envelope);
  if (Array.isArray(node)) return node.find((item) => item && typeof item === "object") || {};
  if (!node || typeof node !== "object") return {};
  for (const key of DATA_KEYS) {
    if (node[key] && typeof node[key] === "object" && !Array.isArray(node[key])) return node[key];
    if (Array.isArray(node[key])) return node[key].find((item) => item && typeof item === "object") || {};
  }
  return node;
}

function renderArgs(value, variables) {
  if (Array.isArray(value)) return value.map((item) => renderArgs(item, variables));
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, renderArgs(item, variables)]));
  if (typeof value !== "string") return value;
  const exact = /^\{(\w+)\}$/.exec(value.trim());
  if (exact) return variables[exact[1]];
  return value.replace(/\{(\w+)\}/g, (_match, key) => text(variables[key]));
}

function todayVariables(extra = {}) {
  const now = new Date();
  const month = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 0));
  const monthValue = `${month.getUTCFullYear()}${String(month.getUTCMonth() + 1).padStart(2, "0")}`;
  return {
    month: monthValue,
    month_dash: `${monthValue.slice(0, 4)}-${monthValue.slice(4)}`,
    month_first: `${monthValue.slice(0, 4)}-${monthValue.slice(4)}-01`,
    today: now.toISOString().slice(0, 10),
    ...extra,
  };
}

async function rpc(state, method, params) {
  const id = ++state.sequence;
  const signal = timeoutSignal(state.timeout);
  const requestHeaders = { ...headers(state.config) };
  if (state.sessionId) requestHeaders["mcp-session-id"] = state.sessionId;
  try {
    const response = await fetch(endpoint(state.config), {
      method: "POST",
      headers: requestHeaders,
      body: JSON.stringify({ jsonrpc: "2.0", id, method, params }),
      signal: signal.signal,
      redirect: "error",
    });
    const bodyText = await response.text();
    if (response.status === 429) throw new CustomSourceError(`HTTP 429：${bodyText.slice(0, 160)}`);
    if (!response.ok) throw new CustomSourceError(`HTTP ${response.status}：${bodyText.slice(0, 200)}`);
    const body = parseBody(bodyText);
    if (!body || typeof body !== "object" || !Object.keys(body).length) throw new CustomSourceError(`无法解析响应（前 200 字：${bodyText.slice(0, 200)}）`);
    if (body.error) {
      const message = body.error && typeof body.error === "object" ? body.error.message : body.error;
      throw new CustomSourceError(`服务器返回错误：${text(message)}`);
    }
    return body.result || {};
  } catch (error) {
    if (error instanceof CustomSourceError) throw error;
    throw new CustomSourceError(`连接失败：${error?.name === "AbortError" ? "请求超时" : text(error?.message || error)}`);
  } finally {
    signal.clear();
  }
}

async function notify(state, method, params) {
  const signal = timeoutSignal(state.timeout);
  const requestHeaders = { ...headers(state.config) };
  if (state.sessionId) requestHeaders["mcp-session-id"] = state.sessionId;
  try {
    const response = await fetch(endpoint(state.config), {
      method: "POST",
      headers: requestHeaders,
      body: JSON.stringify({ jsonrpc: "2.0", method, params }),
      signal: signal.signal,
      redirect: "error",
    });
    await response.arrayBuffer();
    if (!response.ok) throw new CustomSourceError(`HTTP ${response.status}`);
  } finally {
    signal.clear();
  }
}

export async function session(config) {
  let effective = config;
  if (config.auth?.mode === "oauth") {
    const token = await oauthAccessToken(config.url, { dataDir: config.dataDir });
    effective = { ...config, auth: { mode: "bearer", name: "", value: token } };
  }
  const state = { config: effective, timeout: Number(effective.timeout || 40), sequence: 0, sessionId: "" };
  if (effective.handshake !== false) {
    const signal = timeoutSignal(effective.timeout);
    try {
      const response = await fetch(endpoint(effective), {
        method: "POST",
        headers: headers(effective),
        body: JSON.stringify({
          jsonrpc: "2.0", id: 0, method: "initialize",
          params: { protocolVersion: "2024-11-05", capabilities: {}, clientInfo: { name: "IvyeaOps", version: "1.0" } },
        }),
        signal: signal.signal,
        redirect: "error",
      });
      state.sessionId = response.headers.get("mcp-session-id") || "";
      await response.arrayBuffer();
      if (state.sessionId) {
        await notify(state, "notifications/initialized", {});
      }
    } catch {
      // Python compatibility: some MCP servers do not implement initialize;
      // tools/list or tools/call remains the useful operation.
    } finally {
      signal.clear();
    }
  }
  return state;
}

export async function listTools(state) {
  const result = await rpc(state, "tools/list", {});
  return Array.isArray(result.tools) ? result.tools.filter((tool) => tool && typeof tool === "object") : [];
}

export async function callTool(state, tool, argumentsValue = {}) {
  const result = await rpc(state, "tools/call", { name: text(tool), arguments: argumentsValue || {} });
  if (result.isError) {
    const part = Array.isArray(result.content) ? result.content.find((item) => item?.type === "text") : null;
    throw new CustomSourceError(`${text(tool)}：${text(part?.text || "工具返回错误").slice(0, 200)}`);
  }
  const structured = result.structuredContent;
  const part = Array.isArray(result.content) ? result.content.find((item) => item?.type === "text") : null;
  const rawText = text(part?.text);
  if (!rawText && structured !== undefined) return structured;
  if (!rawText) throw new CustomSourceError(`${text(tool)}：返回内容为空`);
  try {
    const parsed = JSON.parse(rawText);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      const code = text(parsed.code);
      if (code && !["OK", "0", "200", "SUCCESS"].includes(code.toUpperCase())) {
        throw new CustomSourceError(`${text(tool)} ${code}：${text(parsed.message).slice(0, 200)}`);
      }
    }
    return parsed;
  } catch (error) {
    if (error instanceof CustomSourceError) throw error;
    if (isNonDataText(rawText)) throw new CustomSourceError(`${text(tool)}：${rawText.trim().slice(0, 200)}`);
    return { _text: rawText.slice(0, 8000) };
  }
}

export async function probe(config) {
  const state = await session(config);
  const tools = await listTools(state);
  return {
    ok: true,
    count: tools.length,
    tools: tools.map((tool) => {
      const schema = tool.inputSchema && typeof tool.inputSchema === "object" ? tool.inputSchema : {};
      return {
        name: tool.name,
        description: text(tool.description).slice(0, 400),
        params: schema.properties && typeof schema.properties === "object" ? Object.keys(schema.properties).sort() : [],
        required: Array.isArray(schema.required) ? schema.required : [],
      };
    }),
  };
}

function numberValue(value) {
  if (value === null || value === undefined || value === "" || typeof value === "boolean") return value;
  if (typeof value === "number") return value;
  const parsed = Number(text(value).replaceAll(",", "").replace("$", "").replace("%", "").trim());
  return Number.isFinite(parsed) ? parsed : value;
}

function mapFields(node, spec = {}) {
  const output = {};
  if (!spec || typeof spec !== "object") return output;
  for (const [target, rule] of Object.entries(spec)) {
    const path = rule && typeof rule === "object" ? text(rule.path) : text(rule);
    let value = resolvePath(node, path);
    if (rule && typeof rule === "object" && rule.per) {
      const denominator = numberValue(resolvePath(node, rule.per));
      const numerator = numberValue(value);
      value = typeof numerator === "number" && typeof denominator === "number" && denominator ? numerator / denominator : null;
    }
    if ((rule?.type === "number") || /price|bsr|rank|sales|rating|review|count|volume|search|cpc|units|value|monthly/i.test(target)) value = numberValue(value);
    if (rule?.type === "string" && value !== null && value !== undefined) value = text(value);
    if ((value === undefined || value === null || value === "") && rule && typeof rule === "object" && rule.default !== undefined) value = rule.default;
    output[target] = value;
  }
  return output;
}

function at(payload, path, envelope) {
  const value = resolvePath(unwrap(payload, envelope), path);
  return value === undefined ? resolvePath(payload, path) : value;
}

function preview(value) {
  if (Array.isArray(value)) return value.slice(0, 20).map((item) => preview(item));
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, preview(item)]));
  if (typeof value === "string" && value.length > 2000) return `${value.slice(0, 2000)}…`;
  return value;
}

async function capabilityCall(config, spec, variables) {
  const state = await session(config);
  return callTool(state, spec.tool, renderArgs(spec.args || {}, variables));
}

function baseVariables(query, marketplace) {
  return todayVariables({ query, keyword: query, asin: query, marketplace });
}

export async function test(config, capability, query, marketplace = "US") {
  const spec = config.capabilities?.[capability];
  const variables = baseVariables(query, marketplace);
  if (capability === "keyword_pipeline" || capability === "asin_pipeline") {
    const steps = spec?.steps || [];
    const data = {};
    const errors = [];
    const state = await session(config);
    for (const step of steps) {
      try { data[step.label || step.tool] = await callTool(state, step.tool, renderArgs(step.args || {}, variables)); }
      catch (error) { errors.push(`${step.label || step.tool}: ${text(error.message || error)}`); }
    }
    return { ok: !errors.length, errors, result: preview(data) };
  }
  const payload = await capabilityCall(config, spec, variables);
  const envelope = text(config.envelope);
  const item = at(payload, spec.record, envelope) || record(payload, envelope);
  const mapped = mapFields(item, spec.fields || {});
  if (capability === "home_asin_pulse") {
    const result = {
      asin: query, marketplace, data_source: `custom:${config.id}`, error: null,
      title: mapped.title, brand: mapped.brand, image: mapped.image, price: mapped.price,
      bsr: mapped.bsr, bsr_category: mapped.bsr_category, sub_rank: mapped.sub_rank,
      sub_category: mapped.sub_category, est_sales: mapped.est_sales, rating: mapped.rating,
      review_count: mapped.review_count, variations: mapped.variations,
      coupon: mapped.coupon || null, deal: mapped.deal || null, inventory: mapped.inventory,
      raw_report: payload,
    };
    if (!Object.values(mapped).some((value) => value !== null && value !== undefined && value !== "")) {
      result.error = `「${config.name || config.id}」未返回该 ASIN 的商品详情`;
    }
    return { ok: !result.error, errors: result.error ? [result.error] : [], filled_fields: Object.values(result).filter((value) => value !== null && value !== undefined && value !== "").length, result: preview(result) };
  }
  if (capability === "home_keyword_extends") {
    const list = rows(payload, envelope).map((row) => mapFields(row, spec.row_fields || {})).filter((row) => row.keyword && text(row.keyword).toLowerCase() !== text(query).toLowerCase());
    return { ok: Boolean(list.length), errors: list.length ? [] : [`「${config.name || config.id}」未返回拓展词`], result: preview(list), filled_fields: list.length };
  }
  if (["home_keyword_trend_series", "home_product_trend_series", "home_market_sales_series"].includes(capability)) {
    const list = rows(payload, envelope).map((row) => mapFields(row, spec.row_fields || {}));
    return { ok: Boolean(list.length), errors: list.length ? [] : [`「${config.name || config.id}」未返回趋势数据`], result: preview(list), filled_fields: list.length };
  }
  const errors = [payload?.error, payload?.detail_error, payload?.trend_error].filter(Boolean).map(text);
  const filled = Object.entries(payload && typeof payload === "object" ? payload : mapped)
    .filter(([key, value]) => key !== "raw_report" && value !== null && value !== undefined && value !== "" && !(Array.isArray(value) && !value.length) && !(value && typeof value === "object" && !Array.isArray(value) && !Object.keys(value).length)).length;
  const result = { ...(payload && typeof payload === "object" ? payload : {}), ...mapped };
  return { ok: !errors.length && filled > 3, errors, filled_fields: filled, result: preview(result) };
}
