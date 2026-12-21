import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { createServer } from "node:http";
import { readFile, rm, stat, symlink, mkdtemp } from "node:fs/promises";
import { statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import {
  MEDIA_FILE_TTL_MS,
  MediaExportError,
  MediaExportService,
} from "./media-exports.mjs";
import { RuntimeService } from "./runtime.mjs";

const directories = [];
const servers = [];

async function dataDir(prefix = "ivyea-ops-phase19-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(read, predicate = (value) => Boolean(value), timeoutMs = 5_000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const value = await read();
    if (await predicate(value)) return value;
    await wait(10);
  }
  throw new Error(`phase19 wait timed out after ${timeoutMs}ms`);
}

function fixtureAuth() {
  return {
    principal(request) {
      const user = String(request.headers["x-phase19-user"] || "alice");
      const role = String(request.headers["x-phase19-role"] || "user");
      return {
        id: user,
        email: `${user}@example.test`,
        role,
        tenant_id: String(request.headers["x-phase19-tenant"] || "tenant-a"),
      };
    },
    ensureOrigin() {},
  };
}

function fixtureProvider() {
  return { health: () => ({ provider: "fixture", configured: false, available: false, capabilities: { chat: true, stream: true } }) };
}

async function listen(server) {
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  servers.push(server);
  return `http://127.0.0.1:${server.address().port}`;
}

async function runtimeServer(directory) {
  const runtime = new RuntimeService({
    dataDir: directory,
    authService: fixtureAuth(),
    provider: fixtureProvider(),
    jobOptions: { autoStart: false, tickMs: 20 },
  });
  const server = createServer(async (request, response) => {
    const pathname = new URL(request.url || "/", "http://phase19.local").pathname;
    try {
      if (!(await runtime.handle(request, response, pathname))) {
        response.writeHead(404, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: "not_found" }));
      }
    } catch (error) {
      if (!response.headersSent) {
        response.writeHead(error.status || 500, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: error.code || "phase19_runtime_error", detail: error.detail || error.message }));
      } else response.destroy(error);
    }
  });
  const base = await listen(server);
  return { runtime, server, base };
}

async function closeServer(server, runtime) {
  runtime?.close?.();
  if (!server?.listening) return;
  await new Promise((resolve) => server.close(resolve));
}

async function request(base, path, options = {}) {
  const headers = {
    "x-phase19-user": options.user || "alice",
    "x-phase19-tenant": options.tenant || "tenant-a",
    ...(options.body === undefined ? {} : { "content-type": "application/json" }),
    ...(options.headers || {}),
  };
  const response = await fetch(`${base}${path}`, {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, body, raw };
}

function pngFixture(width = 3, height = 2) {
  const bytes = Buffer.alloc(24);
  bytes.set(Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]));
  bytes.writeUInt32BE(width, 16);
  bytes.writeUInt32BE(height, 20);
  return bytes;
}

function centralDirectoryZip(name, compressed = 1, uncompressed = 1) {
  const nameBytes = Buffer.from(name, "utf8");
  const central = Buffer.alloc(46 + nameBytes.length);
  central.set(Buffer.from([0x50, 0x4b, 0x01, 0x02]), 0);
  central.writeUInt32LE(compressed, 20);
  central.writeUInt32LE(uncompressed, 24);
  central.writeUInt16LE(nameBytes.length, 28);
  nameBytes.copy(central, 46);
  const eocd = Buffer.alloc(22);
  eocd.set(Buffer.from([0x50, 0x4b, 0x05, 0x06]), 0);
  eocd.writeUInt16LE(1, 8);
  eocd.writeUInt16LE(1, 10);
  eocd.writeUInt32LE(central.length, 12);
  eocd.writeUInt32LE(0, 16);
  return Buffer.concat([central, eocd]);
}

async function upload(base, bytes, { filename, mimeType, sessionId = "", user = "alice", tenant = "tenant-a" } = {}) {
  return request(base, "/v1/media/files", {
    user,
    tenant,
    headers: sessionId ? { "x-ivyea-session": sessionId } : {},
    body: {
      filename,
      mime_type: mimeType,
      content_base64: Buffer.from(bytes).toString("base64"),
      ...(sessionId ? { session_id: sessionId } : {}),
    },
  });
}

afterEach(async () => {
  for (const server of servers.splice(0)) await closeServer(server, null);
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("media capabilities, opaque upload, metadata, range download, owner/session isolation and admin listing", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const capabilities = await request(base, "/v1/media/capabilities");
    assert.equal(capabilities.response.status, 200);
    assert.equal(capabilities.body.root, "opaque-id-only");
    assert.equal(capabilities.body.child_process, false);
    assert.ok(capabilities.body.native_exports.includes("csv"));
    assert.ok(capabilities.body.delegated_media.includes("video_ffmpeg"));

    const manifest = await request(base, "/v1/manifest");
    assert.equal(manifest.response.status, 200);
    assert.ok(manifest.body.routes.native.includes("/v1/media/*"));
    assert.ok(manifest.body.routes.sidecar_required.includes("/v1/media/video*"));

    const bytes = await readFile(new URL("./fixtures/phase19-text.txt", import.meta.url));
    const uploaded = await upload(base, bytes, { filename: "phase19-text.txt", mimeType: "text/plain", sessionId: "chat-a" });
    assert.equal(uploaded.response.status, 201);
    const file = uploaded.body.file;
    assert.match(file.id, /^[0-9a-f-]{36}$/i);
    assert.equal(file.parse_status, "ready");
    assert.equal(file.session_id, "chat-a");
    assert.equal(file.metadata.source, "upload");
    assert.equal(file.path, undefined);

    const read = await request(base, `${file.read_url}`, { headers: { "x-ivyea-session": "chat-a" } });
    assert.equal(read.response.status, 200);
    assert.match(read.body.text, /Phase 19 fixture/);
    assert.equal(read.body.raw_available, false);

    const download = await fetch(`${base}${file.download_url}`, {
      headers: { "x-phase19-user": "alice", "x-phase19-tenant": "tenant-a", "x-ivyea-session": "chat-a", range: "bytes=0-10" },
    });
    assert.equal(download.status, 206);
    assert.equal(download.headers.get("accept-ranges"), "bytes");
    assert.equal(download.headers.get("content-range"), `bytes 0-10/${bytes.length}`);
    assert.equal(download.headers.get("content-type"), "application/octet-stream");
    assert.equal((await download.arrayBuffer()).byteLength, 11);

    const wrongSession = await request(base, `${file.download_url}`, { headers: { "x-ivyea-session": "chat-b" } });
    assert.equal(wrongSession.response.status, 404);
    const wrongOwner = await request(base, `${file.status_url}`, { user: "bob", headers: { "x-ivyea-session": "chat-a" } });
    assert.equal(wrongOwner.response.status, 404);

    const bob = await upload(base, Buffer.from("bob"), { filename: "bob.txt", mimeType: "text/plain", user: "bob" });
    assert.equal(bob.response.status, 201);
    const adminList = await request(base, "/v1/media/files?limit=20", { user: "admin", headers: { "x-phase19-role": "admin" } });
    assert.equal(adminList.response.status, 200);
    assert.equal(adminList.body.owner_scoped, false);
    assert.ok(adminList.body.files.some((row) => row.id === file.id));
    assert.ok(adminList.body.files.some((row) => row.id === bob.body.file.id));

    const deleted = await request(base, `/v1/media/files/${file.id}`, { method: "DELETE", headers: { "x-ivyea-session": "chat-a" } });
    assert.equal(deleted.response.status, 200);
    const afterDelete = await request(base, `${file.status_url}`, { headers: { "x-ivyea-session": "chat-a" } });
    assert.equal(afterDelete.response.status, 404);
  } finally {
    await closeServer(server, runtime);
  }
});

test("media parsing rejects unsafe inputs, records invalid magic, delegates office/video and enforces limits", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const invalidImage = await upload(base, Buffer.from("not-a-png"), { filename: "broken.png", mimeType: "image/png" });
    assert.equal(invalidImage.response.status, 201);
    assert.equal(invalidImage.body.file.parse_status, "invalid");
    assert.equal(invalidImage.body.file.error, "invalid_image_magic");

    const mismatch = await upload(base, Buffer.from("{}"), { filename: "data.json", mimeType: "image/png" });
    assert.equal(mismatch.response.status, 415);
    assert.equal(mismatch.body.error, "content_type_mismatch");

    const traversal = await upload(base, Buffer.from("bad"), { filename: "../escape.txt", mimeType: "text/plain" });
    assert.equal(traversal.response.status, 422);
    assert.equal(traversal.body.error, "invalid_filename");

    const unsafeZip = await upload(base, centralDirectoryZip("../evil.txt"), {
      filename: "unsafe.docx",
      mimeType: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    });
    assert.equal(unsafeZip.response.status, 422);
    assert.equal(unsafeZip.body.error, "archive_path_escape");

    const bomb = await upload(base, centralDirectoryZip("word/document.xml", 1, 2_000_000), {
      filename: "bomb.xlsx",
      mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    });
    assert.equal(bomb.response.status, 413);
    assert.equal(bomb.body.error, "zip_bomb");

    const office = await upload(base, Buffer.from("not-a-real-xlsx archive\n"), {
      filename: "phase19-invalid.xlsx",
      mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    });
    assert.equal(office.response.status, 201);
    assert.equal(office.body.file.parse_status, "invalid");
    assert.equal(office.body.file.delegation, "fastapi_sidecar");

    const video = await request(base, "/v1/media/video", {
      body: { filename: "clip.mp4", content_base64: Buffer.from("fixture").toString("base64") },
    });
    assert.equal(video.response.status, 501);
    assert.equal(video.body.error, "sidecar_required");
    assert.equal(video.body.delegation, "fastapi_sidecar");

    const oversized = await upload(base, Buffer.alloc(10 * 1024 * 1024 + 1, 0x61), { filename: "large.bin", mimeType: "application/octet-stream" });
    assert.equal(oversized.response.status, 413);
    assert.equal(oversized.body.error, "file_too_large");
  } finally {
    await closeServer(server, runtime);
  }
});

test("media storage uses 0600 opaque files, rejects symlink escape and cleans expired files", async () => {
  const directory = await dataDir();
  let now = Date.now();
  const service = new MediaExportService({ dataDir: directory, clock: () => now });
  const owner = "alice@example.test";
  const tenantId = "tenant-a";
  try {
    const created = service.upload({ owner, tenantId, sessionId: "s1", filename: "owned.txt", mimeType: "text/plain", bytes: Buffer.from("private") });
    const ownerHash = createHash("sha256").update(`${tenantId}\0${owner}`).digest("hex").slice(0, 32);
    const target = join(service.root, ownerHash, `${created.file.id}.bin`);
    assert.equal(statSync(target).mode & 0o777, 0o600);
    now += MEDIA_FILE_TTL_MS + 1;
    const cleaned = service.cleanup({ owner, tenantId, sessionId: "s1", before: now });
    assert.deepEqual(cleaned.ids, [created.file.id]);
    assert.equal(cleaned.removed, 1);
    await assert.rejects(stat(target), /ENOENT/);
  } finally {
    service.close();
  }

  const outside = await mkdtemp(join(tmpdir(), "ivyea-ops-phase19-outside-"));
  directories.push(outside);
  const service2 = new MediaExportService({ dataDir: directory });
  const ownerHash = createHash("sha256").update(`${tenantId}\0${owner}`).digest("hex").slice(0, 32);
  await rm(join(service2.root, ownerHash), { recursive: true, force: true });
  await symlink(outside, join(service2.root, ownerHash));
  try {
    assert.throws(
      () => service2.upload({ owner, tenantId, filename: "escape.txt", mimeType: "text/plain", bytes: Buffer.from("escape") }),
      (error) => error instanceof MediaExportError && error.code === "symlink_not_allowed",
    );
  } finally {
    service2.close();
  }
});

test("native exports preserve columns, pagination, BOM and redaction while delegating XLSX/PDF families", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const csv = await fetch(`${base}/v1/exports`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-phase19-user": "alice", "x-phase19-tenant": "tenant-a" },
      body: JSON.stringify({
        format: "csv",
        name: "phase19.csv",
        bom: true,
        columns: [{ key: "name", label: "Name" }, { key: "token", label: "Token" }],
        rows: [{ name: "A|B", token: "fixture-secret" }, { name: "second", token: "other" }],
      }),
    });
    assert.equal(csv.status, 200);
    assert.match(csv.headers.get("content-disposition"), /phase19\.csv/);
    const csvBytes = Buffer.from(await csv.arrayBuffer());
    assert.deepEqual([...csvBytes.subarray(0, 3)], [0xef, 0xbb, 0xbf]);
    const csvText = csvBytes.toString("utf8");
    assert.match(csvText, /A\|B/);
    assert.doesNotMatch(csvText, /fixture-secret/);
    assert.match(csvText, /\[redacted\]/);

    const page = await request(base, "/v1/exports", {
      body: { format: "json", page: 2, page_size: 1, rows: [{ id: 1 }, { id: 2 }], columns: ["id"] },
    });
    assert.equal(page.response.status, 200);
    const pageBody = JSON.parse(page.raw);
    assert.equal(pageBody.page, 2);
    assert.equal(pageBody.total_pages, 2);
    assert.deepEqual(pageBody.rows, [{ id: 2 }]);

    const html = await fetch(`${base}/v1/exports`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-phase19-user": "alice", "x-phase19-tenant": "tenant-a" },
      body: JSON.stringify({ format: "html", rows: [{ value: "<script>alert(1)</script>" }] }),
    });
    assert.equal(html.status, 200);
    const htmlText = await html.text();
    assert.doesNotMatch(htmlText, /<script>/);
    assert.match(htmlText, /&lt;script&gt;/);

    const delegated = await request(base, "/v1/exports", { body: { format: "xlsx", rows: [{ id: 1 }] } });
    assert.equal(delegated.response.status, 503);
    assert.equal(delegated.body.error, "sidecar_required");
    assert.equal(delegated.body.runtime, "node-native");
  } finally {
    await closeServer(server, runtime);
  }
});

test("durable native export jobs stream progress, persist an opaque artifact and cancel before execution", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const created = await request(base, "/v1/exports/jobs", {
      headers: { "x-ivyea-session": "export-session" },
      body: { format: "json", session_id: "export-session", rows: [{ id: 1 }, { id: 2 }] },
    });
    assert.equal(created.response.status, 202);
    const runId = created.body.run.id;
    assert.equal(created.body.run.status, "queued");

    runtime.jobs.start();
    const events = await request(base, `/v1/exports/jobs/${runId}/events`, { headers: { "x-ivyea-session": "export-session" } });
    assert.equal(events.response.status, 200);
    assert.match(events.raw, /event: queued/);
    assert.match(events.raw, /event: progress/);

    const succeeded = await waitFor(() => runtime.jobs.getRun(runId), (run) => run?.status === "succeeded");
    assert.equal(succeeded.result.format, "json");
    assert.match(succeeded.result.artifact.id, /^[0-9a-f-]{36}$/i);
    assert.ok(runtime.jobs.listEvents(runId).some((event) => event.event === "progress"));

    const artifact = await request(base, `/v1/exports/artifacts/${succeeded.result.artifact.id}`, { headers: { "x-ivyea-session": "export-session" } });
    assert.equal(artifact.response.status, 200);
    assert.equal(artifact.body.artifact.id, succeeded.result.artifact.id);
    const artifactDownload = await fetch(`${base}/v1/exports/artifacts/${succeeded.result.artifact.id}/download`, {
      headers: { "x-phase19-user": "alice", "x-phase19-tenant": "tenant-a", "x-ivyea-session": "export-session", range: "bytes=0-10" },
    });
    assert.equal(artifactDownload.status, 206);
    assert.equal((await artifactDownload.arrayBuffer()).byteLength, 11);

    const cancelled = await request(base, "/v1/exports/jobs", {
      headers: { "x-ivyea-session": "cancel-session" },
      body: { format: "json", session_id: "cancel-session", rows: [{ id: 3 }] },
    });
    const cancelledId = cancelled.body.run.id;
    const cancelResponse = await request(base, `/v1/exports/jobs/${cancelledId}/cancel`, { method: "POST", headers: { "x-ivyea-session": "cancel-session" }, body: {} });
    assert.equal(cancelResponse.response.status, 200);
    assert.equal(cancelResponse.body.run.status, "cancelled");
    assert.equal(runtime.jobs.getRun(cancelledId).status, "cancelled");
    assert.equal(runtime.jobs.getRun(cancelledId).result, null);
  } finally {
    await closeServer(server, runtime);
  }
});

test("desktop and Windows compatibility stays plan-only, fail-closed and secret-redacted", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    for (const path of ["/v1/desktop/capabilities", "/v1/windows/capabilities"]) {
      const capabilities = await request(base, path);
      assert.equal(capabilities.response.status, 200);
      assert.equal(capabilities.body.complete, false);
      assert.equal(capabilities.body.plan_only, true);
      assert.equal(capabilities.body.executed, false);
      assert.equal(capabilities.body.child_process, false);
      assert.equal(capabilities.body.shell, false);
      assert.equal(capabilities.body.powershell, false);
      assert.equal(capabilities.body.browser, false);
      assert.equal(capabilities.body.updater, false);
    }
    const status = await request(base, "/v1/windows/status");
    assert.equal(status.response.status, 200);
    assert.equal(status.body.status, "sidecar_required");
    const plan = await request(base, "/v1/desktop/plan", { method: "POST", body: { action: "update", details: { token: "fixture-secret", path: "/tmp/example" } } });
    assert.equal(plan.response.status, 501);
    assert.equal(plan.body.plan_only, true);
    assert.equal(plan.body.executed, false);
    assert.equal(plan.body.requested.token, "[redacted]");
    assert.doesNotMatch(JSON.stringify(plan.body), /fixture-secret/);
  } finally {
    await closeServer(server, runtime);
  }
});
