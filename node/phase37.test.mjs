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

async function dataDir(prefix = "ivyea-ops-phase37-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase37-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: "user",
        tenant_id: String(request.headers["x-phase37-tenant"] || "tenant-a"),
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
    "x-phase37-user": user,
    "x-phase37-tenant": options.tenant || "tenant-a",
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

test("Phase 37 serves an authenticated static ops-tools metadata catalog without execution or network", async () => {
  const directory = await dataDir();
  const calls = [];
  const { base } = await serverFor(directory, {
    fetchImpl: async () => {
      calls.push("network");
      throw new Error("network forbidden");
    },
  });

  const unauthenticated = await request(base, "/api/ivyea-agent/ops-tools", { user: "" });
  assert.equal(unauthenticated.response.status, 401);

  const result = await request(base, "/api/ivyea-agent/ops-tools");
  assert.equal(result.response.status, 200, JSON.stringify(result.body));
  assert.equal(result.body.ok, true);
  assert.equal(result.body.runtime, "node-native");
  assert.equal(result.body.source, "node_ivyea_ops_tools_fixture");
  assert.equal(result.body.fixture_only, true);
  assert.equal(result.body.external_transport, false);
  assert.equal(result.body.sidecar_required, false);
  assert.equal(result.body.catalog_mode, "static_metadata_only");
  assert.equal(result.body.execution_available, false);
  assert.equal(result.body.execution_delegation, "fastapi_sidecar");
  assert.equal(result.body.permission_filtering, "fastapi_sidecar");
  assert.deepEqual(result.body.principal, { role: "metadata_only", email: "" });
  assert.ok(result.body.tools.length >= 20);
  assert.equal(result.body.total, result.body.tools.length);
  assert.deepEqual(result.body.modules, [...result.body.modules].sort());
  assert.ok(result.body.tools.every((tool) => (
    tool.source === "node_fixture"
      && tool.fixture_only === true
      && tool.metadata_only === true
      && tool.executable === false
      && tool.sidecar_required === true
      && tool.execution === "fastapi_sidecar"
      && tool.destructive === false
  )));
  assert.ok(!result.body.tools.some((tool) => /(?:publish|operate|sellersprite|write|delete)/i.test(tool.name)));
  assert.doesNotMatch(result.raw, /phase37-secret|authorization:|Bearer\s+/i);
  assert.deepEqual(calls, []);
});

test("Phase 37 preserves module and query filtering while keeping the Python metadata row shape", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);

  const listing = await request(base, "/api/ivyea-agent/ops-tools?module=listing&query=PROJECT");
  assert.equal(listing.response.status, 200);
  assert.equal(listing.body.total, listing.body.tools.length);
  assert.ok(listing.body.total >= 2);
  assert.deepEqual(listing.body.modules, ["listing"]);
  assert.ok(listing.body.tools.every((tool) => tool.module === "listing"));
  assert.ok(listing.body.tools.every((tool) => /project/i.test(`${tool.name} ${tool.title} ${tool.description}`)));
  assert.ok(listing.body.tools.every((tool) => Object.hasOwn(tool, "board") && Object.hasOwn(tool, "page")));

  const market = await request(base, "/api/ivyea-agent/ops-tools?module=市场调研&query=history");
  assert.equal(market.response.status, 200);
  assert.deepEqual(market.body.modules, ["market"]);
  assert.deepEqual(market.body.tools.map((tool) => tool.name), ["market_history"]);

  const none = await request(base, "/api/ivyea-agent/ops-tools?module=listing&query=does-not-exist");
  assert.equal(none.response.status, 200);
  assert.deepEqual(none.body.tools, []);
  assert.equal(none.body.total, 0);
  assert.deepEqual(none.body.modules, []);
});

test("Phase 37 keeps static metadata deterministic across principals and data roots", async () => {
  const firstDirectory = await dataDir("ivyea-ops-phase37-first-");
  const secondDirectory = await dataDir("ivyea-ops-phase37-second-");
  const first = await serverFor(firstDirectory);
  const second = await serverFor(secondDirectory);

  const alice = await request(first.base, "/api/ivyea-agent/ops-tools", { user: "alice" });
  const bob = await request(first.base, "/api/ivyea-agent/ops-tools", { user: "bob" });
  const isolated = await request(second.base, "/api/ivyea-agent/ops-tools", { user: "carol" });
  const comparable = (body) => ({
    ok: body.ok,
    tools: body.tools,
    total: body.total,
    modules: body.modules,
    principal: body.principal,
    source: body.source,
    catalog_mode: body.catalog_mode,
    execution_available: body.execution_available,
  });
  assert.deepEqual(comparable(alice.body), comparable(bob.body));
  assert.deepEqual(comparable(alice.body), comparable(isolated.body));
  assert.equal(alice.body.data_gap.includes("every ops tool execution"), true);
});

test("Phase 37 remains authenticated GET-only and fails explicitly when local runtime is missing", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);
  const post = await request(base, "/api/ivyea-agent/ops-tools", { method: "POST", body: {} });
  assert.equal(post.response.status, 405);
  assert.equal(post.body.error, "method_not_allowed");
  assert.equal(post.response.headers.get("allow"), "GET");

  const missingRuntimeDirectory = await dataDir("ivyea-ops-phase37-missing-runtime-");
  const missingRuntimeServer = createServer({
    auth: fixtureAuth(),
    dataDir: missingRuntimeDirectory,
    runtime: false,
    runtimeEnv,
  });
  const missingBase = await listen(missingRuntimeServer);
  servers.push(missingRuntimeServer);
  const missing = await request(missingBase, "/api/ivyea-agent/ops-tools");
  assert.equal(missing.response.status, 503);
  assert.equal(missing.body.error, "sidecar_required");
  assert.deepEqual(missing.body.tools, []);
  assert.equal(missing.body.total, 0);
  assert.equal(missing.body.sidecar_required, true);
  assert.equal(missing.body.execution_available, false);
  assert.equal(missing.body.external_transport, false);
});

test("Phase 37 preserves exact FastAPI fallthrough for the ops-tools path and query", async () => {
  const directory = await dataDir();
  const seen = [];
  const backend = createHttpServer((incoming, response) => {
    seen.push(`${incoming.method} ${incoming.url}`);
    incoming.resume();
    const raw = JSON.stringify({
      ok: true,
      tools: [{ name: "sidecar_tool", module: "market", board: "市场调研", title: "Sidecar", description: "authoritative", destructive: false, long_running: false, page: "/market" }],
      total: 1,
      modules: ["market"],
      source: "fastapi_fixture",
    });
    response.writeHead(200, { "content-type": "application/json", "content-length": Buffer.byteLength(raw) });
    response.end(raw);
  });
  const backendUrl = await listen(backend);
  backendServers.push(backend);
  const { base } = await serverFor(directory, { backendUrl });

  const result = await request(base, "/api/ivyea-agent/ops-tools?module=market&query=history");
  assert.equal(result.response.status, 200);
  assert.equal(result.body.source, "fastapi_fixture");
  assert.deepEqual(seen, ["GET /api/ivyea-agent/ops-tools?module=market&query=history"]);
});

test("Phase 37 advertises metadata-only ops-tools boundaries without changing incomplete semantics", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);
  const health = await request(base, "/v1/health");
  assert.equal(health.response.status, 200);
  assert.equal(health.body.compatibility.complete, false);
  assert.equal(health.body.compatibility.not_complete, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_ops_tools_local, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_ops_tools_execution, false);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_ops_tools_dynamic_catalog, false);
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.ops_tools, "node_fixture_metadata_only");
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.ops_tools_execution, "sidecar_required");
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.ops_tools_permission_filtering, "sidecar_required");
  assert.equal(health.body.boundaries.business_integrations.lingxing.operation_writes, "disabled");
  assert.equal(health.body.boundaries.business_integrations.erp.listing_evidence, "candidate_only_preview");
  assert.equal(health.body.boundaries.listing_sellersprite.sellersprite_browser_enabled, false);
  assert.equal(health.body.boundaries.listing_sellersprite.listing_publish_execution_enabled, false);

  const manifest = await request(base, "/v1/manifest");
  assert.equal(manifest.body.complete, false);
  assert.equal(manifest.body.not_complete, true);
  assert.ok(manifest.body.routes.native.some((route) => route.includes("/api/ivyea-agent/ops-tools")));
});
