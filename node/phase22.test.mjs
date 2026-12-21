import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";
import bcrypt from "bcryptjs";

import { AuthService } from "./auth.mjs";
import { createServer } from "./server.mjs";

const servers = [];
const directories = [];

const DOC = {
  title: "Fixture insight report",
  kicker: "offline",
  verdict: { label: "可用", tone: "good" },
  verdict_text: "fixture result",
  sections: [{ title: "Summary", blocks: [{ t: "note", text: "No external provider was called." }] }],
};

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function fixtureConfig({ xlsx = false } = {}) {
  return {
    configured: true,
    options: {
      sources: [{ id: "fixture", label: "Fixture", ready: true, note: "offline" }],
      default_source: "fixture",
      default_ready: true,
      cross_sources: [],
      extra_sources: [],
      agents: [{ id: "fixture", label: "Fixture", ready: true, note: "" }],
      current_agent: "fixture",
    },
    jobs: {
      keyword: {
        label: "Market keyword",
        group: "market",
        steps: [{ key: "collect", title: "Collect" }, { key: "summarize", title: "Summarize" }],
        estimate: 7,
        title: ({ query } = {}) => `Keyword ${query || "fixture"}`,
        handler: async ({ progress, params }) => {
          progress(40, "fixture collect", { step: "collect", step_status: "done" });
          await wait(10);
          progress(80, "fixture summarize", { step: "summarize", step_status: "running" });
          return { doc: DOC, warnings: ["fixture-only"], spent: 5, secret: "do-not-leak", params };
        },
        downloads: xlsx ? { xlsx: Buffer.from("fixture-xlsx-bytes").toString("base64") } : {},
      },
      failing: {
        label: "Failing fixture",
        group: "deep",
        steps: [{ key: "run", title: "Run" }],
        result: { doc: DOC },
        handler: async () => { throw Object.assign(new Error("fixture failure"), { code: "fixture_failure" }); },
      },
      slow: {
        label: "Slow fixture",
        group: "playbook",
        steps: [{ key: "wait", title: "Wait" }],
        handler: async ({ signal, progress }) => {
          progress(10, "waiting", { step: "wait", step_status: "running" });
          await new Promise((resolve, reject) => {
            const timer = setTimeout(resolve, 800);
            const abort = () => { clearTimeout(timer); reject(Object.assign(new Error("aborted"), { name: "AbortError" })); };
            signal.addEventListener("abort", abort, { once: true });
          });
          return { doc: DOC, spent: 1 };
        },
      },
    },
  };
}

async function fixtureServer({ insightFixtures = fixtureConfig(), noInsightFixtures = false, auth = false, authOptions = {} } = {}) {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase22-data-"));
  const distDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase22-dist-"));
  directories.push(dataDir, distDir);
  await writeFile(join(distDir, "index.html"), "<!doctype html><title>phase22</title>");
  const authService = auth
    ? new AuthService({
      dataDir,
      secret: "phase22-secret",
      adminUser: "admin",
      adminPasswordHash: bcrypt.hashSync("admin-password", 4),
      ...authOptions,
    })
    : false;
  const server = createServer({ dataDir, distDir, auth: authService, insightFixtures: noInsightFixtures ? undefined : insightFixtures });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  servers.push(server);
  return { base: `http://127.0.0.1:${server.address().port}`, dataDir, auth: authService };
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

async function registerAndLogin(base, dataDir, email, headers = {}) {
  const registered = await fetch(`${base}/api/auth/register`, {
    method: "POST",
    headers: { "content-type": "application/json", ...headers },
    body: JSON.stringify({ email, password: "phase22-user-password" }),
  });
  assert.equal(registered.status, 200);
  const db = new DatabaseSync(join(dataDir, "users.sqlite3"));
  db.prepare("UPDATE users SET status='active', approved_at=? WHERE email=?").run(Date.now(), email);
  db.close();
  return login(base, email, "phase22-user-password", headers);
}

async function request(base, path, options = {}) {
  const response = await fetch(`${base}${path}`, {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: { ...(options.body === undefined ? {} : { "content-type": "application/json" }), ...(options.headers || {}) },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, raw, body };
}

async function waitForTerminal(base, id, headers = {}) {
  let latest;
  for (let index = 0; index < 80; index += 1) {
    latest = await request(base, `/api/insight/jobs/${encodeURIComponent(id)}`, { headers });
    if (["done", "failed", "cancelled"].includes(latest.body?.status)) return latest;
    await wait(25);
  }
  throw new Error(`insight job did not finish: ${JSON.stringify(latest?.body)}`);
}

afterEach(async () => {
  while (servers.length) {
    const server = servers.pop();
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
  while (directories.length) await rm(directories.pop(), { recursive: true, force: true });
});

test("Phase 22 Insight fixture facade preserves catalog, lifecycle, replay and exact consumer shapes", async () => {
  const edge = await fixtureServer();
  const kinds = await request(edge.base, "/api/insight/kinds");
  assert.equal(kinds.response.status, 200);
  assert.equal(kinds.body.configured, true);
  assert.ok(kinds.body.kinds.some((item) => item.key === "keyword"));

  const options = await request(edge.base, "/api/insight/options");
  assert.equal(options.response.status, 200);
  assert.equal(options.body.default_source, "fixture");
  assert.equal(options.body.fixture_only, true);
  assert.equal(options.body.provenance.fixture, true);

  const estimate = await request(edge.base, "/api/insight/estimate", { method: "POST", body: { kind: "keyword", params: { query: "phone" } } });
  assert.deepEqual(estimate.body, { estimate: 7 });

  const created = await request(edge.base, "/api/insight/jobs", {
    method: "POST",
    headers: { "idempotency-key": "phase22-key" },
    body: { kind: "keyword", params: { query: "phone", token: "fixture-secret" } },
  });
  assert.equal(created.response.status, 200);
  assert.match(created.body.id, /^[0-9a-f-]{36}$/);
  assert.equal(created.body.kind, "keyword");
  assert.ok(["queued", "running", "done"].includes(created.body.status));
  assert.doesNotMatch(created.raw, /fixture-secret/);

  const replay = await request(edge.base, "/api/insight/jobs", {
    method: "POST",
    headers: { "idempotency-key": "phase22-key" },
    body: { kind: "keyword", params: { query: "phone", token: "fixture-secret" } },
  });
  assert.equal(replay.body.id, created.body.id);

  const done = await waitForTerminal(edge.base, created.body.id);
  assert.equal(done.body.status, "done");
  assert.equal(done.body.result.provenance.fixture, true);
  assert.equal(done.body.result.provenance.external_transport, false);
  assert.equal(done.body.result.data_gap.code, "fixture_only");
  assert.equal(done.body.result.doc.title, DOC.title);
  assert.doesNotMatch(done.raw, /do-not-leak|fixture-secret/);

  const listed = await request(edge.base, "/api/insight/jobs?group=market");
  assert.equal(listed.response.status, 200);
  assert.ok(Array.isArray(listed.body));
  assert.equal(listed.body[0].id, created.body.id);
  assert.equal(listed.body.fixture_only, undefined);
  assert.match(listed.response.headers.get("x-ivyea-query-id"), /^[0-9a-f]{64}$/);
  assert.match(listed.response.headers.get("x-ivyea-provenance"), /"fixture":true/);

  const events = await fetch(`${edge.base}/api/insight/jobs/${created.body.id}/events?from=0`);
  assert.equal(events.status, 200);
  const eventText = await events.text();
  assert.match(eventText, /event: queued/);
  assert.match(eventText, /event: started/);
  assert.match(eventText, /event: progress/);
  assert.match(eventText, /event: final/);
  assert.match(eventText, /"fixture":true/);

  for (const format of ["html", "md", "json"]) {
    const download = await fetch(`${edge.base}/api/insight/jobs/${created.body.id}/download?fmt=${format}`);
    assert.equal(download.status, 200);
    assert.match(download.headers.get("content-disposition"), new RegExp(`\\.${format}`));
    assert.equal(download.headers.get("x-ivyea-runtime"), "node-native");
  }
  const xlsx = await request(edge.base, `/api/insight/jobs/${created.body.id}/download?fmt=xlsx`);
  assert.equal(xlsx.response.status, 503);
  assert.equal(xlsx.body.error, "sidecar_required");
  assert.equal(xlsx.body.data_gap.code, "sidecar_required");

  const deleted = await request(edge.base, `/api/insight/jobs/${created.body.id}`, { method: "DELETE" });
  assert.equal(deleted.response.status, 200);
  assert.deepEqual(deleted.body, { ok: true });
  const missing = await request(edge.base, `/api/insight/jobs/${created.body.id}`);
  assert.equal(missing.response.status, 404);
});

test("Phase 22 Insight fixture facade fails, cancels and resumes durably", async () => {
  const edge = await fixtureServer();
  const failed = await request(edge.base, "/api/insight/jobs", { method: "POST", body: { kind: "failing", params: {} } });
  const failedDetail = await waitForTerminal(edge.base, failed.body.id);
  assert.equal(failedDetail.body.status, "failed");
  assert.match(failedDetail.body.error, /fixture failure/);

  const slow = await request(edge.base, "/api/insight/jobs", { method: "POST", body: { kind: "slow", params: {} } });
  const cancelled = await request(edge.base, `/api/insight/jobs/${slow.body.id}/cancel`, { method: "POST" });
  assert.deepEqual(cancelled.body, { ok: true });
  const cancelledDetail = await waitForTerminal(edge.base, slow.body.id);
  assert.equal(cancelledDetail.body.status, "cancelled");
  const resumed = await request(edge.base, `/api/insight/jobs/${slow.body.id}/resume`, { method: "POST" });
  assert.deepEqual(resumed.body, { ok: true });
  const resumedDetail = await waitForTerminal(edge.base, slow.body.id);
  assert.equal(resumedDetail.body.status, "done");
});

test("Phase 22 Insight fixture facade keeps bounds, CSRF, owner isolation and sidecar fallback", async () => {
  const edge = await fixtureServer({ auth: true, authOptions: { allowedOrigins: ["https://allowed.phase22.test"] } });
  const admin = await login(edge.base, "admin", "admin-password", { origin: "https://allowed.phase22.test" });
  const deniedOrigin = await request(edge.base, "/api/insight/jobs", { method: "POST", headers: { cookie: admin }, body: { kind: "keyword", params: {} } });
  assert.equal(deniedOrigin.response.status, 403);
  assert.equal(deniedOrigin.body.detail, "origin not allowed");

  const allowed = await request(edge.base, "/api/insight/jobs", {
    method: "POST", headers: { cookie: admin, origin: "https://allowed.phase22.test" }, body: { kind: "keyword", params: {} },
  });
  assert.equal(allowed.response.status, 200);
  const user = await registerAndLogin(edge.base, edge.dataDir, "phase22-user@example.test", { origin: "https://allowed.phase22.test" });
  const foreign = await request(edge.base, `/api/insight/jobs/${allowed.body.id}`, { headers: { cookie: user, origin: "https://allowed.phase22.test" } });
  assert.equal(foreign.response.status, 404);

  const huge = await request(edge.base, "/api/insight/estimate", {
    method: "POST", headers: { cookie: admin, origin: "https://allowed.phase22.test" }, body: { kind: "keyword", params: { q: "x".repeat(140_000) } },
  });
  assert.equal(huge.response.status, 413);
  const wrongMethod = await request(edge.base, "/api/insight/estimate", { headers: { cookie: admin, origin: "https://allowed.phase22.test" } });
  assert.equal(wrongMethod.response.status, 405);

  const noFixture = await fixtureServer({ noInsightFixtures: true });
  const noFixtureResult = await request(noFixture.base, "/api/insight/jobs", { method: "POST", body: { kind: "keyword", params: {} } });
  assert.equal(noFixtureResult.response.status, 503);
  assert.equal(noFixtureResult.body.error, "sidecar_required");
});

test("Phase 22 explicit xlsx bytes are used without enabling external transport", async () => {
  const edge = await fixtureServer({ insightFixtures: fixtureConfig({ xlsx: true }) });
  const created = await request(edge.base, "/v1/insight/jobs", { method: "POST", body: { kind: "keyword", params: {} } });
  const done = await waitForTerminal(edge.base, created.body.id);
  assert.equal(done.body.status, "done");
  const xlsx = await fetch(`${edge.base}/v1/insight/jobs/${created.body.id}/download?fmt=xlsx`);
  assert.equal(xlsx.status, 200);
  assert.equal(await xlsx.text(), "fixture-xlsx-bytes");
  const bootstrap = await fetch(`${edge.base}/v1/system/bootstrap`);
  assert.equal(bootstrap.status, 200);
  const bootstrapBody = await bootstrap.json();
  assert.equal(bootstrapBody.complete, false);
  assert.equal(bootstrapBody.capabilities.insight_fixture_jobs, true);
  assert.equal(bootstrapBody.capabilities.insight_external_transport, false);
});
