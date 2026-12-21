import { platform, release, version } from "node:os";

export const DESKTOP_COMPAT_VERSION = "19.0.0";
export const WINDOWS_ALIASES = Object.freeze(["/v1/windows/capabilities", "/v1/windows/status", "/v1/windows/plan"]);

const SENSITIVE_DETAIL_RE = /(token|secret|password|passwd|credential|cookie|authorization|api[_-]?key|localstorage|sessionstorage|private[_-]?key)/i;

function safeText(value, max = 120) {
  return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max);
}

function requestedAction(value) {
  const action = safeText(value || "status", 80).trim().toLowerCase();
  return /^[a-z][a-z0-9_.:-]{0,79}$/.test(action) ? action : "status";
}

export class DesktopCompatibilityService {
  constructor({ runtime = "node-native", clock = Date.now } = {}) {
    this.runtime = runtime;
    this.clock = clock;
    this.startedAt = Number.isFinite(Number(clock?.())) ? Number(clock()) : Date.now();
    this.closed = false;
  }

  capabilities() {
    return {
      runtime: this.runtime,
      version: DESKTOP_COMPAT_VERSION,
      complete: false,
      platform_update_supported: false,
      plan_only: true,
      executed: false,
      fail_closed: true,
      sidecar_required: true,
      child_process: false,
      shell: false,
      powershell: false,
      browser: false,
      updater: false,
      external_network: false,
      platforms: {
        darwin: { status: "delegated", native: false },
        win32: { status: "delegated", native: false },
        linux: { status: "unsupported", native: false },
      },
      actions: ["capabilities", "status", "plan"],
      sidecar_owner: "fastapi_sidecar",
    };
  }

  status() {
    const caps = this.capabilities();
    return {
      ok: true,
      runtime: this.runtime,
      platform: platform(),
      os_release: safeText(release(), 120),
      node: safeText(version(), 160),
      uptime_ms: Math.max(0, Date.now() - this.startedAt),
      status: "sidecar_required",
      available: false,
      configured: false,
      platform_update_supported: false,
      plan_only: true,
      executed: false,
      fail_closed: true,
      sidecar_required: true,
      capabilities: caps,
      reason: "Node compatibility facade never starts a desktop app, shell, browser, PowerShell or updater.",
    };
  }

  plan(action = "status", details = {}) {
    const normalized = requestedAction(action);
    const safeDetails = details && typeof details === "object" && !Array.isArray(details)
      ? Object.fromEntries(Object.entries(details).slice(0, 20).map(([key, value]) => [safeText(key, 80), SENSITIVE_DETAIL_RE.test(String(key)) ? "[redacted]" : safeText(value, 240)]))
      : {};
    return {
      ok: false,
      runtime: this.runtime,
      action: normalized,
      requested: safeDetails,
      status: "sidecar_required",
      error: "sidecar_required",
      delegation: "fastapi_sidecar",
      boundary: "fastapi_sidecar",
      platform_update_supported: false,
      plan_only: true,
      executed: false,
      fail_closed: true,
      sidecar_required: true,
      child_process: false,
      reason: "Desktop and Windows installation/update remains FastAPI sidecar-owned; no local command is executed.",
    };
  }

  close() { this.closed = true; }
}

export function desktopRoute(pathname) {
  const path = String(pathname || "");
  const prefix = path.startsWith("/v1/windows/") ? "/v1/windows" : "/v1/desktop";
  if (!path.startsWith(`${prefix}/`)) return null;
  const suffix = path.slice(prefix.length + 1);
  if (!["capabilities", "status", "plan"].includes(suffix)) return null;
  return { suffix, alias: prefix === "/v1/windows", prefix };
}