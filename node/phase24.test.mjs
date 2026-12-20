import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { createServer } from "./server.mjs";

const servers = [];
const directories = [];

function wait(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

async function fixtureServer(options = {}) {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase24-data-"));
  const hasFixtures = options.noFixtures !== true;
  const resultFixtures = Object.hasOwn(options, "results") ? options.results : {};
  const server = createServer({ auth: false, dataDir, ...(hasFixtures ? { resultFixtures } : {}) });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  servers.push(server);
  directories.push(dataDir);
  return { base: `http://127.0.0.1:${server.address().port}`, dataDir };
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

async function waitForResult(base, id, headers = {}, expected = ["succeeded"]) {
  let latest;
  for (let index = 0; index < 120; index += 1) {
    latest = await request(base, `/v1/results/${encodeURIComponent(id)}`, { headers });
    if (expected.includes(latest.body?.result?.status)) return latest;
    await wait(20);
  }
  throw new Error(`result did not reach ${expected.join(",")}: ${JSON.stringify(latest?.body)}`);
}

function resultId(body) { return body?.result?.result_id || body?.result?.id || ""; }

afterEach(async () => {
  while (servers.length) {
    const server = servers.pop();
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
  while (directories.length) await rm(directories.pop(), { recursive: true, force: true });
});

test("Phase 24 exposes durable result metadata, index, idempotency and fixture provenance", async () => {
  const edge = await fixtureServer();
  const headers = { "x-ivyea-session": "phase24-a" };
  const body = {
    kind: "report.fixture",
    title: "Offline report",
    session_id: "phase24-a",
    value: { rows: [{ i: 1, title: "one" }, { i: 2, title: "two" }], password: "do-not-leak" },
    metadata: { source: "local", authorization: "Bearer secret-token" },
    idempotency_key: "phase24-idempotent",
  };
  const created = await request(edge.base, "/v1/results", { method: "POST", headers, body });
  assert.equal(created.response.status, 202);
  const id = resultId(created.body);
  assert.match(id, /^[0-9a-f]{24}$/);
  assert.equal(created.body.result.provenance.fixture, true);
  assert.equal(created.body.result.data_gap.code, "fixture_only");
  assert.equal(JSON.stringify(created.body).includes("do-not-leak"), false);

  const replay = await request(edge.base, "/v1/results", { method: "POST", headers, body });
  assert.equal(replay.response.status, 202);
  assert.equal(replay.body.replayed, true);
  assert.equal(resultId(replay.body), id);
  const detail = await waitForResult(edge.base, id, headers);
  assert.equal(detail.body.result.status, "succeeded");
  assert.equal(detail.body.result.preview.rows.length, 2);

  const index = await request(edge.base, "/v1/result-index?limit=10", { headers });
  assert.equal(index.response.status, 200);
  assert.equal(index.body.total, 1);
  assert.equal(index.body.results[0].result_id, id);
  assert.match(index.response.headers.get("x-ivyea-provenance"), /node_phase24_fixture/);

  const read = await request(edge.base, `/v1/results/${id}/read?path=rows&query=two`, { headers });
  assert.equal(read.response.status, 200);
  assert.equal(read.body.rows.length, 1);
  assert.equal(read.body.rows[0].title, "two");

  const bridge = await request(edge.base, "/api/ivyea-agent-bridge/result", {
    method: "POST", headers, body: { result_id: id, path: "rows", offset: 0, limit: 1 },
  });
  assert.equal(bridge.response.status, 200);
  assert.equal(bridge.body.ok, true);
  assert.equal(bridge.body.rows.length, 1);
});

test("Phase 24 keeps text pagination, redaction, SSE replay and native export bounded", async () => {
  const edge = await fixtureServer();
  const headers = { "x-ivyea-session": "phase24-text" };
  const longText = "界".repeat(17_000);
  const created = await request(edge.base, "/v1/results", {
    method: "POST", headers, body: { kind: "text.fixture", session_id: "phase24-text", value: longText, idempotency_key: "text-one" },
  });
  const id = resultId(created.body);
  await waitForResult(edge.base, id, headers);
  const detail = await request(edge.base, `/v1/results/${id}`, { headers });
  assert.equal(detail.body.result.preview.length, 16_000);
  assert.equal(detail.body.result.more.total_chars, 17_000);

  const pageOne = await request(edge.base, `/v1/results/${id}/read?offset=0&limit=1`, { headers });
  const pageTwo = await request(edge.base, `/v1/results/${id}/read?offset=16000&limit=1`, { headers });
  assert.equal(pageOne.body.text.length, 16_000);
  assert.equal(pageOne.body.next_offset, 16_000);
  assert.equal(pageTwo.body.text, "界".repeat(1_000));
  assert.equal(pageTwo.body.next_offset, null);

  const eventResponse = await fetch(`${edge.base}/v1/results/${id}/events?from=0`, { headers });
  const eventRaw = await eventResponse.text();
  assert.equal(eventResponse.status, 200);
  assert.match(eventResponse.headers.get("content-type"), /text\/event-stream/);
  assert.match(eventRaw, /event: queued/);
  assert.match(eventRaw, /event: progress/);
  assert.match(eventRaw, /event: final/);

  const download = await fetch(`${edge.base}/v1/results/${id}/download?format=json`, { headers });
  assert.equal(download.status, 200);
  assert.match(download.headers.get("content-disposition"), /attachment/);
  const downloaded = await download.text();
  assert.match(downloaded, /total_rows/);
  assert.equal(downloaded.includes("Bearer hidden"), false);

  const office = await request(edge.base, `/v1/results/${id}/download?format=xlsx`, { headers });
  assert.equal(office.response.status, 503);
  assert.equal(office.body.error, "sidecar_required");
  assert.equal(office.body.delegation, "fastapi_sidecar");
});

test("Phase 24 enforces session isolation and preserves cancellation, timeout and failure states", async () => {
  const edge = await fixtureServer();
  const a = { "x-ivyea-session": "phase24-owner-a" };
  const b = { "x-ivyea-session": "phase24-owner-b" };
  const created = await request(edge.base, "/v1/results", {
    method: "POST", headers: a, body: { kind: "slow.fixture", session_id: "phase24-owner-a", value: { ok: true }, execution: { delay_ms: 900 }, timeout_ms: 2_000 },
  });
  const id = resultId(created.body);
  const foreign = await request(edge.base, `/v1/results/${id}`, { headers: b });
  assert.equal(foreign.response.status, 404);
  const cancelled = await request(edge.base, `/v1/results/${id}/cancel`, { method: "POST", headers: a });
  assert.equal(cancelled.response.status, 200);
  const cancelledDetail = await waitForResult(edge.base, id, a, ["cancelled"]);
  assert.equal(cancelledDetail.body.result.status, "cancelled");

  const timed = await request(edge.base, "/v1/results", {
    method: "POST", headers: a, body: { kind: "timeout.fixture", session_id: "phase24-owner-a", value: { timeout: true }, execution: { delay_ms: 200 }, timeout_ms: 50, idempotency_key: "timeout" },
  });
  const timedDetail = await waitForResult(edge.base, resultId(timed.body), a, ["timed_out"]);
  assert.equal(timedDetail.body.result.status, "timed_out");

  const failed = await request(edge.base, "/v1/results", {
    method: "POST", headers: a, body: { kind: "failed.fixture", session_id: "phase24-owner-a", value: { fail: true }, execution: { fail: true, message: "fixture failure" }, idempotency_key: "failure" },
  });
  const failedDetail = await waitForResult(edge.base, resultId(failed.body), a, ["failed"]);
  assert.equal(failedDetail.body.result.status, "failed");
  assert.equal(failedDetail.body.result.error.code, "fixture_result_failure");
  assert.equal(JSON.stringify(failedDetail.body).includes("secret"), false);
});

test("Phase 24 returns explicit sidecar boundaries without result fixtures", async () => {
  const edge = await fixtureServer({ noFixtures: true });
  const direct = await request(edge.base, "/v1/results");
  assert.equal(direct.response.status, 503);
  assert.equal(direct.body.error, "sidecar_required");
  assert.equal(direct.body.delegation, "fastapi_sidecar");

  const bridge = await request(edge.base, "/api/ivyea-agent-bridge/result", {
    method: "POST", body: { result_id: "000000000000000000000000" },
  });
  assert.equal(bridge.response.status, 503);
  assert.equal(bridge.body.error, "sidecar_required");

  const bootstrap = await request(edge.base, "/v1/system/bootstrap");
  assert.equal(bootstrap.body.complete, false);
  assert.equal(bootstrap.body.capabilities.result_fixture_archive, false);
  assert.equal(bootstrap.body.safety.no_external_network, true);
  const manifest = await request(edge.base, "/v1/manifest");
  assert.equal(manifest.body.complete, false);
  assert.ok(manifest.body.routes.sidecar_required.some((route) => route.includes("/v1/results")));
});

test("Phase 24 rejects invalid methods, paths, bounds and sensitive export formats", async () => {
  const edge = await fixtureServer();
  const headers = { "x-ivyea-session": "phase24-negative" };
  const method = await request(edge.base, "/v1/results", { method: "PUT", headers, body: {} });
  assert.equal(method.response.status, 405);
  const missing = await request(edge.base, "/v1/results/not-a-result/read?offset=-1", { headers });
  assert.equal(missing.response.status, 400);
  const created = await request(edge.base, "/v1/results", { method: "POST", headers, body: { session_id: "phase24-negative", value: { rows: [1] } } });
  const id = resultId(created.body);
  const badPath = await request(edge.base, `/v1/results/${id}/read?path=../secret`, { headers });
  assert.equal(badPath.response.status, 400);
  const badLimit = await request(edge.base, `/v1/results/${id}/read?limit=5001`, { headers });
  assert.equal(badLimit.response.status, 422);
  const badBridge = await request(edge.base, "/api/ivyea-agent-bridge/result", { method: "POST", headers, body: { result_id: id, offset: "bad" } });
  assert.equal(badBridge.response.status, 200);
  assert.equal(badBridge.body.ok, false);
  assert.equal(badBridge.body.error, "bad_request");
});
