import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { AuthError } from "./auth.mjs";
import { readSettingsFile } from "./config.mjs";
import { createServer } from "./server.mjs";
import { FixtureProvider } from "./runtime-provider.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const ALLOWED_ORIGIN = "https://phase32.example";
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
      const user = String(request.headers["x-phase32-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return { id: user, email: `${user}@example.test`, role: "user", tenant_id: "tenant-a", permissions: [] };
    },
    ensureOrigin(request) {
      if (["POST", "PUT", "PATCH", "DELETE"].includes(String(request.method || "").toUpperCase()) && request.headers.origin !== ALLOWED_ORIGIN) {
        throw new AuthError(403, "origin not allowed");
      }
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

function headers() {
  return { "x-phase32-user": "alice", origin: ALLOWED_ORIGIN };
}

function listen(server) {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolve(`http://127.0.0.1:${server.address().port}`));
  });
}

async function json(base, path, options = {}) {
  const init = {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: { ...(options.body === undefined ? {} : { "content-type": "application/json" }), ...headers(), ...(options.headers || {}) },
  };
  if (options.body !== undefined) init.body = JSON.stringify(options.body);
  const response = await fetch(`${base}${path}`, init);
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, raw, body };
}

async function child(dataDir, mode) {
  const server = createServer({
    auth: fixtureAuth(),
    dataDir,
    provider: fixtureProvider(dataDir),
    runtimeEnv,
  });
  const base = await listen(server);
  try {
    const health = await json(base, "/v1/health");
    assert.equal(health.response.status, 200);
    assert.equal(health.body.compatibility.complete, false);
    assert.equal(health.body.compatibility.not_complete, true);
    assert.equal(health.body.compatibility.capabilities.search_config_status, true);
    assert.equal(health.body.compatibility.capabilities.search_config_clear, true);
    assert.equal(health.body.compatibility.capabilities.search_external_configure, false);
    assert.equal(health.body.boundaries.listing_sellersprite.sellersprite_browser_enabled, false);
    assert.equal(health.body.boundaries.listing_sellersprite.listing_publish_execution_enabled, false);
    assert.equal(health.body.boundaries.business_integrations.erp.listing_evidence, "candidate_only_preview");

    const bootstrap = await json(base, "/v1/system/bootstrap");
    assert.equal(bootstrap.response.status, 200);
    assert.equal(bootstrap.body.complete, false);
    const manifest = await json(base, "/v1/manifest");
    assert.equal(manifest.response.status, 200);
    assert.ok(manifest.body.routes.native.some((route) => String(route).includes("config/search")));

    if (mode === "write") {
      const delegated = await json(base, "/v1/config/search", {
        method: "POST", body: { api_key: "phase32-process-secret", provider: "tavily" },
      });
      assert.equal(delegated.response.status, 501);
      assert.equal(delegated.body.ok, false);
      assert.equal(delegated.body.error, "sidecar_required");
      assert.doesNotMatch(delegated.raw, /phase32-process-secret/);

      const apiDelegated = await json(base, "/api/settings/search", {
        method: "POST", body: { api_key: "phase32-api-secret" },
      });
      assert.equal(apiDelegated.response.status, 200);
      assert.equal(apiDelegated.body.ok, false);
      assert.doesNotMatch(apiDelegated.raw, /phase32-api-secret/);

      const cleared = await json(base, "/v1/config/search", { method: "POST", body: { clear: true } });
      assert.equal(cleared.response.status, 200);
      assert.equal(cleared.body.local_reset, true);
      assert.equal(cleared.body.sidecar_reset, false);
      assert.equal(readSettingsFile(dataDir).search_api_key, undefined);
      assert.equal(readSettingsFile(dataDir).search_provider, undefined);
      process.stdout.write(JSON.stringify({ mode, provider: cleared.body.provider, configured: cleared.body.configured }) + "\n");
      return;
    }

    const status = await json(base, "/v1/config/search");
    assert.equal(status.response.status, 200);
    assert.equal(status.body.provider, "builtin");
    assert.equal(status.body.configured, false);
    assert.equal(status.body.credentials_persisted, false);
    assert.doesNotMatch(status.raw, /phase32-process-secret|phase32-api-secret/);
    const apiStatus = await json(base, "/api/settings/search");
    assert.equal(apiStatus.response.status, 200);
    assert.equal(apiStatus.body.provider, "builtin");
    assert.equal(apiStatus.body.configured, false);
    assert.equal(readSettingsFile(dataDir).search_api_key, undefined);
    assert.equal(readSettingsFile(dataDir).search_base_url, undefined);
    const logs = await json(base, "/v1/system/service/logs?lines=20");
    assert.equal(logs.response.status, 200);
    assert.doesNotMatch(logs.raw, /phase32-process-secret|phase32-api-secret/);
    process.stdout.write(JSON.stringify({ mode, provider: status.body.provider, configured: status.body.configured }) + "\n");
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
      else reject(new Error(`phase32 child ${mode} exited ${code ?? signal}: ${stderr || stdout}`));
    });
  });
}

async function parent() {
  const shared = await mkdtemp(join(tmpdir(), "ivyea-ops-phase32-process-"));
  const isolated = await mkdtemp(join(tmpdir(), "ivyea-ops-phase32-empty-"));
  try {
    const write = await spawnChild(shared, "write");
    assert.match(write.stdout, /"mode":"write"/);
    const replay = await spawnChild(shared, "replay");
    assert.match(replay.stdout, /"mode":"replay"/);
    const empty = await spawnChild(isolated, "replay");
    assert.match(empty.stdout, /"mode":"replay"/);
    assert.equal(readSettingsFile(isolated).search_api_key, undefined);
    process.stdout.write("phase32-process-probe: passed; search configuration remained sidecar-only, secrets were not persisted or replayed, and an isolated dataDir stayed empty\n");
  } finally {
    await rm(shared, { recursive: true, force: true });
    await rm(isolated, { recursive: true, force: true });
  }
}

if (process.argv[2] && process.argv[3]) await child(process.argv[2], process.argv[3]);
else await parent();
