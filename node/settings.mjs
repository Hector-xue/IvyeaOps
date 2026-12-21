import { AuthError, readJson, writeJson } from "./auth.mjs";
import { saveSettings, settingsResponse } from "./config.mjs";
import { SettingsEffectError, settingsEffectCapabilities } from "./settings-side-effects.mjs";
import { configureSearch, searchStatus } from "./search-config.mjs";
import { aiCallLog, settingsHealth } from "./settings-diagnostics.mjs";

const SETTINGS_PATH = "/api/settings";
const SEARCH_PATH = "/api/settings/search";
const HEALTH_PATH = "/api/settings/health";
const AI_LOG_PATH = "/api/settings/ai-log";
const EFFECTS_BASE = "/api/settings/effects";
const EFFECTS_CAPABILITIES = `${EFFECTS_BASE}/capabilities`;

function errorPayload(error, fallback = "Node settings service internal error") {
  return {
    detail: error?.detail || error?.message || fallback,
    ...(error?.code ? { code: String(error.code).slice(0, 80) } : {}),
  };
}

function requestIdempotency(request, body) {
  return String(body?.idempotency_key || request.headers["idempotency-key"] || "").trim();
}

function ownerOf(principal) {
  return String(principal?.email || principal?.username || principal?.id || "admin").slice(0, 240);
}

function requireSettingsObject(body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new AuthError(422, "请求体不是有效对象");
  if (!body.settings || typeof body.settings !== "object" || Array.isArray(body.settings)) {
    throw new AuthError(422, "settings 必须是对象");
  }
  return body.settings;
}

function requirePlanId(body) {
  const planId = String(body?.plan_id || "").trim();
  if (!planId || planId.length > 180) throw new AuthError(422, "plan_id 必须有效");
  return planId;
}

function sendError(response, error) {
  if (error instanceof AuthError || error instanceof SettingsEffectError || Number.isInteger(error?.status)) {
    writeJson(response, error.status || 400, errorPayload(error));
  } else if (!response.headersSent) {
    writeJson(response, 500, { detail: "Node settings service internal error" });
  } else {
    response.destroy(error);
  }
}

async function handleDiagnosticsRoute(request, response, pathname, { authService, backendUrl, dataDir, runtime } = {}) {
  const isHealth = pathname === HEALTH_PATH;
  const isAiLog = pathname === AI_LOG_PATH;
  if (!isHealth && !isAiLog) return false;
  // A configured FastAPI deployment remains authoritative for diagnostics that
  // may include live integrations or the Python in-memory AI call log.
  if (backendUrl) return false;
  try {
    authService.principal(request);
    if (request.method !== "GET") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed" }, { allow: "GET" });
      return true;
    }
    const env = runtime?.providerEnv || process.env;
    const payload = isHealth
      ? settingsHealth({ dataDir, provider: runtime?.provider, env })
      : aiCallLog();
    writeJson(response, 200, payload, { "cache-control": "no-store" });
  } catch (error) {
    sendError(response, error);
  }
  return true;
}

async function handleSearchRoute(request, response, pathname, { authService, backendUrl } = {}) {
  if (pathname !== SEARCH_PATH || !["GET", "POST"].includes(request.method)) return false;
  // Keep a configured FastAPI deployment authoritative for this sidecar-owned
  // operation. The Node-only facade below is used only when no backend exists.
  if (backendUrl) return false;
  try {
    if (request.method === "GET") {
      authService.principal(request);
      writeJson(response, 200, searchStatus(), { "cache-control": "no-store" });
      return true;
    }
    authService.ensureOrigin(request);
    authService.principal(request);
    const body = await readJson(request);
    const result = configureSearch(body);
    writeJson(response, result.status === 501 ? 200 : result.status, result.body, { "cache-control": "no-store" });
  } catch (error) {
    sendError(response, error);
  }
  return true;
}

async function handleEffectRoute(request, response, pathname, { authService, effectService } = {}) {
  const isPlan = pathname === `${EFFECTS_BASE}/plan` && request.method === "POST";
  const isApply = pathname === `${EFFECTS_BASE}/apply` && request.method === "POST";
  const isStatus = pathname === `${EFFECTS_BASE}/status` && request.method === "GET";
  const isCapabilities = pathname === EFFECTS_CAPABILITIES && request.method === "GET";
  const isRollback = pathname === `${EFFECTS_BASE}/rollback` && request.method === "POST";
  if (!isPlan && !isApply && !isStatus && !isCapabilities && !isRollback) return false;
  try {
    authService.ensureOrigin(request);
    const principal = authService.requireAdmin(request);
    const owner = ownerOf(principal);
    if (!effectService) throw new SettingsEffectError("settings effect service is unavailable", "settings_effects_unavailable", 503);
    if (isCapabilities) {
      writeJson(response, 200, effectService.capabilities?.() || settingsEffectCapabilities());
      return true;
    }
    if (isStatus) {
      const query = new URL(request.url || "/", "http://ivyea-ops.local").searchParams;
      writeJson(response, 200, effectService.status({ planId: query.get("plan_id") || "", owner }));
      return true;
    }
    const body = await readJson(request);
    if (isPlan) {
      writeJson(response, 200, effectService.plan({
        settings: body?.settings || {},
        actions: body?.actions,
        owner,
        idempotencyKey: requestIdempotency(request, body),
        expectedVersion: body?.expected_version,
        source: body?.source || "settings_plan",
      }));
      return true;
    }
    if (isApply) {
      writeJson(response, 200, await effectService.apply({
        planId: requirePlanId(body),
        owner,
        retry: body?.retry === true,
      }));
      return true;
    }
    writeJson(response, 200, await effectService.rollback({ planId: requirePlanId(body), owner }));
    return true;
  } catch (error) {
    sendError(response, error);
    return true;
  }
}

/** Handle local settings persistence and the fixture-only effect facade. */
export async function handleSettingsRoute(
  request,
  response,
  pathname,
  { authService, dataDir, effectService, backendUrl, runtime } = {},
) {
  if (!authService) return false;
  if (await handleDiagnosticsRoute(request, response, pathname, { authService, backendUrl, dataDir, runtime })) return true;
  if (await handleSearchRoute(request, response, pathname, { authService, backendUrl })) return true;
  if (await handleEffectRoute(request, response, pathname, { authService, effectService })) return true;
  if (pathname !== SETTINGS_PATH || request.method !== "PATCH") return false;

  try {
    authService.ensureOrigin(request);
    const principal = authService.requireAdmin(request);
    const body = await readJson(request);
    const settings = requireSettingsObject(body);
    if (!effectService) throw new SettingsEffectError("settings effect service is unavailable", "settings_effects_unavailable", 503);
    const result = await effectService.saveSettingsAndApply({
      settings,
      actions: body.actions,
      owner: ownerOf(principal),
      idempotencyKey: requestIdempotency(request, body),
      expectedVersion: body.expected_version,
      source: "settings_patch",
    });
    writeJson(response, 200, {
      ...settingsResponse({ dataDir }),
      settings_saved: true,
      version: result.version,
      side_effects: result.sideEffects,
      replayed: Boolean(result.replayed),
    }, { "cache-control": "no-store" });
  } catch (error) {
    sendError(response, error);
  }
  return true;
}
