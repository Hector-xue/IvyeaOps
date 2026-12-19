import { getSetting, loadSettings } from "./config.mjs";

export const PROVIDER_DEFAULTS = Object.freeze({
  deepseek: { baseUrl: "https://api.deepseek.com/v1", model: "deepseek-chat" },
  openai: { baseUrl: "https://api.openai.com/v1", model: "gpt-4o-mini" },
});

const PROVIDER_ALIASES = new Map([
  ["deepseek", "deepseek"],
  ["openai", "openai"],
  ["openai-compatible", "openai-compatible"],
  ["openai_compatible", "openai-compatible"],
  ["compatible", "openai-compatible"],
]);

export class ProviderError extends Error {
  constructor(message, { status = 502, code = "provider_error", cause } = {}) {
    super(message);
    this.name = "ProviderError";
    this.status = status;
    this.code = code;
    this.cause = cause;
  }
}

export class ProviderUnavailable extends ProviderError {
  constructor(reason = "provider is not configured") {
    super("Node runtime provider is unavailable", { status: 503, code: reason });
    this.name = "ProviderUnavailable";
    this.reason = reason;
  }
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
  const apiKey = String(
    stored.ivyea_agent_api_key || envText(env, "IVYEA_AGENT_API_KEY") ||
      (configuredProvider === "deepseek" ? envText(env, "DEEPSEEK_API_KEY") :
        configuredProvider === "openai" || configuredProvider === "openai-compatible" ? envText(env, "OPENAI_API_KEY") : ""),
  ).trim();
  const configuredBase = String(
    stored.ivyea_agent_base_url || envText(env, "IVYEA_AGENT_BASE_URL") || defaults.baseUrl || "",
  ).trim();
  const baseUrl = safeBaseUrl(configuredBase, configuredProvider);
  let reason = "";
  if (!configuredProvider) reason = "provider_missing";
  else if (!["deepseek", "openai", "openai-compatible"].includes(configuredProvider)) reason = "provider_unsupported";
  else if (!baseUrl) reason = "base_url_invalid";
  else if (!model) reason = "model_missing";
  else if (!apiKey) reason = "api_key_missing";
  return {
    provider: configuredProvider,
    model,
    base_url: baseUrl,
    apiKey,
    configured: !reason,
    available: !reason,
    reason,
  };
}

function safeProviderBody(response) {
  const status = Number(response?.status || 502);
  if (status === 401 || status === 403) return "provider_auth_failed";
  if (status === 404) return "provider_endpoint_not_found";
  if (status === 429) return "provider_rate_limited";
  if (status >= 500) return "provider_unavailable";
  return "provider_http_error";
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

function normalizeCompletion(payload, config) {
  const body = parseJsonObject(payload);
  const choice = parseJsonObject(body.choices?.[0]);
  const message = parseJsonObject(choice.message);
  const delta = parseJsonObject(choice.delta);
  const toolCalls = Array.isArray(message.tool_calls) ? message.tool_calls : [];
  return {
    text: normalizeContent(message.content || choice.text || ""),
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
  if (raw === "[DONE]") return { done: true };
  try { return parseJsonObject(JSON.parse(raw)); } catch { return null; }
}

function contentFromChunk(payload) {
  const choice = parseJsonObject(payload?.choices?.[0]);
  const delta = parseJsonObject(choice.delta);
  return normalizeContent(delta.content || choice.text || "");
}

export class ChatCompletionsProvider {
  constructor({ dataDir, env = process.env, settings, fetchImpl = globalThis.fetch } = {}) {
    this.dataDir = dataDir;
    this.env = env;
    this.settings = settings;
    this.fetch = fetchImpl;
  }

  config() {
    return resolveProviderConfig({ dataDir: this.dataDir, env: this.env, settings: this.settings });
  }

  health() {
    const config = this.config();
    return {
      provider: config.provider || null,
      configured: config.configured,
      available: config.available,
      model: config.model || null,
      reason: config.reason || null,
      capabilities: {
        chat: true,
        stream: true,
        sessions: true,
        tools: false,
        vision: false,
      },
    };
  }

  _requestConfig(signal) {
    const config = this.config();
    if (!config.available) throw new ProviderUnavailable(config.reason || "provider_unavailable");
    return { config, signal };
  }

  _headers(config) {
    return {
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      authorization: `Bearer ${config.apiKey || ""}`,
    };
  }

  async complete({ messages, signal, temperature, max_tokens } = {}) {
    const { config } = this._requestConfig(signal);
    let response;
    try {
      response = await this.fetch(`${config.base_url}/chat/completions`, {
        method: "POST",
        headers: this._headers({ ...config, apiKey: config.apiKey }),
        body: JSON.stringify({
          model: config.model,
          messages: Array.isArray(messages) ? messages : [],
          stream: false,
          ...(Number.isFinite(temperature) ? { temperature } : {}),
          ...(Number.isInteger(max_tokens) && max_tokens > 0 ? { max_tokens } : {}),
        }),
        signal,
      });
    } catch (error) {
      if (signal?.aborted || error?.name === "AbortError") throw error;
      throw new ProviderError("provider request failed", { code: "provider_network_error", cause: error });
    }
    if (!response.ok) throw new ProviderError("provider request failed", { status: response.status >= 400 && response.status < 600 ? response.status : 502, code: safeProviderBody(response) });
    let payload;
    try { payload = await response.json(); } catch (error) {
      throw new ProviderError("provider returned invalid JSON", { code: "provider_invalid_json", cause: error });
    }
    return normalizeCompletion(payload, config);
  }

  async *stream({ messages, signal, temperature, max_tokens } = {}) {
    const { config } = this._requestConfig(signal);
    let response;
    try {
      response = await this.fetch(`${config.base_url}/chat/completions`, {
        method: "POST",
        headers: this._headers(config),
        body: JSON.stringify({
          model: config.model,
          messages: Array.isArray(messages) ? messages : [],
          stream: true,
          ...(Number.isFinite(temperature) ? { temperature } : {}),
          ...(Number.isInteger(max_tokens) && max_tokens > 0 ? { max_tokens } : {}),
        }),
        signal,
      });
    } catch (error) {
      if (signal?.aborted || error?.name === "AbortError") throw error;
      throw new ProviderError("provider request failed", { code: "provider_network_error", cause: error });
    }
    if (!response.ok) throw new ProviderError("provider request failed", { status: response.status >= 400 && response.status < 600 ? response.status : 502, code: safeProviderBody(response) });
    if (!response.body) {
      let payload;
      try { payload = await response.json(); } catch (error) {
        throw new ProviderError("provider returned invalid JSON", { code: "provider_invalid_json", cause: error });
      }
      yield { type: "completion", completion: normalizeCompletion(payload, config) };
      return;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let usage = {};
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let boundary;
        while ((boundary = buffer.search(/\r?\n\r?\n/)) >= 0) {
          const block = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary).replace(/^\r?\n\r?\n/, "");
          const payload = parseSseBlock(block);
          if (!payload) continue;
          if (payload.done) return;
          const text = contentFromChunk(payload);
          if (payload.usage) usage = parseJsonObject(payload.usage);
          if (text) yield { type: "token", text };
          const choice = parseJsonObject(payload.choices?.[0]);
          if (choice.finish_reason || payload.usage) {
            yield { type: "meta", finish_reason: choice.finish_reason || "", usage };
          }
        }
      }
      if (buffer.trim()) {
        const payload = parseSseBlock(buffer);
        const text = contentFromChunk(payload);
        if (text) yield { type: "token", text };
        if (payload?.usage) yield { type: "meta", usage: parseJsonObject(payload.usage) };
      }
    } finally {
      try { reader.releaseLock(); } catch {}
    }
  }
}

export function createProvider(options = {}) {
  if (options && typeof options === "object" && typeof options.complete === "function" && typeof options.health === "function") {
    return options;
  }
  return new ChatCompletionsProvider(options);
}

export { normalizeCompletion, safeBaseUrl, normalizeProvider };
