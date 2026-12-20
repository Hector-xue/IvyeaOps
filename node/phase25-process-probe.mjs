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

async function waitForJob(base, id, headers, expected = ["succeeded", "failed", "delegated", "cancelled", "timed_out"]) {
  let latest;
  for (let index = 0; index < 160; index += 1) {
    latest = await json(base, `/v1/media/process/jobs/${id}`, { headers });
    if (expected.includes(latest.body?.run?.status)) return latest.body.run;
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  throw new Error(`media processing did not finish: ${JSON.stringify(latest?.body)}`);
}

async function waitForResult(base, id, headers) {
  let latest;
  for (let index = 0; index < 160; index += 1) {
    latest = await json(base, `/v1/results/${id}`, { headers });
    if (latest.body?.result?.status === "succeeded") return latest.body.result;
    if (["failed", "cancelled", "timed_out", "delegated"].includes(latest.body?.result?.status)) break;
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  throw new Error(`result archive did not finish: ${JSON.stringify(latest?.body)}`);
}

async function child(dataDir) {
  const headers = { "content-type": "application/json", "x-ivyea-session": "phase25-process" };
  const server = createServer({
    auth: false,
    dataDir,
    resultFixtures: {},
    runtimeEnv: { IVYEA_AGENT_EXTERNAL_ENABLED: "0", IVYEA_MCP_EXTERNAL_ENABLED: "0", SELLERSPRITE_BROWSER_ENABLED: "false", LISTING_PUBLISH_EXECUTION_ENABLED: "false" },
  });
  const base = await listen(server);
  let fileId;
  let jobId;
  let resultId;
  try {
    const health = await json(base, "/v1/health");
    assert.equal(health.response.status, 200);
    const mediaCapabilities = await json(base, "/v1/media/capabilities");
    assert.equal(mediaCapabilities.body.external_network, false);
    assert.equal(mediaCapabilities.body.child_process, false);
    const bootstrap = await json(base, "/v1/system/bootstrap");
    assert.equal(bootstrap.body.complete, false);
    assert.equal(bootstrap.body.capabilities.media_file_processing, true);
    const uploaded = await json(base, "/v1/media/files", {
      method: "POST", headers,
      body: { filename: "durable.txt", content: "durable media fixture\nAuthorization: Bearer should-not-leak" },
    });
    assert.equal(uploaded.response.status, 201);
    fileId = uploaded.body.file.id;
    const created = await json(base, `/v1/media/files/${fileId}/process`, {
      method: "POST", headers,
      body: { session_id: "phase25-process", idempotency_key: "phase25-process-job" },
    });
    assert.equal(created.response.status, 202);
    jobId = created.body.run.id;
    const run = await waitForJob(base, jobId, headers, ["succeeded"]);
    resultId = run.result.result_id;
    assert.match(resultId, /^[0-9a-f]{24}$/);
    assert.equal(run.result.preview.text.includes("should-not-leak"), false);
    await waitForResult(base, resultId, headers);
    await new Promise((resolve) => server.close(resolve));

    const restarted = createServer({
      auth: false,
      dataDir,
      resultFixtures: {},
      runtimeEnv: { IVYEA_AGENT_EXTERNAL_ENABLED: "0", IVYEA_MCP_EXTERNAL_ENABLED: "0", SELLERSPRITE_BROWSER_ENABLED: "false", LISTING_PUBLISH_EXECUTION_ENABLED: "false" },
    });
    const restartedBase = await listen(restarted);
    try {
      const file = await json(restartedBase, `/v1/media/files/${fileId}`, { headers });
      assert.equal(file.response.status, 200);
      assert.equal(file.body.file.id, fileId);
      const detail = await json(restartedBase, `/v1/media/process/jobs/${jobId}`, { headers });
      assert.equal(detail.response.status, 200);
      assert.equal(detail.body.run.status, "succeeded");
      const events = await fetch(`${restartedBase}/v1/media/process/jobs/${jobId}/events?from=0`, { headers });
      assert.equal(events.status, 200);
      const eventText = await events.text();
      assert.match(eventText, /event: queued/);
      assert.match(eventText, /event: progress/);
      assert.match(eventText, /event: final/);
      const result = await json(restartedBase, `/v1/results/${resultId}`, { headers });
      assert.equal(result.response.status, 200);
      assert.equal(result.body.result.status, "succeeded");
      const read = await json(restartedBase, `/v1/results/${resultId}/read?path=preview`, { headers });
      assert.equal(read.response.status, 200);
      assert.equal(read.body.value.text.includes("should-not-leak"), false);

      const delegatedUpload = await json(restartedBase, "/v1/media/files", {
        method: "POST", headers,
        body: { filename: "archive.pdf", content_base64: Buffer.from("%PDF-1.7\n").toString("base64") },
      });
      const delegatedJob = await json(restartedBase, `/v1/media/files/${delegatedUpload.body.file.id}/process`, { method: "POST", headers, body: {} });
      const delegated = await waitForJob(restartedBase, delegatedJob.body.run.id, headers, ["delegated"]);
      assert.equal(delegated.status, "delegated");
      assert.equal(delegated.result.error, "sidecar_required");
      assert.equal(delegated.result.delegation, "fastapi_sidecar");
    } finally {
      if (restarted.listening) await new Promise((resolve) => restarted.close(resolve));
    }

    const noFixture = createServer({
      auth: false,
      dataDir: join(dataDir, "no-result-fixture"),
      runtimeEnv: { IVYEA_AGENT_EXTERNAL_ENABLED: "0", IVYEA_MCP_EXTERNAL_ENABLED: "0", SELLERSPRITE_BROWSER_ENABLED: "false", LISTING_PUBLISH_EXECUTION_ENABLED: "false" },
    });
    const noFixtureBase = await listen(noFixture);
    try {
      const bootstrap = await json(noFixtureBase, "/v1/system/bootstrap");
      assert.equal(bootstrap.body.complete, false);
      assert.equal(bootstrap.body.capabilities.media_file_processing, true);
      assert.equal(bootstrap.body.capabilities.media_file_processing_result_archive, false);
      const noResultUpload = await json(noFixtureBase, "/v1/media/files", {
        method: "POST", headers,
        body: { filename: "no-result.txt", content: "native without archive" },
      });
      const noResultJob = await json(noFixtureBase, `/v1/media/files/${noResultUpload.body.file.id}/process`, { method: "POST", headers, body: {} });
      const noResultRun = await waitForJob(noFixtureBase, noResultJob.body.run.id, headers, ["succeeded"]);
      assert.equal(noResultRun.result.result_id, undefined);
    } finally {
      if (noFixture.listening) await new Promise((resolve) => noFixture.close(resolve));
    }
    process.stdout.write(`phase25-process-probe child: durable media/job/result replay passed (${dataDir})\n`);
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
      if (code !== 0) reject(new Error(`phase25 child failed (${code ?? signal}): ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase25-process-"));
  try {
    const result = await runChild(join(dataDir, "child"));
    assert.match(result.stdout, /durable media\/job\/result replay passed/);
    process.stdout.write("phase25-process-probe: passed; isolated child used offline media fixtures only\n");
  } finally {
    await rm(dataDir, { recursive: true, force: true });
  }
}

if ((process.argv[2] || "") === "child") await child(process.argv[3]);
else await main();
