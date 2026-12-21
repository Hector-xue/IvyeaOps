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

async function dataDir(prefix = "ivyea-ops-phase34-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase34-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: "user",
        tenant_id: String(request.headers["x-phase34-tenant"] || "tenant-a"),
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
  return { "x-phase34-user": user, "x-phase34-tenant": "tenant-a" };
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

test("Phase 34 serves redacted local IvyeaAgent status/version metadata without probing", async () => {
  const directory = await dataDir();
  saveSettings({
    ivyea_agent_url: "https://agent-user:agent-password@agent.fixture.test:8765/agent?token=url-secret#fragment",
    ivyea_agent_token: "phase34-agent-token",
    sellersprite_key: "phase34-sellersprite-secret",
    listing_publish_execution_enabled: true,
    lingxing_operate_enabled: true,
  }, { dataDir: directory });
  const calls = [];
  const { base } = await serverFor(directory, {
    fetchImpl: async () => { calls.push("network"); throw new Error("network forbidden"); },
  });

  assert.equal((await request(base, "/api/ivyea-agent/status", { user: "" })).response.status, 401);
  assert.equal((await request(base, "/api/ivyea-agent/version", { user: "" })).response.status, 401);

  const aliceStatus = await request(base, "/api/ivyea-agent/status", { user: "alice" });
  const bobStatus = await request(base, "/api/ivyea-agent/status", { user: "bob" });
  assert.equal(aliceStatus.response.status, 200);
  assert.equal(bobStatus.response.status, 200);
  assert.deepEqual(aliceStatus.body, bobStatus.body);
  assert.equal(aliceStatus.body.ok, false);
  assert.equal(aliceStatus.body.available, false);
  assert.equal(aliceStatus.body.base_url, "https://agent.fixture.test:8765/agent");
  assert.equal(aliceStatus.body.token_configured, true);
  assert.equal(aliceStatus.body.health, null);
  assert.equal(aliceStatus.body.error, "sidecar_required");
  assert.equal(aliceStatus.body.runtime, "node-native");
  assert.equal(aliceStatus.body.source, "node_ivyea_agent_compat");
  assert.equal(aliceStatus.body.fixture_only, true);
  assert.equal(aliceStatus.body.external_transport, false);
  assert.equal(aliceStatus.body.sidecar_probe, false);
  assert.equal(aliceStatus.body.child_process, false);
  assert.equal(aliceStatus.body.sidecar_required, true);
  assert.equal(aliceStatus.body.provenance.redacted, true);

  const version = await request(base, "/api/ivyea-agent/version", { user: "alice" });
  assert.equal(version.response.status, 200);
  assert.equal(version.body.version, "");
  assert.equal(version.body.installed, "");
  assert.equal(version.body.latest, "");
  assert.equal(version.body.latest_known, false);
  assert.equal(version.body.update_available, false);
  assert.equal(version.body.available, false);
  assert.equal(version.body.error, "sidecar_required");
  assert.equal(version.body.base_url, "https://agent.fixture.test:8765/agent");
  assert.equal(version.body.token_configured, true);
  assert.equal(version.body.external_transport, false);
  assert.equal(version.body.sidecar_probe, false);

  assert.doesNotMatch(aliceStatus.raw, /agent-user|agent-password|url-secret|phase34-agent-token|phase34-sellersprite-secret/);
  assert.doesNotMatch(version.raw, /agent-user|agent-password|url-secret|phase34-agent-token/);
  assert.deepEqual(calls, []);
});

test("Phase 34 keeps upgrade aliases fail-closed and enforces read-only methods", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);

  const statusPost = await request(base, "/api/ivyea-agent/status", { method: "POST", body: {} });
  assert.equal(statusPost.response.status, 405);
  assert.equal(statusPost.body.error, "method_not_allowed");
  assert.equal(statusPost.response.headers.get("allow"), "GET");

  const versionPost = await request(base, "/api/ivyea-agent/version", { method: "POST", body: {} });
  assert.equal(versionPost.response.status, 405);
  assert.equal(versionPost.body.error, "method_not_allowed");

  const upgrade = await request(base, "/api/ivyea-agent/upgrade", { method: "POST", body: {} });
  assert.equal(upgrade.response.status, 501);
  assert.equal(upgrade.body.started, false);
  assert.equal(upgrade.body.error, "sidecar_required");
  assert.equal(upgrade.body.sidecar_required, true);
  assert.equal(upgrade.body.external_transport, false);
  assert.match(upgrade.body.data_gap, /sidecar/i);

  const progress = await request(base, "/api/ivyea-agent/upgrade/progress");
  assert.equal(progress.response.status, 501);
  assert.equal(progress.body.phase, "idle");
  assert.equal(progress.body.error, "sidecar_required");
  assert.equal(progress.body.sidecar_required, true);

  const upgradeGet = await request(base, "/api/ivyea-agent/upgrade");
  assert.equal(upgradeGet.response.status, 405);
  assert.equal(upgradeGet.body.error, "method_not_allowed");
});

test("Phase 34 advertises local status/version capabilities while retaining incomplete semantics", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);
  const health = await request(base, "/v1/health");
  assert.equal(health.response.status, 200);
  assert.equal(health.body.compatibility.complete, false);
  assert.equal(health.body.compatibility.not_complete, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_status_local, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_version_local, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_upgrade, false);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_sidecar_fallthrough, true);
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.status, "local_metadata_only");
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.version, "local_metadata_only");
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.upgrade, "sidecar_required");
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.sidecar_probe, false);

  const manifest = await request(base, "/v1/manifest");
  assert.equal(manifest.response.status, 200);
  assert.ok(manifest.body.routes.native.some((route) => route.includes("/api/ivyea-agent/status|version")));
  assert.equal(manifest.body.complete, false);
  assert.equal(manifest.body.not_complete, true);
});

test("Phase 34 keeps FastAPI authoritative for all IvyeaAgent aliases when configured", async () => {
  const directory = await dataDir();
  const seen = [];
  const backend = createHttpServer((request, response) => {
    seen.push(`${request.method} ${request.url}`);
    request.resume();
    const body = JSON.stringify({ source: "fastapi_fixture", path: request.url });
    response.writeHead(200, { "content-type": "application/json", "content-length": Buffer.byteLength(body) });
    response.end(body);
  });
  const backendUrl = await listen(backend);
  backendServers.push(backend);
  const { base } = await serverFor(directory, { backendUrl });

  for (const [path, method] of [
    ["/api/ivyea-agent/status", "GET"],
    ["/api/ivyea-agent/version", "GET"],
    ["/api/ivyea-agent/upgrade", "POST"],
    ["/api/ivyea-agent/upgrade/progress", "GET"],
  ]) {
    const result = await request(base, path, { method, body: method === "POST" ? {} : undefined });
    assert.equal(result.response.status, 200);
    assert.equal(result.body.source, "fastapi_fixture");
  }
  assert.deepEqual(seen, [
    "GET /api/ivyea-agent/status",
    "GET /api/ivyea-agent/version",
    "POST /api/ivyea-agent/upgrade",
    "GET /api/ivyea-agent/upgrade/progress",
  ]);
});
