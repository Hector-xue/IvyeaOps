import assert from "node:assert/strict";
import { createServer as httpServer } from "node:http";
import { DatabaseSync } from "node:sqlite";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";
import bcrypt from "bcryptjs";

import { AuthService } from "./auth.mjs";
import { BusinessReadonlyAdapter } from "./business-readonly.mjs";
import { ivyeaBusinessToolDefinitions } from "./ivyea-business-tools.mjs";
import { ListingReadonly } from "./listing-readonly.mjs";
import { createServer } from "./server.mjs";

const servers = [];
const directories = [];

async function listen(server) {
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  servers.push(server);
  return `http://127.0.0.1:${server.address().port}`;
}

async function fixtureServer({ businessFixtures, backendUrl, businessReadonlyOptions, authOptions = {} } = {}) {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase21-data-"));
  const distDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase21-dist-"));
  directories.push(dataDir, distDir);
  await writeFile(join(distDir, "index.html"), "<!doctype html><title>phase21</title>");
  const auth = new AuthService({
    dataDir,
    secret: "phase21-secret",
    adminUser: "admin",
    adminPasswordHash: bcrypt.hashSync("admin-password", 4),
    ...authOptions,
  });
  const server = createServer({ dataDir, distDir, auth, businessFixtures, backendUrl, businessReadonlyOptions });
  return { base: await listen(server), dataDir, server };
}

async function login(base, username = "admin", password = "admin-password", headers = {}) {
  const response = await fetch(`${base}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json", ...headers },
    body: JSON.stringify({ username, password }),
  });
  assert.equal(response.status, 200);
  return response.headers.get("set-cookie").split(";", 1)[0];
}

async function createActiveUser(dataDir, email = "phase21-user@example.test") {
  const db = new DatabaseSync(join(dataDir, "users.sqlite3"));
  db.prepare("UPDATE users SET status='active', approved_at=? WHERE email=?").run(Date.now(), email);
  db.close();
}

async function registerAndLogin(base, dataDir, email = "phase21-user@example.test") {
  const registered = await fetch(`${base}/api/auth/register`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ email, password: "phase21-user-password" }),
  });
  assert.equal(registered.status, 200);
  await createActiveUser(dataDir, email);
  return login(base, email, "phase21-user-password");
}

async function request(base, path, options = {}) {
  const response = await fetch(`${base}${path}`, {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: {
      ...(options.body === undefined ? {} : { "content-type": "application/json" }),
      ...(options.headers || {}),
    },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, body, raw };
}

function standardFixtures(capture = {}, sessionId = "*") {
  return {
    "market.history": {
      scope: { owner: "admin", session_id: sessionId },
      response: ({ context }) => {
        capture.sessionId = context.sessionId;
        return [{ id: "history-1", mode: "keyword", query: "phone case", marketplace: "US", ts: 1_735_555_200, report: "fixture report" }];
      },
    },
    "insight.options": {
      scope: { owner: "admin", session_id: sessionId },
      response: {
        sources: ["sorftime"],
        default_source: "sorftime",
        default_ready: true,
        cross_sources: [],
        extra_sources: [],
        agents: [],
        current_agent: "fixture",
      },
    },
    "lingxing.read:sellers": {
      scope: { owner: "admin", session_id: sessionId },
      response: ({ request: input }) => ({
        dataset: "sellers",
        rows: [{ sid: 1, name: "fixture store", secret: "do-not-leak" }],
        count: 1,
        synced_at: "2026-12-20T00:00:00Z",
        cached: true,
        params: input.body.params,
      }),
    },
    "lingxing.dashboard": {
      scope: { owner: "admin", session_id: sessionId },
      response: {
        scope: { sids: [], days: 7, store_count: 0 },
        totals: { spend: 0, sales: 0, orders: 0, clicks: 0, impressions: 0, acos: 0, roas: 0, ctr: 0, cvr: 0 },
        prev_totals: null,
        by_store: [],
        by_campaign: [],
        trend: [],
      },
    },
  };
}

afterEach(async () => {
  while (servers.length) {
    const server = servers.pop();
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
  while (directories.length) await rm(directories.pop(), { recursive: true, force: true });
});

test("Phase 21 API aliases preserve array contracts, object metadata and principal-derived sessions", async () => {
  const capture = {};
  const edge = await fixtureServer({ businessFixtures: standardFixtures(capture) });
  const cookie = await login(edge.base);

  const history = await request(edge.base, "/api/market/history?data_source=sorftime", { headers: { cookie } });
  assert.equal(history.response.status, 200);
  assert.ok(Array.isArray(history.body));
  assert.equal(history.body.length, 1);
  assert.equal(history.body[0].query, "phone case");
  assert.equal(history.body.query_id, undefined);
  assert.match(history.response.headers.get("x-ivyea-query-id"), /^[0-9a-f]{64}$/);
  assert.equal(history.response.headers.get("x-ivyea-runtime"), "node-native");
  assert.match(history.response.headers.get("x-ivyea-provenance"), /"fixture":true/);
  assert.match(capture.sessionId, /^api-[0-9a-f]{48}$/);

  const options = await request(edge.base, "/api/insight/options", { headers: { cookie } });
  assert.equal(options.response.status, 200);
  assert.equal(options.body.default_source, "sorftime");
  assert.equal(options.body.provenance.fixture, true);
  assert.match(options.body.query_id, /^[0-9a-f]{64}$/);

  const read = await request(edge.base, "/api/lingxing/read/sellers", {
    method: "POST",
    headers: { cookie, "x-ivyea-session": "api-read-session" },
    body: { params: { offset: "0", length: "25" }, force: false },
  });
  assert.equal(read.response.status, 200);
  assert.equal(read.body.params.offset, 0);
  assert.equal(read.body.params.length, 25);
  assert.equal(read.body.rows[0].secret, undefined);
  assert.doesNotMatch(read.raw, /do-not-leak/);
  assert.equal(read.body.capability, "lingxing.read");
});

test("Phase 21 API aliases retain admin and owner/session isolation with explicit fail-closed gaps", async () => {
  const edge = await fixtureServer({ businessFixtures: standardFixtures({}, "api-read-session") });
  const adminCookie = await login(edge.base);
  const userCookie = await registerAndLogin(edge.base, edge.dataDir);

  const adminOnly = await request(edge.base, "/api/lingxing/dashboard", { headers: { cookie: userCookie } });
  assert.equal(adminOnly.response.status, 403);
  assert.equal(adminOnly.body.error, "admin_required");

  const foreignSession = await request(edge.base, "/api/market/history", { headers: { cookie: adminCookie, "x-ivyea-session": "foreign-session" } });
  assert.equal(foreignSession.response.status, 503);
  assert.equal(foreignSession.body.error, "sidecar_required");
  assert.equal(foreignSession.body.data_gap.code, "sidecar_required");

  const userOwner = await request(edge.base, "/api/market/history", { headers: { cookie: userCookie } });
  assert.equal(userOwner.response.status, 503);
  assert.equal(userOwner.body.error, "sidecar_required");
  assert.equal(userOwner.body.provenance.fixture, false);

  const wrongMethod = await request(edge.base, "/api/market/history", { method: "POST", headers: { cookie: adminCookie }, body: {} });
  assert.equal(wrongMethod.response.status, 405);
  assert.equal(wrongMethod.response.headers.get("allow"), "GET");
});

test("Phase 21 API aliases reject incomplete and oversized fixture responses without leaking secrets", async () => {
  const incomplete = await fixtureServer({
    businessFixtures: {
      "insight.options": { scope: { owner: "admin" }, response: { sources: [] } },
    },
  });
  const incompleteCookie = await login(incomplete.base);
  const incompleteResult = await request(incomplete.base, "/api/insight/options", { headers: { cookie: incompleteCookie } });
  assert.equal(incompleteResult.response.status, 502);
  assert.equal(incompleteResult.body.error, "incomplete_payload");

  const oversized = await fixtureServer({
    businessFixtures: {
      "market.history": {
        scope: { owner: "admin" },
        response: Array.from({ length: 3 }, (_, index) => ({ id: `history-${index}`, mode: "keyword", query: "q", marketplace: "US", ts: index, report: "r" })),
      },
    },
    businessReadonlyOptions: { maxRows: 2 },
  });
  const oversizedCookie = await login(oversized.base);
  const oversizedResult = await request(oversized.base, "/api/market/history", { headers: { cookie: oversizedCookie } });
  assert.equal(oversizedResult.response.status, 413);
  assert.equal(oversizedResult.body.error, "response_rows_too_large");
  assert.doesNotMatch(oversizedResult.raw, /do-not-leak/);
});

test("Phase 21 health and compatibility metadata expose fixture-only ownership without claiming completion", async () => {
  const edge = await fixtureServer({ businessFixtures: {} });
  const cookie = await login(edge.base);

  const health = await request(edge.base, "/v1/health", { headers: { cookie } });
  assert.equal(health.response.status, 200);
  assert.equal(health.body.capabilities.business_api_readonly_aliases, true);
  assert.equal(health.body.capabilities.business_api_fixture_only, true);
  assert.equal(health.body.boundaries.business_readonly.api_aliases.fixture_only, true);
  assert.equal(health.body.boundaries.business_readonly.api_aliases.enabled, true);
  assert.ok(health.body.boundaries.business_readonly.capabilities.some((item) => item.capability === "market.history"));

  const bootstrap = await request(edge.base, "/v1/system/bootstrap", { headers: { cookie } });
  assert.equal(bootstrap.response.status, 200);
  assert.equal(bootstrap.body.complete, false);
  assert.equal(bootstrap.body.capabilities.business_readonly_fixture_aliases, true);
  assert.equal(bootstrap.body.capabilities.business_writes, false);

  const manifest = await request(edge.base, "/v1/manifest", { headers: { cookie } });
  assert.equal(manifest.response.status, 200);
  assert.equal(manifest.body.complete, false);
  assert.ok(manifest.body.routes.fixture_readonly.some((item) => item.includes("/v1/market/history")));
  assert.ok(manifest.body.routes.sidecar_required.includes("/v1/market/research"));
});

test("Phase 21 MCP business tools register bounded reads and preserve array results", async () => {
  const adapter = new BusinessReadonlyAdapter({
    fixtures: {
      "market.history": {
        scope: { owner: "admin", session_id: "mcp-session" },
        response: [{ id: "mcp-history", mode: "asin", query: "B000FIXT01", marketplace: "US", ts: 1, report: "fixture" }],
      },
      "insight.options": {
        scope: { owner: "admin", session_id: "mcp-session" },
        response: { sources: [], default_source: "sorftime", cross_sources: [], extra_sources: [], agents: [], current_agent: "fixture" },
      },
    },
  });
  const definitions = ivyeaBusinessToolDefinitions({ businessReadonly: adapter, listing: new ListingReadonly({ fixtures: {} }) });
  assert.ok(definitions.some((item) => item.name === "market.history"));
  assert.ok(definitions.some((item) => item.name === "lingxing.dashboard"));
  assert.ok(definitions.some((item) => item.name === "amazon.audit.sources"));

  const history = definitions.find((item) => item.name === "market.history");
  const result = await history.handler({ data_source: "sorftime" }, {
    principal: { email: "admin", role: "admin" },
    context: { owner: "admin", session_id: "mcp-session" },
  });
  assert.equal(result.response_kind, "array");
  assert.equal(result.count, 1);
  assert.equal(result.items[0].id, "mcp-history");
  assert.match(result.query_id, /^[0-9a-f]{64}$/);
  assert.equal(result.provenance.fixture, true);

  const options = definitions.find((item) => item.name === "insight.options");
  const optionsResult = await options.handler({}, {
    principal: { email: "admin", role: "admin" },
    context: { owner: "admin", session_id: "mcp-session" },
  });
  assert.equal(optionsResult.default_source, "sorftime");
  assert.equal(optionsResult.http_status, 200);
});

test("Phase 21 API aliases remain sidecar-owned without explicit fixtures and never turn writes into success", async () => {
  const backend = httpServer((request, response) => {
    response.writeHead(200, { "content-type": "application/json" });
    response.end(JSON.stringify({ sidecar: true, path: request.url }));
  });
  const backendBase = await listen(backend);
  const delegated = await fixtureServer({ backendUrl: backendBase });
  const cookie = await login(delegated.base);

  const proxied = await request(delegated.base, "/api/market/history", { headers: { cookie } });
  assert.equal(proxied.response.status, 200);
  assert.equal(proxied.body.sidecar, true);
  assert.match(proxied.body.path, /^\/api\/market\/history/);

  const write = await request(delegated.base, "/api/market/research", { headers: { cookie }, body: { mode: "keyword", query: "phone" } });
  assert.equal(write.response.status, 200);
  assert.equal(write.body.sidecar, true);
  assert.match(write.body.path, /^\/api\/market\/research/);

  const noBackend = await fixtureServer({ businessFixtures: {} });
  const noBackendCookie = await login(noBackend.base);
  const report = await request(noBackend.base, "/api/insight/jobs", { headers: { cookie: noBackendCookie }, body: { kind: "keyword" } });
  assert.equal(report.response.status, 503);
  assert.equal(report.body.error, "sidecar_required");
  const publish = await request(noBackend.base, "/api/listing/publish", { headers: { cookie: noBackendCookie }, body: { asin: "B000FIXT01" } });
  assert.equal(publish.response.status, 503);
  assert.equal(publish.body.error, "sidecar_required");
});
