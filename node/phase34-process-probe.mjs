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
const SECRET = "phase34-process-agent-secret";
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
      const user = String(request.headers["x-phase34-user"] || "");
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
  const response = await fetch(`${base}${path}`, { headers: { "x-phase34-user": "alice" } });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, raw, body };
}

async function child(dataDir, mode) {
  if (mode === "write") {
    saveSettings({
      ivyea_agent_url: "https://agent.fixture.test:8765/",
      ivyea_agent_token: SECRET,
      sellersprite_key: `${SECRET}-seller`,
      listing_publish_execution_enabled: true,
      lingxing_operate_enabled: true,
    }, { dataDir });
  }
  const persistedSettings = readSettingsFile(dataDir);
  const expectedBaseUrl = String(persistedSettings.ivyea_agent_url || "http://127.0.0.1:8765").replace(/\/$/, "");
  const server = createServer({
    auth: fixtureAuth(),
    dataDir,
    provider: fixtureProvider(dataDir),
    runtimeEnv,
    fetchImpl: async () => { throw new Error("network forbidden"); },
  });
  const base = await listen(server);
  try {
    const status = await json(base, "/api/ivyea-agent/status");
    assert.equal(status.response.status, 200);
    assert.equal(status.body.runtime, "node-native");
    assert.equal(status.body.source, "node_ivyea_agent_compat");
    assert.equal(status.body.available, false);
    assert.equal(status.body.sidecar_probe, false);
    assert.equal(status.body.external_transport, false);
    assert.equal(status.body.token_configured, Boolean(persistedSettings.ivyea_agent_token));
    assert.equal(status.body.base_url, expectedBaseUrl);
    assert.doesNotMatch(status.raw, /phase34-process-agent-secret/);

    const version = await json(base, "/api/ivyea-agent/version");
    assert.equal(version.response.status, 200);
    assert.equal(version.body.version, "");
    assert.equal(version.body.latest_known, false);
    assert.equal(version.body.sidecar_required, true);
    assert.doesNotMatch(version.raw, /phase34-process-agent-secret/);

    const upgrade = await fetch(`${base}/api/ivyea-agent/upgrade`, {
      method: "POST",
      headers: { "x-phase34-user": "alice", "content-type": "application/json" },
      body: "{}",
    });
    const upgradeRaw = await upgrade.text();
    assert.equal(upgrade.status, 501);
    assert.doesNotMatch(upgradeRaw, /phase34-process-agent-secret/);

    assert.doesNotMatch(JSON.stringify(readSettingsFile(dataDir)), /phase34-process-agent-secret/);
    process.stdout.write(JSON.stringify({ mode, status_source: status.body.source, version_source: version.body.source, base_url: status.body.base_url }) + "\n");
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
      else reject(new Error(`phase34 child ${mode} exited ${code ?? signal}: ${stderr || stdout}`));
    });
  });
}

async function main() {
  const shared = await mkdtemp(join(tmpdir(), "ivyea-ops-phase34-process-"));
  const isolated = await mkdtemp(join(tmpdir(), "ivyea-ops-phase34-empty-"));
  try {
    const write = await spawnChild(shared, "write");
    assert.match(write.stdout, /"mode":"write"/);
    const replay = await spawnChild(shared, "replay");
    assert.match(replay.stdout, /"mode":"replay"/);
    const empty = await spawnChild(isolated, "replay");
    assert.match(empty.stdout, /"mode":"replay"/);
    assert.doesNotMatch(JSON.stringify(readSettingsFile(isolated)), /phase34-process-agent-secret/);
    process.stdout.write("phase34-process-probe: passed; status/version stayed local metadata-only, secrets remained redacted across fresh processes, and upgrade stayed sidecar_required\n");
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
