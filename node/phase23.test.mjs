import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { createServer } from "./server.mjs";

const servers = [];
const directories = [];

const CATEGORY = {
  query: "phone accessories",
  marketplace: "US",
  mode: "category",
  node_id: "node-fixture",
  category_name: "Phone Accessories",
  source: "name",
  data_source: "fixture",
  error: null,
  summary: { count: 1, avg_price: 19.99, total_sales: 42 },
  bands: [{ label: "0-25", min: 0, max: 25, count: 1, sales: 42 }],
  top: [{ rank: 1, asin: "B000FIXT01", title: "Fixture item", brand: "Fixture", price: 19.99, bsr: 1, est_sales: 42, rating: 4.8, review_count: 12 }],
  changes: { new_entrants: [], movers: [], has_baseline: false },
};

const HOME_PULSE = {
  current: { asin: "B000FIXT01", marketplace: "US", error: null, title: "Fixture item", brand: "Fixture", image: null, price: 19.99, bsr: 1, bsr_category: "Phone", sub_rank: 1, sub_category: "Accessories", est_sales: 42, rating: 4.8, review_count: 12, variations: 1, coupon: null, deal: null, inventory: 20 },
  delta: { price: 1.25, bsr: -2 },
  prev_ts: 1700000000000,
};

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function waitSignal(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(Object.assign(new Error("aborted"), { name: "AbortError" }));
      return;
    }
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(timer);
      reject(Object.assign(new Error("aborted"), { name: "AbortError" }));
    }, { once: true });
  });
}

function researchResult(query) {
  return { report: `# Fixture ${query}\n\nNo external provider was called.`, metrics: { query, count: 1 }, secret: "fixture-secret" };
}

function marketFixtures() {
  return {
    history: [{ id: "market-history-1", mode: "keyword", query: "old fixture", marketplace: "US", provider: "fixture", data_source: "fixture", elapsed_s: 0.1, ts: 1700000000000, report: "offline" }],
    pulse: ({ request }) => ({ keyword: request.keyword, marketplace: request.marketplace, detail: { volume: 10 }, detail_error: null, trend: { week: 1 }, trend_error: null }),
    jobs: {
      keyword: {
        events: [
          { event: { type: "phase", phase: "collect" } },
          { event: { type: "attempt", provider: "sorftime" } },
          { event: { type: "source", requested: "sorftime", actual: "sorftime", label: "Sorftime" } },
          { event: { type: "progress", step: "collect", done: 1, total: 2 } },
          { event: { type: "token", text: "fixture token", provider: "sorftime" } },
        ],
        handler: async ({ query, signal, progress }) => {
          if (query === "fail") throw Object.assign(new Error("fixture failure"), { code: "fixture_failure" });
          if (query === "slow" || query === "timeout") await waitSignal(700, signal);
          progress(60, "fixture summarize", { stream_data: { type: "progress", step: "summarize", done: 2, total: 2 } });
          return researchResult(query);
        },
      },
      asin: { result: ({ query }) => researchResult(query) },
    },
  };
}

function playbookFixtures() {
  return {
    history: [{ id: "playbook-history-1", mode: "keyword", query: "old playbook", marketplace: "US", price: "19.99", cost: "5", data_source: "fixture", ts: 1700000000000, report: "offline" }],
    jobs: {
      keyword: {
        events: [{ type: "phase", phase: "outline" }, { type: "source", requested: "sorftime", actual: "sorftime", label: "Sorftime" }],
        result: ({ query, price }) => ({ report: `# Playbook ${query}\nPrice ${price}`, plan: ["fixture step"] }),
      },
    },
  };
}

function homeFixtures() {
  return {
    pulse: HOME_PULSE,
    category: ({ request }) => ({ ...CATEGORY, query: request.query, marketplace: request.marketplace }),
    "category-result": { cached: CATEGORY, ts: 1700000000000 },
    "market-series": ({ request }) => ({ query: request.query, marketplace: request.marketplace, data_source: request.data_source, market: [{ day: "2026-12-19", search_volume: 10, total_sales: 5, avg_price: 19.99 }], own: [{ day: "2026-12-19", value: 2 }], competitor: [{ day: "2026-12-19", value: 3 }] }),
    "keyword-pulse": { keyword: "phone", marketplace: "US", detail: { volume: 10 }, detail_error: null, trend: { week: 1 }, trend_error: null },
  };
}

async function fixtureServer({ phase23 = true } = {}) {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase23-data-"));
  const distDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase23-dist-"));
  directories.push(dataDir, distDir);
  await writeFile(join(distDir, "index.html"), "<!doctype html><title>phase23</title>");
  const server = createServer({
    auth: false,
    dataDir,
    ...(phase23 ? { marketFixtures: marketFixtures(), playbookFixtures: playbookFixtures(), homeFixtures: homeFixtures() } : {}),
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  servers.push(server);
  return { base: `http://127.0.0.1:${server.address().port}`, dataDir, server };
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

function dataFrames(raw) {
  return raw.split("\n\n").filter((part) => part.trim().startsWith("data:")).map((part) => JSON.parse(part.trim().slice(5).trim()));
}

async function waitForStatus(base, path, expected, headers = {}) {
  let latest;
  for (let index = 0; index < 160; index += 1) {
    latest = await request(base, path, { headers });
    if (expected.includes(latest.body?.status)) return latest;
    await wait(20);
  }
  throw new Error(`job did not reach ${expected.join(",")}: ${JSON.stringify(latest?.body)}`);
}

afterEach(async () => {
  while (servers.length) {
    const server = servers.pop();
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
  while (directories.length) await rm(directories.pop(), { recursive: true, force: true });
});

test("Phase 23 preserves market/playbook/Home contracts and data-only fixture SSE", async () => {
  const edge = await fixtureServer();

  const health = await request(edge.base, "/v1/health");
  assert.equal(health.response.status, 200);
  assert.equal(health.body.capabilities.market_fixture_jobs, true);
  assert.equal(health.body.capabilities.market_fixture_structured_reads, true);
  assert.equal(health.body.capabilities.playbook_fixture_sse_replay, true);
  assert.equal(health.body.capabilities.home_fixture_structured_reads, true);

  const bootstrap = await request(edge.base, "/v1/system/bootstrap");
  assert.equal(bootstrap.response.status, 200);
  assert.equal(bootstrap.body.complete, false);
  assert.equal(bootstrap.body.capabilities.market_fixture_jobs, true);
  assert.ok(bootstrap.body.delegation.fastapi_sidecar.includes("real_amazon_lingxing_erp_feishu_sif_transports"));

  const manifest = await request(edge.base, "/v1/manifest");
  assert.equal(manifest.response.status, 200);
  assert.equal(manifest.body.complete, false);
  assert.ok(manifest.body.routes.fixture_readonly.some((route) => route.includes("/v1/market/research")));
  assert.ok(manifest.body.routes.sidecar_required.some((route) => route.includes("/v1/reports")));

  const marketHistory = await request(edge.base, "/api/market/history");
  assert.equal(marketHistory.response.status, 200);
  assert.ok(Array.isArray(marketHistory.body));
  assert.equal(marketHistory.body[0].query, "old fixture");
  assert.equal(marketHistory.body.provenance, undefined);
  assert.match(marketHistory.response.headers.get("x-ivyea-runtime"), /node-native/);
  assert.match(marketHistory.response.headers.get("x-ivyea-provenance"), /fixture/);

  const playbookHistory = await request(edge.base, "/api/playbook/history");
  assert.equal(playbookHistory.response.status, 200);
  assert.equal(playbookHistory.body[0].price, "19.99");

  const pulse = await request(edge.base, "/api/market/pulse", { method: "POST", body: { keyword: "phone", marketplace: "US" } });
  assert.equal(pulse.response.status, 200);
  assert.equal(pulse.body.keyword, "phone");
  assert.equal(pulse.body.provenance.fixture, true);
  assert.equal(pulse.body.data_gap.code, "fixture_only");

  const asinPulse = await request(edge.base, "/api/home/pulse", { method: "POST", body: { asin: "B000FIXT01", marketplace: "US", data_source: "fixture" } });
  assert.equal(asinPulse.response.status, 200);
  assert.equal(asinPulse.body.current.asin, "B000FIXT01");
  assert.equal(asinPulse.body.provenance.fixture, true);

  const category = await request(edge.base, "/api/home/category", { method: "POST", body: { query: "phone accessories", marketplace: "US", mode: "category", data_source: "fixture" } });
  assert.equal(category.response.status, 200);
  assert.equal(category.body.query, "phone accessories");
  assert.equal(category.body.top[0].asin, "B000FIXT01");

  const categoryCached = await request(edge.base, "/api/home/category-result?query=phone%20accessories&marketplace=US&mode=category&data_source=fixture");
  assert.equal(categoryCached.response.status, 200);
  assert.equal(categoryCached.body.cached.top[0].asin, "B000FIXT01");
  assert.equal(categoryCached.body.ts, 1700000000000);

  const series = await request(edge.base, "/api/home/market-series?query=phone&marketplace=US&data_source=fixture");
  assert.equal(series.response.status, 200);
  assert.equal(series.body.market[0].search_volume, 10);
  assert.equal(series.body.provenance.fixture, true);

  const keywordPulse = await request(edge.base, "/api/home/keyword-pulse", { method: "POST", body: { keyword: "phone", marketplace: "US", data_source: "fixture" } });
  assert.equal(keywordPulse.response.status, 200);
  assert.equal(keywordPulse.body.keyword, "phone");
  assert.equal(keywordPulse.body.detail_error, null);

  const streamResponse = await fetch(`${edge.base}/api/market/research`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ mode: "keyword", query: "stream", marketplace: "US", data_source: "sorftime", cross_sources: ["sorftime"] }),
  });
  assert.equal(streamResponse.status, 200);
  const streamRaw = await streamResponse.text();
  const stream = dataFrames(streamRaw);
  assert.ok(stream.length >= 4);
  assert.ok(stream.every((event) => ["phase", "progress", "attempt", "source", "token", "done", "warn", "error", "crosscheck"].includes(event.type)));
  assert.ok(stream.some((event) => event.type === "attempt" && event.provider === "fixture"));
  assert.ok(stream.some((event) => event.type === "source" && event.actual === "fixture"));
  assert.ok(stream.some((event) => event.type === "done" && event.data_source === "fixture"));
  assert.doesNotMatch(streamRaw, /event:/);
  const streamJobId = streamResponse.headers.get("x-ivyea-job-id");
  assert.match(streamJobId, /^[0-9a-f-]{36}$/);
  const streamDone = await waitForStatus(edge.base, `/api/market/jobs/${streamJobId}`, ["done"]);
  assert.equal(streamDone.body.result.provenance.external_transport, false);
  assert.doesNotMatch(streamDone.raw, /fixture-secret/);

  const playbookStreamResponse = await fetch(`${edge.base}/api/playbook/generate`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ mode: "keyword", query: "stream", marketplace: "US", price: "19.99", cost: "5", data_source: "sorftime" }),
  });
  assert.equal(playbookStreamResponse.status, 200);
  const playbookFrames = dataFrames(await playbookStreamResponse.text());
  assert.ok(playbookFrames.some((event) => event.type === "done" && event.data_source === "fixture"));
  assert.ok(playbookFrames.every((event) => !["sorftime", "SellerSprite"].includes(event.provider)));

  const xlsx = await request(edge.base, `/api/market/jobs/${streamJobId}/download?fmt=xlsx`);
  assert.equal(xlsx.response.status, 503);
  assert.equal(xlsx.body.error, "sidecar_required");
  const jsonDownload = await fetch(`${edge.base}/api/market/jobs/${streamJobId}/download?fmt=json`);
  assert.equal(jsonDownload.status, 200);
  assert.match(jsonDownload.headers.get("content-disposition"), /\.json/);
});

test("Phase 23 durable jobs enforce idempotency, replay, timeout, cancel/resume, bounds and isolation", async () => {
  const edge = await fixtureServer();
  const headersA = { "x-ivyea-session": "phase23-a" };
  const headersB = { "x-ivyea-session": "phase23-b" };

  const first = await request(edge.base, "/api/market/jobs", { method: "POST", headers: { ...headersA, "idempotency-key": "phase23-idempotent" }, body: { mode: "keyword", query: "normal", marketplace: "US", data_source: "fixture" } });
  assert.equal(first.response.status, 200);
  const replay = await request(edge.base, "/api/market/jobs", { method: "POST", headers: { ...headersA, "idempotency-key": "phase23-idempotent" }, body: { mode: "keyword", query: "normal", marketplace: "US", data_source: "fixture" } });
  assert.equal(replay.body.id, first.body.id);
  const done = await waitForStatus(edge.base, `/api/market/jobs/${first.body.id}`, ["done"], headersA);
  assert.equal(done.body.status, "done");

  const events = await fetch(`${edge.base}/api/market/jobs/${first.body.id}/events?from=0`, { headers: headersA });
  assert.equal(events.status, 200);
  const eventsRaw = await events.text();
  assert.match(eventsRaw, /event: queued/);
  assert.match(eventsRaw, /event: final/);
  assert.match(eventsRaw, /node_phase23_fixture/);

  const wrongSession = await request(edge.base, `/api/market/jobs/${first.body.id}`, { headers: headersB });
  assert.equal(wrongSession.response.status, 404);
  const listA = await request(edge.base, "/api/market/jobs", { headers: headersA });
  const listB = await request(edge.base, "/api/market/jobs", { headers: headersB });
  assert.ok(listA.body.some((row) => row.id === first.body.id));
  assert.ok(!listB.body.some((row) => row.id === first.body.id));

  const slow = await request(edge.base, "/api/market/jobs", { method: "POST", headers: headersA, body: { mode: "keyword", query: "slow", marketplace: "US", data_source: "fixture" } });
  assert.equal(slow.response.status, 200);
  const cancel = await request(edge.base, `/api/market/jobs/${slow.body.id}/cancel`, { method: "POST", headers: headersA });
  assert.equal(cancel.body.ok, true);
  const cancelled = await waitForStatus(edge.base, `/api/market/jobs/${slow.body.id}`, ["cancelled"], headersA);
  assert.equal(cancelled.body.status, "cancelled");
  const resumed = await request(edge.base, `/api/market/jobs/${slow.body.id}/resume`, { method: "POST", headers: headersA });
  assert.equal(resumed.body.ok, true);
  const resumedDone = await waitForStatus(edge.base, `/api/market/jobs/${slow.body.id}`, ["done"], headersA);
  assert.equal(resumedDone.body.status, "done");

  const timeout = await request(edge.base, "/api/market/jobs", { method: "POST", headers: headersA, body: { mode: "keyword", query: "timeout", marketplace: "US", data_source: "fixture", timeout_ms: 50 } });
  const timedOut = await waitForStatus(edge.base, `/api/market/jobs/${timeout.body.id}`, ["failed"], headersA);
  assert.equal(timedOut.body.status, "failed");
  const timeoutEvents = await fetch(`${edge.base}/api/market/jobs/${timeout.body.id}/events?from=0`, { headers: headersA });
  assert.match(await timeoutEvents.text(), /event: timeout/);

  const failed = await request(edge.base, "/api/market/jobs", { method: "POST", headers: headersA, body: { mode: "keyword", query: "fail", marketplace: "US", data_source: "fixture" } });
  const failedDetail = await waitForStatus(edge.base, `/api/market/jobs/${failed.body.id}`, ["failed"], headersA);
  assert.match(failedDetail.body.error, /fixture failure/);

  const audit = edge.server.ivyeaConfig.runtime.jobs.auditLog({ runId: first.body.id });
  assert.ok(audit.some((row) => row.action === "run_claimed"));
  assert.ok(audit.some((row) => row.action === "run_succeeded"));

  const tooLong = await request(edge.base, "/api/market/jobs", { method: "POST", headers: headersA, body: { mode: "keyword", query: "x".repeat(241), marketplace: "US", data_source: "fixture" } });
  assert.equal(tooLong.response.status, 400);
  assert.equal(tooLong.body.error, "invalid_query");
  const wrongMethod = await request(edge.base, "/api/market/research", { method: "GET" });
  assert.equal(wrongMethod.response.status, 405);
});

test("Phase 23 keeps no-fixture and external integration boundaries explicit", async () => {
  const edge = await fixtureServer({ phase23: false });
  for (const path of ["/v1/market/research", "/v1/market/pulse", "/v1/playbook/generate", "/v1/home/pulse"]) {
    const options = path.endsWith("research") || path.endsWith("pulse") || path.endsWith("generate")
      ? { method: "POST", body: path.includes("home") ? { asin: "B000FIXT01", marketplace: "US" } : path.includes("market/pulse") ? { keyword: "phone", marketplace: "US" } : { mode: "keyword", query: "phone", marketplace: "US", price: "19.99" } }
      : {};
    const response = await request(edge.base, path, options);
    assert.equal(response.response.status, 503, `${path} should remain sidecar-owned`);
    assert.equal(response.body.error, "sidecar_required");
    assert.equal(response.body.data_gap.code, "sidecar_required");
  }
  const safety = await request(edge.base, "/v1/manifest");
  assert.equal(safety.body.complete, false);
  assert.equal(safety.body.provider.external_enabled, false);
  assert.equal(safety.body.safety.no_external_network, true);
  assert.ok(safety.body.delegation.fastapi_sidecar.includes("real_ivyea_agent_provider_transport"));
});
