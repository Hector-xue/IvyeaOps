import {
  PROVIDER_DEFAULTS,
  normalizeHeaders,
  normalizeProvider,
  resolveProviderConfig,
  safeBaseUrl,
} from "./runtime-provider.mjs";

const MODEL_MAX = 200;
const BASE_URL_MAX = 500;
const API_KEY_MAX = 8_000;
const API_KEY_REF_MAX = 220;
const TIMEOUT_MAX = 120_000;
const RETRY_MAX = 3;
const RETRY_BASE_MAX = 10_000;

export const NODE_MODEL_PROVIDERS = Object.freeze([
  Object.freeze({ id: "fixture", label: "Fixture", description: "Offline in-process provider for tests and local probes", models: ["fixture-chat"], default_model: "fixture-chat", runtime: "node-native", boundary: "fixture_only" }),
  Object.freeze({ id: "deepseek", label: "DeepSeek", description: "DeepSeek Chat Completions transport", models: ["deepseek-chat"], default_model: "deepseek-chat", runtime: "node-native", boundary: "explicit_external_opt_in" }),
  Object.freeze({ id: "openai", label: "OpenAI", description: "OpenAI Chat Completions transport", models: ["gpt-4o-mini"], default_model: "gpt-4o-mini", runtime: "node-native", boundary: "explicit_external_opt_in" }),
  Object.freeze({ id: "openai-compatible", label: "OpenAI-compatible", description: "Configured OpenAI-compatible Chat Completions endpoint", models: [], default_model: "", runtime: "node-native", boundary: "explicit_external_opt_in" }),
]);

export const SIDECAR_MODEL_PROVIDERS = Object.freeze([
  "openrouter", "siliconflow", "dashscope", "zhipu", "zai-coding", "glm-coding", "kimi-code",
  "groq", "together", "xiaomi", "kimi",
]);

const NODE_PROVIDER_MAP = new Map(NODE_MODEL_PROVIDERS.map((item) => [item.id, item]));
const MODEL_CATALOG_SOURCE = "node_model_catalog";

function modelCatalogMetadata({ sidecarRequired = false } = {}) {
  return {
    source: MODEL_CATALOG_SOURCE,
    fixture_only: true,
    external_transport: false,
    sidecar_required: Boolean(sidecarRequired),
    provenance: {
      runtime: "node-native",
      source: MODEL_CATALOG_SOURCE,
      fixture_only: true,
      external_transport: false,
      redacted: true,
    },
  };
}

export class ModelConfigError extends Error {
  constructor(status, detail, code = "model_config_invalid") {
    super(detail);
    this.name = "ModelConfigError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

function isObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function text(value, max, field) {
  if (typeof value !== "string") throw new ModelConfigError(422, `${field} must be a string`, `invalid_${field}`);
  const output = value.trim();
  if (!output || output.length > max || /[\u0000-\u001f\u007f]/.test(output)) {
    throw new ModelConfigError(422, `${field} is invalid`, `invalid_${field}`);
  }
  return output;
}

function optionalText(value, max, field) {
  if (value === undefined || value === null || value === "") return "";
  return text(value, max, field);
}

function integer(value, min, max, field) {
  if (typeof value !== "number" || !Number.isInteger(value) || value < min || value > max) {
    throw new ModelConfigError(422, `${field} must be an integer between ${min} and ${max}`, `invalid_${field}`);
  }
  return value;
}

function inputValue(body, key, ...aliases) {
  for (const name of [key, ...aliases]) {
    if (Object.hasOwn(body, name)) return { present: true, value: body[name] };
  }
  return { present: false, value: undefined };
}

function healthView(provider) {
  let raw = {};
  try { raw = provider?.health?.() || {}; } catch { raw = {}; }
  const capabilities = isObject(raw.capabilities) ? raw.capabilities : {};
  const keyStatus = ["configured", "missing", "invalid_ref", "not_required"].includes(String(raw.key_status))
    ? String(raw.key_status) : "unknown";
  const keySource = ["settings", "environment", "environment_reference", "reference", "none"].includes(String(raw.key_source))
    ? String(raw.key_source) : "unknown";
  const headerNames = Array.isArray(raw.header_names)
    ? raw.header_names.filter((item) => /^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}$/.test(String(item))).map(String).sort()
    : [];
  return {
    provider: typeof raw.provider === "string" && raw.provider ? raw.provider : null,
    configured: Boolean(raw.configured),
    available: Boolean(raw.available),
    model: typeof raw.model === "string" && raw.model ? raw.model : null,
    reason: typeof raw.reason === "string" && /^[a-z0-9_.-]{1,80}$/i.test(raw.reason) ? raw.reason : null,
    external_enabled: Boolean(raw.external_enabled),
    key_status: keyStatus,
    key_source: keySource,
    header_names: headerNames,
    timeout_ms: Number.isInteger(raw.timeout_ms) ? raw.timeout_ms : null,
    retry_max: Number.isInteger(raw.retry_max) ? raw.retry_max : null,
    capabilities: Object.fromEntries(Object.entries(capabilities).filter(([key, value]) => /^[a-z0-9_.-]{1,50}$/i.test(key) && typeof value === "boolean")),
  };
}

function descriptorView(descriptor, active) {
  const isActive = active.provider === descriptor.id;
  const models = [...descriptor.models];
  if (isActive && active.model && !models.includes(active.model)) models.push(active.model);
  return {
    id: descriptor.id,
    provider: descriptor.id,
    label: descriptor.label,
    description: descriptor.description,
    models,
    default_model: descriptor.default_model,
    active: isActive,
    configured: isActive ? active.configured : false,
    available: isActive ? active.available : false,
    model: isActive ? active.model : null,
    reason: isActive ? active.reason : "not_active",
    external_enabled: isActive ? active.external_enabled : false,
    key_status: isActive ? active.key_status : "not_configured",
    key_source: isActive ? active.key_source : "none",
    header_names: isActive ? active.header_names : [],
    capabilities: isActive ? active.capabilities : { chat: true, stream: true, json: true, sse: true },
    runtime: descriptor.runtime,
    boundary: descriptor.boundary,
  };
}

export function modelProviderCatalog({ provider } = {}) {
  const active = healthView(provider);
  return {
    ok: true,
    runtime: "node-native",
    ...modelCatalogMetadata(),
    providers: NODE_MODEL_PROVIDERS.map((descriptor) => descriptorView(descriptor, active)),
    active,
    supported: NODE_MODEL_PROVIDERS.map((item) => item.id),
    sidecar: {
      required: true,
      providers: [...SIDECAR_MODEL_PROVIDERS],
      boundary: "fastapi_sidecar",
      detail: "IvyeaAgent provider parity, auth flows and catalog remain FastAPI sidecar-owned",
    },
    capabilities: {
      catalog: true,
      configure: true,
      health: true,
      chat_completions: true,
      streaming: true,
      fixture_only_default: true,
    },
  };
}

export function modelProviderModels(providerId, { provider } = {}) {
  const normalized = normalizeProvider(providerId);
  const descriptor = NODE_PROVIDER_MAP.get(normalized);
  if (!descriptor) {
    if (SIDECAR_MODEL_PROVIDERS.includes(normalized)) {
      return {
        status: 501,
        body: {
          ok: false,
          error: "sidecar_required",
          provider: normalized,
          runtime: "node-native",
          ...modelCatalogMetadata({ sidecarRequired: true }),
          boundary: "fastapi_sidecar",
          delegation: "fastapi_sidecar",
          detail: "This provider model catalog remains on the FastAPI sidecar",
        },
      };
    }
    return { status: 404, body: { ok: false, error: "model_provider_not_found", provider: normalized, runtime: "node-native" } };
  }
  const active = healthView(provider);
  const models = [...descriptor.models];
  if (active.provider === normalized && active.model && !models.includes(active.model)) models.push(active.model);
  return {
    status: 200,
    body: {
      ok: true,
      runtime: "node-native",
      ...modelCatalogMetadata(),
      provider: normalized,
      provider_id: normalized,
      label: descriptor.label,
      models,
      default_model: descriptor.default_model || active.model || "",
      active: active.provider === normalized,
      configured: active.provider === normalized ? active.configured : false,
      available: active.provider === normalized ? active.available : false,
      key_status: active.provider === normalized ? active.key_status : "not_configured",
      capabilities: active.provider === normalized ? active.capabilities : { chat: true, stream: true, json: true, sse: true },
      boundary: descriptor.boundary,
    },
  };
}

function collectConfigBody(body) {
  if (!isObject(body)) throw new ModelConfigError(422, "request body must be an object", "invalid_body");
  const nested = isObject(body.config) ? body.config : isObject(body.settings) ? body.settings : {};
  return { ...nested, ...body };
}

export function normalizeModelConfiguration(input) {
  const body = collectConfigBody(input);
  const providerInput = inputValue(body, "provider", "provider_id");
  if (!providerInput.present) throw new ModelConfigError(422, "provider is required", "provider_required");
  const provider = normalizeProvider(text(providerInput.value, 80, "provider"));
  const descriptor = NODE_PROVIDER_MAP.get(provider);
  if (!descriptor) {
    if (SIDECAR_MODEL_PROVIDERS.includes(provider)) throw new ModelConfigError(501, "provider configuration remains on the FastAPI sidecar", "sidecar_required");
    throw new ModelConfigError(422, "provider is unsupported by the Node runtime", "provider_unsupported");
  }

  const modelInput = inputValue(body, "model", "model_id");
  const suppliedModel = modelInput.present ? text(modelInput.value, MODEL_MAX, "model") : descriptor.default_model;
  if (!suppliedModel) throw new ModelConfigError(422, "model is required for an OpenAI-compatible provider", "model_required");

  const baseInput = inputValue(body, "base_url", "baseUrl");
  const suppliedBase = baseInput.present ? optionalText(baseInput.value, BASE_URL_MAX, "base_url") : (PROVIDER_DEFAULTS[provider]?.baseUrl || "");
  const baseUrl = provider === "fixture" ? "" : safeBaseUrl(suppliedBase, provider);
  if (provider !== "fixture" && !baseUrl) throw new ModelConfigError(422, "base_url must be an absolute HTTP(S) URL without credentials or query", "base_url_invalid");

  const keyInput = inputValue(body, "api_key", "apiKey");
  const refInput = inputValue(body, "api_key_ref", "apiKeyRef", "key_ref");
  if (keyInput.present && refInput.present && String(keyInput.value || "") && String(refInput.value || "")) {
    throw new ModelConfigError(422, "api_key and api_key_ref are mutually exclusive", "api_key_conflict");
  }
  const apiKey = keyInput.present ? optionalText(keyInput.value, API_KEY_MAX, "api_key") : undefined;
  const apiKeyRef = refInput.present ? optionalText(refInput.value, API_KEY_REF_MAX, "api_key_ref") : undefined;
  if (apiKeyRef && !/^env:[A-Za-z_][A-Za-z0-9_]*$/.test(apiKeyRef)) {
    throw new ModelConfigError(422, "api_key_ref must use env:NAME form", "api_key_ref_invalid");
  }

  const headersInput = inputValue(body, "headers", "http_headers");
  let headers;
  if (headersInput.present) {
    const parsed = normalizeHeaders(headersInput.value);
    if (parsed.error) throw new ModelConfigError(422, "headers contain invalid names or values", "headers_invalid");
    headers = parsed.headers;
  }

  const externalInput = inputValue(body, "external_enabled", "externalEnabled");
  if (externalInput.present && typeof externalInput.value !== "boolean") {
    throw new ModelConfigError(422, "external_enabled must be a boolean", "invalid_external_enabled");
  }
  const timeoutInput = inputValue(body, "timeout_ms", "timeoutMs");
  const retryInput = inputValue(body, "retry_max", "retryMax");
  const retryBaseInput = inputValue(body, "retry_base_ms", "retryBaseMs");
  const settings = {
    ivyea_agent_provider: provider,
    ivyea_agent_model: suppliedModel,
    ivyea_agent_base_url: baseUrl,
    ...(keyInput.present ? { ivyea_agent_api_key: apiKey, ivyea_agent_api_key_ref: "" } : {}),
    ...(refInput.present ? { ivyea_agent_api_key_ref: apiKeyRef, ivyea_agent_api_key: "" } : {}),
    ...(headersInput.present ? { ivyea_agent_headers: JSON.stringify(headers) } : {}),
    ...(externalInput.present ? { ivyea_agent_external_enabled: externalInput.value } : {}),
    ...(timeoutInput.present ? { ivyea_agent_timeout_ms: integer(timeoutInput.value, 1_000, TIMEOUT_MAX, "timeout_ms") } : {}),
    ...(retryInput.present ? { ivyea_agent_retry_max: integer(retryInput.value, 0, RETRY_MAX, "retry_max") } : {}),
    ...(retryBaseInput.present ? { ivyea_agent_retry_base_ms: integer(retryBaseInput.value, 0, RETRY_BASE_MAX, "retry_base_ms") } : {}),
  };
  return {
    settings,
    public: {
      provider,
      model: suppliedModel,
      base_url: baseUrl,
      external_enabled: externalInput.present ? externalInput.value : undefined,
      header_names: headers ? Object.keys(headers).sort() : undefined,
      key_changed: keyInput.present || refInput.present,
      timeout_ms: settings.ivyea_agent_timeout_ms,
      retry_max: settings.ivyea_agent_retry_max,
      retry_base_ms: settings.ivyea_agent_retry_base_ms,
    },
  };
}

export function publicConfiguredModel(provider) {
  const active = healthView(provider);
  return {
    provider: active.provider,
    model: active.model,
    configured: active.configured,
    available: active.available,
    reason: active.reason,
    external_enabled: active.external_enabled,
    key_status: active.key_status,
    key_source: active.key_source,
    header_names: active.header_names,
    timeout_ms: active.timeout_ms,
    retry_max: active.retry_max,
    capabilities: active.capabilities,
    runtime: "node-native",
    boundary: "node-native_transport",
  };
}

export function currentProviderConfig({ dataDir, env, settings } = {}) {
  const config = resolveProviderConfig({ dataDir, env, settings });
  return {
    provider: config.provider || null,
    model: config.model || null,
    base_url: config.base_url || null,
    external_enabled: Boolean(config.external_enabled),
    configured: Boolean(config.configured),
    available: Boolean(config.available),
    reason: config.reason || null,
    key_status: config.key_status,
    key_source: config.key_source,
    header_names: [...(config.header_names || [])],
    timeout_ms: config.timeout_ms,
    retry_max: config.retry_max,
    retry_base_ms: config.retry_base_ms,
  };
}
