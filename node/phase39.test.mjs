import assert from "node:assert/strict";
import { createServer as createHttpServer } from "node:http";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { AuthError } from "./auth.mjs";
import { createServer } from "./server.mjs";
import { FixtureProvider } from "./runtime-provider.mjs";

const directories = [];
const servers = [];
const backendServers = [];
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
  lingxing_operate_enabled: "false",
};

async function dataDir(prefix = "ivyea-ops-phase39-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase39-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: "user",
        tenant_id: String(request.headers["x-phase39-tenant"] || "tenant-a"),
        permissions: [],
      };
    },
    ensureOrigin() {},
    close() {},
  };
}

function fixtureProvider(directory) {
  return new FixtureProvider({
    dataDir: directory,
    env: runtimeEnv,
    settings: { ivyea_agent_provider: "fixture", ivyea_agent_model: "fixture-chat" },
  });
}

async function listen(server) {
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  return `http://127.0.0.1:${server.address().port}`;
}

async function serverFor(directory, options = {}) {
  const server = createServer({
    auth: fixtureAuth(),
    dataDir: directory,
    provider: options.provider || fixtureProvider(directory),
    runtimeEnv,
    fetchImpl: options.fetchImpl || (async () => { throw new Error("network forbidden"); }),
    ...options,
  });
  const base = await listen(server);
  servers.push(server);
  return { server, base };
}

function headers(user = "alice", options = {}) {
  return {
    "x-phase39-user": user,
    "x-phase39-tenant": options.tenant || "tenant-a",
    ...(options.headers || {}),
  };
}

async function request(base, path, options = {}) {
  const init = {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: headers(options.user === undefined ? "alice" : options.user, options),
  };
  if (options.body !== undefined) {
    init.headers["content-type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  if (options.rawBody !== undefined) init.body = options.rawBody;
  const response = await fetch(`${base}${path}`, init);
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, raw, body };
}

async function stop(server) {
  if (server?.listening) await new Promise((resolve) => server.close(resolve));
}

async function upload(base, filename, content, options = {}) {
  const body = {
    filename,
    session_id: options.session || "phase39-session-a",
    ...(options.mimeType ? { mime_type: options.mimeType } : {}),
  };
  if (Buffer.isBuffer(content)) body.content_base64 = content.toString("base64");
  else body.content = String(content);
  const result = await request(base, "/v1/console/files", {
    user: options.user,
    tenant: options.tenant,
    headers: { "x-ivyea-session": options.session || "phase39-session-a" },
    body,
  });
  assert.equal(result.response.status, 201, JSON.stringify(result.body));
  return result.body.file;
}

function pngFixture() {
  const bytes = Buffer.alloc(24);
  Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).copy(bytes, 0);
  bytes.writeUInt32BE(3, 16);
  bytes.writeUInt32BE(4, 20);
  return bytes;
}

function pdfFixture() {
  return Buffer.from("%PDF-1.7\nphase39 fixture\n", "utf8");
}

afterEach(async () => {
  for (const server of servers.splice(0)) await stop(server);
  for (const server of backendServers.splice(0)) await stop(server);
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("Phase 39 maps console file aliases to the opaque local lifecycle with real text/raw semantics", async () => {
  const directory = await dataDir();
  const networkCalls = [];
  const { base } = await serverFor(directory, {
    fetchImpl: async () => {
      networkCalls.push("network");
      throw new Error("network forbidden");
    },
  });
  const file = await upload(
    base,
    "report.txt",
    "Authorization: Bearer super-secret\npassword=hidden-password\ntoken: hidden-token\nnormal line\n",
  );

  const unauthenticated = await request(base, `/api/ivyea-agent/console/files/${file.id}/text`, { user: "" });
  assert.equal(unauthenticated.response.status, 401);

  const listing = await request(base, "/api/ivyea-agent/console/sessions/phase39-session-a/files?limit=1&offset=0&q=report");
  assert.equal(listing.response.status, 200, JSON.stringify(listing.body));
  assert.equal(listing.body.ok, true);
  assert.equal(listing.body.files.length, 1);
  assert.equal(listing.body.files[0].id, file.id);
  assert.equal(listing.body.files[0].path, "session://phase39-session-a/report.txt");
  assert.equal(listing.body.files[0].exists, true);
  assert.equal(listing.body.files[0].previewable, true);
  assert.equal(listing.body.session_id, "phase39-session-a");
  assert.equal(listing.body.owner_scoped, true);
  assert.doesNotMatch(listing.raw, new RegExp(directory.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));

  const text = await request(base, `/api/ivyea-agent/console/files/${file.id}/text`);
  assert.equal(text.response.status, 200, JSON.stringify(text.body));
  assert.equal(text.body.ok, true);
  assert.equal(text.body.name, "report.txt");
  assert.equal(text.body.kind, "text");
  assert.equal(text.body.path, "session://phase39-session-a/report.txt");
  assert.match(text.body.text, /normal line/);
  assert.doesNotMatch(text.body.text, /super-secret|hidden-password|hidden-token/);
  assert.match(text.body.text, /REDACTED/);
  assert.doesNotMatch(text.raw, /Authorization: Bearer|hidden-password|hidden-token|ivyea-ops-phase39/);

  const ranged = await request(base, `/api/ivyea-agent/console/files/${file.id}/raw?download=0`, {
    headers: { range: "bytes=0-4" },
  });
  assert.equal(ranged.response.status, 206);
  assert.equal(ranged.raw, "Autho");
  assert.equal(ranged.response.headers.get("content-range"), `bytes 0-4/${Buffer.byteLength("Authorization: Bearer super-secret\npassword=hidden-password\ntoken: hidden-token\nnormal line\n")}`);
  assert.equal(ranged.response.headers.get("content-disposition").startsWith("attachment"), true);
  assert.equal(ranged.response.headers.get("x-content-type-options"), "nosniff");
  assert.equal(ranged.response.headers.get("accept-ranges"), "bytes");
  assert.equal(ranged.response.headers.get("content-security-policy"), null);
  assert.deepEqual(networkCalls, []);
});

test("Phase 39 keeps console aliases owner/tenant/session scoped and delegates unsafe parsers", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);
  const alice = await upload(base, "alice.md", "# alice\n", { session: "alice-session" });
  const bob = await upload(base, "bob.md", "# bob\n", { user: "bob", session: "bob-session" });
  const tenantB = await upload(base, "tenant-b.md", "# other tenant\n", { tenant: "tenant-b", session: "tenant-b-session" });
  const image = await upload(base, "preview.png", pngFixture(), { session: "alice-session", mimeType: "image/png" });
  const pdf = await upload(base, "report.pdf", pdfFixture(), { session: "alice-session", mimeType: "application/pdf" });

  const own = await request(base, "/api/ivyea-agent/console/sessions/alice-session/files");
  assert.equal(own.response.status, 200, JSON.stringify(own.body));
  assert.deepEqual(own.body.files.map((row) => row.id), [pdf, image, alice].map((row) => row.id));
  assert.ok(own.body.files.every((row) => row.path.startsWith("session://alice-session/")));

  const foreignSession = await request(base, "/api/ivyea-agent/console/sessions/bob-session/files");
  assert.equal(foreignSession.response.status, 200);
  assert.deepEqual(foreignSession.body.files, []);
  const foreignFile = await request(base, `/api/ivyea-agent/console/files/${bob.id}/text`);
  assert.equal(foreignFile.response.status, 404);
  assert.equal(foreignFile.body.error, "file_not_found");
  const foreignTenant = await request(base, `/api/ivyea-agent/console/files/${tenantB.id}/raw`);
  assert.equal(foreignTenant.response.status, 404);
  assert.equal(foreignTenant.body.error, "file_not_found");

  const imageRaw = await request(base, `/api/ivyea-agent/console/files/${image.id}/raw?download=0`);
  assert.equal(imageRaw.response.status, 200);
  assert.equal(imageRaw.response.headers.get("content-type"), "image/png");
  assert.equal(imageRaw.response.headers.get("content-disposition").startsWith("inline"), true);
  assert.equal(imageRaw.response.headers.get("content-security-policy"), "sandbox");
  assert.equal(imageRaw.response.headers.get("x-content-type-options"), "nosniff");

  const pdfText = await request(base, `/api/ivyea-agent/console/files/${pdf.id}/text`);
  assert.equal(pdfText.response.status, 501, JSON.stringify(pdfText.body));
  assert.equal(pdfText.body.error, "sidecar_required");
  assert.equal(pdfText.body.sidecar_required, true);
  assert.equal(pdfText.body.delegation, "fastapi_sidecar");
  const pdfRaw = await request(base, `/api/ivyea-agent/console/files/${pdf.id}/raw?download=0`);
  assert.equal(pdfRaw.response.status, 200);
  assert.equal(pdfRaw.response.headers.get("content-type"), "application/pdf");
  assert.equal(pdfRaw.response.headers.get("content-disposition").startsWith("inline"), true);
  assert.equal(pdfRaw.response.headers.get("content-security-policy"), "sandbox");
  assert.doesNotMatch(pdfRaw.raw, new RegExp(directory.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
});

test("Phase 39 aliases are authenticated GET-only boundaries and retain compatibility metadata", async () => {
  const directory = await dataDir();
  const { base } = await serverFor(directory);
  const paths = [
    "/api/ivyea-agent/console/sessions/phase39-session-a/files",
    "/api/ivyea-agent/console/files/00000000-0000-4000-8000-000000000000/text",
    "/api/ivyea-agent/console/files/00000000-0000-4000-8000-000000000000/raw",
  ];
  for (const path of paths) {
    const post = await request(base, path, { method: "POST", body: {} });
    assert.equal(post.response.status, 405, `${path}: ${post.raw}`);
    assert.equal(post.body.error, "method_not_allowed");
    assert.equal(post.response.headers.get("allow"), "GET");
  }

  const bootstrap = await request(base, "/v1/system/bootstrap");
  assert.equal(bootstrap.response.status, 200);
  assert.equal(bootstrap.body.complete, false);
  assert.equal(bootstrap.body.not_complete, true);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_files_aliases_local, true);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_files_aliases_owner_scope, true);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_files_aliases_session_scope, true);
  assert.equal(bootstrap.body.capabilities.ivyea_agent_console_files_aliases_paths, false);
  assert.equal(bootstrap.body.safety.no_external_network, true);
  assert.equal(bootstrap.body.safety.no_child_process, true);
  assert.equal(bootstrap.body.safety.sellersprite_browser_enabled, false);
  assert.equal(bootstrap.body.safety.listing_publish_execution_enabled, false);
  assert.equal(bootstrap.body.safety.lingxing_operate_enabled, false);
  const manifest = await request(base, "/v1/manifest");
  assert.equal(manifest.response.status, 200);
  assert.ok(manifest.body.routes.runtime_native.some((route) => route.includes("console/sessions/:session_id/files")));
});

test("Phase 39 fails closed without runtime and preserves exact FastAPI fallthrough", async () => {
  const missingDirectory = await dataDir("ivyea-ops-phase39-missing-runtime-");
  const missing = await serverFor(missingDirectory, { runtime: false });
  const unavailable = await request(missing.base, "/api/ivyea-agent/console/sessions/missing/files");
  assert.equal(unavailable.response.status, 503);
  assert.equal(unavailable.body.error, "sidecar_required");
  assert.deepEqual(unavailable.body.files, []);
  assert.equal(unavailable.body.physical_paths, false);
  const unavailableText = await request(missing.base, "/api/ivyea-agent/console/files/00000000-0000-4000-8000-000000000000/text");
  assert.equal(unavailableText.response.status, 503);
  assert.equal(unavailableText.body.error, "sidecar_required");
  assert.equal(unavailableText.body.files, undefined);

  const directory = await dataDir();
  const seen = [];
  const backend = createHttpServer((incoming, response) => {
    const chunks = [];
    incoming.on("data", (chunk) => chunks.push(chunk));
    incoming.on("end", () => {
      seen.push({ method: incoming.method, url: incoming.url, body: Buffer.concat(chunks).toString("utf8") });
      const raw = JSON.stringify({ ok: true, source: "fastapi_fixture", method: incoming.method, url: incoming.url });
      response.writeHead(200, { "content-type": "application/json", "content-length": Buffer.byteLength(raw) });
      response.end(raw);
    });
  });
  const backendUrl = await listen(backend);
  backendServers.push(backend);
  const configured = await serverFor(directory, { backendUrl });
  const sessionPath = "/api/ivyea-agent/console/sessions/sidecar-session/files?limit=3&offset=1";
  const textPath = "/api/ivyea-agent/console/files/opaque-file/text?preview=1";
  const rawPath = "/api/ivyea-agent/console/files/opaque-file/raw?download=0";
  const sessionResult = await request(configured.base, sessionPath, { user: "" });
  const textResult = await request(configured.base, textPath, { user: "" });
  const rawResult = await request(configured.base, rawPath, { user: "" });
  for (const result of [sessionResult, textResult, rawResult]) {
    assert.equal(result.response.status, 200, JSON.stringify(result.body));
    assert.equal(result.body.source, "fastapi_fixture");
  }
  assert.deepEqual(seen, [
    { method: "GET", url: sessionPath, body: "" },
    { method: "GET", url: textPath, body: "" },
    { method: "GET", url: rawPath, body: "" },
  ]);
});
