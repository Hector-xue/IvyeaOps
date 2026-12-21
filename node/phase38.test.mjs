import assert from "node:assert/strict";
import { createServer as createHttpServer } from "node:http";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { AuthError } from "./auth.mjs";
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

async function dataDir(prefix = "ivyea-ops-phase38-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase38-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: "user",
        tenant_id: String(request.headers["x-phase38-tenant"] || "tenant-a"),
        permissions: [],
      };
    },
    ensureOrigin() {},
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
    provider: options.provider || fixtureProvider(directory),
    runtimeEnv,
    fetchImpl: options.fetchImpl || (async () => { throw new Error("network forbidden"); }),
    ...options,
  });
  const base = await listen(server);
  servers.push(server);
  return { server, base };
}

function headers(user = "alice", options = {}) {
  return {
    "x-phase38-user": user,
    "x-phase38-tenant": options.tenant || "tenant-a",
    ...(options.headers || {}),
  };
}

async function request(base, path, options = {}) {
  const init = {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: headers(options.user === undefined ? "alice" : options.user, options),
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

async function createWorkspace(base, name, options = {}) {
  const result = await request(base, "/v1/console/workspaces", {
    user: options.user,
    tenant: options.tenant,
    body: { name },
  });
  assert.equal(result.response.status, 200, JSON.stringify(result.body));
  return result;
}

afterEach(async () => {
  for (const server of servers.splice(0)) await stop(server);
  for (const server of backendServers.splice(0)) await stop(server);
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("Phase 38 serves authenticated owner/tenant-scoped workspace names with redacted paths", async () => {
  const directory = await dataDir();
  const calls = [];
  const { server, base } = await serverFor(directory, {
    fetchImpl: async () => {
      calls.push("network");
      throw new Error("network forbidden");
    },
  });

  const unauthenticated = await request(base, "/api/ivyea-agent/console/workspaces", { user: "" });
  assert.equal(unauthenticated.response.status, 401);

  await createWorkspace(base, "alice-workspace", { user: "alice" });
  await createWorkspace(base, "bob-workspace", { user: "bob" });
  await createWorkspace(base, "alice-other-tenant", { user: "alice", tenant: "tenant-b" });

  // Simulate a legacy/path-bound row in the local compatibility store. The API
  // must still redact it rather than turning Node into a filesystem bridge.
  server.ivyeaConfig.runtime.compat.db.prepare(
    "INSERT INTO compat_workspaces (name, owner, tenant_id, path_display, created_at) VALUES (?, ?, ?, ?, ?)",
  ).run("alice-path-bound", "alice@example.test", "tenant-a", "/Users/lijiashuo/phase38-secret-workspace", Date.now());

  const first = await request(base, "/api/ivyea-agent/console/workspaces", {
    user: "alice",
    headers: { "x-ivyea-session": "session-one" },
  });
  const replay = await request(base, "/api/ivyea-agent/console/workspaces", {
    user: "alice",
    headers: { "x-ivyea-session": "session-two" },
  });
  const bob = await request(base, "/api/ivyea-agent/console/workspaces", { user: "bob" });
  const otherTenant = await request(base, "/api/ivyea-agent/console/workspaces", {
    user: "alice",
    tenant: "tenant-b",
  });

  for (const result of [first, replay, bob, otherTenant]) {
    assert.equal(result.response.status, 200, JSON.stringify(result.body));
    assert.equal(result.body.ok, true);
    assert.equal(result.body.runtime, "node-native");
    assert.equal(result.body.source, "node_ivyea_console_workspaces_fixture");
    assert.equal(result.body.fixture_only, true);
    assert.equal(result.body.external_transport, false);
    assert.equal(result.body.sidecar_required, false);
    assert.equal(result.body.owner_scoped, true);
    assert.equal(result.body.tenant_scoped, true);
    assert.equal(result.body.session_scoped, false);
    assert.equal(result.body.filesystem_binding, "fastapi_sidecar");
    assert.equal(result.body.redacted, true);
    assert.ok(result.body.workspaces.every((row) => (
      typeof row.name === "string"
        && row.name.length <= 120
        && row.path === ""
        && typeof row.builtin === "boolean"
    )));
    assert.doesNotMatch(result.raw, /phase38-secret|Users\/lijiashuo|path_display|Bearer\s+/i);
  }

  const names = (result) => result.body.workspaces.map((row) => row.name);
  assert.deepEqual(names(first), ["默认工作区", "alice-workspace", "alice-path-bound"]);
  assert.deepEqual(names(replay), names(first));
  assert.deepEqual(names(bob), ["默认工作区", "bob-workspace"]);
  assert.deepEqual(names(otherTenant), ["默认工作区", "alice-other-tenant"]);
  assert.deepEqual(calls, []);
});

test("Phase 38 keeps workspace aliases authenticated, method-bounded and sidecar-owned for writes", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);

  const post = await request(base, "/api/ivyea-agent/console/workspaces", {
    method: "POST",
    body: { name: "would-not-write", path: "/private/phase38-secret" },
  });
  assert.equal(post.response.status, 501);
  assert.equal(post.body.error, "sidecar_required");
  assert.equal(post.body.executed, false);
  assert.equal(post.body.filesystem_binding, "fastapi_sidecar");
  assert.doesNotMatch(post.raw, /phase38-secret|private/);

  const deletion = await request(base, "/api/ivyea-agent/console/workspaces/alice-workspace", {
    method: "DELETE",
  });
  assert.equal(deletion.response.status, 501);
  assert.equal(deletion.body.error, "sidecar_required");
  assert.equal(deletion.body.executed, false);
  assert.match(deletion.body.detail, /filesystem-bound workspace deletion/i);

  const rootPut = await request(base, "/api/ivyea-agent/console/workspaces", { method: "PUT", body: {} });
  assert.equal(rootPut.response.status, 405);
  assert.equal(rootPut.body.error, "method_not_allowed");
  assert.equal(rootPut.response.headers.get("allow"), "GET, POST");

  const namedGet = await request(base, "/api/ivyea-agent/console/workspaces/alice-workspace");
  assert.equal(namedGet.response.status, 405);
  assert.equal(namedGet.body.error, "method_not_allowed");
  assert.equal(namedGet.response.headers.get("allow"), "DELETE");

  const unauthenticated = await request(base, "/api/ivyea-agent/console/workspaces", { user: "" });
  assert.equal(unauthenticated.response.status, 401);
});

test("Phase 38 fails closed without the local runtime and preserves exact FastAPI fallthrough", async () => {
  const missingDirectory = await dataDir("ivyea-ops-phase38-missing-runtime-");
  const missing = await serverFor(missingDirectory, { runtime: false });
  const unavailable = await request(missing.base, "/api/ivyea-agent/console/workspaces");
  assert.equal(unavailable.response.status, 503);
  assert.equal(unavailable.body.error, "sidecar_required");
  assert.deepEqual(unavailable.body.workspaces, []);
  assert.equal(unavailable.body.external_transport, false);
  assert.equal(unavailable.body.owner_scoped, true);

  const directory = await dataDir();
  const seen = [];
  const backend = createHttpServer((incoming, response) => {
    const chunks = [];
    incoming.on("data", (chunk) => chunks.push(chunk));
    incoming.on("end", () => {
      seen.push({ method: incoming.method, url: incoming.url, body: Buffer.concat(chunks).toString("utf8") });
      const raw = JSON.stringify({ ok: true, source: "fastapi_fixture", workspaces: [{ name: "sidecar", path: "/srv/authoritative", builtin: false }] });
      response.writeHead(200, { "content-type": "application/json", "content-length": Buffer.byteLength(raw) });
      response.end(raw);
    });
  });
  const backendUrl = await listen(backend);
  backendServers.push(backend);
  const configured = await serverFor(directory, { backendUrl });

  const get = await request(configured.base, "/api/ivyea-agent/console/workspaces?scope=live", { user: "" });
  const post = await request(configured.base, "/api/ivyea-agent/console/workspaces?scope=live", {
    method: "POST",
    user: "",
    body: { name: "sidecar-created", path: "/srv/authoritative" },
  });
  const deletion = await request(configured.base, "/api/ivyea-agent/console/workspaces/sidecar?force=1", {
    method: "DELETE",
    user: "",
  });

  assert.equal(get.response.status, 200);
  assert.equal(get.body.source, "fastapi_fixture");
  assert.equal(post.response.status, 200);
  assert.equal(post.body.source, "fastapi_fixture");
  assert.equal(deletion.response.status, 200);
  assert.equal(deletion.body.source, "fastapi_fixture");
  assert.deepEqual(seen, [
    { method: "GET", url: "/api/ivyea-agent/console/workspaces?scope=live", body: "" },
    { method: "POST", url: "/api/ivyea-agent/console/workspaces?scope=live", body: JSON.stringify({ name: "sidecar-created", path: "/srv/authoritative" }) },
    { method: "DELETE", url: "/api/ivyea-agent/console/workspaces/sidecar?force=1", body: "" },
  ]);
});

test("Phase 38 advertises workspace capability boundaries and retains global safety flags", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);

  const health = await request(base, "/v1/health");
  assert.equal(health.response.status, 200);
  assert.equal(health.body.compatibility.complete, false);
  assert.equal(health.body.compatibility.not_complete, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_console_workspaces_local, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_console_workspaces_owner_scope, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_console_workspaces_tenant_scope, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_console_workspaces_session_scope, false);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_console_workspaces_paths, false);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_console_workspaces_writes, false);
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.console_workspaces, "node_fixture_owner_tenant_scoped_redacted");
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.console_workspaces_writes, "sidecar_required");
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.console_workspaces_paths, "sidecar_required");
  assert.equal(health.body.boundaries.business_integrations.lingxing.operation_writes, "disabled");
  assert.equal(health.body.boundaries.business_integrations.erp.listing_evidence, "candidate_only_preview");
  assert.equal(health.body.boundaries.listing_sellersprite.sellersprite_browser_enabled, false);
  assert.equal(health.body.boundaries.listing_sellersprite.listing_publish_execution_enabled, false);

  const bootstrap = await request(base, "/v1/system/bootstrap");
  assert.equal(bootstrap.response.status, 200);
  assert.equal(bootstrap.body.complete, false);
  assert.equal(bootstrap.body.not_complete, true);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_workspaces_local, true);

  const manifest = await request(base, "/v1/manifest");
  assert.equal(manifest.response.status, 200);
  assert.equal(manifest.body.complete, false);
  assert.equal(manifest.body.not_complete, true);
  assert.ok(manifest.body.routes.native.some((route) => route.includes("/api/ivyea-agent/console/workspaces")));

  const modelExtra = await request(base, "/api/ivyea-agent/model/providers/fixture/models/extra");
  assert.equal(modelExtra.response.status, 503);
  assert.equal(modelExtra.body.runtime, "node-edge");
});
