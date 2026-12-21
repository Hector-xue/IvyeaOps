import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { mkdir, mkdtemp, rm, symlink, unlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { afterEach, test } from "node:test";
import bcrypt from "bcryptjs";

import { AuthService } from "./auth.mjs";
import { createBackup, inspectBackup, restoreBackup } from "./backup.mjs";
import { createServer } from "./server.mjs";
import {
  IVYEA_COMPAT_MAX_FILE_BYTES,
  IVYEA_COMPAT_MAX_OWNER_BYTES,
  IVYEA_COMPAT_MAX_OWNER_FILES,
} from "./ivyea-compat.mjs";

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

async function fixture(options = {}) {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase26-data-"));
  directories.push(dataDir);
  const server = createServer({
    auth: false,
    dataDir,
    runtimeEnv: {
      IVYEA_AGENT_EXTERNAL_ENABLED: "0",
      IVYEA_MCP_EXTERNAL_ENABLED: "0",
      SELLERSPRITE_BROWSER_ENABLED: "false",
      LISTING_PUBLISH_EXECUTION_ENABLED: "false",
    },
    ...options,
  });
  return { dataDir, server, base: await listen(server) };
}

async function authFixture() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase26-auth-"));
  directories.push(dataDir);
  const auth = new AuthService({
    dataDir,
    secret: "phase26-fixture-secret",
    adminUser: "admin",
    adminPasswordHash: bcrypt.hashSync("admin-password", 4),
  });
  const server = createServer({
    auth,
    dataDir,
    runtimeEnv: {
      IVYEA_AGENT_EXTERNAL_ENABLED: "0",
      IVYEA_MCP_EXTERNAL_ENABLED: "0",
      SELLERSPRITE_BROWSER_ENABLED: "false",
      LISTING_PUBLISH_EXECUTION_ENABLED: "false",
    },
  });
  const base = await listen(server);
  return { auth, server, base, dataDir };
}

async function request(base, path, options = {}) {
  const headers = { ...(options.headers || {}) };
  let body = options.body;
  if (options.json !== undefined) {
    body = JSON.stringify(options.json);
    headers["content-type"] ||= "application/json";
  }
  const response = await fetch(`${base}${path}`, {
    method: options.method || (body === undefined ? "GET" : "POST"),
    headers,
    body,
  });
  const raw = await response.text();
  let parsed = null;
  try { parsed = raw ? JSON.parse(raw) : null; } catch { parsed = raw; }
  return { response, body: parsed, raw };
}

async function login(base, username = "admin", password = "admin-password") {
  const result = await request(base, "/api/auth/login", { json: { username, password } });
  assert.equal(result.response.status, 200, JSON.stringify(result.body));
  return String(result.response.headers.get("set-cookie") || "").split(";", 1)[0];
}

async function activeUser(auth, base, email, password = "user-password") {
  const registered = await request(base, "/api/auth/register", { json: { email, password } });
  assert.equal(registered.response.status, 200, JSON.stringify(registered.body));
  auth._database().prepare("UPDATE users SET status='active' WHERE email=?").run(email);
  return login(base, email, password);
}

async function upload(base, headers, filename, content, extra = {}, path = "/v1/console/files") {
  const json = { filename, ...extra };
  if (Buffer.isBuffer(content)) json.content_base64 = content.toString("base64");
  else json.content = String(content);
  const result = await request(base, path, { method: "POST", headers, json });
  assert.equal(result.response.status, path === "/v1/files" ? 200 : 201, JSON.stringify(result.body));
  return result.body.file;
}

function pngFixture(width = 3, height = 4) {
  const bytes = Buffer.alloc(24);
  Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).copy(bytes, 0);
  bytes.writeUInt32BE(width, 16);
  bytes.writeUInt32BE(height, 20);
  return bytes;
}

function emptyZip() {
  return Buffer.from([0x50, 0x4b, 0x05, 0x06, ...new Array(18).fill(0)]);
}

afterEach(async () => {
  for (const server of servers.splice(0)) {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("Phase 26 exposes scoped opaque console/agent/chat file lifecycle with metadata, query, import and range", async () => {
  const edge = await fixture();
  const headers = { "x-ivyea-session": "phase26-console-a" };

  const bootstrap = await request(edge.base, "/v1/system/bootstrap");
  assert.equal(bootstrap.response.status, 200);
  assert.equal(bootstrap.body.complete, false);
  assert.equal(bootstrap.body.not_complete, true);
  assert.equal(bootstrap.body.capabilities.console_files, true);
  assert.equal(bootstrap.body.capabilities.agent_files_opaque_alias, true);
  assert.equal(bootstrap.body.safety.no_external_network, true);
  assert.equal(bootstrap.body.safety.no_child_process, true);
  const manifest = await request(edge.base, "/v1/manifest");
  assert.equal(manifest.body.complete, false);
  assert.ok(manifest.body.routes.native.some((route) => route.includes("console/sessions")));
  assert.ok(manifest.body.routes.sidecar_required.some((route) => route.includes("results")));

  const imported = await request(edge.base, "/v1/files/import", {
    method: "POST", headers, json: { fixture: "readme.txt", session_id: "phase26-console-a", idempotency_key: "fixture-readme" },
  });
  assert.equal(imported.response.status, 201, JSON.stringify(imported.body));
  assert.equal(imported.body.file.source, "fixture_import");
  assert.equal(imported.body.file.kind, "text");
  const importedId = imported.body.file.id;
  const replay = await request(edge.base, "/v1/console/files/import", {
    method: "POST", headers, json: { fixture: "readme.txt", session_id: "phase26-console-a", idempotency_key: "fixture-readme" },
  });
  assert.equal(replay.response.status, 201);
  assert.equal(replay.body.replayed, true);
  assert.equal(replay.body.file.id, importedId);

  const text = await request(edge.base, `/v1/console/files/${importedId}/text`, { headers });
  assert.equal(text.response.status, 200);
  assert.equal(text.body.kind, "text");
  assert.match(text.body.text, /lifecycle fixture\n/);
  assert.equal(text.body.text.includes("\\n"), false);
  assert.equal(text.body.raw_available, true);

  const metadata = await request(edge.base, `/v1/files/${importedId}/metadata`, { headers });
  assert.equal(metadata.response.status, 200);
  assert.equal(metadata.body.file.exists, true);
  assert.equal(metadata.body.file.path, "session://phase26-console-a/readme.txt");
  assert.equal(metadata.body.file.size, Buffer.byteLength("IvyeaOps Node file lifecycle fixture\n"));
  assert.equal(metadata.body.file.previewable, true);

  const listing = await request(edge.base, "/v1/console/sessions/phase26-console-a/files?limit=1&offset=0&q=readme", { headers });
  assert.equal(listing.response.status, 200);
  assert.equal(listing.body.files.length, 1);
  assert.equal(listing.body.total, 1);
  assert.equal(listing.body.has_more, false);
  assert.equal(listing.body.files[0].id, importedId);
  assert.equal(listing.body.files[0].exists, true);
  const agentListing = await request(edge.base, "/v1/agent/files?session_id=phase26-console-a", { headers });
  assert.equal(agentListing.response.status, 200);
  assert.equal(agentListing.body.files[0].id, importedId);
  const chatListing = await request(edge.base, "/v1/chat/sessions/phase26-console-a/files", { headers });
  assert.equal(chatListing.response.status, 200);
  assert.equal(chatListing.body.files[0].path, "session://phase26-console-a/readme.txt");

  const ranged = await request(edge.base, `/v1/console/files/${importedId}/raw?download=0`, {
    headers: { ...headers, range: "bytes=0-4" },
  });
  assert.equal(ranged.response.status, 206);
  assert.equal(ranged.raw, "Ivyea");
  assert.equal(ranged.response.headers.get("content-range"), `bytes 0-4/${metadata.body.file.size}`);
  assert.equal(ranged.response.headers.get("accept-ranges"), "bytes");
  assert.equal(ranged.response.headers.get("x-content-type-options"), "nosniff");
  assert.equal(ranged.response.headers.get("content-disposition").startsWith("attachment"), true);
  const suffix = await request(edge.base, `/v1/console/files/${importedId}/raw`, {
    headers: { ...headers, range: "bytes=-4" },
  });
  assert.equal(suffix.response.status, 206);
  assert.equal(suffix.raw, "ure\n");
  const badRange = await request(edge.base, `/v1/console/files/${importedId}/raw`, {
    headers: { ...headers, range: "bytes=999-1000" },
  });
  assert.equal(badRange.response.status, 416);
  assert.equal(badRange.response.headers.get("content-range"), `bytes */${metadata.body.file.size}`);

  const second = await upload(edge.base, headers, "notes.txt", "second file", { session_id: "phase26-console-a" });
  const queried = await request(edge.base, "/v1/console/files?q=notes&limit=1&offset=0", { headers });
  assert.equal(queried.body.files.length, 1);
  assert.equal(queried.body.files[0].id, second.id);
  const deleted = await request(edge.base, `/v1/agent/files/${second.id}`, { method: "DELETE", headers });
  assert.equal(deleted.response.status, 200);
  assert.equal(deleted.body.deleted, second.id);
  const missing = await request(edge.base, `/v1/console/files/${second.id}`, { headers });
  assert.equal(missing.response.status, 404);
});

test("Phase 26 keeps owner/session isolation and does not expose physical paths", async () => {
  const edge = await authFixture();
  const ownerA = await activeUser(edge.auth, edge.base, "phase26-owner-a@example.com");
  const ownerB = await activeUser(edge.auth, edge.base, "phase26-owner-b@example.com");
  const file = await upload(edge.base, { cookie: ownerA, "x-ivyea-session": "owner-a-session" }, "scoped.txt", "owner A", { session_id: "owner-a-session" });
  assert.equal(file.session_id, "owner-a-session");

  const own = await request(edge.base, `/v1/console/sessions/owner-a-session/files`, { headers: { cookie: ownerA } });
  assert.equal(own.response.status, 200);
  assert.equal(own.body.files.length, 1);
  const otherSession = await request(edge.base, "/v1/console/sessions/owner-b-session/files", { headers: { cookie: ownerA } });
  assert.equal(otherSession.response.status, 200);
  assert.equal(otherSession.body.files.length, 0);
  const foreignMetadata = await request(edge.base, `/v1/console/files/${file.id}/metadata`, { headers: { cookie: ownerB } });
  assert.equal(foreignMetadata.response.status, 404);
  const foreignRaw = await request(edge.base, `/v1/console/files/${file.id}/raw`, { headers: { cookie: ownerB } });
  assert.equal(foreignRaw.response.status, 404);
  const foreignRead = await request(edge.base, `/v1/files/${file.id}/read`, { headers: { cookie: ownerA, "x-ivyea-session": "owner-b-session" } });
  assert.equal(foreignRead.response.status, 404);
  const foreignDelete = await request(edge.base, `/v1/console/files/${file.id}`, { method: "DELETE", headers: { cookie: ownerB } });
  assert.equal(foreignDelete.response.status, 404);
  const ownRead = await request(edge.base, `/v1/files/${file.id}/read`, { headers: { cookie: ownerA, "x-ivyea-session": "owner-a-session" } });
  assert.equal(ownRead.response.status, 200);
  assert.equal(ownRead.body.text, "owner A");
  assert.equal(ownRead.body.file.download_url.includes(edge.dataDir), false);
});

test("Phase 26 rejects path/shell inputs, sensitive data, unsafe MIME and storage escapes", async () => {
  const edge = await fixture();
  const headers = { "x-ivyea-session": "phase26-security" };
  for (const body of [
    { filename: "unsafe.txt", content: "x", local_path: "/etc/passwd" },
    { filename: "unsafe.txt", content: "x", options: { source_path: "/etc/passwd" } },
    { filename: "unsafe.txt", content: "x", command: "cat /etc/passwd" },
  ]) {
    const rejected = await request(edge.base, "/v1/console/files", { method: "POST", headers, json: body });
    assert.equal(rejected.response.status, 422, JSON.stringify(rejected.body));
    assert.equal(rejected.body.error, "opaque_file_id_required");
  }
  const importPath = await request(edge.base, "/v1/files/import", {
    method: "POST", headers, json: { filename: "x.txt", content: "x", source_url: "file:///etc/passwd" },
  });
  assert.equal(importPath.response.status, 422);
  assert.equal(importPath.body.error, "opaque_file_id_required");
  const sensitive = await request(edge.base, "/v1/console/files", {
    method: "POST", headers, json: { filename: "api-key.txt", content: "secret" },
  });
  assert.equal(sensitive.response.status, 422);
  assert.equal(sensitive.body.error, "sensitive_filename");
  const traversal = await request(edge.base, "/v1/console/files", {
    method: "POST", headers, json: { filename: "../escape.txt", content: "bad" },
  });
  assert.equal(traversal.response.status, 422);
  assert.equal(traversal.body.error, "invalid_filename");
  const mismatch = await request(edge.base, "/v1/console/files", {
    method: "POST", headers, json: { filename: "mismatch.txt", content: "bad", mime_type: "application/json" },
  });
  assert.equal(mismatch.response.status, 415);
  assert.equal(mismatch.body.error, "content_type_mismatch");
  const unknownFixture = await request(edge.base, "/v1/files/import", {
    method: "POST", headers, json: { fixture: "not-a-fixture.txt" },
  });
  assert.equal(unknownFixture.response.status, 404);
  assert.equal(unknownFixture.body.error, "fixture_not_found");
  const invalidBase64 = await request(edge.base, "/v1/files/import", {
    method: "POST", headers, json: { filename: "bad.txt", content_base64: "not base64!" },
  });
  assert.equal(invalidBase64.response.status, 422);
  assert.equal(invalidBase64.body.error, "invalid_base64");

  const secretText = await upload(edge.base, headers, "safe.txt", "Authorization: Bearer super-secret\npassword=hidden-password\ntoken: hidden-token");
  const preview = await request(edge.base, `/v1/console/files/${secretText.id}/text`, { headers });
  assert.equal(preview.response.status, 200);
  assert.equal(preview.body.text.includes("super-secret"), false);
  assert.equal(preview.body.text.includes("hidden-password"), false);
  assert.equal(preview.body.text.includes("hidden-token"), false);
  assert.match(preview.body.text, /REDACTED/);

  const storageDir = join(edge.dataDir, "ivyea-compat-files", createHash("sha256").update("anonymous").digest("hex").slice(0, 32));
  const symlinkFile = await upload(edge.base, headers, "symlink.txt", "do not follow");
  const storagePath = join(storageDir, `${symlinkFile.id}.bin`);
  const outside = join(edge.dataDir, "outside.txt");
  await writeFile(outside, "outside");
  await unlink(storagePath);
  await symlink(outside, storagePath);
  const symlinkRead = await request(edge.base, `/v1/console/files/${symlinkFile.id}/raw`, { headers });
  assert.equal(symlinkRead.response.status, 409);
  assert.equal(symlinkRead.body.error, "symlink_not_allowed");
  await unlink(storagePath);
});

test("Phase 26 bounds size/count/rate and keeps binary parsing delegated", async () => {
  const edge = await fixture();
  const headers = { "x-ivyea-session": "phase26-limits" };
  const tooLarge = await request(edge.base, "/v1/console/files", {
    method: "POST",
    headers: { ...headers, "x-file-name": "too-large.txt", "content-type": "text/plain" },
    body: Buffer.alloc(IVYEA_COMPAT_MAX_FILE_BYTES + 1, 0x61),
  });
  assert.equal(tooLarge.response.status, 413);
  assert.equal(tooLarge.body.error, "file_too_large");
  const requestTooLarge = await request(edge.base, "/v1/console/files", {
    method: "POST",
    headers: { ...headers, "x-file-name": "request-too-large.txt", "content-type": "text/plain" },
    body: Buffer.alloc(16 * 1024 * 1024 + 1, 0x62),
  });
  assert.equal(requestTooLarge.response.status, 413);
  assert.equal(requestTooLarge.body.error, "request_too_large");

  for (let index = 0; index < 30; index += 1) {
    const result = await request(edge.base, "/v1/console/files", {
      method: "POST", headers, json: { filename: `rate-${index}.txt`, content: "x" },
    });
    assert.equal(result.response.status, 201, JSON.stringify(result.body));
  }
  const rateLimited = await request(edge.base, "/v1/console/files", {
    method: "POST", headers, json: { filename: "rate-limit.txt", content: "x" },
  });
  assert.equal(rateLimited.response.status, 429);
  assert.equal(rateLimited.body.error, "upload_rate_limited");

  const delegatedCases = [
    ["book.docx", emptyZip()],
    ["report.pdf", Buffer.from("%PDF-1.7\n")],
    ["layers.psd", Buffer.from("8BPS\x00\x01\x00\x00")],
    ["recording.mp3", Buffer.from("ID3\x04\x00\x00\x00")],
    ["clip.mp4", Buffer.from("\x00\x00\x00\x18ftypmp42")],
  ];
  const delegatedEdge = await fixture();
  const delegatedHeaders = { "x-ivyea-session": "phase26-delegated" };
  for (const [filename, bytes] of delegatedCases) {
    const file = await upload(delegatedEdge.base, delegatedHeaders, filename, bytes);
    const text = await request(delegatedEdge.base, `/v1/console/files/${file.id}/text`, { headers: delegatedHeaders });
    assert.equal(text.response.status, 501, `${filename}: ${JSON.stringify(text.body)}`);
    assert.equal(text.body.error, "sidecar_required");
  }
  const pdf = await upload(delegatedEdge.base, delegatedHeaders, "inline.pdf", Buffer.from("%PDF-1.7\n"));
  const inlinePdf = await request(delegatedEdge.base, `/v1/console/files/${pdf.id}/raw?download=0`, { headers: delegatedHeaders });
  assert.equal(inlinePdf.response.status, 200);
  assert.equal(inlinePdf.response.headers.get("content-type"), "application/pdf");
  assert.equal(inlinePdf.response.headers.get("content-disposition").startsWith("inline"), true);
  assert.equal(inlinePdf.response.headers.get("content-security-policy"), "sandbox");
  const html = await upload(delegatedEdge.base, delegatedHeaders, "page.html", "<script>should not execute</script>");
  const htmlRaw = await request(delegatedEdge.base, `/v1/console/files/${html.id}/raw?download=0`, { headers: delegatedHeaders });
  assert.equal(htmlRaw.response.status, 200);
  assert.equal(htmlRaw.response.headers.get("content-disposition").startsWith("attachment"), true);
  assert.equal(htmlRaw.response.headers.get("content-type"), "application/octet-stream");
});

test("Phase 26 enforces persisted owner quotas and fixture-only workspaces", async () => {
  const edge = await fixture();
  const headers = { "x-ivyea-session": "phase26-quota" };
  const first = await upload(edge.base, headers, "quota.txt", "quota");
  const db = new DatabaseSync(join(edge.dataDir, "ivyea_compat.sqlite3"));
  db.prepare("UPDATE compat_files SET size=? WHERE id=?").run(IVYEA_COMPAT_MAX_OWNER_BYTES, first.id);
  db.close();
  const byteQuota = await request(edge.base, "/v1/console/files", {
    method: "POST", headers, json: { filename: "quota-next.txt", content: "x" },
  });
  assert.equal(byteQuota.response.status, 413);
  assert.equal(byteQuota.body.error, "owner_bytes_quota_exceeded");

  const countEdge = await fixture();
  const countHeaders = { "x-ivyea-session": "phase26-count" };
  const seed = await upload(countEdge.base, countHeaders, "count-seed.txt", "x");
  const countDb = new DatabaseSync(join(countEdge.dataDir, "ivyea_compat.sqlite3"));
  const insert = countDb.prepare(`INSERT INTO compat_files
    (id,owner,tenant_id,session_id,filename,mime_type,extension,size,sha256,storage_name,parse_status,parser,delegation,idempotency_key,created_at,updated_at,expires_at,kind,action,changes,first_seen,last_seen,source)
    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`);
  const now = Date.now();
  for (let index = 1; index < IVYEA_COMPAT_MAX_OWNER_FILES; index += 1) {
    insert.run(randomUUID(), "anonymous", "", "phase26-count", `seed-${index}.txt`, "text/plain", ".txt", 1, "seed", `${randomUUID()}.bin`, "ready", "node-text-v1", "", "", now, now, now + 86_400_000, "text", "upload", 1, now, now, "test_seed");
  }
  countDb.close();
  assert.equal(seed.session_id, "phase26-count");
  const countQuota = await request(countEdge.base, "/v1/console/files", {
    method: "POST", headers: countHeaders, json: { filename: "count-next.txt", content: "x" },
  });
  assert.equal(countQuota.response.status, 413);
  assert.equal(countQuota.body.error, "file_count_quota_exceeded");

  const invalidPathWorkspace = await request(edge.base, "/v1/console/workspaces", {
    method: "POST", headers, json: { name: "outside", path: "/etc" },
  });
  assert.equal(invalidPathWorkspace.response.status, 501);
  assert.equal(invalidPathWorkspace.body.error, "sidecar_required");
  const unsafeWorkspace = await request(edge.base, "/v1/console/workspaces", {
    method: "POST", headers, json: { name: "unsafe", options: { directory: "/etc" } },
  });
  assert.equal(unsafeWorkspace.response.status, 422);
  assert.equal(unsafeWorkspace.body.error, "opaque_file_id_required");
  const created = await request(edge.base, "/v1/console/workspaces", {
    method: "POST", headers, json: { name: "fixture-workspace" },
  });
  assert.equal(created.response.status, 200);
  assert.equal(created.body.fixture_only, true);
  const listed = await request(edge.base, "/v1/agent/workspaces", { headers });
  assert.ok(listed.body.workspaces.some((workspace) => workspace.name === "fixture-workspace" && workspace.path === ""));
  const deleted = await request(edge.base, "/v1/console/workspaces/fixture-workspace", { method: "DELETE", headers });
  assert.equal(deleted.response.status, 200);
  const missing = await request(edge.base, "/v1/console/workspaces/fixture-workspace", { method: "DELETE", headers });
  assert.equal(missing.response.status, 404);
});

test("Phase 26 backup and restore include compat database and opaque file root", async () => {
  const edge = await fixture();
  const headers = { "x-ivyea-session": "phase26-backup" };
  const file = await upload(edge.base, headers, "backup.txt", "persisted backup fixture");
  const backupDir = join(edge.dataDir, "..", "phase26-backups");
  const created = createBackup({ dataDir: edge.dataDir, backupDir, includeMedia: false });
  const inspected = inspectBackup(created.path);
  assert.equal(inspected.ok, true, JSON.stringify(inspected));
  assert.ok(inspected.entries.includes("db/ivyea_compat.sqlite3"));
  assert.ok(inspected.entries.includes(`files/ivyea-compat-files/${createHash("sha256").update("anonymous").digest("hex").slice(0, 32)}/${file.id}.bin`));
  assert.ok(inspected.entries.includes("db/background_jobs.sqlite3"));
  assert.equal(inspected.entries.some((entry) => entry.endsWith(".sqlite3-wal")), false);
  const dryRunTarget = await mkdtemp(join(tmpdir(), "ivyea-ops-phase26-restore-dry-"));
  await rm(dryRunTarget, { recursive: true, force: true });
  const dryRun = restoreBackup({ path: created.path, dataDir: dryRunTarget, backupDir: join(dryRunTarget, "backups"), dryRun: true });
  assert.equal(dryRun.ok, true, JSON.stringify(dryRun));
  assert.equal(dryRun.dry_run, true);
  const restoredTarget = await mkdtemp(join(tmpdir(), "ivyea-ops-phase26-restore-"));
  await rm(restoredTarget, { recursive: true, force: true });
  const restored = restoreBackup({ path: created.path, dataDir: restoredTarget, backupDir: join(dirname(restoredTarget), "phase26-restore-backups"), dryRun: false, confirm: true });
  assert.equal(restored.ok, true, JSON.stringify(restored));
  assert.equal(restored.health.ok, true);
  assert.ok(restored.restored > 0);
  await rm(dryRunTarget, { recursive: true, force: true });
  await rm(restoredTarget, { recursive: true, force: true });
});
