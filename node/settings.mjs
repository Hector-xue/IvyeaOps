import { AuthError, readJson, writeJson } from "./auth.mjs";
import { saveSettings, settingsResponse } from "./config.mjs";
import { syncRelay } from "./mcp-relay.mjs";

const SETTINGS_PATH = "/api/settings";

/** Handle only the core settings persistence route; probes and actions stay in FastAPI. */
export async function handleSettingsRoute(
  request,
  response,
  pathname,
  { authService, dataDir, relayUrl } = {},
) {
  if (!authService || pathname !== SETTINGS_PATH || request.method !== "PATCH") return false;

  try {
    // FastAPI's origin middleware runs before the route dependency, so preserve
    // that ordering for the local replacement as well.
    authService.ensureOrigin(request);
    authService.requireAdmin(request);
    const body = await readJson(request);
    if (!body || typeof body !== "object" || Array.isArray(body)) {
      throw new AuthError(422, "请求体不是有效对象");
    }
    const settings = body.settings;
    if (!settings || typeof settings !== "object" || Array.isArray(settings)) {
      throw new AuthError(422, "settings 必须是对象");
    }
    saveSettings(settings, { dataDir });
    try {
      syncRelay({ dataDir, relayUrl });
    } catch {
      // The local settings write remains authoritative; relay synchronization
      // is a best-effort side effect with no credential-bearing diagnostics.
    }
    writeJson(response, 200, settingsResponse({ dataDir }), { "cache-control": "no-store" });
  } catch (error) {
    if (error instanceof AuthError || Number.isInteger(error?.status)) {
      writeJson(response, error.status, { detail: error.detail || error.message });
    } else if (!response.headersSent) {
      writeJson(response, 500, { detail: "Node settings service internal error" });
    } else {
      response.destroy(error);
    }
  }
  return true;
}
