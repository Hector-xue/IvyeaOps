import { getSetting } from "./config.mjs";
import { AuthError, writeJson } from "./auth.mjs";
import { modelProviderCatalog, modelProviderModels } from "./model-config.mjs";
import { ivyeaOpsToolsCatalog, ivyeaOpsToolsUnavailable } from "./ivyea-ops-tools.mjs";

const AGENT_URL_ENV = "IVYEA_AGENT_URL";
const AGENT_TOKEN_ENV = "IVYEA_AGENT_TOKEN";
const AGENT_API_TOKEN_ENV = "IVYEA_API_TOKEN";

function text(value) {
  return String(value ?? "").trim();
}

function configuredAgentUrl({ dataDir, env = process.env } = {}) {
  const raw = text(getSetting("ivyea_agent_url", { dataDir, env }));
  if (!raw) return "";
  try {
    const parsed = new URL(raw);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
    // The URL is display metadata only. Never expose userinfo, query strings,
    // or fragments because deployments sometimes put credentials in them.
    parsed.username = "";
    parsed.password = "";
    parsed.search = "";
    parsed.hash = "";
    return parsed.toString().replace(/\/$/, "");
  } catch {
    return "";
  }
}

function tokenConfigured({ dataDir, env = process.env } = {}) {
  return Boolean(
    text(getSetting("ivyea_agent_token", { dataDir, env }))
      || text(env?.[AGENT_TOKEN_ENV])
      || text(env?.[AGENT_API_TOKEN_ENV]),
  );
}

function provenance() {
  return {
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    sidecar_probe: false,
    child_process: false,
    redacted: true,
  };
}

function sidecarBoundary(detail) {
  return {
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    sidecar_probe: false,
    child_process: false,
    sidecar_required: true,
    delegation: "fastapi_sidecar",
    boundary: "fastapi_sidecar",
    data_gap: detail,
    provenance: provenance(),
  };
}

function localStatus({ dataDir, env } = {}) {
  const baseUrl = configuredAgentUrl({ dataDir, env });
  return {
    ok: false,
    available: false,
    base_url: baseUrl,
    token_configured: tokenConfigured({ dataDir, env }),
    health: null,
    error: "sidecar_required",
    ...sidecarBoundary("Node does not probe or transport IvyeaAgent health; FastAPI remains authoritative"),
  };
}

function localVersion({ dataDir, env } = {}) {
  return {
    // Empty version fields are intentional: Node has no IvyeaAgent install and
    // must not infer one from the IvyeaOps package version or run a CLI probe.
    version: "",
    available: false,
    installed: "",
    latest: "",
    update_available: false,
    latest_known: false,
    frozen: false,
    error: "sidecar_required",
    ...sidecarBoundary("Installed/latest IvyeaAgent versions require sidecar CLI and release checks"),
    base_url: configuredAgentUrl({ dataDir, env }),
    token_configured: tokenConfigured({ dataDir, env }),
  };
}

function delegatedUpgrade(pathname) {
  const detail = pathname.endsWith("/progress")
    ? "IvyeaAgent upgrade progress remains owned by the FastAPI sidecar"
    : "IvyeaAgent upgrade remains owned by the FastAPI sidecar; Node never executes upgrades";
  return {
    ok: false,
    started: false,
    already_running: false,
    phase: "idle",
    percent: 0,
    before: "",
    after: "",
    error: "sidecar_required",
    ...sidecarBoundary(detail),
  };
}

function methodNotAllowed(response, allow) {
  writeJson(response, 405, {
    detail: "Method Not Allowed",
    error: "method_not_allowed",
    runtime: "node-native",
  }, { allow });
}

function skillAliasUnavailable(response) {
  writeJson(response, 503, {
    ok: false,
    skills: [],
    error: "sidecar_required",
    detail: "Node skill aliases require the local compatibility runtime; FastAPI remains authoritative for the live agent skill store",
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    child_process: false,
    sidecar_required: true,
    delegation: "fastapi_sidecar",
    boundary: "fastapi_sidecar",
  }, { "cache-control": "no-store", "retry-after": "60" });
}

function modelAliasUnavailable(response, { providerId = "" } = {}) {
  writeJson(response, 503, {
    ok: false,
    ...(providerId ? { provider: providerId, provider_id: providerId, catalog: null } : { providers: [], active: null }),
    error: "sidecar_required",
    detail: "Node model aliases require the local compatibility runtime; live IvyeAgent provider discovery remains FastAPI-owned",
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    child_process: false,
    sidecar_required: true,
    delegation: "fastapi_sidecar",
    boundary: "fastapi_sidecar",
  }, { "cache-control": "no-store", "retry-after": "60" });
}

function opsToolsAliasUnavailable(response) {
  writeJson(response, 503, ivyeaOpsToolsUnavailable(), { "cache-control": "no-store", "retry-after": "60" });
}

function consoleWorkspacesAliasUnavailable(response) {
  writeJson(response, 503, {
    ok: false,
    workspaces: [],
    error: "sidecar_required",
    detail: "Node workspace metadata requires the local compatibility runtime; FastAPI remains authoritative for the live console index",
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    sidecar_required: true,
    delegation: "fastapi_sidecar",
    boundary: "fastapi_sidecar",
    owner_scoped: true,
    tenant_scoped: true,
    session_scoped: false,
  }, { "cache-control": "no-store", "retry-after": "60" });
}

function consoleWorkspacesAliasDelegated(response, { pathBound = false } = {}) {
  writeJson(response, 501, {
    ok: false,
    workspaces: [],
    error: "sidecar_required",
    detail: pathBound
      ? "Filesystem-bound workspace deletion remains on the FastAPI sidecar"
      : "Workspace creation remains on the FastAPI sidecar",
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    sidecar_required: true,
    delegation: "fastapi_sidecar",
    boundary: "fastapi_sidecar",
    owner_scoped: true,
    tenant_scoped: true,
    session_scoped: false,
    filesystem_binding: "fastapi_sidecar",
    executed: false,
  }, { "cache-control": "no-store" });
}

function consoleFilesAliasUnavailable(response, { route = "" } = {}) {
  writeJson(response, 503, {
    ok: false,
    ...(route === "session_files" ? { files: [] } : {}),
    error: "sidecar_required",
    detail: "Node console file aliases require the local opaque compatibility runtime; the live FastAPI file index and physical paths remain sidecar-owned",
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    sidecar_required: true,
    delegation: "fastapi_sidecar",
    boundary: "fastapi_sidecar",
    opaque_file_ids: true,
    physical_paths: false,
    parser: "fastapi_sidecar",
    data_gap: "Node can serve only its owner/tenant/session-scoped compatibility file store; live agent files and Office/PDF parsing remain sidecar-owned",
  }, { "cache-control": "no-store", "retry-after": "60" });
}

function consoleFilesAliasError(response, error) {
  const status = Number(error?.status);
  if (!Number.isInteger(status) || status < 400 || status > 599) return false;
  const sidecar = error?.code === "sidecar_required" || status === 501;
  writeJson(response, status, {
    ok: false,
    error: String(error?.code || "compatibility_error"),
    detail: String(error?.detail || error?.message || "console file compatibility request failed"),
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    ...(sidecar ? { sidecar_required: true, delegation: "fastapi_sidecar", boundary: "fastapi_sidecar" } : {}),
  }, { "cache-control": "no-store" });
  return true;
}

function consoleSessionsAliasUnavailable(response) {
  writeJson(response, 503, {
    ok: false,
    sessions: [],
    workspaces: [],
    agent_available: false,
    total: 0,
    offset: 0,
    has_more: false,
    error: "sidecar_required",
    detail: "Node console session listing requires the local RuntimeStore compatibility runtime; FastAPI remains authoritative for the live console index",
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    sidecar_required: true,
    delegation: "fastapi_sidecar",
    boundary: "fastapi_sidecar",
    owner_scoped: true,
    tenant_scoped: false,
    session_scoped: false,
    data_gap: "Node does not read Python console_sessions.sqlite3, native IvyeaAgent chat_sessions or external console bridge rows",
  }, { "cache-control": "no-store", "retry-after": "60" });
}

function consoleAgentAliasUnavailable(response) {
  writeJson(response, 503, {
    ok: false,
    agent: "ivyea",
    label: "IvyeaAgent",
    chip: "",
    display: "IvyeaAgent",
    per_turn_model: true,
    ready: false,
    error: "sidecar_required",
    detail: "Node console agent brief requires the local RuntimeStore compatibility runtime; FastAPI remains authoritative for the live agent registry",
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    sidecar_required: true,
    delegation: "fastapi_sidecar",
    boundary: "fastapi_sidecar",
    owner_scoped: true,
    tenant_scoped: false,
    session_scoped: true,
    real_ivyea_agent: false,
    data_gap: "Node does not read the FastAPI global-agent registry or external console bridge session ownership",
  }, { "cache-control": "no-store", "retry-after": "60" });
}

function consoleAgentAliasError(response, error) {
  const status = Number(error?.status);
  if (!Number.isInteger(status) || status < 400 || status > 599) return false;
  const sidecar = error?.code === "sidecar_required" || status === 501;
  writeJson(response, status, {
    ok: false,
    agent: "ivyea",
    label: "IvyeaAgent",
    chip: "",
    display: "IvyeaAgent",
    per_turn_model: true,
    ready: false,
    error: String(error?.code || "compatibility_error"),
    detail: String(error?.detail || error?.message || "console agent compatibility request failed"),
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    ...(sidecar ? { sidecar_required: true, delegation: "fastapi_sidecar", boundary: "fastapi_sidecar" } : {}),
    owner_scoped: true,
    tenant_scoped: false,
    session_scoped: true,
  }, { "cache-control": "no-store" });
  return true;
}

function consoleSessionsAliasError(response, error) {
  const status = Number(error?.status);
  if (!Number.isInteger(status) || status < 400 || status > 599) return false;
  const sidecar = error?.code === "sidecar_required" || status === 501;
  writeJson(response, status, {
    ok: false,
    sessions: [],
    workspaces: [],
    error: String(error?.code || "compatibility_error"),
    detail: String(error?.detail || error?.message || "console session compatibility request failed"),
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    ...(sidecar ? { sidecar_required: true, delegation: "fastapi_sidecar", boundary: "fastapi_sidecar" } : {}),
  }, { "cache-control": "no-store" });
  return true;
}

function consoleWorkspacesAlias(response, runtime, principal) {
  const rows = runtime?.compat?.consoleWorkspaces?.(principal);
  if (!Array.isArray(rows)) {
    consoleWorkspacesAliasUnavailable(response);
    return;
  }
  const workspaces = rows.map((row) => ({
    name: String(row?.name || "").slice(0, 120),
    // The local fixture never returns filesystem paths. Path binding is a
    // privileged FastAPI-sidecar operation and must not become a Node leak.
    path: "",
    builtin: Boolean(row?.builtin),
  })).filter((row) => row.name);
  writeJson(response, 200, {
    ok: true,
    workspaces,
    runtime: "node-native",
    source: "node_ivyea_console_workspaces_fixture",
    fixture_only: true,
    external_transport: false,
    sidecar_required: false,
    owner_scoped: true,
    tenant_scoped: true,
    session_scoped: false,
    filesystem_binding: "fastapi_sidecar",
    redacted: true,
    data_gap: "Node serves owner-scoped fixture workspace names only; live FastAPI indexing, filesystem-bound paths and cross-owner administration remain sidecar-owned",
  }, { "cache-control": "no-store" });
}

function modelAliasModels(response, runtime, encodedProviderId, incoming) {
  let providerId;
  try {
    providerId = decodeURIComponent(encodedProviderId);
  } catch {
    writeJson(response, 400, {
      ok: false,
      error: "invalid_provider_id",
      detail: "provider_id is not valid URL encoding",
      runtime: "node-native",
    });
    return true;
  }

  const result = modelProviderModels(providerId, { provider: runtime.provider });
  if (result.status !== 200) {
    writeJson(response, result.status, result.body);
    return true;
  }

  const refreshRequested = ["1", "true", "yes", "on"].includes(
    String(incoming.searchParams.get("refresh") || "").trim().toLowerCase(),
  );
  const normalizedProvider = String(result.body.provider || providerId);
  if (refreshRequested && normalizedProvider !== "fixture") {
    writeJson(response, 501, {
      ok: false,
      error: "sidecar_required",
      provider: normalizedProvider,
      provider_id: normalizedProvider,
      runtime: "node-native",
      source: "node_ivyea_agent_compat",
      fixture_only: true,
      external_transport: false,
      sidecar_required: true,
      delegation: "fastapi_sidecar",
      boundary: "fastapi_sidecar",
      refresh_requested: true,
      refresh_executed: false,
      detail: "Refreshing a live provider model catalog remains on the FastAPI sidecar",
    });
    return true;
  }

  writeJson(response, 200, {
    ok: true,
    catalog: {
      ...result.body,
      provider_id: normalizedProvider,
      source: "node_model_catalog",
    },
    runtime: "node-native",
    source: "node_ivyea_agent_compat",
    fixture_only: true,
    external_transport: false,
    sidecar_required: false,
    refresh_requested: refreshRequested,
    refresh_executed: false,
    data_gap: "This is a static local metadata catalog; live IvyeaAgent discovery and provider probing remain sidecar-owned",
  });
  return true;
}

function authenticate(authService, request, response) {
  if (!authService) return { id: "anonymous", role: "anonymous", email: "anonymous" };
  try {
    return authService.principal(request);
  } catch (error) {
    if (error instanceof AuthError) {
      writeJson(response, error.status, { detail: error.detail });
      return null;
    }
    writeJson(response, 401, { detail: "not authenticated" });
    return null;
  }
}

/**
 * Handle only the read-only IvyeaAgent aliases that can be honest offline.
 * Returning false for a configured backend preserves FastAPI as the source of
 * truth for live health/version/upgrade and the real agent skill store.
 */
export async function handleIvyeaAgentRoute(
  request,
  response,
  pathname,
  { authService, backendUrl, dataDir, env = process.env, runtime = null } = {},
) {
  const isStatus = pathname === "/api/ivyea-agent/status";
  const isVersion = pathname === "/api/ivyea-agent/version";
  const isUpgrade = pathname === "/api/ivyea-agent/upgrade";
  const isUpgradeProgress = pathname === "/api/ivyea-agent/upgrade/progress";
  const isSkills = pathname === "/api/ivyea-agent/skills";
  const isSkillsSearch = pathname === "/api/ivyea-agent/skills/search";
  const isModelProviders = pathname === "/api/ivyea-agent/model/providers";
  const modelModelsMatch = pathname.match(/^\/api\/ivyea-agent\/model\/providers\/([^/]+)\/models$/);
  const isOpsTools = pathname === "/api/ivyea-agent/ops-tools";
  const isConsoleAgent = pathname === "/api/ivyea-agent/console/agent";
  const consoleSessionsMatch = pathname === "/api/ivyea-agent/console/sessions";
  const consoleWorkspacesMatch = pathname.match(/^\/api\/ivyea-agent\/console\/workspaces(?:\/([^/]+))?$/);
  const consoleSessionFilesMatch = pathname.match(/^\/api\/ivyea-agent\/console\/sessions\/([^/]+)\/files$/);
  const consoleFileAliasMatch = pathname.match(/^\/api\/ivyea-agent\/console\/files\/([^/]+)\/(text|raw)$/);
  if (!isStatus && !isVersion && !isUpgrade && !isUpgradeProgress && !isSkills && !isSkillsSearch && !isModelProviders && !modelModelsMatch && !isOpsTools && !isConsoleAgent && !consoleSessionsMatch && !consoleWorkspacesMatch && !consoleSessionFilesMatch && !consoleFileAliasMatch) return false;
  if (backendUrl) return false;

  const principal = authenticate(authService, request, response);
  if (!principal) return true;

  if (isSkills || isSkillsSearch) {
    if (request.method !== "GET") {
      methodNotAllowed(response, "GET");
      return true;
    }
    if (!runtime?.compat?.handle) {
      skillAliasUnavailable(response);
      return true;
    }
    const incoming = new URL(request.url || pathname, "http://ivyea-ops.local");
    const mappedPath = isSkillsSearch ? "/v1/skills/search" : "/v1/skills";
    const mappedRequest = Object.create(request);
    mappedRequest.url = `${mappedPath}${incoming.search}`;
    const handled = await runtime.compat.handle({
      request: mappedRequest,
      response,
      pathname: mappedPath,
      principal,
    });
    if (handled) return true;
    skillAliasUnavailable(response);
    return true;
  }

  if (isModelProviders || modelModelsMatch) {
    if (request.method !== "GET") {
      methodNotAllowed(response, "GET");
      return true;
    }
    if (!runtime?.provider) {
      modelAliasUnavailable(response, { providerId: modelModelsMatch ? modelModelsMatch[1] : "" });
      return true;
    }
    const incoming = new URL(request.url || pathname, "http://ivyea-ops.local");
    if (isModelProviders) {
      writeJson(response, 200, modelProviderCatalog({ provider: runtime.provider }), { "cache-control": "no-store" });
      return true;
    }
    return modelAliasModels(response, runtime, modelModelsMatch[1], incoming);
  }

  if (isConsoleAgent) {
    if (request.method !== "GET") {
      methodNotAllowed(response, "GET");
      return true;
    }
    if (!runtime?.consoleAgent) {
      consoleAgentAliasUnavailable(response);
      return true;
    }
    const incoming = new URL(request.url || pathname, "http://ivyea-ops.local");
    const mappedRequest = Object.create(request);
    mappedRequest.url = `/v1/console/agent${incoming.search}`;
    try {
      const handled = await runtime.consoleAgent(mappedRequest, response, principal);
      if (handled) return true;
    } catch (error) {
      if (consoleAgentAliasError(response, error)) return true;
      throw error;
    }
    consoleAgentAliasUnavailable(response);
    return true;
  }

  if (consoleSessionsMatch) {
    if (request.method !== "GET") {
      methodNotAllowed(response, "GET");
      return true;
    }
    if (!runtime?.consoleSessionList) {
      consoleSessionsAliasUnavailable(response);
      return true;
    }
    const incoming = new URL(request.url || pathname, "http://ivyea-ops.local");
    const mappedRequest = Object.create(request);
    mappedRequest.url = `/v1/console/sessions${incoming.search}`;
    try {
      const handled = await runtime.consoleSessionList(mappedRequest, response, principal);
      if (handled) return true;
    } catch (error) {
      if (consoleSessionsAliasError(response, error)) return true;
      throw error;
    }
    consoleSessionsAliasUnavailable(response);
    return true;
  }

  if (consoleWorkspacesMatch) {
    const workspaceName = consoleWorkspacesMatch[1] || "";
    const isRoot = !workspaceName;
    const allowed = isRoot ? "GET, POST" : "DELETE";
    if ((isRoot && request.method === "GET")) {
      if (!runtime?.compat?.consoleWorkspaces) {
        consoleWorkspacesAliasUnavailable(response);
        return true;
      }
      consoleWorkspacesAlias(response, runtime, principal);
      return true;
    }
    if (isRoot && request.method === "POST") {
      consoleWorkspacesAliasDelegated(response);
      return true;
    }
    if (!isRoot && request.method === "DELETE") {
      consoleWorkspacesAliasDelegated(response, { pathBound: true });
      return true;
    }
    methodNotAllowed(response, allowed);
    return true;
  }

  if (consoleSessionFilesMatch || consoleFileAliasMatch) {
    if (request.method !== "GET") {
      methodNotAllowed(response, "GET");
      return true;
    }
    const route = consoleSessionFilesMatch ? "session_files" : consoleFileAliasMatch[2];
    if (!runtime?.compat?.handle) {
      consoleFilesAliasUnavailable(response, { route });
      return true;
    }
    const incoming = new URL(request.url || pathname, "http://ivyea-ops.local");
    const mappedPath = consoleSessionFilesMatch
      ? `/v1/console/sessions/${consoleSessionFilesMatch[1]}/files`
      : `/v1/console/files/${consoleFileAliasMatch[1]}/${consoleFileAliasMatch[2]}`;
    const mappedRequest = Object.create(request);
    mappedRequest.url = `${mappedPath}${incoming.search}`;
    try {
      const handled = await runtime.compat.handle({
        request: mappedRequest,
        response,
        pathname: mappedPath,
        principal,
      });
      if (handled) return true;
    } catch (error) {
      if (consoleFilesAliasError(response, error)) return true;
      throw error;
    }
    consoleFilesAliasUnavailable(response, { route });
    return true;
  }

  if (isOpsTools) {
    if (request.method !== "GET") {
      methodNotAllowed(response, "GET");
      return true;
    }
    if (!runtime?.compat?.handle) {
      opsToolsAliasUnavailable(response);
      return true;
    }
    const incoming = new URL(request.url || pathname, "http://ivyea-ops.local");
    writeJson(response, 200, ivyeaOpsToolsCatalog({
      module: incoming.searchParams.get("module") || "",
      query: incoming.searchParams.get("query") || "",
    }), { "cache-control": "no-store" });
    return true;
  }

  if (isStatus || isVersion) {
    if (request.method !== "GET") {
      methodNotAllowed(response, "GET");
      return true;
    }
    writeJson(response, 200, isStatus ? localStatus({ dataDir, env }) : localVersion({ dataDir, env }), {
      "cache-control": "no-store",
    });
    return true;
  }

  if (isUpgrade && request.method !== "POST") {
    methodNotAllowed(response, "POST");
    return true;
  }
  if (isUpgradeProgress && request.method !== "GET") {
    methodNotAllowed(response, "GET");
    return true;
  }
  writeJson(response, 501, delegatedUpgrade(pathname), { "cache-control": "no-store" });
  return true;
}

export { configuredAgentUrl, localStatus, localVersion, tokenConfigured };
