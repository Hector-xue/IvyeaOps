import { existsSync, readFileSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { loadSettings } from "./config.mjs";

const PACKAGE_VERSION = (() => {
  try {
    const packageJson = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));
    return String(packageJson?.version || "dev");
  } catch {
    return "dev";
  }
})();

const PATH_FIELDS = Object.freeze([
  ["hermes_db", "hermes_db"],
  ["codex_db", "codex_db"],
  ["feishu_codex_db", "feishu_codex_db"],
  ["kiro_gateway_db", "kiro_gateway_db"],
  ["kiro_cli_db", "kiro_cli_db"],
  ["kiro_cli_sessions_dir", "kiro_cli_sessions_dir"],
  ["claude_projects_dir", "claude_projects_dir"],
]);

const RUNNER_FIELDS = Object.freeze([
  ["hermes_bin", "Hermes"],
  ["codex_bin", "Codex"],
  ["claude_bin", "Claude"],
  ["kiro_cli_bin", "Kiro"],
]);

function text(value) {
  return String(value ?? "").trim();
}

function localPathStatus(value, { directory = false } = {}) {
  const configured = text(value);
  if (!configured) {
    return {
      ok: false,
      configured: false,
      detail: directory ? "not configured" : "not configured path",
      source: "node_settings",
      probe: false,
      external_transport: false,
    };
  }
  try {
    const stat = statSync(configured);
    const valid = directory ? stat.isDirectory() : stat.isFile();
    return {
      ok: valid,
      configured: true,
      detail: valid ? configured : `${configured} is not a ${directory ? "directory" : "file"}`,
      source: "node_settings",
      probe: false,
      external_transport: false,
      execution: false,
    };
  } catch {
    return {
      ok: false,
      configured: true,
      detail: `path not found: ${configured}`,
      source: "node_settings",
      probe: false,
      external_transport: false,
      execution: false,
    };
  }
}

function configuredStatus(settings, key, label) {
  const configured = Boolean(text(settings?.[key]));
  return {
    ok: configured,
    configured,
    detail: configured
      ? `${label} is configured; Node transport is disabled`
      : "not configured",
    source: "node_settings",
    probe: false,
    external_transport: false,
    sidecar_required: true,
  };
}

function providerStatus(provider) {
  let raw = {};
  try {
    raw = provider?.health?.() || {};
  } catch {
    raw = {};
  }
  const providerId = text(raw.provider);
  const fixture = providerId === "fixture";
  const available = fixture && Boolean(raw.available);
  return {
    ok: available,
    configured: Boolean(raw.configured),
    detail: fixture
      ? (available ? "Node fixture provider is ready; no network probe" : "Node fixture provider is unavailable")
      : (providerId ? "External provider status is not probed by Node" : "Node provider is not configured"),
    agent: providerId || "node-runtime",
    provider: providerId || null,
    model: text(raw.model) || null,
    source: fixture ? "node_fixture" : "node_provider_metadata",
    fixture_only: fixture,
    probe: false,
    external_transport: false,
    sidecar_required: !fixture,
  };
}

function runnerStatus(settings, key, label) {
  const status = localPathStatus(settings?.[key]);
  return {
    ...status,
    detail: status.configured
      ? (status.ok ? `${label} path exists; execution is disabled` : status.detail)
      : "not configured; Node does not resolve PATH or run external agents",
    runner: label,
    execution: false,
  };
}

function integrationsStatus(settings) {
  return Object.fromEntries(PATH_FIELDS.map(([key, name]) => [name, localPathStatus(settings?.[key], { directory: key.endsWith("_dir") || key.endsWith("_sessions_dir") })]));
}

function brainRootStatus(settings, env) {
  const configured = text(settings?.brain_root) || text(env?.IVYEA_OPS_BRAIN_ROOT) || join(homedir(), "brain");
  return {
    ...localPathStatus(configured, { directory: true }),
    detail: existsSync(configured) ? configured : `directory not found: ${configured}`,
    source: text(settings?.brain_root) || text(env?.IVYEA_OPS_BRAIN_ROOT) ? "node_settings" : "node_default",
  };
}

export function settingsHealth({ dataDir, provider, env = process.env } = {}) {
  const settings = loadSettings({ dataDir });
  const providerRow = providerStatus(provider);
  const imageConfigured = Boolean(text(settings.image_model) || text(settings.image_api_key) || text(settings.image_base_url));
  return {
    runtime: "node-native",
    source: "node_settings_diagnostics",
    fixture_only: true,
    external_transport: false,
    sidecar_probe: false,
    child_process: false,
    version: { ok: true, detail: PACKAGE_VERSION, source: "node_package", probe: false },
    ai_chain: {
      text: providerRow,
      vision: {
        ok: false,
        configured: Boolean(text(settings.vision_model) || text(settings.vision_api_key) || text(settings.vision_base_url)),
        tier: 0,
        tier_label: "Node facade: not probed",
        detail: "Vision capability is not probed by the Node settings facade",
        source: "node_settings_diagnostics",
        probe: false,
        external_transport: false,
        sidecar_required: true,
      },
    },
    ivyea_agent: {
      ok: false,
      configured: Boolean(text(settings.ivyea_agent_url)),
      detail: "IvyeaAgent sidecar is not probed by Node",
      source: "node_settings_diagnostics",
      probe: false,
      external_transport: false,
      sidecar_required: true,
    },
    image: {
      ok: false,
      configured: imageConfigured,
      detail: imageConfigured
        ? "Image provider is configured; Node does not probe or transport image requests"
        : "not configured",
      source: "node_settings_diagnostics",
      probe: false,
      external_transport: false,
      sidecar_required: true,
    },
    sorftime: configuredStatus(settings, "sorftime_key", "Sorftime API key"),
    sellersprite: {
      ...configuredStatus(settings, "sellersprite_key", "SellerSprite API key"),
      browser_enabled: false,
      browser_storage_access: false,
      cookie_access: false,
      token_access: false,
    },
    brain_root: brainRootStatus(settings, env),
    runners: Object.fromEntries(RUNNER_FIELDS.map(([key, label]) => [key.replace("_bin", ""), runnerStatus(settings, key, label)])),
    integrations: integrationsStatus(settings),
    provenance: {
      runtime: "node-native",
      source: "node_settings_diagnostics",
      fixture_only: true,
      external_transport: false,
      network_probe: false,
      process_probe: false,
      sidecar_health: "not_probed",
      unsupported_python_checks: ["network", "IvyeaAgent", "CLI discovery", "vision readiness"],
    },
  };
}

export function aiCallLog() {
  return {
    calls: [],
    runtime: "node-native",
    source: "node_empty_compatibility_log",
    fixture_only: true,
    external_transport: false,
    redacted: true,
    sidecar_required: true,
    data_gap: "Python ai_synthesis_service keeps an in-memory call log that Node does not read",
    provenance: {
      runtime: "node-native",
      source: "node_empty_compatibility_log",
      external_transport: false,
      sidecar_probe: false,
    },
  };
}
