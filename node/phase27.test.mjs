import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";
import bcrypt from "bcryptjs";

import { AuthService } from "./auth.mjs";
import {
  BusinessReadonlyAdapter,
  FixtureReadonlyTransport,
  businessReadonlyCapabilities,
  businessReadonlyRoute,
  normalizeBusinessReadonlyRequest,
} from "./business-readonly.mjs";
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

async function fixtureServer({ businessFixtures = {}, runtimeSettings } = {}) {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase27-data-"));
  const distDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase27-dist-"));
  directories.push(dataDir, distDir);
  await writeFile(join(distDir, "index.html"), "<!doctype html><title>phase27</title>");
  const auth = new AuthService({
    dataDir,
    secret: "phase27-secret",
    adminUser: "admin",
    adminPasswordHash: bcrypt.hashSync("admin-password", 4),
  });
  const server = createServer({
    dataDir,
    distDir,
    auth,
    businessFixtures,
    runtimeSettings,
    runtimeEnv: { IVYEA_AGENT_EXTERNAL_ENABLED: "0", IVYEA_MCP_EXTERNAL_ENABLED: "0", SELLERSPRITE_BROWSER_ENABLED: "false", LISTING_PUBLISH_EXECUTION_ENABLED: "false" },
  });
  return { base: await listen(server), dataDir, server };
}

async function login(base, username = "admin", password = "admin-password") {
  const response = await fetch(`${base}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  assert.equal(response.status, 200);
  return response.headers.get("set-cookie").split(";", 1)[0];
}

async function userLogin(base, dataDir) {
  const email = "phase27-user@example.test";
  const registered = await fetch(`${base}/api/auth/register`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ email, password: "phase27-user-password" }),
  });
  assert.equal(registered.status, 200);
  const db = new DatabaseSync(join(dataDir, "users.sqlite3"));
  db.prepare("UPDATE users SET status='active', approved_at=? WHERE email=?").run(Date.now(), email);
  db.close();
  return login(base, email, "phase27-user-password");
}

async function request(base, path, options = {}) {
  const response = await fetch(`${base}${path}`, {
    method: options.method || "GET",
    headers: { ...(options.body === undefined ? {} : { "content-type": "application/json" }), ...(options.headers || {}) },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, body, raw };
}

function readFixtures(sessionId = "phase27-session") {
  const scope = { owner: "admin", session_id: sessionId };
  return {
    "lingxing.optimizer.runs": {
      scope,
      response: { runs: [{ id: "opt-1", sid: 7, started_at: "2026-12-19T00:00:00Z", finished_at: "2026-12-19T00:05:00Z", status: "done", phase: "complete", done: 2, total: 2, summary: "fixture optimizer", error: "" }] },
    },
    "lingxing.optimizer.run:opt-1": {
      scope,
      response: { id: "opt-1", sid: 7, started_at: "2026-12-19T00:00:00Z", finished_at: "2026-12-19T00:05:00Z", status: "done", phase: "complete", done: 2, total: 2, summary: "fixture optimizer", error: "", result: { candidates: [], note: "fixture", secret: "redact-me" } },
    },
    "lingxing.optimizer.findings:opt-1": {
      scope,
      response: { findings: [{ id: "finding-1", action: "adjust_bid", evidence: { source: "lingxing" } }], data_notes: ["fixture only"], unsupported: [] },
    },
    "lingxing.auto.config": {
      scope,
      response: { config: { enabled: false, schedule: "", scope: {}, guardrails: {} } },
    },
    "lingxing.auto.runs": {
      scope,
      response: { runs: [{ id: "auto-1", started_at: "2026-12-18T00:00:00Z", finished_at: "2026-12-18T00:01:00Z", status: "done", trigger: "manual", summary: "fixture auto", error: "" }] },
    },
    "lingxing.auto.run:auto-1": {
      scope,
      response: { id: "auto-1", started_at: "2026-12-18T00:00:00Z", finished_at: "2026-12-18T00:01:00Z", status: "done", trigger: "manual", summary: "fixture auto", error: "", scope: {}, metrics: {}, proposals: [] },
    },
    "lingxing.help": { scope, response: { markdown: "# LingXing fixture help" } },
    "lingxing.review.providers": { scope, response: { available: ["fixture"], review_providers: ["fixture"], analysis_provider: "fixture", personas: [], rules_doc: "", rules_doc_default: "" } },
    "lingxing.operate.op-types": { scope, response: { op_types: [{ id: "adjust_bid", write: true }] } },
    "amazon.audit.list": { scope, response: { items: [{ job_id: "audit-1", asin: "B000FIXT01", marketplace: "US", mode: "fixture", status: "succeeded", progress: 100, created_at: "2026-12-18T00:00:00Z" }], busy: false } },
    "amazon.audit.detail:audit-1": { scope, response: { job_id: "audit-1", asin: "B000FIXT01", marketplace: "US", mode: "fixture", status: "succeeded", progress: 100, created_at: "2026-12-18T00:00:00Z", started_at: "2026-12-18T00:00:01Z", finished_at: "2026-12-18T00:01:00Z", error: "", raw_md: "fixture report", structured: { score: 1 }, runner_pref: "fixture", runner_used: "fixture", source: "node_fixture" } },
  };
}

afterEach(async () => {
  while (servers.length) {
    const server = servers.pop();
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
  while (directories.length) await rm(directories.pop(), { recursive: true, force: true });
});

test("Phase 27 LingXing and Amazon read contracts preserve shapes, provenance, redaction and scoped IDs", async () => {
  const edge = await fixtureServer({ businessFixtures: readFixtures() });
  const cookie = await login(edge.base);
  const headers = { cookie, "x-ivyea-session": "phase27-session" };

  const optimizer = await request(edge.base, "/v1/lingxing/optimizer/runs?sid=7&limit=5", { headers });
  assert.equal(optimizer.response.status, 200);
  assert.equal(optimizer.body.runs[0].id, "opt-1");
  assert.match(optimizer.body.query_id, /^[0-9a-f]{64}$/);
  assert.equal(optimizer.body.provenance.scope.session_id, "phase27-session");

  const detail = await request(edge.base, "/v1/lingxing/optimizer/runs/opt-1", { headers });
  assert.equal(detail.response.status, 200);
  assert.equal(detail.body.result.secret, undefined);
  assert.equal(detail.body.id, "opt-1");
  assert.equal(detail.body.provenance.fixture, true);

  const findings = await request(edge.base, "/v1/lingxing/optimizer/runs/opt-1/findings", { headers });
  assert.equal(findings.response.status, 200);
  assert.equal(findings.body.findings[0].action, "adjust_bid");

  const autoConfig = await request(edge.base, "/v1/lingxing/auto/config", { headers });
  assert.equal(autoConfig.response.status, 200);
  assert.equal(autoConfig.body.config.enabled, false);
  const autoRuns = await request(edge.base, "/v1/lingxing/auto/runs?limit=1", { headers });
  assert.equal(autoRuns.body.runs[0].id, "auto-1");
  const autoDetail = await request(edge.base, "/v1/lingxing/auto/runs/auto-1", { headers });
  assert.equal(autoDetail.body.proposals.length, 0);

  const help = await request(edge.base, "/v1/lingxing/help", { headers });
  assert.match(help.body.markdown, /fixture help/);
  const providers = await request(edge.base, "/v1/lingxing/review/providers", { headers });
  assert.deepEqual(providers.body.available, ["fixture"]);
  const opTypes = await request(edge.base, "/v1/lingxing/operate/op-types", { headers });
  assert.equal(opTypes.body.op_types[0].write, true);

  const auditList = await request(edge.base, "/v1/amazon/audit/list?limit=1", { headers });
  assert.equal(auditList.response.status, 200);
  assert.equal(auditList.body.items[0].job_id, "audit-1");
  assert.equal(auditList.body.busy, false);
  const audit = await request(edge.base, "/v1/amazon/audit/audit-1", { headers });
  assert.equal(audit.response.status, 200);
  assert.equal(audit.body.status, "succeeded");
  assert.equal(audit.body.query_id.length, 64);
});

test("Phase 27 dynamic reads fail closed for wrong scope, malformed IDs, absent fixtures and bounded queries", async () => {
  const edge = await fixtureServer({ businessFixtures: readFixtures("phase27-session") });
  const cookie = await login(edge.base);
  const scoped = { cookie, "x-ivyea-session": "phase27-session" };
  const foreign = await request(edge.base, "/v1/amazon/audit/audit-1", { headers: { cookie, "x-ivyea-session": "other-session" } });
  assert.equal(foreign.response.status, 503);
  assert.equal(foreign.body.error, "sidecar_required");
  assert.equal(foreign.body.provenance.fixture, false);

  const malformed = await request(edge.base, "/v1/lingxing/optimizer/runs/%2F", { headers: scoped });
  assert.equal(malformed.response.status, 422);
  assert.equal(malformed.body.error, "invalid_run_id");

  const absent = await request(edge.base, "/v1/amazon/audit/unknown", { headers: scoped });
  assert.equal(absent.response.status, 503);
  assert.equal(absent.body.error, "sidecar_required");

  const badLimit = await request(edge.base, "/v1/lingxing/auto/runs?limit=0", { headers: scoped });
  assert.equal(badLimit.response.status, 200);
  assert.equal(badLimit.body.runs.length, 1);

  const userCookie = await userLogin(edge.base, edge.dataDir);
  const user = await request(edge.base, "/v1/lingxing/optimizer/runs", { headers: { cookie: userCookie, "x-ivyea-session": "phase27-user-session" } });
  assert.equal(user.response.status, 403);
  assert.equal(user.body.error, "admin_required");
});

test("Phase 27 adapter keeps timeout, rate, not-found, data-gap and response row limits", async () => {
  const route = businessReadonlyRoute("/v1/lingxing/optimizer/runs/opt-404");
  const normalized = normalizeBusinessReadonlyRequest(route, { url: new URL("/v1/lingxing/optimizer/runs/opt-404", "http://fixture.local") });
  const context = { owner: "admin", sessionId: "phase27-adapter", admin: true };
  const notFound = await new BusinessReadonlyAdapter({ transport: new FixtureReadonlyTransport({ fixtures: { "lingxing.optimizer.run:opt-404": { scope: { owner: "admin", session_id: "phase27-adapter" }, error: { status: 404, code: "not_found", detail: "missing run" } } } }) }).read({ route, request: normalized, context });
  assert.equal(notFound.status, 404);
  assert.equal(notFound.body.error, "not_found");
  assert.equal(notFound.body.data_gap.code, "not_found");

  const timeout = await new BusinessReadonlyAdapter({ timeoutMs: 10, transport: { fixture: true, read: async () => new Promise(() => {}) } }).read({ route, request: normalized, context });
  assert.equal(timeout.status, 504);
  assert.equal(timeout.body.error, "upstream_timeout");

  const limited = new BusinessReadonlyAdapter({ rateLimit: { max: 1, windowMs: 60_000 }, transport: new FixtureReadonlyTransport({ fixtures: {} }) });
  await limited.read({ route, request: normalized, context });
  const second = await limited.read({ route, request: normalized, context });
  assert.equal(second.status, 429);
  assert.equal(second.body.error, "upstream_rate_limited");

  const listRoute = businessReadonlyRoute("/v1/amazon/audit/list");
  const listRequest = normalizeBusinessReadonlyRequest(listRoute, { url: new URL("/v1/amazon/audit/list", "http://fixture.local") });
  const oversized = await new BusinessReadonlyAdapter({ maxRows: 1, transport: new FixtureReadonlyTransport({ fixtures: { "amazon.audit.list": { scope: { owner: "admin", session_id: "phase27-adapter" }, response: { items: [{ job_id: "a" }, { job_id: "b" }], busy: false } } } }) }).read({ route: listRoute, request: listRequest, context });
  assert.equal(oversized.status, 413);
  assert.equal(oversized.body.error, "response_rows_too_large");
});

test("Phase 27 MCP registry exposes only read tools and keeps dynamic contracts admin-scoped", async () => {
  const adapter = new BusinessReadonlyAdapter({ fixtures: readFixtures("mcp-phase27") });
  const definitions = ivyeaBusinessToolDefinitions({ businessReadonly: adapter, listing: new ListingReadonly({ fixtures: {} }) });
  for (const capability of businessReadonlyCapabilities()) {
    const toolName = capability.capability === "asin.inspect" ? "amazon.asin.inspect" : capability.capability;
    const tool = definitions.find((item) => item.name === toolName);
    assert.ok(tool, `missing MCP tool ${toolName}`);
    assert.deepEqual(tool.scopes, ["read"]);
    assert.equal(tool.access, "read");
  }
  const runs = definitions.find((item) => item.name === "lingxing.optimizer.runs");
  const result = await runs.handler({ sid: 7, limit: 2 }, { principal: { email: "admin", role: "admin" }, context: { owner: "admin", session_id: "mcp-phase27", admin: true } });
  assert.equal(result.runs[0].id, "opt-1");
  const detail = definitions.find((item) => item.name === "amazon.audit.detail");
  const audit = await detail.handler({ job_id: "audit-1" }, { principal: { email: "admin", role: "admin" }, context: { owner: "admin", session_id: "mcp-phase27", admin: true } });
  assert.equal(audit.status, "succeeded");
});

test("Phase 27 Feishu/SIF status is redacted and every write/provider boundary remains fail-closed", async () => {
  const edge = await fixtureServer({ businessFixtures: readFixtures() });
  const cookie = await login(edge.base);
  const headers = { cookie, "x-ivyea-session": "phase27-session" };
  for (const kind of ["feishu", "sif"]) {
    const status = await request(edge.base, `/v1/config/${kind}`, { headers });
    assert.equal(status.response.status, 200);
    assert.equal(status.body.status_only, true);
    assert.equal(status.body.external_network, false);
    assert.equal(status.body.oauth, false);
    assert.equal(status.body.writes, false);
    assert.equal(status.body.probe, false);
    assert.equal(status.body.sidecar_required, true);
    assert.ok(Object.values(status.body.local_settings.fields).every((field) => field.value === ""));
    const write = await request(edge.base, `/v1/config/${kind}`, { method: "POST", headers, body: { sif_key: "do-not-send", secret: "do-not-send" } });
    assert.equal(write.response.status, 501);
    assert.equal(write.body.executed, false);
    assert.doesNotMatch(write.raw, /do-not-send/);
  }

  const health = await request(edge.base, "/v1/health", { headers });
  assert.equal(health.body.capabilities.business_writes, false);
  assert.equal(health.body.boundaries.business_integrations.feishu.status_only, true);
  assert.equal(health.body.boundaries.business_integrations.sif.status_only, true);
  const bootstrap = await request(edge.base, "/v1/system/bootstrap", { headers });
  const manifest = await request(edge.base, "/v1/manifest", { headers });
  assert.equal(bootstrap.body.complete, false);
  assert.equal(manifest.body.complete, false);
  assert.ok(manifest.body.routes.sidecar_required.includes("/v1/config/sif*"));

  const blockedPaths = [
    "/v1/amazon/audit/start", "/v1/amazon/audit/audit-1/cancel", "/v1/amazon/audit/audit-1/download",
    "/v1/lingxing/optimizer/run", "/v1/lingxing/auto/run", "/v1/lingxing/operate/manual",
    "/v1/erp/listing/publish", "/v1/listing/publish", "/v1/sellersprite/api/query",
    "/v1/inventory/update", "/v1/orders/order-1/cancel",
  ];
  for (const path of blockedPaths) {
    const blocked = await request(edge.base, path, { method: "POST", headers, body: { payload: { price: 1 } } });
    assert.equal(blocked.response.status, 501, path);
    assert.equal(blocked.body.runtime, "node-native", path);
  }
});
