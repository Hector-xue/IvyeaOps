import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { createServer } from "./server.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
};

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

function wait(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

async function waitFor(base, path, headers, expected) {
  let latest;
  for (let index = 0; index < 250; index += 1) {
    latest = await json(base, path, { headers });
    if (expected.includes(latest.body?.run?.status)) return latest.body.run;
    await wait(20);
  }
  throw new Error(`phase29 process job did not finish: ${JSON.stringify(latest?.body)}`);
}

async function child(dataDir, mode) {
  const headers = { "content-type": "application/json", "x-ivyea-session": "phase29-process" };
  const server = createServer({ auth: false, dataDir, runtimeEnv });
  const base = await listen(server);
  try {
    const health = await json(base, "/v1/health");
    assert.equal(health.response.status, 200);
    assert.equal(health.body.compatibility.complete, false);
    assert.equal(health.body.compatibility.capabilities.background_job_recovery, true);
    assert.equal(health.body.boundaries.listing_sellersprite.sellersprite_browser_enabled, false);
    assert.equal(health.body.boundaries.listing_sellersprite.listing_publish_execution_enabled, false);
    const bootstrap = await json(base, "/v1/system/bootstrap");
    const manifest = await json(base, "/v1/manifest");
    assert.equal(bootstrap.body.complete, false);
    assert.equal(manifest.body.complete, false);
    assert.ok(manifest.body.routes.runtime_native.includes("/v1/exports/jobs|:job_id|events|cancel|resume"));

    if (mode === "write") {
      const upload = await json(base, "/v1/media/files", {
        method: "POST", headers,
        body: { filename: "phase29-durable.txt", content: "durable phase29\nAuthorization: Bearer should-not-leak" },
      });
      assert.equal(upload.response.status, 201);
      const fileId = upload.body.file.id;
      const mediaCreated = await json(base, `/v1/media/files/${fileId}/process`, {
        method: "POST", headers,
        body: { session_id: "phase29-process", idempotency_key: "phase29-media-process" },
      });
      assert.equal(mediaCreated.response.status, 202);
      const mediaRun = await waitFor(base, `/v1/media/process/jobs/${mediaCreated.body.run.id}`, headers, ["succeeded"]);
      assert.equal(mediaRun.result.provenance.source, "node_phase25_file_processing");
      assert.equal(mediaRun.result.preview.text.includes("should-not-leak"), false);

      const exportCreated = await json(base, "/v1/exports/jobs", {
        method: "POST", headers,
        body: {
          session_id: "phase29-process",
          idempotency_key: "phase29-export-process",
          payload: { format: "csv", name: "phase29-durable-export", rows: [{ id: "fixture", token: "hidden" }] },
        },
      });
      assert.equal(exportCreated.response.status, 202);
      const exportRun = await waitFor(base, `/v1/exports/jobs/${exportCreated.body.run.id}`, headers, ["succeeded"]);
      assert.equal(exportRun.result.fixture_only, true);
      assert.ok(exportRun.result.artifact?.id);
      process.stdout.write(JSON.stringify({ mode, fileId, mediaJobId: mediaRun.id, exportJobId: exportRun.id, artifactId: exportRun.result.artifact.id }));
      return;
    }

    if (mode === "replay") {
      const jobs = await json(base, "/v1/jobs", { headers });
      assert.equal(jobs.response.status, 200);
      const mediaJobs = await json(base, "/v1/media/process/jobs", { headers });
      const mediaJobId = process.argv[5];
      const exportJobId = process.argv[6];
      const artifactId = process.argv[7];
      const exportJob = await json(base, `/v1/exports/jobs/${exportJobId}`, { headers });
      const mediaJob = await json(base, `/v1/media/process/jobs/${mediaJobId}`, { headers });
      assert.equal(mediaJob.response.status, 200);
      assert.equal(mediaJob.body.run.status, "succeeded");
      assert.equal(exportJob.response.status, 200);
      assert.equal(exportJob.body.run.status, "succeeded");
      assert.equal(mediaJobs.body.runs.some((run) => run.id === mediaJobId), true);
      assert.equal(jobs.body.runs.some((run) => run.id === exportJobId), true);
      const mediaEvents = await fetch(`${base}/v1/media/process/jobs/${mediaJobId}/events?from=0`, { headers });
      const mediaEventText = await mediaEvents.text();
      assert.equal(mediaEvents.status, 200);
      assert.match(mediaEventText, /event: queued/);
      assert.match(mediaEventText, /event: final/);
      const exportEvents = await fetch(`${base}/v1/exports/jobs/${exportJobId}/events?from=0`, { headers });
      const exportEventText = await exportEvents.text();
      assert.equal(exportEvents.status, 200);
      assert.match(exportEventText, /event: queued/);
      assert.match(exportEventText, /event: final/);
      const artifact = await json(base, `/v1/exports/artifacts/${artifactId}`, { headers });
      assert.equal(artifact.response.status, 200);
      assert.equal(artifact.body.artifact.id, artifactId);
      const download = await fetch(`${base}/v1/exports/artifacts/${artifactId}/download`, { headers });
      const downloaded = await download.text();
      assert.equal(download.status, 200);
      assert.doesNotMatch(downloaded, /hidden/);
      process.stdout.write(`phase29 replay child: media/export jobs, artifacts and SSE events replayed from ${dataDir}`);
      return;
    }

    if (mode === "empty") {
      const jobs = await json(base, "/v1/jobs", { headers });
      const mediaJobs = await json(base, "/v1/media/process/jobs", { headers });
      assert.equal(jobs.response.status, 200);
      assert.equal(mediaJobs.response.status, 200);
      assert.equal(jobs.body.runs.length, 0);
      assert.equal(mediaJobs.body.runs.length, 0);
      process.stdout.write("phase29 isolated child: background job stores are empty");
      return;
    }
    throw new Error(`unknown probe mode ${mode}`);
  } finally {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
}

function runChild(dataDir, mode, args = []) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [SCRIPT, "child", dataDir, mode, ...args], {
      cwd: process.cwd(),
      env: { ...process.env, ...runtimeEnv },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("exit", (code, signal) => {
      if (code !== 0) reject(new Error(`phase29 child failed (${code ?? signal}): ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase29-process-"));
  try {
    const dataDir = join(root, "shared");
    const written = await runChild(dataDir, "write");
    const ids = JSON.parse(written.stdout);
    assert.match(ids.fileId, /^[0-9a-f-]{36}$/);
    assert.match(ids.mediaJobId, /^[A-Za-z0-9_-]{1,160}$/);
    assert.match(ids.exportJobId, /^[A-Za-z0-9_-]{1,160}$/);
    assert.match(ids.artifactId, /^[0-9a-f-]{36}$/);
    const replayed = await runChild(dataDir, "replay", [ids.mediaJobId, ids.exportJobId, ids.artifactId]);
    assert.match(replayed.stdout, /media\/export jobs, artifacts and SSE events replayed/);
    const isolated = await runChild(join(root, "isolated"), "empty");
    assert.match(isolated.stdout, /background job stores are empty/);
    process.stdout.write("phase29-process-probe: passed; durable media/export jobs replayed across fresh processes and isolated dataDir remained empty\n");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}

if ((process.argv[2] || "") === "child") await child(process.argv[3], process.argv[4]);
else await main();
