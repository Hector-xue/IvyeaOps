import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { mkdir, mkdtemp, rm, symlink, unlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";
import bcrypt from "bcryptjs";

import { AuthService } from "./auth.mjs";
import { saveSettings } from "./config.mjs";
import { createServer } from "./server.mjs";
import {
  IVYEA_COMPAT_MAX_FILE_BYTES,
  IvyeaCompatibilityService,
} from "./ivyea-compat.mjs";

const servers = [];
const directories = [];

async function listen(server) {
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  servers.push(server);
  const address = server.address();
  return `http://127.0.0.1:${address.port}`;
}

async function fixture() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase15-"));
  directories.push(dataDir);
  const distDir = join(dataDir, "dist");
  await mkdir(join(distDir, "assets"), { recursive: true });
  await writeFile(join(distDir, "index.html"), "<!doctype html><title>phase15</title>");
  const auth = new AuthService({
    dataDir,
    secret: "phase15-fixture-secret",
    adminUser: "admin",
    adminPasswordHash: bcrypt.hashSync("admin-password", 4),
  });
  const server = createServer({ distDir, auth });
  return { auth, server, base: await listen(server), dataDir };
}

async function closeServer(server) {
  if (!server?.listening) return;
  await new Promise((resolve) => server.close(resolve));
}

async function responseBody(response) {
  const raw = await response.text();
  if (!raw) return null;
  try { return JSON.parse(raw); } catch { return raw; }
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
  return { response, body: await responseBody(response) };
}

function cookieFrom(response) {
  return String(response.headers.get("set-cookie") || "").split(";", 1)[0];
}

async function login(base, username = "admin", password = "admin-password", headers = {}) {
  const result = await request(base, "/api/auth/login", {
    json: { username, password },
    headers,
  });
  assert.equal(result.response.status, 200, JSON.stringify(result.body));
  return cookieFrom(result.response);
}

async function activeUser(auth, base, email, password = "user-password", headers = {}) {
  const registered = await request(base, "/api/auth/register", { json: { email, password }, headers });
  assert.equal(registered.response.status, 200, JSON.stringify(registered.body));
  auth._database().prepare("UPDATE users SET status='active' WHERE email=?").run(email);
  return login(base, email, password, headers);
}

async function upload(base, cookie, value, headers = {}) {
  return request(base, "/v1/files", {
    json: value,
    headers: { cookie, ...headers },
  });
}

afterEach(async () => {
  for (const server of servers.splice(0)) await closeServer(server);
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("serves honest bootstrap, manifest, fixture skills and fail-closed service/auth state", async () => {
  const { auth, base, dataDir } = await fixture();
  const unauthenticated = await request(base, "/v1/system/bootstrap");
  assert.equal(unauthenticated.response.status, 401);

  saveSettings({
    alert_app_id: "app-id",
    alert_app_secret: "feishu-secret",
    alert_webhook: "https://secret.invalid/webhook",
  }, { dataDir });
  const admin = await login(base);

  const bootstrap = await request(base, "/v1/system/bootstrap", { headers: { cookie: admin } });
  assert.equal(bootstrap.response.status, 200);
  assert.equal(bootstrap.body.api_version, "v1");
  assert.equal(bootstrap.body.compatibility_version, "15.0.0");
  assert.equal(bootstrap.body.schema_version, 1);
  assert.deepEqual(bootstrap.body.supported_api_versions, ["v1"]);
  assert.equal(bootstrap.body.complete, false);
  assert.equal(bootstrap.body.not_complete, true);
  assert.deepEqual(bootstrap.body.provider, {
    mode: "fixture-only", source: "node_fixture", external_enabled: false, network: false,
  });
  assert.equal(bootstrap.body.safety.no_child_process, true);
  assert.equal(bootstrap.body.safety.no_systemctl, true);
  assert.equal(bootstrap.body.safety.no_external_network, true);
  assert.equal(bootstrap.body.safety.sellersprite_browser_enabled, false);
  assert.equal(bootstrap.body.safety.listing_publish_execution_enabled, false);
  assert.ok(bootstrap.body.delegation.fastapi_sidecar.includes("real_ivyea_agent_provider_transport"));
  assert.match(bootstrap.body.message, /not a complete IvyeaAgent/i);
  assert.doesNotMatch(JSON.stringify(bootstrap.body), /feishu-secret|webhook/);

  const manifest = await request(base, "/v1/manifest", { headers: { cookie: admin } });
  assert.equal(manifest.response.status, 200);
  assert.equal(manifest.body.version, "15.0.0");
  assert.equal(manifest.body.version_compatibility.compatible, true);
  assert.equal(manifest.body.complete, false);
  assert.ok(manifest.body.routes.native.includes("/v1/files"));
  assert.ok(manifest.body.routes.sidecar_required.includes("/v1/auth/*"));

  const search = await request(base, "/v1/skills/search?q=amazon&limit=10", { headers: { cookie: admin } });
  assert.equal(search.response.status, 200);
  assert.equal(search.body.source, "node_fixture");
  assert.equal(search.body.trust_boundary, "builtin_fixture_only");
  assert.equal(search.body.skills.length, 2);
  assert.ok(search.body.skills.every((skill) => skill.executable === false && skill.installable === false));
  assert.ok(search.body.skills.every((skill) => skill.source === "node_fixture" && skill.trust === "builtin_fixture"));

  const selected = await request(base, "/v1/skills/amazon-listing-review/select", {
    method: "POST", headers: { cookie: admin, "x-ivyea-session": "phase15-skill-session" },
    json: { selected: true },
  });
  assert.equal(selected.response.status, 200);
  assert.equal(selected.body.selected, true);
  const listed = await request(base, "/v1/skills", {
    headers: { cookie: admin, "x-ivyea-session": "phase15-skill-session" },
  });
  assert.equal(listed.body.skills.find((skill) => skill.id === "amazon-listing-review").selected, true);

  const service = await request(base, "/v1/system/service/status", { headers: { cookie: admin } });
  assert.equal(service.response.status, 200);
  assert.equal(service.body.status, "sidecar_required");
  assert.equal(service.body.available, false);
  assert.equal(service.body.plan_only, true);
  assert.equal(service.body.controls.start, false);
  assert.equal(service.body.safety.child_process, false);
  const start = await request(base, "/v1/system/service/start", {
    method: "POST", headers: { cookie: admin }, json: { host: "127.0.0.1", port: 8765 },
  });
  assert.equal(start.response.status, 501);
  assert.equal(start.body.error, "sidecar_required");
  assert.equal(start.body.executed, false);
  assert.equal(start.body.fail_closed, true);

  const authStatus = await request(base, "/v1/auth", { headers: { cookie: admin } });
  assert.equal(authStatus.response.status, 200);
  assert.deepEqual(authStatus.body.providers.map((provider) => provider.id), [
    "qwen-oauth", "openai-codex", "kimi-code", "anthropic-oauth", "google-gemini-cli", "copilot",
  ]);
  assert.ok(authStatus.body.providers.every((provider) => provider.ready === false && provider.configured === false && provider.token === ""));
  assert.doesNotMatch(JSON.stringify(authStatus.body), /feishu-secret|webhook/);

  const feishu = await request(base, "/v1/config/feishu", { headers: { cookie: admin } });
  assert.equal(feishu.response.status, 200);
  assert.equal(feishu.body.local_settings.fields.alert_app_id.configured, true);
  assert.equal(feishu.body.local_settings.fields.alert_app_id.value, "");
  assert.equal(feishu.body.local_settings.fields.alert_app_secret.value, "");
  assert.equal(feishu.body.redacted, true);
  const amazon = await request(base, "/v1/config/amazon", { headers: { cookie: admin } });
  assert.equal(amazon.response.status, 200);
  assert.equal(amazon.body.sidecar_required, true);
  assert.doesNotMatch(JSON.stringify({ feishu, amazon }), /feishu-secret|https:\/\/secret\.invalid\/webhook/);
});

test("enforces admin skill mutations and the shared Origin/CSRF gate", async () => {
  const { auth, base } = await fixture();
  auth.allowedOrigins.add("https://allowed.example");
  const admin = await login(base, "admin", "admin-password", { origin: "https://allowed.example" });
  const user = await activeUser(auth, base, "phase15-user@example.com", "user-password", { origin: "https://allowed.example" });

  const deniedOrigin = await request(base, "/v1/skills/amazon-listing-review/select", {
    method: "POST", headers: { cookie: admin, origin: "https://evil.example" }, json: { session_id: "csrf" },
  });
  assert.equal(deniedOrigin.response.status, 403);
  assert.equal(deniedOrigin.body.detail, "origin not allowed");

  const userSelection = await request(base, "/v1/skills/amazon-listing-review/select", {
    method: "POST", headers: { cookie: user, origin: "https://allowed.example" }, json: { session_id: "user-skill" },
  });
  assert.equal(userSelection.response.status, 200);
  const userDisable = await request(base, "/v1/skills/amazon-listing-review/disable", {
    method: "POST", headers: { cookie: user, origin: "https://allowed.example" }, json: {},
  });
  assert.equal(userDisable.response.status, 403);
  assert.equal(userDisable.body.error, "admin_required");

  const disabled = await request(base, "/v1/skills/amazon-listing-review/disable", {
    method: "POST", headers: { cookie: admin, origin: "https://allowed.example" }, json: {},
  });
  assert.equal(disabled.response.status, 200);
  assert.equal(disabled.body.enabled, false);
  const selectDisabled = await request(base, "/v1/skills/amazon-listing-review/select", {
    method: "POST", headers: { cookie: user, origin: "https://allowed.example" }, json: { session_id: "user-skill" },
  });
  assert.equal(selectDisabled.response.status, 409);
  assert.equal(selectDisabled.body.error, "skill_disabled");
  const enabled = await request(base, "/v1/skills/amazon-listing-review/enable", {
    method: "POST", headers: { cookie: admin, origin: "https://allowed.example" }, json: {},
  });
  assert.equal(enabled.response.status, 200);
  assert.equal(enabled.body.enabled, true);
});

test("keeps opaque files scoped, bounded, redacted, atomic and sidecar-aware", async () => {
  const { auth, base, dataDir } = await fixture();
  const admin = await login(base);
  const ownerA = await activeUser(auth, base, "phase15-owner-a@example.com");
  const ownerB = await activeUser(auth, base, "phase15-owner-b@example.com");

  const first = await upload(base, ownerA, {
    filename: "note.txt", content: "phase 15 text", session_id: "session-a", idempotency_key: "same-upload",
  });
  assert.equal(first.response.status, 200, JSON.stringify(first.body));
  const fileId = first.body.file.id;
  assert.match(fileId, /^[0-9a-f-]{36}$/i);
  assert.equal(first.body.file.parse_status, "ready");
  assert.equal(first.body.file.parser, "node-text-v1");
  assert.equal(first.body.file.download_url.includes(dataDir), false);
  assert.equal(first.body.file.read_url.includes(dataDir), false);

  const replayed = await upload(base, ownerA, {
    filename: "note.txt", content: "phase 15 text", session_id: "session-a", idempotency_key: "same-upload",
  });
  assert.equal(replayed.response.status, 200);
  assert.equal(replayed.body.replayed, true);
  assert.equal(replayed.body.file.id, fileId);
  const conflict = await upload(base, ownerA, {
    filename: "note.txt", content: "different", session_id: "session-a", idempotency_key: "same-upload",
  });
  assert.equal(conflict.response.status, 409);
  assert.equal(conflict.body.error, "idempotency_conflict");

  const read = await request(base, `/v1/files/${fileId}/read`, { headers: { cookie: ownerA, "x-ivyea-session": "session-a" } });
  assert.equal(read.response.status, 200);
  assert.equal(read.body.text, "phase 15 text");
  const noSession = await request(base, `/v1/files/${fileId}/read`, { headers: { cookie: ownerA } });
  assert.equal(noSession.response.status, 404);
  const foreignSession = await request(base, `/v1/files/${fileId}/read`, { headers: { cookie: ownerA, "x-ivyea-session": "session-b" } });
  assert.equal(foreignSession.response.status, 404);
  const foreignOwner = await request(base, `/v1/files/${fileId}`, { headers: { cookie: ownerB, "x-ivyea-session": "session-a" } });
  assert.equal(foreignOwner.response.status, 404);
  const adminRead = await request(base, `/v1/files/${fileId}/read`, { headers: { cookie: admin } });
  assert.equal(adminRead.response.status, 200);

  const scopedList = await request(base, "/v1/files?session_id=session-a", { headers: { cookie: ownerA } });
  assert.equal(scopedList.response.status, 200);
  assert.equal(scopedList.body.files.length, 1);
  const emptyList = await request(base, "/v1/files", { headers: { cookie: ownerA } });
  assert.equal(emptyList.body.files.length, 0);
  const downloaded = await fetch(`${base}/v1/files/${fileId}/download`, { headers: { cookie: ownerA, "x-ivyea-session": "session-a" } });
  assert.equal(downloaded.status, 200);
  assert.equal(await downloaded.text(), "phase 15 text");
  assert.match(downloaded.headers.get("content-disposition"), /note\.txt/);

  const multipartBoundary = "AaB03x";
  const multipart = [
    `--${multipartBoundary}\r\nContent-Disposition: form-data; name="file"; filename="upper.txt"\r\nContent-Type: text/plain\r\n\r\nuppercase boundary\r\n`,
    `--${multipartBoundary}\r\nContent-Disposition: form-data; name="session_id"\r\n\r\nmultipart-session\r\n`,
    `--${multipartBoundary}--\r\n`,
  ].join("");
  const multipartResult = await request(base, "/v1/files/upload", {
    method: "POST", headers: { cookie: ownerA, "content-type": `multipart/form-data; boundary=${multipartBoundary}` }, body: multipart,
  });
  assert.equal(multipartResult.response.status, 200, JSON.stringify(multipartResult.body));
  assert.equal(multipartResult.body.file.filename, "upper.txt");

  const pdf = await upload(base, ownerA, { filename: "document.pdf", content_base64: Buffer.from("pdf-fixture").toString("base64"), session_id: "session-a" });
  assert.equal(pdf.response.status, 200);
  assert.equal(pdf.body.file.parse_status, "sidecar_required");
  const pdfRead = await request(base, `/v1/files/${pdf.body.file.id}/read`, { headers: { cookie: ownerA, "x-ivyea-session": "session-a" } });
  assert.equal(pdfRead.response.status, 501);
  assert.equal(pdfRead.body.error, "sidecar_required");

  for (const filename of ["../escape.txt", ".env", "secret.txt", "payload.exe"]) {
    const rejected = await upload(base, ownerA, { filename, content: "bad", session_id: "bad-path" });
    assert.ok([415, 422].includes(rejected.response.status), `${filename}: ${JSON.stringify(rejected.body)}`);
  }
  const raw = await request(base, "/v1/files", {
    method: "POST", headers: { cookie: ownerA, "x-file-name": "raw.txt", "content-type": "text/plain" }, body: "raw body",
  });
  assert.equal(raw.response.status, 200);
  assert.equal(raw.body.file.session_id, "");

  const tooLarge = await request(base, "/v1/files", {
    method: "POST", headers: { cookie: ownerA, "x-file-name": "large.txt", "content-type": "text/plain" },
    body: Buffer.alloc(IVYEA_COMPAT_MAX_FILE_BYTES + 1, 0x61),
  });
  assert.equal(tooLarge.response.status, 413);
  assert.equal(tooLarge.body.error, "file_too_large");

  const rawPath = join(dataDir, "ivyea-compat-files", createHash("sha256").update("phase15-owner-a@example.com").digest("hex").slice(0, 32), `${fileId}.bin`);
  const outside = join(dataDir, "outside.txt");
  await writeFile(outside, "outside");
  await unlink(rawPath);
  await symlink(outside, rawPath);
  const symlinkRead = await request(base, `/v1/files/${fileId}/download`, { headers: { cookie: ownerA, "x-ivyea-session": "session-a" } });
  assert.equal(symlinkRead.response.status, 409);
  assert.equal(symlinkRead.body.error, "symlink_not_allowed");
  await unlink(rawPath);

  const cleanup = await request(base, "/v1/files/cleanup", {
    method: "POST", headers: { cookie: ownerA }, json: { session_id: "session-a", before: Date.now() + 1 },
  });
  assert.equal(cleanup.response.status, 200);
  assert.ok(cleanup.body.removed >= 2);
  const deleted = await request(base, `/v1/files/${fileId}`, { method: "DELETE", headers: { cookie: ownerA, "x-ivyea-session": "session-a" } });
  assert.equal(deleted.response.status, 404);
});

test("keeps config/auth mutations delegated and known route methods explicit", async () => {
  const { auth, base } = await fixture();
  const admin = await login(base);
  const user = await activeUser(auth, base, "phase15-method-user@example.com");
  const wrongBootstrap = await request(base, "/v1/system/bootstrap", { method: "POST", headers: { cookie: admin }, json: {} });
  assert.equal(wrongBootstrap.response.status, 405);
  assert.equal(wrongBootstrap.body.error, "method_not_allowed");
  assert.match(wrongBootstrap.response.headers.get("allow"), /GET/);
  const wrongService = await request(base, "/v1/system/service/start", { headers: { cookie: admin } });
  assert.equal(wrongService.response.status, 405);
  const forbiddenAuth = await request(base, "/v1/auth", { headers: { cookie: user } });
  assert.equal(forbiddenAuth.response.status, 403);
  const unknownProvider = await request(base, "/v1/auth/not-a-provider/start", {
    method: "POST", headers: { cookie: admin }, json: {},
  });
  assert.equal(unknownProvider.response.status, 404);
  assert.equal(unknownProvider.body.error, "auth_provider_not_found");
  const configure = await request(base, "/v1/config/amazon", {
    method: "POST", headers: { cookie: admin }, json: { refresh_token: "do-not-store" },
  });
  assert.equal(configure.response.status, 501);
  assert.equal(configure.body.error, "sidecar_required");
  assert.doesNotMatch(JSON.stringify(configure.body), /do-not-store/);

  const noOriginMutation = await request(base, "/v1/files", {
    method: "POST", headers: { cookie: admin }, json: { filename: "method.txt", content: "ok" },
  });
  assert.equal(noOriginMutation.response.status, 200);

  const dataDir = auth.dataDir;
  const service = new IvyeaCompatibilityService({ dataDir });
  service.close();
  const db = new DatabaseSync(join(dataDir, "ivyea_compat.sqlite3"));
  db.prepare("UPDATE compat_meta SET value=? WHERE key=?").run("99", "schema_version");
  db.close();
  assert.throws(() => new IvyeaCompatibilityService({ dataDir }), (error) => error?.status === 503 && error?.code === "future_schema");
});

test("replays idempotent uploads without spending the rate window", async () => {
  const { base } = await fixture();
  const admin = await login(base);
  const initial = await upload(base, admin, { filename: "replay.txt", content: "same", idempotency_key: "replay-key" });
  assert.equal(initial.response.status, 200);
  for (let index = 0; index < 35; index += 1) {
    const replay = await upload(base, admin, { filename: "replay.txt", content: "same", idempotency_key: "replay-key" });
    assert.equal(replay.response.status, 200, JSON.stringify(replay.body));
    assert.equal(replay.body.replayed, true);
  }
});
