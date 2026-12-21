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

async function dataDir(prefix = "ivyea-ops-phase40-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase40-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: String(request.headers["x-phase40-role"] || "user"),
        tenant_id: String(request.headers["x-phase40-tenant"] || "tenant-a"),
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
    "x-phase40-user": user,
    "x-phase40-tenant": options.tenant || "tenant-a",
    ...(options.role ? { "x-phase40-role": options.role } : {}),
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
    role: options.role,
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

test("Phase 40 serves the real console session-list envelope with owner isolation, filters and redaction", async () => {
  const directory = await dataDir();
  const networkCalls = [];
  const { base } = await serverFor(directory, {
    fetchImpl: async () => {
      networkCalls.push("network");
      throw new Error("network forbidden");
    },
  });
  const alpha = await createSession(base, {
    title: "Alpha Bearer phase40-title-secret",
    workspace: "ops",
    source: "console",
    message: "alpha password=phase40-password visible alpha",
  });
  const beta = await createSession(base, {
    title: "Beta report",
    workspace: "research",
    source: "brain",
    message: "beta visible",
  });
  const aliceTenantB = await createSession(base, {
    title: "Alice tenant fixture",
    workspace: "ops",
    source: "assistant",
    message: "same owner different tenant",
  }, { tenant: "tenant-b" });
  const bob = await createSession(base, {
    title: "Bob private",
    workspace: "ops",
    source: "console",
    message: "bob private",
  }, { user: "bob" });

  const unauthenticated = await request(base, "/api/ivyea-agent/console/sessions", { user: "" });
  assert.equal(unauthenticated.response.status, 401);

  const filtered = await request(base, "/api/ivyea-agent/console/sessions?workspace=ops&source=console&q=alpha&limit=1&offset=0");
  assert.equal(filtered.response.status, 200, JSON.stringify(filtered.body));
  assert.equal(filtered.body.ok, true);
  assert.equal(filtered.body.sessions.length, 1);
  assert.equal(filtered.body.sessions[0].id, alpha.id);
  assert.equal(filtered.body.sessions[0].workspace, "ops");
  assert.equal(filtered.body.sessions[0].source, "console");
  assert.equal(filtered.body.total, 1);
  assert.equal(filtered.body.offset, 0);
  assert.equal(filtered.body.has_more, false);
  assert.equal(filtered.body.owner_scoped, true);
  assert.equal(filtered.body.tenant_scoped, false);
  assert.equal(filtered.body.session_scoped, false);
  assert.equal(typeof filtered.body.agent_available, "boolean");
  assert.ok(Array.isArray(filtered.body.workspaces));
  assert.doesNotMatch(filtered.raw, /phase40-title-secret|phase40-password/);
  assert.doesNotMatch(filtered.raw, /console_sessions\.sqlite3|runtime_sessions/);

  const pageOne = await request(base, "/api/ivyea-agent/console/sessions?limit=1&offset=0");
  const pageTwo = await request(base, "/api/ivyea-agent/console/sessions?limit=1&offset=1");
  assert.equal(pageOne.response.status, 200);
  assert.equal(pageTwo.response.status, 200);
  assert.equal(pageOne.body.total, 3);
  assert.equal(pageOne.body.sessions.length, 1);
  assert.equal(pageTwo.body.sessions.length, 1);
  assert.notEqual(pageOne.body.sessions[0].id, pageTwo.body.sessions[0].id);
  assert.equal(pageOne.body.has_more, true);
  assert.equal(pageTwo.body.has_more, true);

  const brain = await request(base, "/api/ivyea-agent/console/sessions?source=brain");
  assert.equal(brain.response.status, 200);
  assert.deepEqual(brain.body.sessions.map((row) => row.id), [beta.id]);
  const unknownSource = await request(base, "/api/ivyea-agent/console/sessions?source=unknown");
  assert.equal(unknownSource.response.status, 200);
  assert.deepEqual(unknownSource.body.sessions, []);

  const bobList = await request(base, "/api/ivyea-agent/console/sessions", { user: "bob" });
  assert.equal(bobList.response.status, 200);
  assert.equal(bobList.body.total, 1);
  assert.equal(bobList.body.sessions[0].id, bob.id);
  const adminList = await request(base, "/api/ivyea-agent/console/sessions", { user: "root", role: "admin" });
  assert.equal(adminList.response.status, 200);
  assert.equal(adminList.body.total, 4);
  const differentTenant = await request(base, "/api/ivyea-agent/console/sessions", { tenant: "tenant-b" });
  assert.equal(differentTenant.response.status, 200);
  assert.equal(differentTenant.body.total, 3);
  const foreignSessionHeader = await request(base, "/api/ivyea-agent/console/sessions", {
    headers: { "x-ivyea-session": "bob-session" },
  });
  assert.equal(foreignSessionHeader.response.status, 200);
  assert.equal(foreignSessionHeader.body.total, 3);
  assert.deepEqual(networkCalls, []);
});

test("Phase 40 enforces FastAPI-compatible query bounds and GET-only method boundary", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);
  const invalid = [
    ["q=" + "q".repeat(121), "invalid_q"],
    ["workspace=" + "w".repeat(121), "invalid_workspace"],
    ["source=" + "s".repeat(21), "invalid_source"],
    ["limit=201", "invalid_limit"],
    ["limit=0", "invalid_limit"],
    ["offset=5001", "invalid_offset"],
    ["offset=-1", "invalid_pagination"],
    ["limit=not-a-number", "invalid_pagination"],
  ];
  for (const [query, code] of invalid) {
    const result = await request(base, `/api/ivyea-agent/console/sessions?${query}`);
    assert.equal(result.response.status, 422, `${query}: ${result.raw}`);
    assert.equal(result.body.ok, false);
    assert.equal(result.body.error, code, `${query}: ${result.raw}`);
    assert.deepEqual(result.body.sessions, []);
    assert.deepEqual(result.body.workspaces, []);
  }

  for (const method of ["POST", "PUT", "DELETE"]) {
    const result = await request(base, "/api/ivyea-agent/console/sessions", {
      method,
      ...(method === "POST" ? { body: { message: "must not execute" } } : {}),
    });
    assert.equal(result.response.status, 405, `${method}: ${result.raw}`);
    assert.equal(result.body.error, "method_not_allowed");
    assert.equal(result.response.headers.get("allow"), "GET");
  }

  const bootstrap = await request(base, "/v1/system/bootstrap");
  assert.equal(bootstrap.response.status, 200);
  assert.equal(bootstrap.body.complete, false);
  assert.equal(bootstrap.body.not_complete, true);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_sessions_alias_local, true);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_sessions_owner_scope, true);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_sessions_tenant_scope, false);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_sessions_pagination, true);
  assert.equal(bootstrap.body.safety.no_external_network, true);
});

test("Phase 40 returns structured missing-runtime errors and preserves backend fallthrough", async () => {
  const missingDirectory = await dataDir("ivyea-ops-phase40-missing-runtime-");
  const missing = await serverFor(missingDirectory, { runtime: false });
  const unavailable = await request(missing.base, "/api/ivyea-agent/console/sessions?limit=10");
  assert.equal(unavailable.response.status, 503, JSON.stringify(unavailable.body));
  assert.equal(unavailable.body.error, "sidecar_required");
  assert.deepEqual(unavailable.body.sessions, []);
  assert.deepEqual(unavailable.body.workspaces, []);
  assert.equal(unavailable.body.owner_scoped, true);
  assert.equal(unavailable.body.tenant_scoped, false);
  assert.equal(unavailable.body.data_gap.includes("console_sessions.sqlite3"), true);

  const directory = await dataDir();
  const seen = [];
  const backend = createHttpServer((incoming, response) => {
    const chunks = [];
    incoming.on("data", (chunk) => chunks.push(chunk));
    incoming.on("end", () => {
      seen.push({
        method: incoming.method,
        url: incoming.url,
        body: Buffer.concat(chunks).toString("utf8"),
      });
      const raw = JSON.stringify({ ok: true, source: "fastapi_fixture", method: incoming.method, url: incoming.url });
      response.writeHead(200, { "content-type": "application/json", "content-length": Buffer.byteLength(raw) });
      response.end(raw);
    });
  });
  const backendUrl = await listen(backend);
  backendServers.push(backend);
  const configured = await serverFor(directory, { backendUrl });
  const getPath = "/api/ivyea-agent/console/sessions?workspace=ops&limit=3&offset=1";
  const postPath = "/api/ivyea-agent/console/sessions?source=console";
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
