import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "./server.mjs";

const SCRIPT = fileURLToPath(import.meta.url);

function listen(server) {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolve(`http://127.0.0.1:${server.address().port}`));
  });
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

async function waitFor(base, id, headers) {
  let latest;
  for (let index = 0; index < 120; index += 1) {
    latest = await json(base, `/v1/results/${id}`, { headers });
    if (latest.body?.result?.status === "succeeded") return latest;
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  throw new Error(`result did not finish: ${JSON.stringify(latest?.body)}`);
}

async function child(dataDir) {
  const headers = { "x-ivyea-session": "phase24-process" };
  const resultFixtures = { results: [] };
  const server = createServer({ auth: false, dataDir, resultFixtures });
  const base = await listen(server);
  let id;
  try {
    const health = await json(base, "/v1/health");
    assert.equal(health.body.capabilities.result_fixture_archive, true);
    assert.equal(health.body.capabilities.result_sse_replay, true);
    const created = await json(base, "/v1/results", {
      method: "POST", headers,
      body: { kind: "process.fixture", session_id: "phase24-process", value: { rows: [{ process: true }] }, idempotency_key: "process-result" },
    });
    assert.equal(created.response.status, 202);
    id = created.body.result.result_id;
    assert.match(id, /^[0-9a-f]{24}$/);
    await waitFor(base, id, headers);
    await new Promise((resolve) => server.close(resolve));

    const restarted = createServer({ auth: false, dataDir, resultFixtures });
    const restartedBase = await listen(restarted);
    try {
      const detail = await json(restartedBase, `/v1/results/${id}`, { headers });
      assert.equal(detail.response.status, 200);
      assert.equal(detail.body.result.status, "succeeded");
      const events = await fetch(`${restartedBase}/v1/results/${id}/events?from=0`, { headers });
      assert.equal(events.status, 200);
      const text = await events.text();
      assert.match(text, /event: queued/);
      assert.match(text, /event: progress/);
      assert.match(text, /event: final/);
      const bridge = await json(restartedBase, "/api/ivyea-agent-bridge/result", { method: "POST", headers, body: { result_id: id, path: "rows" } });
      assert.equal(bridge.response.status, 200);
      assert.equal(bridge.body.ok, true);
      assert.equal(bridge.body.rows[0].process, true);

      const noFixture = createServer({ auth: false, dataDir: join(dataDir, "no-fixture") });
      const noFixtureBase = await listen(noFixture);
      try {
        const delegated = await json(noFixtureBase, "/v1/results");
        assert.equal(delegated.response.status, 503);
        assert.equal(delegated.body.error, "sidecar_required");
        const bridgeFallback = await json(noFixtureBase, "/api/ivyea-agent-bridge/result", { method: "POST", body: { result_id: id } });
        assert.equal(bridgeFallback.response.status, 503);
        assert.equal(bridgeFallback.body.error, "sidecar_required");
      } finally {
        if (noFixture.listening) await new Promise((resolve) => noFixture.close(resolve));
      }
    } finally {
      if (restarted.listening) await new Promise((resolve) => restarted.close(resolve));
    }
    process.stdout.write(`phase24-process-probe child: durable result replay passed (${dataDir})\n`);
  } finally {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
}

function runChild(dataDir) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [SCRIPT, "child", dataDir], {
      cwd: process.cwd(),
      env: { ...process.env, IVYEA_AGENT_EXTERNAL_ENABLED: "0", IVYEA_MCP_EXTERNAL_ENABLED: "0", SELLERSPRITE_BROWSER_ENABLED: "false", LISTING_PUBLISH_EXECUTION_ENABLED: "false" },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("exit", (code, signal) => {
      if (code !== 0) reject(new Error(`phase24 child failed (${code ?? signal}): ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase24-process-"));
  try {
    const result = await runChild(join(dataDir, "child"));
    assert.match(result.stdout, /durable result replay passed/);
    process.stdout.write("phase24-process-probe: passed; isolated child used offline result fixtures only\n");
  } finally {
    await rm(dataDir, { recursive: true, force: true });
  }
}

if ((process.argv[2] || "") === "child") await child(process.argv[3]);
else await main();
