import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { AuthError } from "./auth.mjs";
import { readSettingsFile } from "./config.mjs";
import { createServer } from "./server.mjs";
import { FixtureProvider } from "./runtime-provider.mjs";

const directories = [];
const servers = [];
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
  lingxing_operate_enabled: "false",
};
const ALLOWED_ORIGIN = "https://phase32.example";

async function dataDir(prefix = "ivyea-ops-phase32-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase32-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: String(request.headers["x-phase32-role"] || "user"),
        tenant_id: String(request.headers["x-phase32-tenant"] || "tenant-a"),
        permissions: [],
      };
    },
    ensureOrigin(request) {
      if (["POST", "PUT", "PATCH", "DELETE"].includes(String(request.method || "").toUpperCase()) && request.headers.origin !== ALLOWED_ORIGIN) {
        throw new AuthError(403, "origin not allowed");
      }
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

async function serverFor(directory) {
  const server = createServer({
    auth: fixtureAuth(),
    dataDir: directory,
    provider: fixtureProvider(directory),
    runtimeEnv,
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  servers.push(server);
  return `http://127.0.0.1:${server.address().port}`;
}

function headers(options = {}) {
  return {
    ...(options.user ? { "x-phase32-user": options.user } : {}),
    ...(options.tenant ? { "x-phase32-tenant": options.tenant } : {}),
    ...(options.origin ? { origin: options.origin } : {}),
  };
}

async function request(base, path, options = {}) {
  const init = {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: { ...headers(options), ...(options.headers || {}) },
  };
  if (options.body !== undefined) {
    init.headers["content-type"] = "application/json";
    init.body = JSON.stringify(options.body);
  } else if (options.rawBody !== undefined) {
    init.headers["content-type"] = options.contentType || "application/json";
    init.body = options.rawBody;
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
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("Phase 32 exposes offline search status/reset while delegating external provider configuration", async () => {
  const directory = await dataDir();
  const base = await serverFor(directory);

  const unauthenticatedApi = await request(base, "/api/settings/search");
  assert.equal(unauthenticatedApi.response.status, 401);
  const unauthenticatedRuntime = await request(base, "/v1/config/search");
  assert.equal(unauthenticatedRuntime.response.status, 401);

  const health = await request(base, "/v1/health");
  assert.equal(health.response.status, 200);
  assert.equal(health.body.compatibility.complete, false);
  assert.equal(health.body.compatibility.not_complete, true);
  assert.equal(health.body.compatibility.capabilities.search_config_status, true);
  assert.equal(health.body.compatibility.capabilities.search_config_clear, true);
  assert.equal(health.body.compatibility.capabilities.search_external_configure, false);
  assert.equal(health.body.compatibility.boundaries.search_configuration.external_configuration, "sidecar_required");
  assert.equal(health.body.boundaries.listing_sellersprite.sellersprite_browser_enabled, false);
  assert.equal(health.body.boundaries.listing_sellersprite.listing_publish_execution_enabled, false);
  assert.equal(health.body.boundaries.business_integrations.erp.listing_evidence, "candidate_only_preview");

  const manifest = await request(base, "/v1/manifest", { user: "alice" });
  assert.equal(manifest.response.status, 200);
  assert.ok(manifest.body.routes.native.some((route) => String(route).includes("config/search")));
  assert.ok(manifest.body.routes.sidecar_required.some((route) => String(route).includes("config/search")));

  const status = await request(base, "/api/settings/search", { user: "alice" });
  assert.equal(status.response.status, 200);
  assert.equal(status.body.ok, true);
  assert.equal(status.body.provider, "builtin");
  assert.equal(status.body.configured, false);
  assert.equal(status.body.fixture_only, true);
  assert.equal(status.body.external_transport, false);
  assert.equal(status.body.credentials_persisted, false);
  assert.doesNotMatch(status.raw, /api_key|secret|token/i);

  const runtimeStatus = await request(base, "/v1/config/search", { user: "bob" });
  assert.equal(runtimeStatus.response.status, 200);
  assert.equal(runtimeStatus.body.provider, "builtin");
  assert.equal(runtimeStatus.body.configured, false);

  const missingOrigin = await request(base, "/api/settings/search", {
    user: "alice", method: "POST", body: { api_key: "must-not-leak" },
  });
  assert.equal(missingOrigin.response.status, 403);
  assert.doesNotMatch(missingOrigin.raw, /must-not-leak/);

  const externalApi = await request(base, "/api/settings/search", {
    user: "alice", origin: ALLOWED_ORIGIN, method: "POST", body: { api_key: "must-not-leak", provider: "tavily" },
  });
  assert.equal(externalApi.response.status, 200);
  assert.equal(externalApi.body.ok, false);
  assert.equal(externalApi.body.error, "sidecar_required");
  assert.equal(externalApi.body.sidecar_required, true);
  assert.equal(externalApi.body.delegation.boundary, "fastapi_sidecar");
  assert.equal(externalApi.body.delegation.credentials_persisted, false);
  assert.doesNotMatch(externalApi.raw, /must-not-leak|api_key/i);

  const externalRuntime = await request(base, "/v1/config/search", {
    user: "alice", origin: ALLOWED_ORIGIN, method: "POST", body: { base_url: "https://search.example.test", provider: "searxng" },
  });
  assert.equal(externalRuntime.response.status, 501);
  assert.equal(externalRuntime.body.ok, false);
  assert.equal(externalRuntime.body.error, "sidecar_required");
  assert.equal(externalRuntime.body.sidecar_required, true);

  const clearApi = await request(base, "/api/settings/search", {
    user: "alice", origin: ALLOWED_ORIGIN, method: "POST", body: { clear: true },
  });
  assert.equal(clearApi.response.status, 200);
  assert.equal(clearApi.body.ok, true);
  assert.equal(clearApi.body.reset, true);
  assert.equal(clearApi.body.local_reset, true);
  assert.equal(clearApi.body.sidecar_reset, false);
  assert.equal(clearApi.body.configured, false);

  const clearRuntime = await request(base, "/v1/config/search", {
    user: "alice", origin: ALLOWED_ORIGIN, method: "POST", body: { clear: true },
  });
  assert.equal(clearRuntime.response.status, 200);
  assert.equal(clearRuntime.body.sidecar_reset, false);

  const invalidProvider = await request(base, "/api/settings/search", {
    user: "alice", origin: ALLOWED_ORIGIN, method: "POST", body: { api_key: "hidden-provider-key", provider: "unknown" },
  });
  assert.equal(invalidProvider.response.status, 422);
  assert.equal(invalidProvider.body.code, "invalid_provider");
  assert.doesNotMatch(invalidProvider.raw, /hidden-provider-key/);

  const invalidUrl = await request(base, "/v1/config/search", {
    user: "alice", origin: ALLOWED_ORIGIN, method: "POST", body: { base_url: "file:///tmp/search" },
  });
  assert.equal(invalidUrl.response.status, 422);
  assert.equal(invalidUrl.body.error, "invalid_base_url");

  const malformed = await request(base, "/v1/config/search", {
    user: "alice", origin: ALLOWED_ORIGIN, method: "POST", rawBody: "[]",
  });
  assert.equal(malformed.response.status, 422);
  assert.equal(malformed.body.error, "invalid_body");

  const rawSettings = readSettingsFile(directory);
  assert.equal(rawSettings.search_api_key, undefined);
  assert.equal(rawSettings.search_base_url, undefined);
  assert.equal(rawSettings.search_provider, undefined);
  assert.doesNotMatch(JSON.stringify(rawSettings), /must-not-leak|hidden-provider-key|search\.example/i);
});

test("Phase 32 search configuration remains global-status only and does not leak across principals or data roots", async () => {
  const directory = await dataDir();
  const base = await serverFor(directory);
  const alice = await request(base, "/api/settings/search", { user: "alice" });
  const bob = await request(base, "/api/settings/search", { user: "bob", tenant: "tenant-b" });
  assert.equal(alice.response.status, 200);
  assert.equal(bob.response.status, 200);
  assert.deepEqual(
    { provider: alice.body.provider, configured: alice.body.configured, source: alice.body.source },
    { provider: bob.body.provider, configured: bob.body.configured, source: bob.body.source },
  );

  const unsupported = await request(base, "/api/settings/search", {
    user: "bob", origin: ALLOWED_ORIGIN, method: "POST", body: { api_key: "bob-secret" },
  });
  assert.equal(unsupported.body.ok, false);
  assert.doesNotMatch(unsupported.raw, /bob-secret/);
  const replay = await request(base, "/api/settings/search", { user: "alice" });
  assert.equal(replay.body.configured, false);
  assert.equal(replay.body.provider, "builtin");

  const otherDirectory = await dataDir("ivyea-ops-phase32-isolated-");
  const otherBase = await serverFor(otherDirectory);
  const isolated = await request(otherBase, "/v1/config/search", { user: "alice" });
  assert.equal(isolated.response.status, 200);
  assert.equal(isolated.body.configured, false);
  assert.equal(isolated.body.provider, "builtin");
  assert.equal(readSettingsFile(otherDirectory).search_api_key, undefined);

  const logs = await request(base, "/v1/system/service/logs?lines=20", { user: "alice" });
  assert.equal(logs.response.status, 200);
  assert.doesNotMatch(logs.raw, /bob-secret|api_key/);
  assert.equal(logs.body.provenance.source, "mcp_audit");
});
