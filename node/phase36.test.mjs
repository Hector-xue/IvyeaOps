import assert from "node:assert/strict";
import { createServer as createHttpServer } from "node:http";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { AuthError } from "./auth.mjs";
import { createServer } from "./server.mjs";
import { ChatCompletionsProvider, FixtureProvider } from "./runtime-provider.mjs";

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

async function dataDir(prefix = "ivyea-ops-phase36-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase36-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: "user",
        tenant_id: String(request.headers["x-phase36-tenant"] || "tenant-a"),
        permissions: [],
      };
    },
    ensureOrigin() {},
    close() {},
  };
}

function fixtureProvider(directory, calls = []) {
  return new ChatCompletionsProvider({
    dataDir: directory,
    env: runtimeEnv,
    settings: {
      ivyea_agent_provider: "deepseek",
      ivyea_agent_model: "deepseek-chat",
      ivyea_agent_api_key: "phase36-provider-secret",
      ivyea_agent_base_url: "https://api.deepseek.com/v1",
      ivyea_agent_external_enabled: false,
      ivyea_agent_headers: JSON.stringify({ "x-fixture-secret": "phase36-header-secret" }),
    },
    fetchImpl: async () => {
      calls.push("network");
      throw new Error("network forbidden");
    },
  });
}

function localFixtureProvider(directory) {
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
    provider: options.provider || fixtureProvider(directory, options.calls),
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
    "x-phase36-user": user,
    "x-phase36-tenant": options.tenant || "tenant-a",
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

test("Phase 36 serves an authenticated sanitized provider catalog without network", async () => {
  const directory = await dataDir();
  const calls = [];
  const { base } = await serverFor(directory, { calls });

  const unauthenticated = await request(base, "/api/ivyea-agent/model/providers", { user: "" });
  assert.equal(unauthenticated.response.status, 401);

  const result = await request(base, "/api/ivyea-agent/model/providers");
  assert.equal(result.response.status, 200, JSON.stringify(result.body));
  assert.equal(result.body.ok, true);
  assert.equal(result.body.runtime, "node-native");
  assert.equal(result.body.source, "node_model_catalog");
  assert.equal(result.body.fixture_only, true);
  assert.equal(result.body.external_transport, false);
  assert.equal(result.body.sidecar_required, false);
  assert.equal(result.body.provenance.redacted, true);
  assert.deepEqual(result.body.supported, ["fixture", "deepseek", "openai", "openai-compatible"]);
  assert.equal(result.body.active.provider, "deepseek");
  assert.equal(result.body.active.key_status, "configured");
  assert.equal(result.body.active.external_enabled, false);
  assert.ok(result.body.providers.some((provider) => provider.id === "fixture"));
  assert.doesNotMatch(result.raw, /phase36-provider-secret|phase36-header-secret/);
  assert.deepEqual(calls, []);
});

test("Phase 36 preserves the frontend model-detail shape while keeping refresh sidecar-owned", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory, { provider: localFixtureProvider(directory) });

  const encoded = encodeURIComponent("openai-compatible");
  const local = await request(base, `/api/ivyea-agent/model/providers/${encoded}/models?refresh=0`);
  assert.equal(local.response.status, 200, JSON.stringify(local.body));
  assert.equal(local.body.ok, true);
  assert.equal(local.body.source, "node_ivyea_agent_compat");
  assert.equal(local.body.sidecar_required, false);
  assert.equal(local.body.refresh_requested, false);
  assert.equal(local.body.refresh_executed, false);
  assert.equal(local.body.catalog.provider_id, "openai-compatible");
  assert.equal(local.body.catalog.source, "node_model_catalog");
  assert.ok(Array.isArray(local.body.catalog.models));
  assert.equal(local.body.catalog.external_transport, false);

  const fixtureRefresh = await request(base, "/api/ivyea-agent/model/providers/fixture/models?refresh=1");
  assert.equal(fixtureRefresh.response.status, 200);
  assert.equal(fixtureRefresh.body.refresh_requested, true);
  assert.equal(fixtureRefresh.body.refresh_executed, false);
  assert.deepEqual(fixtureRefresh.body.catalog.models, ["fixture-chat"]);

  const liveRefresh = await request(base, "/api/ivyea-agent/model/providers/deepseek/models?refresh=1");
  assert.equal(liveRefresh.response.status, 501);
  assert.equal(liveRefresh.body.error, "sidecar_required");
  assert.equal(liveRefresh.body.refresh_executed, false);

  const sidecar = await request(base, "/api/ivyea-agent/model/providers/openrouter/models");
  assert.equal(sidecar.response.status, 501);
  assert.equal(sidecar.body.error, "sidecar_required");
  const unknown = await request(base, "/api/ivyea-agent/model/providers/not-a-provider/models");
  assert.equal(unknown.response.status, 404);
  assert.equal(unknown.body.error, "model_provider_not_found");
});

test("Phase 36 keeps model aliases authenticated and GET-only, including missing-runtime failure", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);

  for (const path of [
    "/api/ivyea-agent/model/providers",
    "/api/ivyea-agent/model/providers/fixture/models",
  ]) {
    const post = await request(base, path, { method: "POST", body: {} });
    assert.equal(post.response.status, 405, path);
    assert.equal(post.body.error, "method_not_allowed");
    assert.equal(post.response.headers.get("allow"), "GET");
    const missing = await request(base, path, { user: "" });
    assert.equal(missing.response.status, 401, path);
  }

  const missingRuntimeServer = createServer({
    auth: fixtureAuth(),
    dataDir: await dataDir("ivyea-ops-phase36-missing-runtime-"),
    runtime: false,
    runtimeEnv,
  });
  const missingBase = await listen(missingRuntimeServer);
  servers.push(missingRuntimeServer);
  const list = await request(missingBase, "/api/ivyea-agent/model/providers");
  const models = await request(missingBase, "/api/ivyea-agent/model/providers/fixture/models");
  assert.equal(list.response.status, 503);
  assert.deepEqual(list.body.providers, []);
  assert.equal(list.body.sidecar_required, true);
  assert.equal(list.body.external_transport, false);
  assert.equal(models.response.status, 503);
  assert.equal(models.body.catalog, null);
  assert.equal(models.body.sidecar_required, true);
});

test("Phase 36 preserves FastAPI fallthrough for both model aliases", async () => {
  const directory = await dataDir();
  const seen = [];
  const backend = createHttpServer((incoming, response) => {
    seen.push(`${incoming.method} ${incoming.url}`);
    incoming.resume();
    const body = incoming.url.includes("/models")
      ? { ok: true, catalog: { provider_id: "deepseek", models: ["sidecar-model"] }, source: "fastapi_fixture" }
      : { ok: true, providers: [], active: null, source: "fastapi_fixture" };
    const raw = JSON.stringify(body);
    response.writeHead(200, { "content-type": "application/json", "content-length": Buffer.byteLength(raw) });
    response.end(raw);
  });
  const backendUrl = await listen(backend);
  backendServers.push(backend);
  const { base } = await serverFor(directory, { backendUrl });

  const list = await request(base, "/api/ivyea-agent/model/providers");
  const models = await request(base, "/api/ivyea-agent/model/providers/deepseek/models?refresh=1");
  assert.equal(list.response.status, 200);
  assert.equal(list.body.source, "fastapi_fixture");
  assert.equal(models.response.status, 200);
  assert.equal(models.body.source, "fastapi_fixture");
  assert.deepEqual(seen, [
    "GET /api/ivyea-agent/model/providers",
    "GET /api/ivyea-agent/model/providers/deepseek/models?refresh=1",
  ]);
});

test("Phase 36 advertises local model metadata and retained incomplete boundaries", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);
  const health = await request(base, "/v1/health");
  assert.equal(health.response.status, 200);
  assert.equal(health.body.compatibility.complete, false);
  assert.equal(health.body.compatibility.not_complete, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_model_providers_local, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_provider_models_local, true);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_provider_model_refresh, false);
  assert.equal(health.body.compatibility.capabilities.ivyea_agent_provider_probe, false);
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.model_providers, "node_local_sanitized_metadata");
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.provider_models, "node_local_sanitized_metadata");
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.provider_model_refresh, "sidecar_required");
  assert.equal(health.body.compatibility.boundaries.ivyea_agent_aliases.provider_probe, "sidecar_required");

  const manifest = await request(base, "/v1/manifest");
  assert.equal(manifest.body.complete, false);
  assert.equal(manifest.body.not_complete, true);
  assert.ok(manifest.body.routes.native.some((route) => route.includes("/api/ivyea-agent/model/providers")));
});
