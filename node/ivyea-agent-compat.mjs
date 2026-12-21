import { getSetting } from "./config.mjs";
import { AuthError, writeJson } from "./auth.mjs";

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
 * truth for live health/version/upgrade behavior.
 */
export async function handleIvyeaAgentRoute(
  request,
  response,
  pathname,
  { authService, backendUrl, dataDir, env = process.env } = {},
) {
  const isStatus = pathname === "/api/ivyea-agent/status";
  const isVersion = pathname === "/api/ivyea-agent/version";
  const isUpgrade = pathname === "/api/ivyea-agent/upgrade";
  const isUpgradeProgress = pathname === "/api/ivyea-agent/upgrade/progress";
  if (!isStatus && !isVersion && !isUpgrade && !isUpgradeProgress) return false;
  if (backendUrl) return false;

  const principal = authenticate(authService, request, response);
  if (!principal) return true;
  void principal;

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
