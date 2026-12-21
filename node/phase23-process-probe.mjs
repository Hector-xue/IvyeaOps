import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "./server.mjs";

const SCRIPT = fileURLToPath(import.meta.url);

function fixtures() {
  return {
    marketFixtures: {
      history: [{ id: "process-market-history", mode: "keyword", query: "fixture", marketplace: "US", report: "offline" }],
      jobs: { keyword: { result: ({ query }) => ({ report: `market ${query}`, provenance_input: "fixture" }) } },
      pulse: ({ request }) => ({ keyword: request.keyword, marketplace: request.marketplace, detail: {}, detail_error: null, trend: {}, trend_error: null }),
    },
    playbookFixtures: { jobs: { keyword: { result: ({ query }) => ({ report: `playbook ${query}` }) } } },
    homeFixtures: {
      pulse: { current: { asin: "B000FIXT01" }, delta: {}, prev_ts: null },
      "category-result": { cached: null, ts: null },
      "market-series": { query: "fixture", marketplace: "US", market: [], own: [], competitor: [] },
      "keyword-pulse": { keyword: "fixture", marketplace: "US", detail: {}, detail_error: null, trend: {}, trend_error: null },
    },
  };
}

async function listen(server) {
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  return `http://127.0.0.1:${server.address().port}`;
}

async function json(base, path, options = {}) {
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

async function child(dataDir) {
  const config = fixtures();
  const server = createServer({ auth: false, dataDir, ...config });
  const base = await listen(server);
  let id;
  try {
    const health = await json(base, "/v1/health");
    assert.equal(health.body.capabilities.market_fixture_jobs, true);
    assert.equal(health.body.capabilities.playbook_fixture_jobs, true);
    assert.equal(health.body.capabilities.home_fixture_structured_reads, true);
    assert.equal(health.body.capabilities.market_playbook_external_transport, false);

    const stream = await fetch(`${base}/api/market/research`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ mode: "keyword", query: "stream", marketplace: "US", data_source: "fixture" }),
    });
    assert.equal(stream.status, 200);
    const streamText = await stream.text();
    assert.match(streamText, /data: .*"type":"done"/);
    assert.doesNotMatch(streamText, /event:/);
    id = stream.headers.get("x-ivyea-job-id");
    assert.match(id, /^[0-9a-f-]{36}$/);

    const pulse = await json(base, "/api/home/pulse", { method: "POST", body: { asin: "B000FIXT01", marketplace: "US" } });
    assert.equal(pulse.response.status, 200);
    assert.equal(pulse.body.provenance.fixture, true);
    const series = await json(base, "/api/home/market-series?query=fixture&marketplace=US");
    assert.equal(series.response.status, 200);
    assert.equal(series.body.provenance.external_transport, false);

    let detail;
    for (let index = 0; index < 100; index += 1) {
      detail = await json(base, `/api/market/jobs/${id}`);
      if (detail.body.status === "done") break;
      await new Promise((resolve) => setTimeout(resolve, 20));
    }
    assert.equal(detail.body.status, "done");
    assert.equal(detail.body.result.provenance.fixture, true);
    await new Promise((resolve) => server.close(resolve));

    const restarted = createServer({ auth: false, dataDir, ...config });
    const restartedBase = await listen(restarted);
    try {
      const recovered = await json(restartedBase, `/api/market/jobs/${id}`);
      assert.equal(recovered.response.status, 200);
      assert.equal(recovered.body.status, "done");
      const replay = await fetch(`${restartedBase}/api/market/jobs/${id}/events?from=0`);
      assert.equal(replay.status, 200);
      const replayText = await replay.text();
      assert.match(replayText, /event: queued/);
      assert.match(replayText, /event: final/);
      assert.equal(replay.headers.get("x-ivyea-runtime"), "node-native");

      const noFixture = createServer({ auth: false, dataDir: join(dataDir, "no-fixture") });
      const noFixtureBase = await listen(noFixture);
      try {
        const delegated = await json(noFixtureBase, "/v1/market/research", { method: "POST", body: { mode: "keyword", query: "fixture", marketplace: "US" } });
        assert.equal(delegated.response.status, 503);
        assert.equal(delegated.body.error, "sidecar_required");
        assert.equal(delegated.body.data_gap.code, "sidecar_required");
      } finally {
        await new Promise((resolve) => noFixture.close(resolve));
      }
    } finally {
      if (restarted.listening) await new Promise((resolve) => restarted.close(resolve));
    }
    process.stdout.write(`phase23-process-probe child: durable market replay and Home reads passed (${dataDir})\n`);
  } finally {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
}

function runChild(dataDir) {
  return new Promise((resolve, reject) => {
    const processChild = spawn(process.execPath, [SCRIPT, "child", dataDir], {
      cwd: process.cwd(),
      env: { ...process.env, IVYEA_AGENT_EXTERNAL_ENABLED: "0", IVYEA_MCP_EXTERNAL_ENABLED: "0", SELLERSPRITE_BROWSER_ENABLED: "false", LISTING_PUBLISH_EXECUTION_ENABLED: "false" },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    processChild.stdout.on("data", (chunk) => { stdout += chunk; });
    processChild.stderr.on("data", (chunk) => { stderr += chunk; });
    processChild.once("error", reject);
    processChild.once("exit", (code, signal) => {
      if (code !== 0) reject(new Error(`phase23 child failed (${code ?? signal}): ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase23-process-"));
  try {
    const first = await runChild(join(dataDir, "first"));
    assert.match(first.stdout, /durable market replay and Home reads passed/);
    const second = await runChild(join(dataDir, "second"));
    assert.match(second.stdout, /durable market replay and Home reads passed/);
    process.stdout.write("phase23-process-probe: passed; isolated children used offline fixtures only\n");
  } finally {
    await rm(dataDir, { recursive: true, force: true });
  }
}

if ((process.argv[2] || "") === "child") await child(process.argv[3]);
else await main();
