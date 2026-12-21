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

async function dataDir(prefix = "ivyea-ops-phase41-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase41-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: String(request.headers["x-phase41-role"] || "user"),
        tenant_id: String(request.headers["x-phase41-tenant"] || "tenant-a"),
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
    "x-phase41-user": user,
    "x-phase41-tenant": options.tenant || "tenant-a",
    ...(options.role ? { "x-phase41-role": options.role } : {}),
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

async function createSession(base, body, options = {}) {
  const result = await request(base, "/v1/console/sessions", {
    method: "POST",
    user: options.user,
    tenant: options.tenant,
    body,
  });
  assert.equal(result.response.status, 200, JSON.stringify(result.body));
  return result.body.session;
}

afterEach(async () => {
  for (const server of servers.splice(0)) await stop(server);
  for (const server of backendServers.splice(0)) await stop(server);
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("Phase 41 serves the console-agent brief with owner/session isolation and redacted fixture provenance", async () => {
  const directory = await dataDir();
  const networkCalls = [];
  const { base } = await serverFor(directory, {
    fetchImpl: async () => {
      networkCalls.push("network");
      throw new Error("network forbidden");
    },
  });
  const alice = await createSession(base, {
    title: "Alice Bearer phase41-secret-title",
    workspace: "ops",
    source: "console",
    message: "alice password=phase41-secret-password",
  });
  const bob = await createSession(base, {
    title: "Bob private",
    workspace: "ops",
    source: "console",
    message: "bob private",
  }, { user: "bob" });

  const unauthenticated = await request(base, "/api/ivyea-agent/console/agent", { user: "" });
  assert.equal(unauthenticated.response.status, 401);

  const fresh = await request(base, "/api/ivyea-agent/console/agent");
  assert.equal(fresh.response.status, 200, JSON.stringify(fresh.body));
  assert.deepEqual(fresh.body.agent, "ivyea");
  assert.equal(fresh.body.label, "IvyeaAgent");
  assert.equal(fresh.body.chip, "fixture-chat");
  assert.equal(fresh.body.display, "IvyeaAgent · fixture-chat");
  assert.equal(fresh.body.per_turn_model, true);
  assert.equal(fresh.body.ready, true);
  assert.equal(fresh.body.fixture_only, true);
  assert.equal(fresh.body.real_ivyea_agent, false);
  assert.equal(fresh.body.external_transport, false);
  assert.equal(fresh.body.sidecar_required, true);
  assert.equal(fresh.body.owner_scoped, true);
  assert.equal(fresh.body.tenant_scoped, false);
  assert.equal(fresh.body.session_scoped, true);
  assert.equal(fresh.body.provenance.external_network, false);
  assert.doesNotMatch(fresh.raw, /phase41-secret-title|phase41-secret-password/);

  const own = await request(base, `/api/ivyea-agent/console/agent?session_id=${encodeURIComponent(alice.id)}`);
  assert.equal(own.response.status, 200, JSON.stringify(own.body));
  assert.equal(own.body.agent, "ivyea");
  assert.equal(own.body.chip, "fixture-chat");
  assert.equal(own.body.session_scoped, true);

  const foreign = await request(base, `/api/ivyea-agent/console/agent?session_id=${encodeURIComponent(bob.id)}`);
  assert.equal(foreign.response.status, 403, JSON.stringify(foreign.body));
  assert.equal(foreign.body.error, "session_forbidden");
  assert.equal(foreign.body.owner_scoped, true);
  assert.equal(foreign.body.session_scoped, true);
  assert.doesNotMatch(foreign.raw, /bob private/);

  const bobOwn = await request(base, `/api/ivyea-agent/console/agent?session_id=${encodeURIComponent(bob.id)}`, { user: "bob" });
  assert.equal(bobOwn.response.status, 200);
  const missing = await request(base, "/api/ivyea-agent/console/agent?session_id=missing-phase41");
  assert.equal(missing.response.status, 404);
  assert.equal(missing.body.error, "session_not_found");

  const foreignHeader = await request(base, `/api/ivyea-agent/console/agent?session_id=${encodeURIComponent(alice.id)}`, {
    headers: { "x-ivyea-session": bob.id },
  });
  assert.equal(foreignHeader.response.status, 200);
  assert.equal(foreignHeader.body.agent, "ivyea");
  assert.deepEqual(networkCalls, []);
});

test("Phase 41 enforces the FastAPI session_id bound and GET-only alias boundary", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);
  const invalid = await request(base, `/api/ivyea-agent/console/agent?session_id=${"x".repeat(201)}`);
  assert.equal(invalid.response.status, 422, invalid.raw);
  assert.equal(invalid.body.ok, false);
  assert.equal(invalid.body.error, "invalid_session_id");
  assert.equal(invalid.body.owner_scoped, true);
  assert.equal(invalid.body.session_scoped, true);

  for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
    const result = await request(base, "/api/ivyea-agent/console/agent", {
      method,
      ...(method === "POST" ? { body: { session_id: "must-not-write" } } : {}),
    });
    assert.equal(result.response.status, 405, `${method}: ${result.raw}`);
    assert.equal(result.body.error, "method_not_allowed");
    assert.equal(result.response.headers.get("allow"), "GET");
  }

  const bootstrap = await request(base, "/v1/system/bootstrap");
  assert.equal(bootstrap.response.status, 200);
  assert.equal(bootstrap.body.complete, false);
  assert.equal(bootstrap.body.not_complete, true);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_agent_alias_local, true);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_agent_owner_scope, true);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_agent_tenant_scope, false);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_agent_session_scope, true);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_agent_redaction, true);
  assert.equal(bootstrap.body.safety.no_external_network, true);
  assert.equal(bootstrap.body.safety.no_child_process, true);

  const manifest = await request(base, "/v1/manifest");
  assert.equal(manifest.response.status, 200);
  assert.ok(manifest.body.routes.runtime_native.some((route) => String(route).includes("/api/ivyea-agent/console/agent")));
});

test("Phase 41 fails closed without RuntimeStore and preserves exact backend fallthrough", async () => {
  const missingDirectory = await dataDir("ivyea-ops-phase41-missing-runtime-");
  const missing = await serverFor(missingDirectory, { runtime: false });
  const unavailable = await request(missing.base, "/api/ivyea-agent/console/agent?session_id=missing");
  assert.equal(unavailable.response.status, 503, JSON.stringify(unavailable.body));
  assert.equal(unavailable.body.error, "sidecar_required");
  assert.equal(unavailable.body.ready, false);
  assert.equal(unavailable.body.owner_scoped, true);
  assert.equal(unavailable.body.tenant_scoped, false);
  assert.equal(unavailable.body.session_scoped, true);
  assert.equal(unavailable.body.data_gap.includes("global-agent registry"), true);

  const directory = await dataDir();
  const seen = [];
  const backend = createHttpServer((incoming, response) => {
    const chunks = [];
    incoming.on("data", (chunk) => chunks.push(chunk));
    incoming.on("end", () => {
      seen.push({ method: incoming.method, url: incoming.url, body: Buffer.concat(chunks).toString("utf8") });
      const raw = JSON.stringify({ ok: true, source: "fastapi_fixture", method: incoming.method, url: incoming.url });
      response.writeHead(200, { "content-type": "application/json", "content-length": Buffer.byteLength(raw) });
      response.end(raw);
    });
  });
  const backendUrl = await listen(backend);
  backendServers.push(backend);
  const configured = await serverFor(directory, { backendUrl });
  const getPath = "/api/ivyea-agent/console/agent?session_id=sidecar-session&view=brief";
  const postPath = "/api/ivyea-agent/console/agent?session_id=sidecar-session";
  const getResult = await request(configured.base, getPath, { user: "" });
  const postResult = await request(configured.base, postPath, { method: "POST", user: "", body: { untouched: "body" } });
  assert.equal(getResult.response.status, 200, JSON.stringify(getResult.body));
  assert.equal(postResult.response.status, 200, JSON.stringify(postResult.body));
  assert.equal(getResult.body.source, "fastapi_fixture");
  assert.equal(postResult.body.source, "fastapi_fixture");
  assert.deepEqual(seen, [
    { method: "GET", url: getPath, body: "" },
    { method: "POST", url: postPath, body: JSON.stringify({ untouched: "body" }) },
  ]);
});
