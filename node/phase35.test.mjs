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

async function dataDir(prefix = "ivyea-ops-phase35-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase35-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: "user",
        tenant_id: String(request.headers["x-phase35-tenant"] || "tenant-a"),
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
    provider: fixtureProvider(directory),
    runtimeEnv,
    ...options,
  });
  const base = await listen(server);
  servers.push(server);
  return { server, base };
}

function headers(user = "alice", options = {}) {
  return {
    "x-phase35-user": user,
    "x-phase35-tenant": options.tenant || "tenant-a",
    ...(options.session ? { "x-ivyea-session": options.session } : {}),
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

afterEach(async () => {
  for (const server of servers.splice(0)) await stop(server);
  for (const server of backendServers.splice(0)) await stop(server);
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("Phase 35 serves authenticated skills aliases from the shared builtin fixture", async () => {
  const directory = await dataDir();
  const calls = [];
  saveSettings({
    ivyea_agent_url: "https://agent-user:agent-password@agent.fixture.test:8765/agent?token=url-secret#fragment",
    ivyea_agent_token: "phase35-agent-secret",
    sellersprite_key: "phase35-sellersprite-secret",
    listing_publish_execution_enabled: true,
    lingxing_operate_enabled: true,
  }, { dataDir: directory });
  const { base } = await serverFor(directory, {
    fetchImpl: async () => { calls.push("network"); throw new Error("network forbidden"); },
  });

  const unauthenticated = await request(base, "/api/ivyea-agent/skills", { user: "" });
  assert.equal(unauthenticated.response.status, 401);

  const alice = await request(base, "/api/ivyea-agent/skills");
  const bob = await request(base, "/api/ivyea-agent/skills", { user: "bob" });
  assert.equal(alice.response.status, 200);
  assert.equal(bob.response.status, 200);
  assert.deepEqual(alice.body, bob.body);
  assert.equal(alice.body.ok, true);
  assert.equal(alice.body.runtime, "node-native");
  assert.equal(alice.body.source, "node_fixture");
  assert.equal(alice.body.trust_boundary, "builtin_fixture_only");
  assert.equal(alice.body.sidecar_required, false);
  assert.ok(alice.body.skills.length > 0);
  assert.ok(alice.body.skills.every((skill) => skill.executable === false && skill.installable === false));
  assert.ok(alice.body.skills.every((skill) => skill.source === "node_fixture" && skill.trust === "builtin_fixture"));
  assert.doesNotMatch(alice.raw, /agent-user|agent-password|url-secret|phase35-agent-secret|phase35-sellersprite-secret/);

  const search = await request(base, "/api/ivyea-agent/skills/search?q=amazon&limit=1");
  assert.equal(search.response.status, 200);
  assert.equal(search.body.query, "amazon");
  assert.equal(search.body.skills.length, 1);
  assert.equal(search.body.skills[0].executable, false);
  assert.equal(search.body.skills[0].installable, false);
  assert.deepEqual(calls, []);
});

test("Phase 35 keeps skill selection owner/session scoped through the alias", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);
  const selected = await request(base, "/v1/skills/amazon-listing-review/select", {
    method: "POST",
    session: "skill-session",
    body: { selected: true },
  });
  assert.equal(selected.response.status, 200, JSON.stringify(selected.body));
  assert.equal(selected.body.selected, true);

  const aliceSelected = await request(base, "/api/ivyea-agent/skills", { session: "skill-session" });
  const aliceOtherSession = await request(base, "/api/ivyea-agent/skills", { session: "other-session" });
  const bobSameSession = await request(base, "/api/ivyea-agent/skills", { user: "bob", session: "skill-session" });
  const skill = (result) => result.body.skills.find((item) => item.id === "amazon-listing-review");
  assert.equal(skill(aliceSelected).selected, true);
  assert.equal(skill(aliceOtherSession).selected, false);
  assert.equal(skill(bobSameSession).selected, false);
});

test("Phase 35 rejects alias mutations and advertises the bounded sidecar boundary", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);
  const listPost = await request(base, "/api/ivyea-agent/skills", { method: "POST", body: {} });
  assert.equal(listPost.response.status, 405);
  assert.equal(listPost.body.error, "method_not_allowed");
  assert.equal(listPost.response.headers.get("allow"), "GET");

  const searchPost = await request(base, "/api/ivyea-agent/skills/search", { method: "POST", body: {} });
  assert.equal(searchPost.response.status, 405);
  assert.equal(searchPost.response.headers.get("allow"), "GET");

  const unsupported = await request(base, "/api/ivyea-agent/skills/install", { method: "POST", body: { id: "remote" } });
  assert.equal(unsupported.response.status, 503);
  assert.equal(unsupported.body.error, "sidecar_required");

  const health = await request(base, "/v1/health");
  assert.equal(health.body.compatibility.complete, false);
  assert.equal(health.body.compatibility.not_complete, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_skills_list_local, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_skills_search_local, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_skill_mutations, false);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_skill_installation, false);
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.skills_list, "builtin_fixture_only");
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.skill_mutations, "sidecar_required");
  assert.match(health.body.compatibility.boundaries.ivyea_agent_aliases.data_gap, /live IvyeaAgent catalog/i);

  const manifest = await request(base, "/v1/manifest");
  assert.ok(manifest.body.routes.native.some((route) => route.includes("/api/ivyea-agent/skills")));
  assert.equal(manifest.body.complete, false);
  assert.equal(manifest.body.not_complete, true);
});

test("Phase 35 keeps FastAPI authoritative for skills aliases when configured", async () => {
  const directory = await dataDir();
  const seen = [];
  const backend = createHttpServer((incoming, response) => {
    seen.push(`${incoming.method} ${incoming.url}`);
    incoming.resume();
    const body = JSON.stringify({ ok: true, source: "fastapi_fixture", skills: [] });
    response.writeHead(200, { "content-type": "application/json", "content-length": Buffer.byteLength(body) });
    response.end(body);
  });
  const backendUrl = await listen(backend);
  backendServers.push(backend);
  const { base } = await serverFor(directory, { backendUrl });

  const list = await request(base, "/api/ivyea-agent/skills");
  const search = await request(base, "/api/ivyea-agent/skills/search?q=amazon&limit=1");
  assert.equal(list.response.status, 200);
  assert.equal(search.response.status, 200);
  assert.equal(list.body.source, "fastapi_fixture");
  assert.equal(search.body.source, "fastapi_fixture");
  assert.deepEqual(seen, [
    "GET /api/ivyea-agent/skills",
    "GET /api/ivyea-agent/skills/search?q=amazon&limit=1",
  ]);
});

test("Phase 35 fails closed when the local compatibility runtime is unavailable", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory, { runtime: false });
  const result = await request(base, "/api/ivyea-agent/skills");
  assert.equal(result.response.status, 503);
  assert.equal(result.body.error, "sidecar_required");
  assert.equal(result.body.sidecar_required, true);
  assert.equal(result.body.external_transport, false);
  assert.equal(result.body.child_process, false);
  assert.deepEqual(result.body.skills, []);
});
