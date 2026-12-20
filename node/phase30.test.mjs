import assert from "node:assert/strict";
import { createServer as createHttpServer } from "node:http";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { FixtureProvider } from "./runtime-provider.mjs";
import { RuntimeService } from "./runtime.mjs";

const directories = [];
const servers = [];
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
};

async function dataDir(prefix = "ivyea-ops-phase30-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    principal(request) {
      const user = String(request.headers["x-phase30-user"] || "alice");
      const role = String(request.headers["x-phase30-role"] || "user");
      const tenant = String(request.headers["x-phase30-tenant"] || "tenant-a");
      return { id: user, email: `${user}@example.test`, role, tenant_id: tenant, permissions: [] };
    },
    ensureOrigin() {},
  };
}

function fixtureProvider(dataDir) {
  return new FixtureProvider({
    dataDir,
    env: runtimeEnv,
    settings: { ivyea_agent_provider: "fixture", ivyea_agent_model: "fixture-chat" },
  });
}

async function runtimeServer(directory) {
  const runtime = new RuntimeService({
    dataDir: directory,
    authService: fixtureAuth(),
    env: runtimeEnv,
    provider: fixtureProvider(directory),
    jobOptions: { autoStart: false },
  });
  const server = createHttpServer(async (request, response) => {
    const pathname = new URL(request.url || "/", "http://phase30.local").pathname;
    try {
      if (!(await runtime.handle(request, response, pathname))) {
        response.writeHead(404, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: "not_found" }));
      }
    } catch (error) {
      if (!response.headersSent) {
        response.writeHead(error.status || 500, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: error.code || "phase30_runtime_error", detail: error.detail || error.message }));
      } else response.destroy(error);
    }
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  servers.push(server);
  return { runtime, server, base: `http://127.0.0.1:${server.address().port}` };
}

function headers(options = {}) {
  return {
    "x-phase30-user": options.user || "alice",
    "x-phase30-tenant": options.tenant || "tenant-a",
    ...(options.role ? { "x-phase30-role": options.role } : {}),
    ...(options.session ? { "x-ivyea-session": options.session } : {}),
    ...(options.headers || {}),
  };
}

async function request(base, path, options = {}) {
  const response = await fetch(`${base}${path}`, {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: { ...(options.body === undefined ? {} : { "content-type": "application/json" }), ...headers(options) },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, body, raw };
}

afterEach(async () => {
  for (const server of servers.splice(0)) {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("Phase 30 exposes bounded, principal-scoped local diagnostics with shared metadata", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const health = await request(base, "/v1/health");
    const bootstrap = await request(base, "/v1/system/bootstrap");
    const manifest = await request(base, "/v1/manifest");
    assert.equal(health.response.status, 200);
    assert.equal(bootstrap.response.status, 200);
    assert.equal(manifest.response.status, 200);
    assert.equal(health.body.compatibility.capabilities.service_logs, true);
    assert.equal(health.body.compatibility.capabilities.service_logs_source, "node_compat_audit");
    assert.equal(health.body.compatibility.boundaries.service_diagnostics.principal_scope, "exact_principal");
    assert.deepEqual(bootstrap.body.runtime_compatibility.capabilities.service_logs_session_filter, true);
    assert.deepEqual(manifest.body.runtime_compatibility.boundaries.service_diagnostics, health.body.compatibility.boundaries.service_diagnostics);
    assert.equal(health.body.compatibility.complete, false);
    assert.equal(health.body.compatibility.not_complete, true);

    const status = await request(base, "/v1/system/service/status", { user: "alice" });
    const serviceHealth = await request(base, "/v1/system/service/health", { user: "alice" });
    assert.equal(status.body.sidecar_required, true);
    assert.equal(status.body.available, false);
    assert.equal(status.body.sidecar_health, "not_probed");
    assert.equal(status.body.sidecar_probe, false);
    assert.equal(status.body.health_scope, "node_runtime");
    assert.equal(serviceHealth.body.sidecar_health, "not_probed");
    assert.equal(serviceHealth.body.health_scope, "node_runtime");

    const first = await request(base, "/v1/system/service/start", {
      user: "alice", session: "phase30-a", role: "admin", body: { host: "127.0.0.1", api_token: "must-not-leak" },
    });
    const second = await request(base, "/v1/system/service/stop", {
      user: "alice", session: "phase30-b", role: "admin", body: { secret: "must-not-leak" },
    });
    assert.equal(first.response.status, 501);
    assert.equal(second.response.status, 501);
    assert.equal(first.body.error, "sidecar_required");
    assert.equal(second.body.executed, false);

    runtime.mcp.audit({
      principal: { email: "alice@example.test" },
      sessionId: "phase30-a",
      action: "compat.synthetic",
      status: "ok",
      detail: { token: "must-not-leak", nested: { password: "also-hidden" }, note: "fixture diagnostic" },
    });

    const scoped = await request(base, "/v1/system/service/logs?lines=2", { user: "alice", session: "phase30-a" });
    assert.equal(scoped.response.status, 200);
    assert.equal(scoped.body.status, "sidecar_required");
    assert.equal(scoped.body.source, "node_compat_audit");
    assert.equal(scoped.body.sidecar_logs_available, false);
    assert.equal(scoped.body.sidecar_probe, false);
    assert.equal(scoped.body.logs.limit, 2);
    assert.ok(scoped.body.logs.entries.length >= 1);
    assert.ok(scoped.body.logs.entries.every((entry) => !Object.hasOwn(entry, "principal")));
    assert.ok(scoped.body.logs.entries.every((entry) => entry.session_id === "phase30-a"));
    assert.ok(scoped.body.logs.lines.every((line) => line.length <= 512));
    assert.doesNotMatch(scoped.raw, /must-not-leak|alice@example\.test/);
    assert.match(scoped.raw, /\[REDACTED\]/);

    const allAlice = await request(base, "/v1/system/service/logs", { user: "alice" });
    assert.equal(allAlice.response.status, 200);
    assert.equal(allAlice.body.logs.limit, 80);
    assert.ok(allAlice.body.logs.entries.some((entry) => entry.session_id === "phase30-a"));
    assert.ok(allAlice.body.logs.entries.some((entry) => entry.session_id === "phase30-b"));

    const foreign = await request(base, "/v1/system/service/logs", { user: "bob" });
    const wrongSession = await request(base, "/v1/system/service/logs?session_id=phase30-a", { user: "bob", session: "phase30-b" });
    assert.equal(foreign.response.status, 200);
    assert.deepEqual(foreign.body.logs.entries, []);
    assert.equal(wrongSession.response.status, 200);
    assert.deepEqual(wrongSession.body.logs.entries, []);
  } finally {
    runtime.close();
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
});

test("Phase 30 rejects malformed log queries and never opens process-control paths", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const invalidLines = await request(base, "/v1/system/service/logs?lines=abc");
    const emptyLines = await request(base, "/v1/system/service/logs?lines=");
    const hugeLines = await request(base, "/v1/system/service/logs?lines=999999999999999999999999999999999999");
    const invalidSession = await request(base, "/v1/system/service/logs?session_id=bad%2Fsession");
    const postLogs = await request(base, "/v1/system/service/logs", { method: "POST", body: {} });
    assert.equal(invalidLines.response.status, 422);
    assert.equal(invalidLines.body.error, "invalid_lines");
    assert.equal(emptyLines.response.status, 422);
    assert.equal(emptyLines.body.error, "invalid_lines");
    assert.equal(hugeLines.response.status, 200);
    assert.equal(hugeLines.body.logs.limit, 500);
    assert.equal(invalidSession.response.status, 422);
    assert.equal(invalidSession.body.error, "invalid_session_id");
    assert.equal(postLogs.response.status, 405);

    for (const action of ["start", "stop", "restart", "autostart"]) {
      const result = await request(base, `/v1/system/service/${action}`, { method: "POST", role: "admin", body: { command: "echo forbidden" } });
      assert.equal(result.response.status, 501);
      assert.equal(result.body.error, "sidecar_required");
      assert.equal(result.body.executed, false);
      assert.equal(result.body.fail_closed, true);
      assert.equal(result.body.boundary, "fastapi_sidecar");
    }
    const logs = await request(base, "/v1/system/service/logs?lines=500", { role: "admin" });
    assert.equal(logs.response.status, 200);
    assert.doesNotMatch(logs.raw, /echo forbidden/);
    assert.equal(logs.body.provenance.sidecar_probe, false);
  } finally {
    runtime.close();
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
});
