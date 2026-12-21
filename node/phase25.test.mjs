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
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase25-data-"));
  const server = createServer({ auth: false, dataDir, ...(options.noFixtures ? {} : { resultFixtures: {} }) });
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

async function upload(base, headers, filename, content, extra = {}) {
  const body = { filename, ...extra };
  if (Buffer.isBuffer(content)) body.content_base64 = content.toString("base64");
  else body.content = String(content);
  const result = await request(base, "/v1/media/files", { method: "POST", headers, body });
  assert.equal(result.response.status, 201);
  return result.body.file;
}

async function waitForJob(base, id, headers, expected = ["succeeded", "failed", "delegated", "cancelled", "timed_out"]) {
  let latest;
  for (let index = 0; index < 160; index += 1) {
    latest = await request(base, `/v1/media/process/jobs/${encodeURIComponent(id)}`, { headers });
    if (expected.includes(latest.body?.run?.status)) return latest.body.run;
    await wait(20);
  }
  throw new Error(`media process job did not reach ${expected.join(",")}: ${JSON.stringify(latest?.body)}`);
}

async function waitForResult(base, id, headers) {
  let latest;
  for (let index = 0; index < 160; index += 1) {
    latest = await request(base, `/v1/results/${encodeURIComponent(id)}`, { headers });
    if (["succeeded", "failed", "cancelled", "timed_out"].includes(latest.body?.result?.status)) return latest;
    await wait(20);
  }
  throw new Error(`result did not reach terminal state: ${JSON.stringify(latest?.body)}`);
}

function emptyZip() {
  return Buffer.from([0x50, 0x4b, 0x05, 0x06, ...new Array(18).fill(0)]);
}

function pngFixture(width = 2, height = 3) {
  const bytes = Buffer.alloc(24);
  Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).copy(bytes, 0);
  bytes.writeUInt32BE(width, 16);
  bytes.writeUInt32BE(height, 20);
  return bytes;
}

async function process(base, fileId, headers, body = {}) {
  const created = await request(base, `/v1/media/files/${encodeURIComponent(fileId)}/process`, { method: "POST", headers, body });
  assert.equal(created.response.status, 202);
  return created;
}

afterEach(async () => {
  while (servers.length) {
    const server = servers.pop();
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
  while (directories.length) await rm(directories.pop(), { recursive: true, force: true });
});

test("Phase 25 processes scoped text and image fixtures with archive, redaction, idempotency and replay", async () => {
  const edge = await fixtureServer();
  const headers = { "x-ivyea-session": "phase25-native" };
  const text = await upload(edge.base, headers, "notes.txt", "hello\nAuthorization: Bearer super-secret-token\ntoken=hidden-value\npassword: hidden-password");
  const created = await process(edge.base, text.id, headers, { session_id: "phase25-native", idempotency_key: "native-process" });
  assert.equal(created.body.run.payload.file_id, text.id);
  assert.deepEqual(Object.keys(created.body.run.payload).sort(), ["file_id", "operation"]);
  const run = await waitForJob(edge.base, created.body.run.id, headers, ["succeeded"]);
  assert.equal(run.result.processing.status, "ready");
  assert.equal(run.result.processing.parser, "node-text-v2");
  assert.equal(run.result.preview.truncated, false);
  assert.match(run.result.preview.text, /hello/);
  assert.equal(run.result.preview.text.includes("super-secret-token"), false);
  assert.equal(run.result.preview.text.includes("hidden-value"), false);
  assert.equal(run.result.preview.text.includes("hidden-password"), false);
  assert.equal(run.result.provenance.source, "node_phase25_file_processing");
  assert.equal(run.result.data_gap.code, "fixture_only");
  assert.match(run.result.result_id, /^[0-9a-f]{24}$/);
  const replay = await process(edge.base, text.id, headers, { session_id: "phase25-native", idempotency_key: "native-process" });
  assert.equal(replay.body.replayed, true);
  assert.equal(replay.body.run.id, created.body.run.id);

  const events = await fetch(`${edge.base}/v1/media/process/jobs/${created.body.run.id}/events?from=0`, { headers });
  const eventText = await events.text();
  assert.equal(events.status, 200);
  assert.match(eventText, /event: queued/);
  assert.match(eventText, /event: progress/);
  assert.match(eventText, /event: final/);

  const archived = await waitForResult(edge.base, run.result.result_id, headers);
  assert.equal(archived.body.result.status, "succeeded");
  assert.equal(archived.body.result.preview.provenance.source, "node_phase25_file_processing");
  const read = await request(edge.base, `/v1/results/${run.result.result_id}/read?path=preview`, { headers });
  assert.equal(read.response.status, 200);
  assert.equal(read.body.value.text.includes("hidden-value"), false);

  const image = await upload(edge.base, headers, "pixel.png", pngFixture(17, 19));
  const imageRun = await waitForJob(edge.base, (await process(edge.base, image.id, headers)).body.run.id, headers, ["succeeded"]);
  assert.equal(imageRun.result.processing.status, "ready");
  assert.equal(imageRun.result.processing.parser, "node-image-header-v1");
  assert.equal(imageRun.result.preview.raw_available, false);
  assert.equal(imageRun.result.preview.metadata.width, 17);
  assert.equal(imageRun.result.preview.metadata.height, 19);

  const capabilities = await request(edge.base, "/v1/media/capabilities");
  assert.equal(capabilities.response.status, 200);
  assert.equal(capabilities.body.file_processing.input, "scoped_opaque_file_id_only");
  assert.equal(capabilities.body.file_processing.max_preview_bytes, 64 * 1024);
  assert.equal(capabilities.body.child_process, false);
  assert.equal(capabilities.body.external_network, false);
});

test("Phase 25 delegates Office, PDF, PSD and audio/video without pretending to parse", async () => {
  const edge = await fixtureServer();
  const headers = { "x-ivyea-session": "phase25-delegated" };
  const cases = [
    ["book.docx", emptyZip()],
    ["report.pdf", Buffer.from("%PDF-1.7\n")],
    ["layers.psd", Buffer.from("8BPS\x00\x01\x00\x00")],
    ["recording.mp3", Buffer.from("ID3\x04\x00\x00\x00")],
    ["clip.mp4", Buffer.from("\x00\x00\x00\x18ftypmp42")],
  ];
  for (const [filename, bytes] of cases) {
    const file = await upload(edge.base, headers, filename, bytes);
    const created = await process(edge.base, file.id, headers);
    const run = await waitForJob(edge.base, created.body.run.id, headers, ["delegated"]);
    assert.equal(run.status, "delegated");
    assert.equal(run.result.error, "sidecar_required");
    assert.equal(run.result.delegation, "fastapi_sidecar");
    assert.equal(run.result.data_gap.code, "sidecar_required");
    assert.equal(run.result.provenance.external_transport, false);
    assert.equal(run.result.file_id, file.id);
  }
});

test("Phase 25 rejects paths, sensitive names and foreign file/job scopes", async () => {
  const edge = await fixtureServer();
  const ownerA = { "x-ivyea-session": "phase25-owner-a" };
  const ownerB = { "x-ivyea-session": "phase25-owner-b" };
  const traversal = await request(edge.base, "/v1/media/files", { method: "POST", headers: ownerA, body: { filename: "../secret.txt", content: "no" } });
  assert.equal(traversal.response.status, 422);
  assert.equal(traversal.body.error, "invalid_filename");
  const sensitive = await request(edge.base, "/v1/media/files", { method: "POST", headers: ownerA, body: { filename: "token.txt", content: "no" } });
  assert.equal(sensitive.response.status, 422);
  assert.equal(sensitive.body.error, "sensitive_filename");
  const file = await upload(edge.base, ownerA, "scope.txt", "scoped");
  const pathAttempt = await request(edge.base, `/v1/media/files/${file.id}/process`, { method: "POST", headers: ownerA, body: { path: "/etc/passwd" } });
  assert.equal(pathAttempt.response.status, 422);
  assert.equal(pathAttempt.body.error, "opaque_file_id_required");
  const foreignCreate = await request(edge.base, `/v1/media/files/${file.id}/process`, { method: "POST", headers: ownerB, body: {} });
  assert.equal(foreignCreate.response.status, 404);
  const created = await process(edge.base, file.id, ownerA, { delay_ms: 100 });
  const foreignJob = await request(edge.base, `/v1/media/process/jobs/${created.body.run.id}`, { headers: ownerB });
  assert.equal(foreignJob.response.status, 404);
  const list = await request(edge.base, "/v1/media/process/jobs", { headers: ownerB });
  assert.equal(list.response.status, 200);
  assert.equal(list.body.runs.length, 0);
});

test("Phase 25 preserves cancel and timeout terminal states on durable processing jobs", async () => {
  const edge = await fixtureServer();
  const headers = { "x-ivyea-session": "phase25-lifecycle" };
  const file = await upload(edge.base, headers, "slow.txt", "bounded lifecycle");
  const timeout = await process(edge.base, file.id, headers, { delay_ms: 200, timeout_ms: 50, idempotency_key: "phase25-timeout" });
  const timed = await waitForJob(edge.base, timeout.body.run.id, headers, ["timed_out"]);
  assert.equal(timed.status, "timed_out");
  assert.equal(timed.error.code, "job_timeout");

  const cancel = await process(edge.base, file.id, headers, { delay_ms: 600, idempotency_key: "phase25-cancel" });
  const cancelled = await request(edge.base, `/v1/media/process/jobs/${cancel.body.run.id}/cancel`, { method: "POST", headers });
  assert.equal(cancelled.response.status, 200);
  const canceledRun = await waitForJob(edge.base, cancel.body.run.id, headers, ["cancelled"]);
  assert.equal(canceledRun.status, "cancelled");
});

test("Phase 25 native processing remains usable without result fixtures and keeps bootstrap incomplete", async () => {
  const edge = await fixtureServer({ noFixtures: true });
  const headers = { "x-ivyea-session": "phase25-no-result" };
  const file = await upload(edge.base, headers, "offline.txt", "offline fixture only");
  const created = await process(edge.base, file.id, headers);
  const run = await waitForJob(edge.base, created.body.run.id, headers, ["succeeded"]);
  assert.equal(run.result.result_id, undefined);
  assert.equal(run.result.provenance.fixture, true);
  assert.equal(run.result.data_gap.code, "fixture_only");
  const bootstrap = await request(edge.base, "/v1/system/bootstrap");
  assert.equal(bootstrap.body.complete, false);
  assert.equal(bootstrap.body.capabilities.media_file_processing, true);
  assert.equal(bootstrap.body.capabilities.media_file_processing_result_archive, false);
  const manifest = await request(edge.base, "/v1/manifest");
  assert.equal(manifest.body.complete, false);
  assert.ok(manifest.body.routes.native.some((route) => route.includes("media/process/jobs")));
});
