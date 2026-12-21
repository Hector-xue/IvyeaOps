import { getSetting, loadSettings } from "./config.mjs";

export const PROVIDER_DEFAULTS = Object.freeze({
  deepseek: { baseUrl: "https://api.deepseek.com/v1", model: "deepseek-chat" },
  openai: { baseUrl: "https://api.openai.com/v1", model: "gpt-4o-mini" },
  "openai-compatible": { baseUrl: "", model: "" },
  fixture: { baseUrl: "", model: "fixture-chat" },
});

export const PROVIDER_TIMEOUT_DEFAULT_MS = 60_000;
export const PROVIDER_TIMEOUT_MAX_MS = 120_000;
export const PROVIDER_RETRY_DEFAULT_MAX = 2;
export const PROVIDER_RETRY_MAX = 3;
export const PROVIDER_RETRY_BASE_DEFAULT_MS = 250;
export const PROVIDER_RETRY_BASE_MAX_MS = 10_000;

const SUPPORTED_PROVIDERS = new Set(["deepseek", "openai", "openai-compatible", "fixture"]);
const PROVIDER_ALIASES = new Map([
  ["deepseek", "deepseek"],
  ["openai", "openai"],
  ["fixture", "fixture"],
  ["mock", "fixture"],
  ["openai-compatible", "openai-compatible"],
  ["openai_compatible", "openai-compatible"],
  ["compatible", "openai-compatible"],
]);
const ENV_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;
const HEADER_NAME_RE = /^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}$/;
const FORBIDDEN_HEADERS = new Set([
  "authorization", "proxy-authorization", "cookie", "set-cookie", "host", "content-length",
]);

export class ProviderError extends Error {
  constructor(message, { status = 502, code = "provider_error", cause, retryable = false, retryAfterMs = 0 } = {}) {
    // Provider errors intentionally expose a fixed public message. The upstream
    // response body and the underlying error can contain credentials or prompts.
    super(String(message || "provider request failed"));
    this.name = "ProviderError";
    this.status = status;
    this.code = code;
    this.cause_name = cause?.name ? String(cause.name).slice(0, 80) : "";
    this.retryable = Boolean(retryable);
    this.retryAfterMs = Math.max(0, Number(retryAfterMs) || 0);
  }
}

export class ProviderUnavailable extends ProviderError {
  constructor(reason = "provider is not configured") {
    super("Node runtime provider is unavailable", { status: 503, code: reason });
    this.name = "ProviderUnavailable";
    this.reason = reason;
  }
}

class ProviderTimeoutSignal extends Error {
  constructor() {
    super("provider request timed out");
    this.name = "ProviderTimeoutSignal";
  }
}

function abortError() {
  const error = new Error("provider request cancelled");
  error.name = "AbortError";
  error.code = "cancelled";
  return error;
}

function normalizeProvider(value) {
  const raw = String(value || "").trim().toLowerCase();
  return PROVIDER_ALIASES.get(raw) || raw;
}

function envText(env, ...names) {
  for (const name of names) {
    const value = String(env?.[name] ?? "").trim();
    if (value) return value;
  }
  return "";
}

function envBool(value, fallback = false) {
  if (typeof value === "boolean") return value;
  const text = String(value ?? "").trim().toLowerCase();
  if (!text) return fallback;
  return ["1", "true", "yes", "on"].includes(text);
}

function boundedInteger(value, fallback, min, max) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return fallback;
  return Math.max(min, Math.min(max, Math.trunc(parsed)));
}

function safeBaseUrl(value, provider) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  let parsed;
  try { parsed = new URL(raw); } catch { return ""; }
  if (!/^https?:$/.test(parsed.protocol) || parsed.username || parsed.password || parsed.search || parsed.hash) return "";
  const pathname = parsed.pathname.replace(/\/+$/, "");
  if (!pathname && provider === "openai-compatible") return "";
  parsed.pathname = pathname || "/v1";
  return parsed.toString().replace(/\/$/, "");
}

function readSettingOrEnv(stored, env, key, ...envNames) {
  const storedValue = stored?.[key];
  if (storedValue !== undefined && storedValue !== null && String(storedValue).trim()) return storedValue;
  return envText(env, ...envNames);
}

function resolveApiKey({ stored, env, provider }) {
  const direct = String(readSettingOrEnv(stored, env, "ivyea_agent_api_key", "IVYEA_AGENT_API_KEY") || "").trim();
  const ref = String(readSettingOrEnv(stored, env, "ivyea_agent_api_key_ref", "IVYEA_AGENT_API_KEY_REF") || "").trim();
  if (direct) return { value: direct, status: "configured", source: stored?.ivyea_agent_api_key ? "settings" : "environment" };
  if (!ref) {
    const fallbackName = provider === "deepseek" ? "DEEPSEEK_API_KEY"
      : provider === "openai" || provider === "openai-compatible" ? "OPENAI_API_KEY" : "";
    const fallback = envText(env, fallbackName);
    return fallback
      ? { value: fallback, status: "configured", source: "environment" }
      : { value: "", status: provider === "fixture" ? "not_required" : "missing", source: "none" };
  }
  const match = /^env:([A-Za-z_][A-Za-z0-9_]*)$/.exec(ref);
  if (!match) return { value: "", status: "invalid_ref", source: "reference" };
  const value = String(env?.[match[1]] ?? "").trim();
  return value
    ? { value, status: "configured", source: "environment_reference" }
    : { value: "", status: "missing", source: "environment_reference" };
}

function parseHeaders(value) {
  if (value === undefined || value === null || value === "") return { headers: {}, error: "" };
  let parsed = value;
  if (typeof value === "string") {
    try { parsed = JSON.parse(value); } catch { return { headers: {}, error: "headers_invalid" }; }
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return { headers: {}, error: "headers_invalid" };
  const headers = {};
  for (const [rawName, rawValue] of Object.entries(parsed)) {
    const name = String(rawName || "").trim();
    const lower = name.toLowerCase();
    if (!HEADER_NAME_RE.test(name) || FORBIDDEN_HEADERS.has(lower)) return { headers: {}, error: "headers_invalid" };
    if (typeof rawValue !== "string" || rawValue.length > 2_000 || /[\r\n\u0000]/.test(rawValue)) {
      return { headers: {}, error: "headers_invalid" };
    }
    headers[lower] = rawValue;
  }
  if (Object.keys(headers).length > 40) return { headers: {}, error: "headers_invalid" };
  return { headers, error: "" };
}

export function normalizeHeaders(value) {
  return parseHeaders(value);
}

function parseRetryAfter(response) {
  const value = String(response?.headers?.get?.("retry-after") || "").trim();
  if (!value) return 0;
  const seconds = Number(value);
  if (Number.isFinite(seconds) && seconds >= 0) return Math.min(30_000, Math.round(seconds * 1_000));
  const timestamp = Date.parse(value);
  if (Number.isFinite(timestamp)) return Math.max(0, Math.min(30_000, timestamp - Date.now()));
  return 0;
}

export function resolveProviderConfig({ dataDir, env = process.env, settings } = {}) {
  const stored = settings && typeof settings === "object" ? settings : loadSettings({ dataDir });
  const configuredProvider = normalizeProvider(
    stored.ivyea_agent_provider || envText(env, "IVYEA_AGENT_PROVIDER") ||
      (envText(env, "DEEPSEEK_API_KEY") ? "deepseek" : envText(env, "OPENAI_API_KEY") ? "openai" : ""),
  );
  const defaults = PROVIDER_DEFAULTS[configuredProvider] || {};
  const model = String(
    stored.ivyea_agent_model || envText(env, "IVYEA_AGENT_MODEL") || defaults.model || "",
  ).trim();
  const key = resolveApiKey({ stored, env, provider: configuredProvider });
  const configuredBase = String(
    stored.ivyea_agent_base_url || envText(env, "IVYEA_AGENT_BASE_URL") || defaults.baseUrl || "",
  ).trim();
  const baseUrl = configuredProvider === "fixture" ? "" : safeBaseUrl(configuredBase, configuredProvider);
  const headerValue = readSettingOrEnv(stored, env, "ivyea_agent_headers", "IVYEA_AGENT_HEADERS_JSON");
  const parsedHeaders = parseHeaders(headerValue);
  const externalEnabled = configuredProvider !== "fixture" && (
    envBool(env?.IVYEA_AGENT_EXTERNAL_ENABLED) || envBool(stored.ivyea_agent_external_enabled)
  );
  const timeoutMs = boundedInteger(
    stored.ivyea_agent_timeout_ms || envText(env, "IVYEA_AGENT_TIMEOUT_MS"),
    PROVIDER_TIMEOUT_DEFAULT_MS,
    1_000,
    PROVIDER_TIMEOUT_MAX_MS,
  );
  const retryMax = boundedInteger(
    stored.ivyea_agent_retry_max || envText(env, "IVYEA_AGENT_RETRY_MAX"),
    PROVIDER_RETRY_DEFAULT_MAX,
    0,
    PROVIDER_RETRY_MAX,
  );
  const retryBaseMs = boundedInteger(
    stored.ivyea_agent_retry_base_ms || envText(env, "IVYEA_AGENT_RETRY_BASE_MS"),
    PROVIDER_RETRY_BASE_DEFAULT_MS,
    0,
    PROVIDER_RETRY_BASE_MAX_MS,
  );
  let reason = "";
  if (!configuredProvider) reason = "provider_missing";
  else if (!SUPPORTED_PROVIDERS.has(configuredProvider)) reason = "provider_unsupported";
  else if (configuredProvider !== "fixture" && !externalEnabled) reason = "external_disabled";
  else if (parsedHeaders.error) reason = parsedHeaders.error;
  else if (configuredProvider !== "fixture" && !baseUrl) reason = "base_url_invalid";
  else if (!model) reason = "model_missing";
  else if (configuredProvider !== "fixture" && key.status === "invalid_ref") reason = "api_key_ref_invalid";
  else if (configuredProvider !== "fixture" && !key.value) reason = "api_key_missing";
  return {
    provider: configuredProvider,
    model,
    base_url: baseUrl,
    apiKey: key.value,
    key_status: key.status,
    key_source: key.source,
    headers: parsedHeaders.headers,
    header_names: Object.keys(parsedHeaders.headers).sort(),
    external_enabled: externalEnabled,
    timeout_ms: timeoutMs,
    retry_max: retryMax,
    retry_base_ms: retryBaseMs,
    configured: !reason,
    available: !reason,
    reason,
  };
}

function isResponseOk(response) {
  return Boolean(response && (response.ok || (Number(response.status) >= 200 && Number(response.status) < 300)));
}

function classifyHttp(response) {
  const status = Number(response?.status || 502);
  const retryAfterMs = parseRetryAfter(response);
  if (status === 401 || status === 403) return new ProviderError("provider authentication failed", { status, code: "provider_auth_failed" });
  if (status === 404) return new ProviderError("provider endpoint was not found", { status, code: "provider_endpoint_not_found" });
  if (status === 429) return new ProviderError("provider rate limit reached", { status, code: "provider_rate_limited", retryable: true, retryAfterMs });
  if (status >= 500 && status <= 599) return new ProviderError("provider upstream is unavailable", { status, code: "provider_unavailable", retryable: true, retryAfterMs });
  return new ProviderError("provider returned an HTTP error", { status: status >= 400 && status <= 599 ? status : 502, code: "provider_http_error" });
}

function protocolError() {
  return new ProviderError("provider returned an invalid Chat Completions response", { code: "provider_protocol_error", status: 502 });
}

function parseJsonObject(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return value;
}

function normalizeContent(value) {
  if (typeof value === "string") return value;
  if (Array.isArray(value)) {
    return value.map((part) => typeof part === "string" ? part : String(part?.text || "")).join("");
  }
  return value === undefined || value === null ? "" : String(value);
}

function validateCompletionPayload(payload) {
  const body = parseJsonObject(payload);
  if (!Array.isArray(body.choices) || !body.choices.length || !body.choices[0] || typeof body.choices[0] !== "object") {
    throw protocolError();
  }
  return body;
}

function normalizeCompletion(payload, config) {
  const body = validateCompletionPayload(payload);
  const choice = parseJsonObject(body.choices[0]);
  const message = parseJsonObject(choice.message);
  const toolCalls = Array.isArray(message.tool_calls) ? message.tool_calls : [];
  return {
    text: normalizeContent(message.content ?? choice.text ?? ""),
    finish_reason: choice.finish_reason || "",
    tool_calls: toolCalls.map((call) => ({
      id: String(call.id || ""),
      type: String(call.type || "function"),
      name: String(call.function?.name || call.name || ""),
      arguments: String(call.function?.arguments || call.arguments || ""),
    })),
    usage: parseJsonObject(body.usage),
    model: String(body.model || config.model),
  };
}

function parseSseBlock(block) {
  const dataLines = [];
  for (const line of String(block).split(/\r?\n/)) {
    if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
  }
  if (!dataLines.length) return null;
  const raw = dataLines.join("\n");
  if (raw.trim() === "[DONE]") return { done: true };
  let parsed;
  try { parsed = JSON.parse(raw); } catch { throw new ProviderError("provider returned malformed SSE data", { code: "provider_protocol_error", status: 502 }); }
  const payload = parseJsonObject(parsed);
  if (!payload || (parsed && typeof parsed !== "object") || Array.isArray(parsed)) throw protocolError();
  if (payload.error) throw protocolError();
  if (!Array.isArray(payload.choices) && !payload.usage) throw protocolError();
  return payload;
}

function contentFromChunk(payload) {
  const choice = parseJsonObject(payload?.choices?.[0]);
  const delta = parseJsonObject(choice.delta);
  return normalizeContent(delta.content ?? choice.text ?? "");
}

function toolCallsFromChunk(payload, calls) {
  const choice = parseJsonObject(payload?.choices?.[0]);
  const deltas = Array.isArray(choice.delta?.tool_calls) ? choice.delta.tool_calls : [];
  for (const delta of deltas) {
    const index = Number.isInteger(delta.index) ? delta.index : calls.size;
    const current = calls.get(index) || { id: "", type: "function", name: "", arguments: "" };
    const fn = parseJsonObject(delta.function);
    current.id = current.id || String(delta.id || "");
    current.type = String(delta.type || current.type || "function");
    current.name += String(fn.name || delta.name || "");
    current.arguments += String(fn.arguments || delta.arguments || "");
    calls.set(index, current);
  }
}

function shouldRetry(error, attempt, config, signal) {
  return error instanceof ProviderError && error.retryable && attempt < config.retry_max && !signal?.aborted;
}

function backoffMs(error, attempt, config) {
  if (error.retryAfterMs > 0) return error.retryAfterMs;
  return Math.min(PROVIDER_RETRY_BASE_MAX_MS, config.retry_base_ms * (2 ** attempt));
}

function createAttemptState(parentSignal, timeoutMs) {
  const controller = new AbortController();
  let timeout = null;
  let timedOut = false;
  let settled = false;
  let parentAbort;
  let timeoutReject;
  let abortReject;
  const timeoutPromise = new Promise((_, reject) => { timeoutReject = reject; });
  const abortPromise = new Promise((_, reject) => { abortReject = reject; });
  if (parentSignal?.aborted) {
    controller.abort();
    abortReject(abortError());
  } else if (parentSignal) {
    parentAbort = () => {
      controller.abort();
      abortReject(abortError());
    };
    parentSignal.addEventListener("abort", parentAbort, { once: true });
  }
  timeout = setTimeout(() => {
    if (settled) return;
    timedOut = true;
    controller.abort();
    timeoutReject(new ProviderTimeoutSignal());
  }, timeoutMs);
  timeout.unref?.();
  return {
    signal: controller.signal,
    timeoutPromise,
    abortPromise,
    get timedOut() { return timedOut; },
    async wait(promise) {
      if (parentSignal?.aborted) throw abortError();
      try {
        return await Promise.race([promise, timeoutPromise, abortPromise]);
      } catch (error) {
        if (parentSignal?.aborted) throw abortError();
        if (error instanceof ProviderTimeoutSignal || timedOut) {
          throw new ProviderError("provider request timed out", { status: 504, code: "provider_timeout", retryable: false });
        }
        throw error;
      }
    },
    dispose() {
      if (settled) return;
      settled = true;
      clearTimeout(timeout);
      if (parentSignal && parentAbort) parentSignal.removeEventListener("abort", parentAbort);
      // Prevent a later abort/timeout from becoming an unhandled rejection.
      timeoutPromise.catch(() => {});
      abortPromise.catch(() => {});
    },
  };
}

function networkError(error, signal) {
  if (signal?.aborted || error?.name === "AbortError") return error?.name === "AbortError" ? error : abortError();
  return new ProviderError("provider network request failed", { code: "provider_network_error", status: 502, retryable: true, cause: error });
}

export class ChatCompletionsProvider {
  constructor({ dataDir, env = process.env, settings, fetchImpl = globalThis.fetch, timeoutMs, retryMax, retryBaseMs, sleepImpl } = {}) {
    this.dataDir = dataDir;
    this.env = env;
    this.settings = settings;
    this.fetch = fetchImpl;
    this.timeoutMs = timeoutMs;
    this.retryMax = retryMax;
    this.retryBaseMs = retryBaseMs;
    this.sleep = sleepImpl || ((ms, signal) => new Promise((resolve, reject) => {
      if (signal?.aborted) { reject(abortError()); return; }
      const timer = setTimeout(resolve, ms);
      const abort = () => { clearTimeout(timer); reject(abortError()); };
      signal?.addEventListener("abort", abort, { once: true });
    }));
  }

  config() {
    const config = resolveProviderConfig({ dataDir: this.dataDir, env: this.env, settings: this.settings });
    if (this.timeoutMs !== undefined) config.timeout_ms = boundedInteger(this.timeoutMs, config.timeout_ms, 1_000, PROVIDER_TIMEOUT_MAX_MS);
    if (this.retryMax !== undefined) config.retry_max = boundedInteger(this.retryMax, config.retry_max, 0, PROVIDER_RETRY_MAX);
    if (this.retryBaseMs !== undefined) config.retry_base_ms = boundedInteger(this.retryBaseMs, config.retry_base_ms, 0, PROVIDER_RETRY_BASE_MAX_MS);
    return config;
  }

  health() {
    const config = this.config();
    return {
      provider: config.provider || null,
      configured: config.configured,
      available: config.available,
      model: config.model || null,
      reason: config.reason || null,
      external_enabled: Boolean(config.external_enabled),
      key_status: config.key_status,
      key_source: config.key_source,
      header_names: config.header_names,
      timeout_ms: config.timeout_ms,
      retry_max: config.retry_max,
      capabilities: {
        chat: true,
        stream: true,
        sessions: true,
        tools: true,
        vision: false,
        json: true,
        sse: true,
        cancellation: true,
        retry: true,
      },
    };
  }

  _requestConfig(signal) {
    const config = this.config();
    if (!config.available) throw new ProviderUnavailable(config.reason || "provider_unavailable");
    if (signal?.aborted) throw abortError();
    return { config, signal };
  }

  _headers(config) {
    return {
      ...config.headers,
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      authorization: `Bearer ${config.apiKey || ""}`,
    };
  }

  async _sleep(ms, signal) {
    if (!ms) return;
    if (signal?.aborted) throw abortError();
    await this.sleep(ms, signal);
    if (signal?.aborted) throw abortError();
  }

  async _open(config, body, signal) {
    const state = createAttemptState(signal, config.timeout_ms);
    try {
      const response = await state.wait(this.fetch(`${config.base_url}/chat/completions`, {
        method: "POST",
        headers: this._headers(config),
        body: JSON.stringify(body),
        signal: state.signal,
      }));
      return { response, state };
    } catch (error) {
      state.dispose();
      if (error instanceof ProviderError || error?.name === "AbortError") throw error;
      throw networkError(error, signal);
    }
  }

  async complete({ messages, signal, temperature, max_tokens, model, tools } = {}) {
    const { config } = this._requestConfig(signal);
    const requestModel = String(model || config.model || "").trim() || config.model;
    const body = {
      model: requestModel,
      messages: Array.isArray(messages) ? messages : [],
      stream: false,
      ...(Array.isArray(tools) && tools.length ? { tools } : {}),
      ...(Number.isFinite(temperature) ? { temperature } : {}),
      ...(Number.isInteger(max_tokens) && max_tokens > 0 ? { max_tokens } : {}),
    };
    const requestConfig = { ...config, model: requestModel };
    for (let attempt = 0; ; attempt += 1) {
      if (signal?.aborted) throw abortError();
      let state;
      try {
        const opened = await this._open(config, body, signal);
        state = opened.state;
        if (!isResponseOk(opened.response)) throw classifyHttp(opened.response);
        if (typeof opened.response.json !== "function") throw new ProviderError("provider returned invalid JSON", { code: "provider_invalid_json" });
        const payload = await state.wait(opened.response.json());
        return normalizeCompletion(payload, requestConfig);
      } catch (error) {
        const mapped = error instanceof ProviderError || error?.name === "AbortError" ? error : networkError(error, signal);
        if (!shouldRetry(mapped, attempt, config, signal)) throw mapped;
        await this._sleep(backoffMs(mapped, attempt, config), signal);
      } finally {
        state?.dispose();
      }
    }
  }

  async *_streamOnce(config, body, requestConfig, signal) {
    const opened = await this._open(config, body, signal);
    const { response, state } = opened;
    try {
      if (!isResponseOk(response)) throw classifyHttp(response);
      if (!response.body || typeof response.body.getReader !== "function") {
        if (typeof response.json !== "function") throw new ProviderError("provider returned invalid JSON", { code: "provider_invalid_json" });
        const payload = await state.wait(response.json());
        yield { type: "completion", completion: normalizeCompletion(payload, requestConfig) };
        return;
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let usage = {};
      let finishReason = "";
      const toolCalls = new Map();
      try {
        while (true) {
          const result = await state.wait(reader.read());
          if (result.done) break;
          buffer += decoder.decode(result.value, { stream: true });
          let boundary;
          while ((boundary = buffer.search(/\r?\n\r?\n/)) >= 0) {
            const block = buffer.slice(0, boundary);
            buffer = buffer.slice(boundary).replace(/^\r?\n\r?\n/, "");
            const payload = parseSseBlock(block);
            if (!payload) continue;
            if (payload.done) return;
            const text = contentFromChunk(payload);
            if (payload.usage) usage = parseJsonObject(payload.usage);
            toolCallsFromChunk(payload, toolCalls);
            const choice = parseJsonObject(payload.choices?.[0]);
            if (choice.finish_reason) finishReason = String(choice.finish_reason);
            if (text) yield { type: "token", text };
            if (choice.finish_reason || payload.usage || toolCalls.size) {
              yield {
                type: "meta",
                finish_reason: finishReason,
                usage,
                model: String(payload.model || requestConfig.model),
                ...(toolCalls.size ? { tool_calls: [...toolCalls.values()] } : {}),
              };
            }
          }
        }
        buffer += decoder.decode();
        if (buffer.trim()) {
          const payload = parseSseBlock(buffer);
          if (payload && !payload.done) {
            const text = contentFromChunk(payload);
            if (payload.usage) usage = parseJsonObject(payload.usage);
            toolCallsFromChunk(payload, toolCalls);
            const choice = parseJsonObject(payload.choices?.[0]);
            if (choice.finish_reason) finishReason = String(choice.finish_reason);
            if (text) yield { type: "token", text };
            if (choice.finish_reason || payload.usage || toolCalls.size) {
              yield {
                type: "meta",
                finish_reason: finishReason,
                usage,
                model: String(payload.model || requestConfig.model),
                ...(toolCalls.size ? { tool_calls: [...toolCalls.values()] } : {}),
              };
            }
          }
        }
      } finally {
        try { reader.releaseLock(); } catch {}
      }
    } finally {
      state.dispose();
    }
  }

  async *stream({ messages, signal, temperature, max_tokens, model, tools } = {}) {
    const { config } = this._requestConfig(signal);
    const requestModel = String(model || config.model || "").trim() || config.model;
    const body = {
      model: requestModel,
      messages: Array.isArray(messages) ? messages : [],
      stream: true,
      ...(Array.isArray(tools) && tools.length ? { tools } : {}),
      ...(Number.isFinite(temperature) ? { temperature } : {}),
      ...(Number.isInteger(max_tokens) && max_tokens > 0 ? { max_tokens } : {}),
    };
    const requestConfig = { ...config, model: requestModel };
    for (let attempt = 0; ; attempt += 1) {
      if (signal?.aborted) throw abortError();
      let emitted = false;
      try {
        for await (const event of this._streamOnce(config, body, requestConfig, signal)) {
          emitted = true;
          yield event;
        }
        return;
      } catch (error) {
        const mapped = error instanceof ProviderError || error?.name === "AbortError" ? error : networkError(error, signal);
        if (emitted || !shouldRetry(mapped, attempt, config, signal)) throw mapped;
        await this._sleep(backoffMs(mapped, attempt, config), signal);
      }
    }
  }
}

export class FixtureProvider {
  constructor({ dataDir, env = process.env, settings } = {}) {
    this.dataDir = dataDir;
    this.env = env;
    this.settings = settings;
  }

  config() {
    return resolveProviderConfig({ dataDir: this.dataDir, env: this.env, settings: this.settings });
  }

  health() {
    const config = this.config();
    return {
      provider: "fixture",
      configured: true,
      available: true,
      model: config.model || "fixture-chat",
      reason: null,
      external_enabled: false,
      key_status: "not_required",
      key_source: "none",
      header_names: [],
      capabilities: { chat: true, stream: true, sessions: true, tools: true, vision: false, json: true, sse: true, cancellation: true, retry: false },
    };
  }

  _text(messages) {
    const last = Array.isArray(messages) ? messages.at(-1) : null;
    return `fixture: ${String(last?.content || "")}`;
  }

  _check(signal) {
    if (signal?.aborted) throw abortError();
  }

  async complete({ messages, signal } = {}) {
    this._check(signal);
    return { text: this._text(messages), model: this.health().model, usage: { total_tokens: 0 }, finish_reason: "stop" };
  }

  async *stream({ messages, signal } = {}) {
    this._check(signal);
    const text = this._text(messages);
    const split = Math.max(1, Math.ceil(text.length / 2));
    yield { type: "token", text: text.slice(0, split) };
    this._check(signal);
    if (text.length > split) yield { type: "token", text: text.slice(split) };
    this._check(signal);
    yield { type: "meta", finish_reason: "stop", usage: { total_tokens: 0 }, model: this.health().model };
  }
}

export function createProvider(options = {}) {
  if (options && typeof options === "object" && typeof options.complete === "function" && typeof options.health === "function") {
    return options;
  }
  const config = resolveProviderConfig(options);
  if (config.provider === "fixture") return new FixtureProvider(options);
  return new ChatCompletionsProvider(options);
}

export { normalizeCompletion, safeBaseUrl, normalizeProvider, parseSseBlock, parseHeaders };
