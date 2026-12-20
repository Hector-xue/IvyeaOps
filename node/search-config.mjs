const CHOICE_DEFINITIONS = Object.freeze([
  { id: "bocha", label: "博查" },
  { id: "tavily", label: "Tavily" },
  { id: "brave", label: "Brave" },
  { id: "serper", label: "Serper" },
  { id: "searxng", label: "SearXNG" },
]);

const CHOICES = Object.freeze(CHOICE_DEFINITIONS.map((choice) => Object.freeze({ ...choice })));
const CHOICE_IDS = new Set(CHOICES.map((choice) => choice.id));
const MAX_API_KEY_LENGTH = 4096;
const MAX_BASE_URL_LENGTH = 2048;
const MAX_PROVIDER_LENGTH = 80;

export class SearchConfigError extends Error {
  constructor(status, detail, code = "search_config_error") {
    super(detail);
    this.name = "SearchConfigError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

function publicDelegation(status = "available") {
  return {
    status,
    operation: "search_configuration",
    boundary: status === "sidecar_required" ? "fastapi_sidecar" : "node_native",
    external_transport: false,
    credentials_persisted: false,
    provider_probe: false,
  };
}

function publicProvenance() {
  return {
    runtime: "node-native",
    source: "node_fixture",
    fixture_only: true,
    external_transport: false,
  };
}

export function searchChoices() {
  return CHOICES.map((choice) => ({ ...choice }));
}

export function searchStatus() {
  return {
    ok: true,
    provider: "builtin",
    label: "内置（离线）",
    configured: false,
    detail: "Node 兼容层使用内置离线搜索；真实 provider 配置仍由 IvyeaAgent sidecar 负责。",
    runtime: "node-native",
    source: "node_fixture",
    fixture_only: true,
    external_transport: false,
    sidecar_required: false,
    sidecar_required_for_external: true,
    provider_probe: false,
    credentials_persisted: false,
    reset: false,
    choices: searchChoices(),
    provenance: publicProvenance(),
    delegation: publicDelegation("available"),
  };
}

export function normalizeSearchConfig(body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    throw new SearchConfigError(422, "请求体不是有效对象", "invalid_body");
  }
  const apiKey = body.api_key === undefined ? "" : body.api_key;
  const baseUrl = body.base_url === undefined ? "" : body.base_url;
  const provider = body.provider === undefined ? "" : body.provider;
  const clear = body.clear === undefined ? false : body.clear;
  if (typeof apiKey !== "string" || typeof baseUrl !== "string" || typeof provider !== "string") {
    throw new SearchConfigError(422, "api_key、base_url、provider 必须是字符串", "invalid_search_config");
  }
  if (typeof clear !== "boolean") {
    throw new SearchConfigError(422, "clear 必须是布尔值", "invalid_search_config");
  }
  const normalized = {
    apiKey: apiKey.trim(),
    baseUrl: baseUrl.trim(),
    provider: provider.trim().toLowerCase(),
    clear,
  };
  if (normalized.apiKey.length > MAX_API_KEY_LENGTH) {
    throw new SearchConfigError(422, "api_key 超出长度限制", "invalid_search_config");
  }
  if (normalized.baseUrl.length > MAX_BASE_URL_LENGTH) {
    throw new SearchConfigError(422, "base_url 超出长度限制", "invalid_search_config");
  }
  if (normalized.provider.length > MAX_PROVIDER_LENGTH || (normalized.provider && !CHOICE_IDS.has(normalized.provider))) {
    throw new SearchConfigError(422, "provider 不受支持", "invalid_provider");
  }
  if (normalized.clear) {
    if (normalized.apiKey || normalized.baseUrl || normalized.provider) {
      throw new SearchConfigError(422, "clear 不能和搜索配置同时提交", "invalid_search_config");
    }
    return normalized;
  }
  if (!normalized.apiKey && !normalized.baseUrl) {
    throw new SearchConfigError(422, "api_key 或 base_url 至少填写一项", "missing_search_config");
  }
  if (normalized.baseUrl) {
    let parsed;
    try {
      parsed = new URL(normalized.baseUrl);
    } catch {
      throw new SearchConfigError(422, "base_url 必须是有效的 http(s) 地址", "invalid_base_url");
    }
    if (!["http:", "https:"].includes(parsed.protocol) || !parsed.hostname || parsed.username || parsed.password || parsed.search || parsed.hash) {
      throw new SearchConfigError(422, "base_url 必须是没有凭据和查询参数的 http(s) 地址", "invalid_base_url");
    }
  }
  return normalized;
}

export function configureSearch(body) {
  const normalized = normalizeSearchConfig(body);
  if (normalized.clear) {
    return {
      status: 200,
      body: {
        ...searchStatus(),
        reset: true,
        local_reset: true,
        sidecar_reset: false,
        detail: "Node 兼容层已清除本地搜索状态；IvyeaAgent sidecar 的真实配置未被修改。",
        delegation: publicDelegation("sidecar_required"),
      },
    };
  }
  return {
    status: 501,
    body: {
      ...searchStatus(),
      ok: false,
      detail: "搜索 provider 配置需要 IvyeaAgent FastAPI sidecar；Node 离线兼容层不会接收、保存或探测外部凭据。",
      error: "sidecar_required",
      sidecar_required: true,
      need_provider: !normalized.provider,
      choices: searchChoices(),
      delegation: publicDelegation("sidecar_required"),
    },
  };
}

export const SEARCH_CONFIG_LIMITS = Object.freeze({
  max_api_key_length: MAX_API_KEY_LENGTH,
  max_base_url_length: MAX_BASE_URL_LENGTH,
  max_provider_length: MAX_PROVIDER_LENGTH,
});
