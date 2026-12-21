import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { AuthError } from "./auth.mjs";
import { readSettingsFile, saveSettings } from "./config.mjs";
import { createServer } from "./server.mjs";
import { FixtureProvider } from "./runtime-provider.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const SECRET = "phase33-process-settings-secret";
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
  lingxing_operate_enabled: "false",
};

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase33-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return { id: user, email: `${user}@example.test`, role: "user", permissions: [] };
    },
    close() {},
  };
}

function fixtureProvider(dataDir) {
  return new FixtureProvider({
    dataDir,
    env: runtimeEnv,
    settings: { ivyea_agent_provider: "fixture", ivyea_agent_model: "fixture-chat" },
  });
}

async function listen(server) {
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  return `http://127.0.0.1:${server.address().port}`;
}

async function json(base, path) {
  const response = await fetch(`${base}${path}`, { headers: { "x-phase33-user": "alice" } });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, raw, body };
}

async function child(dataDir, mode) {
  if (mode === "write") {
    saveSettings({ sorftime_key: SECRET, sellersprite_key: `${SECRET}-seller`, brain_root: dataDir }, { dataDir });
  }
  const server = createServer({
    auth: fixtureAuth(),
    dataDir,
    provider: fixtureProvider(dataDir),
    runtimeEnv,
    fetchImpl: async () => { throw new Error("network forbidden"); },
  });
  const base = await listen(server);
  try {
    const health = await json(base, "/api/settings/health");
    assert.equal(health.response.status, 200);
    assert.equal(health.body.runtime, "node-native");
    assert.equal(health.body.source, "node_settings_diagnostics");
    assert.equal(health.body.external_transport, false);
    assert.equal(health.body.provenance.network_probe, false);
    assert.equal(health.body.provenance.process_probe, false);
    assert.doesNotMatch(health.raw, /phase33-process-settings-secret/);

    const log = await json(base, "/api/settings/ai-log");
    assert.equal(log.response.status, 200);
    assert.deepEqual(log.body.calls, []);
    assert.equal(log.body.sidecar_required, true);
    assert.doesNotMatch(log.raw, /phase33-process-settings-secret/);

    const rawSettings = JSON.stringify(readSettingsFile(dataDir));
    assert.doesNotMatch(rawSettings, /phase33-process-settings-secret/);
    process.stdout.write(JSON.stringify({ mode, health_source: health.body.source, ai_log_source: log.body.source }) + "\n");
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

function spawnChild(dataDir, mode) {
  return new Promise((resolve, reject) => {
    const childProcess = spawn(process.execPath, [SCRIPT, dataDir, mode], {
      env: { ...process.env, ...runtimeEnv },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    childProcess.stdout.on("data", (chunk) => { stdout += chunk; });
    childProcess.stderr.on("data", (chunk) => { stderr += chunk; });
    childProcess.once("error", reject);
    childProcess.once("exit", (code, signal) => {
      if (code === 0) resolve({ stdout, stderr });
      else reject(new Error(`phase33 child ${mode} exited ${code ?? signal}: ${stderr || stdout}`));
    });
  });
}

async function main() {
  const shared = await mkdtemp(join(tmpdir(), "ivyea-ops-phase33-process-"));
  const isolated = await mkdtemp(join(tmpdir(), "ivyea-ops-phase33-empty-"));
  try {
    const write = await spawnChild(shared, "write");
    assert.match(write.stdout, /"mode":"write"/);
    const replay = await spawnChild(shared, "replay");
    assert.match(replay.stdout, /"mode":"replay"/);
    const empty = await spawnChild(isolated, "replay");
    assert.match(empty.stdout, /"mode":"replay"/);
    assert.doesNotMatch(JSON.stringify(readSettingsFile(isolated)), /phase33-process-settings-secret/);
    process.stdout.write("phase33-process-probe: passed; settings health stayed local-only, AI log remained an explicit empty compatibility result, secrets were redacted, and shared/isolated process readback was deterministic\n");
  } finally {
    await rm(shared, { recursive: true, force: true });
    await rm(isolated, { recursive: true, force: true });
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const mode = process.argv[3] || "";
  const run = mode ? child(process.argv[2], mode) : main();
  run.catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
}
