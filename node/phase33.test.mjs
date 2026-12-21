import assert from "node:assert/strict";
import { createServer as createHttpServer } from "node:http";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { AuthError } from "./auth.mjs";
import { saveSettings } from "./config.mjs";
import { createServer } from "./server.mjs";
import { FixtureProvider } from "./runtime-provider.mjs";

const directories = [];
const servers = [];
const backendServers = [];
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
  lingxing_operate_enabled: "false",
};

async function dataDir(prefix = "ivyea-ops-phase33-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase33-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: "user",
        tenant_id: String(request.headers["x-phase33-tenant"] || "tenant-a"),
        permissions: [],
      };
    },
    close() {},
  };
}

function fixtureProvider(directory) {
  return new FixtureProvider({
    dataDir: directory,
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

async function serverFor(directory, options = {}) {
  const server = createServer({
    auth: fixtureAuth(),
    dataDir: directory,
    provider: fixtureProvider(directory),
    runtimeEnv,
    ...options,
  });
  const base = await listen(server);
  servers.push(server);
  return { server, base };
}

function headers(user = "alice") {
  return { "x-phase33-user": user, "x-phase33-tenant": "tenant-a" };
}

async function request(base, path, options = {}) {
  const init = {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: { ...headers(options.user === undefined ? "alice" : options.user), ...(options.headers || {}) },
  };
  if (options.body !== undefined) {
    init.headers["content-type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  const response = await fetch(`${base}${path}`, init);
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, raw, body };
}

async function stop(server) {
  if (server?.listening) await new Promise((resolve) => server.close(resolve));
}

afterEach(async () => {
  for (const server of servers.splice(0)) await stop(server);
  for (const server of backendServers.splice(0)) await stop(server);
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("Phase 33 serves local settings health and an explicit empty AI log without probing or leaking secrets", async () => {
  const directory = await dataDir();
  saveSettings({
    sorftime_key: "phase33-sorftime-secret",
    sellersprite_key: "phase33-sellersprite-secret",
    vision_api_key: "phase33-vision-secret",
    image_model: "configured-image-model",
    brain_root: directory,
    hermes_bin: process.execPath,
  }, { dataDir: directory });
  const calls = [];
  const { base } = await serverFor(directory, { fetchImpl: async () => { calls.push("network"); throw new Error("network forbidden"); } });

  assert.equal((await request(base, "/api/settings/health", { user: "" })).response.status, 401);
  assert.equal((await request(base, "/api/settings/ai-log", { user: "" })).response.status, 401);

  const alice = await request(base, "/api/settings/health", { user: "alice" });
  const bob = await request(base, "/api/settings/health", { user: "bob" });
  assert.equal(alice.response.status, 200);
  assert.equal(bob.response.status, 200);
  assert.deepEqual(alice.body, bob.body);
  assert.equal(alice.body.runtime, "node-native");
  assert.equal(alice.body.source, "node_settings_diagnostics");
  assert.equal(alice.body.external_transport, false);
  assert.equal(alice.body.sidecar_probe, false);
  assert.equal(alice.body.child_process, false);
  assert.equal(alice.body.ai_chain.text.ok, true);
  assert.equal(alice.body.ai_chain.text.source, "node_fixture");
  assert.equal(alice.body.ivyea_agent.ok, false);
  assert.equal(alice.body.ivyea_agent.sidecar_required, true);
  assert.equal(alice.body.sellersprite.configured, true);
  assert.equal(alice.body.sellersprite.browser_enabled, false);
  assert.equal(alice.body.sellersprite.cookie_access, false);
  assert.equal(alice.body.brain_root.ok, true);
  assert.equal(alice.body.runners.hermes.ok, true);
  assert.equal(alice.body.runners.hermes.execution, false);
  assert.equal(alice.body.integrations.hermes_db.ok, false);
  assert.doesNotMatch(alice.raw, /phase33-(?:sorftime|sellersprite|vision)-secret/);
  assert.deepEqual(calls, []);

  const log = await request(base, "/api/settings/ai-log", { user: "alice" });
  assert.equal(log.response.status, 200);
  assert.deepEqual(log.body.calls, []);
  assert.equal(log.body.source, "node_empty_compatibility_log");
  assert.equal(log.body.data_gap.includes("Python"), true);
  assert.equal(log.body.external_transport, false);
  assert.doesNotMatch(log.raw, /phase33-(?:sorftime|sellersprite|vision)-secret/);

  const post = await request(base, "/api/settings/health", { method: "POST", user: "alice", body: {} });
  assert.equal(post.response.status, 405);
  assert.equal(post.body.error, "method_not_allowed");
});

test("Phase 33 publishes diagnostics capability metadata while preserving incomplete and disabled boundaries", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);
  const health = await request(base, "/v1/health");
  assert.equal(health.response.status, 200);
  assert.equal(health.body.compatibility.complete, false);
  assert.equal(health.body.compatibility.not_complete, true);
  assert.equal(health.body.compatibility.capabilities.settings_health_local, true);
  assert.equal(health.body.compatibility.capabilities.settings_health_network_probe, false);
  assert.equal(health.body.compatibility.capabilities.settings_ai_log_compatibility, true);
  assert.equal(health.body.compatibility.capabilities.settings_diagnostics_external_transport, false);
  assert.equal(health.body.compatibility.boundaries.settings_diagnostics.health, "local_metadata_only");
  assert.equal(health.body.compatibility.boundaries.settings_diagnostics.ai_log, "empty_compatibility_log");
  assert.equal(health.body.compatibility.boundaries.settings_diagnostics.sidecar_probe, false);
  assert.equal(health.body.compatibility.boundaries.settings_diagnostics.external_transport, false);

  const manifest = await request(base, "/v1/manifest", { user: "alice" });
  assert.equal(manifest.response.status, 200);
  assert.deepEqual(manifest.body.runtime_compatibility.boundaries.settings_diagnostics, health.body.compatibility.boundaries.settings_diagnostics);
  assert.equal(manifest.body.complete, false);
  assert.equal(manifest.body.not_complete, true);
});

test("Phase 33 refuses to treat external provider metadata as a Node readiness probe", async () => {
  const directory = await dataDir();
  const externalProvider = {
    health() {
      return {
        provider: "openai",
        model: "gpt-test",
        configured: true,
        available: true,
      };
    },
  };
  const { base } = await serverFor(directory, { provider: externalProvider });
  const health = await request(base, "/api/settings/health", { user: "alice" });
  assert.equal(health.response.status, 200);
  assert.equal(health.body.ai_chain.text.ok, false);
  assert.equal(health.body.ai_chain.text.fixture_only, false);
  assert.equal(health.body.ai_chain.text.probe, false);
  assert.equal(health.body.ai_chain.text.external_transport, false);
  assert.equal(health.body.ai_chain.text.sidecar_required, true);
  assert.match(health.body.ai_chain.text.detail, /not probed/i);
});

test("Phase 33 keeps FastAPI authoritative when a local sidecar URL is configured", async () => {
  const directory = await dataDir();
  const backend = createHttpServer((request, response) => {
    const body = JSON.stringify({ source: "fastapi_fixture", path: request.url });
    response.writeHead(200, { "content-type": "application/json", "content-length": Buffer.byteLength(body) });
    response.end(body);
  });
  const backendUrl = await listen(backend);
  backendServers.push(backend);
  const { base } = await serverFor(directory, { backendUrl });
  const health = await request(base, "/api/settings/health", { user: "alice" });
  assert.equal(health.response.status, 200);
  assert.equal(health.body.source, "fastapi_fixture");
  assert.equal(health.body.path, "/api/settings/health");
});
