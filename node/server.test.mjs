import assert from "node:assert/strict";
import { createServer } from "node:http";
import { connect as netConnect } from "node:net";
import { createHash } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { access, mkdtemp, mkdir, readFile, stat, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { deflateRawSync } from "node:zlib";
import { afterEach, test } from "node:test";
import bcrypt from "bcryptjs";

import { AuthService, SESSION_MAX_AGE_SECONDS, decodeSession, issueSession } from "./auth.mjs";
import {
  decrypt,
  encrypt,
  getSetting,
  loadSettings,
  masterKey,
  planSettingsMigration,
  readSettingsFile,
  runSettingsMigration,
  saveSettings,
} from "./config.mjs";
import { catalog, listDataSources } from "./data-sources.mjs";
import { openUsersDatabase, transaction } from "./sqlite.mjs";
import { buildBackendUrl, createServer as createEdgeServer, parseBackendUrl } from "./server.mjs";
import { oauthFinish, oauthStart, pendingCount } from "./mcp-oauth.mjs";
import { resolveRelayUrl, syncRelay } from "./mcp-relay.mjs";
import { ChatCompletionsProvider, resolveProviderConfig } from "./runtime-provider.mjs";
import { RuntimeMcpError, RuntimeMcpRegistry } from "./runtime-mcp.mjs";
import {
  RUNTIME_SCHEMA_VERSION,
  RuntimeStore,
  RuntimeStoreCorruptionError,
  RuntimeStoreSchemaError,
} from "./runtime-store.mjs";
import {
  KNOWLEDGE_SCHEMA_VERSION,
  KnowledgeStore,
  KnowledgeStoreCorruptionError,
  KnowledgeStoreSchemaError,
} from "./knowledge-store.mjs";
import { BusinessStore } from "./business-store.mjs";
import { ListingReadonly } from "./listing-readonly.mjs";
import {
  MAX_DOWNLOAD_BYTES,
  MAX_INGEST_BYTES,
  MAX_ROWS,
  MAX_TEXT_LENGTH,
  MAX_UPLOAD_BODY_BYTES,
  createPairing,
  ingestBookmarklet,
  parseExportBytes,
  parseMultipartBody,
  parseVisibleSnapshot,
  persistUpload,
  validateExportName,
} from "./sellersprite-browser.mjs";

const servers = [];
const temporaryDirectories = [];

async function listen(server) {
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  servers.push(server);
  const address = server.address();
  return `http://127.0.0.1:${address.port}`;
}

async function close(server) {
  if (!server?.listening) return;
  await new Promise((resolve) => server.close(resolve));
}

async function fixtureDist() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-node-test-"));
  temporaryDirectories.push(root);
  await mkdir(join(root, "assets"));
  await writeFile(join(root, "index.html"), "<!doctype html><title>fixture</title>");
  await writeFile(join(root, "assets", "app.js"), "console.log('fixture')");
  return root;
}

async function authFixture(options = {}, edgeOptions = {}) {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-auth-test-"));
  temporaryDirectories.push(dataDir);
  const auth = new AuthService({
    dataDir,
    secret: "fixture-secret",
    adminUser: "admin",
    adminPasswordHash: bcrypt.hashSync("admin-password", 4),
    ...options,
  });
  const edge = createEdgeServer({ distDir: await fixtureDist(), auth, ...edgeOptions });
  const base = await listen(edge);
  return { auth, edge, base, dataDir };
}

async function mcpFixture(options = {}) {
  const calls = [];
  const server = createServer((request, response) => {
    const url = new URL(request.url || "/", "http://fixture.local");
    const chunks = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => {
      let payload = {};
      try { payload = JSON.parse(Buffer.concat(chunks).toString("utf8")); } catch {}
      calls.push({ method: payload.method, params: payload.params || {}, url, headers: request.headers });
      const send = (status, body, headers = {}) => {
        const text = typeof body === "string" ? body : JSON.stringify(body);
        response.writeHead(status, {
          "content-type": "application/json",
          "content-length": Buffer.byteLength(text),
          ...headers,
        });
        response.end(text);
      };
      if (options.requiredQuery && url.searchParams.get(options.requiredQuery.name) !== options.requiredQuery.value) {
        send(401, { detail: "query credential rejected" });
        return;
      }
      if (options.requiredHeader && String(request.headers[options.requiredHeader.name.toLowerCase()] || "") !== options.requiredHeader.value) {
        send(401, { detail: "header credential rejected" });
        return;
      }
      if (payload.method === "initialize") {
        send(200, { jsonrpc: "2.0", id: payload.id, result: { protocolVersion: "2024-11-05" } }, { "mcp-session-id": "fixture-session" });
        return;
      }
      if (payload.method === "notifications/initialized") {
        send(200, { jsonrpc: "2.0", result: {} });
        return;
      }
      if (payload.method === "tools/list") {
        if (options.listError) {
          send(200, { jsonrpc: "2.0", id: payload.id, error: { code: -32000, message: options.listError } });
          return;
        }
        const body = JSON.stringify({
          jsonrpc: "2.0",
          id: payload.id,
          result: { tools: [
            { name: "pulse", description: "fixture pulse", inputSchema: { type: "object", properties: { asin: {}, marketplace: {} }, required: ["asin"] } },
            { name: "extends", description: "fixture extends", inputSchema: { type: "object", properties: { keyword: {} } } },
          ] },
        });
        response.writeHead(200, { "content-type": "text/event-stream" });
        response.end(`event: message\ndata: ${body}\n\n`);
        return;
      }
      if (payload.method === "tools/call") {
        const tool = payload.params?.name || "";
        if (options.toolError) {
          send(200, { jsonrpc: "2.0", id: payload.id, result: { isError: true, content: [{ type: "text", text: "fixture tool failed" }] } });
          return;
        }
        if (options.toolCodeError) {
          send(200, { jsonrpc: "2.0", id: payload.id, result: { content: [{ type: "text", text: JSON.stringify({ code: "ERR", message: "fixture code failed" }) }] } });
          return;
        }
        if (options.toolTextError) {
          send(200, { jsonrpc: "2.0", id: payload.id, result: { content: [{ type: "text", text: "Please specify a site to query" }] } });
          return;
        }
        const args = payload.params?.arguments || {};
        let value;
        if (tool === "pulse") {
          value = { asin: args.asin || "B000FIXTURE", title: "Fixture product", brand: "Fixture brand", price: "19.99", bsr: "12", rating: "4.5", review_count: "42" };
        } else if (tool === "extends") {
          value = { data: [{ keyword: "fixture expansion", volume: 100 }, { keyword: args.keyword || "fixture", volume: 99 }] };
        } else {
          value = { data: [{ date: "2026-01", value: 12 }] };
        }
        send(200, { jsonrpc: "2.0", id: payload.id, result: { content: [{ type: "text", text: JSON.stringify(value) }] } });
        return;
      }
      send(404, { detail: "fixture method not found" });
    });
  });
  const base = await listen(server);
  return { server, base, calls };
}

function cookieFrom(response) {
  const value = response.headers.get("set-cookie") || "";
  return value.split(";", 1)[0];
}

async function jsonRequest(base, path, body, options = {}) {
  return fetch(`${base}${path}`, {
    method: options.method || "POST",
    headers: { "content-type": "application/json", ...(options.headers || {}) },
    body: JSON.stringify(body),
  });
}

async function adminCookie(base, headers = {}) {
  const response = await jsonRequest(base, "/api/auth/login", {
    username: "admin",
    password: "admin-password",
  }, { headers });
  assert.equal(response.status, 200);
  return cookieFrom(response);
}

function crc32(value) {
  let crc = 0xffffffff;
  for (const byte of value) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit += 1) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function zipFixture(entries) {
  const locals = [];
  const centrals = [];
  let offset = 0;
  for (const [name, rawValue] of entries) {
    const nameBytes = Buffer.from(name);
    const raw = Buffer.from(rawValue);
    const compressed = deflateRawSync(raw);
    const crc = crc32(raw);
    const local = Buffer.alloc(30 + nameBytes.length + compressed.length);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(8, 8);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(compressed.length, 18);
    local.writeUInt32LE(raw.length, 22);
    local.writeUInt16LE(nameBytes.length, 26);
    nameBytes.copy(local, 30);
    compressed.copy(local, 30 + nameBytes.length);
    locals.push(local);
    const central = Buffer.alloc(46 + nameBytes.length);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(8, 10);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(compressed.length, 20);
    central.writeUInt32LE(raw.length, 24);
    central.writeUInt16LE(nameBytes.length, 28);
    central.writeUInt32LE(offset, 42);
    nameBytes.copy(central, 46);
    centrals.push(central);
    offset += local.length;
  }
  const directory = Buffer.concat(centrals);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(0, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(directory.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, directory, end]);
}

function xlsxFixture() {
  const cell = (ref, value) => `<c r="${ref}" t="inlineStr"><is><t>${value}</t></is></c>`;
  const xml = `<worksheet><sheetData><row r="1">${cell("A1", "asin")}${cell("B1", "title")}</row><row r="2">${cell("A2", "B000XLSX01")}${cell("B2", "XLSX fixture")}</row></sheetData></worksheet>`;
  return zipFixture([["xl/worksheets/sheet1.xml", xml]]);
}

function multipartFixture(fields, filename, data) {
  const boundary = `----ivyea-${Math.random().toString(16).slice(2)}`;
  const chunks = [];
  for (const [name, value] of Object.entries(fields)) {
    chunks.push(Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="${name}"\r\n\r\n${value}\r\n`));
  }
  chunks.push(Buffer.concat([
    Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="file"; filename="${filename}"\r\nContent-Type: application/octet-stream\r\n\r\n`),
    Buffer.from(data),
    Buffer.from("\r\n"),
  ]));
  chunks.push(Buffer.from(`--${boundary}--\r\n`));
  return { boundary, body: Buffer.concat(chunks) };
}

function simpleSource(url, extra = {}) {
  return {
    id: "fixture-source",
    name: "Fixture Source",
    transport: "http",
    url: `${url}/mcp`,
    auth: { mode: "none" },
    ...extra,
  };
}

afterEach(async () => {
  while (servers.length) await close(servers.pop());
  while (temporaryDirectories.length) await rm(temporaryDirectories.pop(), { recursive: true, force: true });
});

test("rejects backend URLs that could hide credentials or queries", () => {
  assert.throws(() => parseBackendUrl("ftp://localhost:8001"), /http/);
  assert.throws(() => parseBackendUrl("http://user:pass@localhost:8001"), /only scheme/);
  assert.throws(() => parseBackendUrl("http://localhost:8001?token=secret"), /only scheme/);

  const backend = parseBackendUrl("http://127.0.0.1:8001/base");
  assert.equal(resolveRelayUrl({ backendUrl: backend, env: {} }), "http://127.0.0.1:8001/base/api/mcp");
  assert.equal(resolveRelayUrl({
    backendUrl: backend,
    env: { IVYEA_OPS_SHARED_MCP_URL: "https://relay.example/shared" },
  }), "https://relay.example/shared");
  assert.equal(resolveRelayUrl({
    backendUrl: backend,
    env: { IVYEA_OPS_SHARED_MCP_URL: "https://relay.example/shared?token=secret" },
  }), null);
  assert.equal(resolveRelayUrl({
    backendUrl: backend,
    env: { IVYEA_OPS_SHARED_MCP_URL: "https://relay.example/" },
  }), "https://relay.example/api/mcp");
});

test("preserves API path and query when building the sidecar URL", () => {
  const backend = parseBackendUrl("http://127.0.0.1:8001/base");
  const target = buildBackendUrl("/api/listing?asin=B0001", backend);
  assert.equal(target.toString(), "http://127.0.0.1:8001/base/api/listing?asin=B0001");
});

test("serves SKG health locally and serves a client-side route", async () => {
  const edge = createEdgeServer({ distDir: await fixtureDist(), auth: false });
  const base = await listen(edge);

  const health = await fetch(`${base}/api/health`);
  assert.equal(health.status, 200);
  assert.deepEqual(await health.json(), { status: "ok" });

  const route = await fetch(`${base}/workbench/console`);
  assert.equal(route.status, 200);
  assert.match(await route.text(), /<title>fixture<\/title>/);

  const asset = await fetch(`${base}/assets/app.js`);
  assert.equal(asset.status, 200);
  assert.equal(await asset.text(), "console.log('fixture')");
});

test("keeps an unmigrated business API at 503 without a FastAPI sidecar", async () => {
  const edge = createEdgeServer({ distDir: await fixtureDist(), auth: false });
  const base = await listen(edge);
  const response = await fetch(`${base}/api/home`);
  assert.equal(response.status, 503);
  const body = await response.json();
  assert.equal(body.runtime, "node-edge");
  assert.match(body.hint, /IVYEA_OPS_BACKEND_URL/);
});

test("matches the Python itsdangerous session format", () => {
  const token = issueSession("admin", "admin", "test-secret-auth-admin", { issuedAt: 1234567890 });
  assert.equal(
    token,
    "eyJpZCI6ImFkbWluIiwiciI6ImFkbWluIiwidCI6MTIzNDU2Nzg5MH0.SZYC0g.2AAwwnKA00xbrtqkEvpmVpDGY_c",
  );
  assert.deepEqual(decodeSession(token, "test-secret-auth-admin", 1_000_000_000), {
    id: "admin",
    r: "admin",
    t: 1234567890,
  });

  const compressedToken =
    ".eJyrVspMUbJSqhgmQElHqQjondLi1CIgs0TJytDI2MTUzNzC0qAWADHeZpI.SZYC0g.L6BD9x7gUv7_ahALn0_K3m-Vl18";
  assert.deepEqual(decodeSession(compressedToken, "test-secret-auth-admin", 1_000_000_000), {
    id: "x".repeat(200),
    r: "user",
    t: 1234567890,
  });
});

test("handles phase-one auth before the configured sidecar proxy", async () => {
  const backend = createServer((_request, response) => {
    response.writeHead(418, { "content-type": "application/json" });
    response.end(JSON.stringify({ sidecar: true }));
  });
  const backendBase = await listen(backend);
  const { base } = await authFixture({}, { backendUrl: backendBase });
  const login = await jsonRequest(base, "/api/auth/login", {
    username: "admin",
    password: "admin-password",
  });
  assert.equal(login.status, 200);
  assert.deepEqual(await login.json(), {
    username: "admin",
    role: "admin",
    permissions: [],
    position: "",
  });
});

test("serves the phase-one admin auth flow locally", async () => {
  const { base } = await authFixture();

  const unauthenticated = await fetch(`${base}/api/auth/me`);
  assert.equal(unauthenticated.status, 401);

  const login = await jsonRequest(base, "/api/auth/login", {
    username: "admin",
    password: "admin-password",
  });
  assert.equal(login.status, 200);
  assert.deepEqual(await login.json(), {
    username: "admin",
    role: "admin",
    permissions: [],
    position: "",
  });
  const cookie = cookieFrom(login);
  assert.match(cookie, /^ivyea_ops_session=/);

  const me = await fetch(`${base}/api/auth/me`, { headers: { cookie } });
  assert.equal(me.status, 200);
  assert.deepEqual(await me.json(), {
    username: "admin",
    role: "admin",
    permissions: [],
    position: "",
  });

  const verify = await fetch(`${base}/api/auth/verify`, { headers: { cookie } });
  assert.equal(verify.status, 204);

  const logout = await fetch(`${base}/api/auth/logout`, { method: "POST" });
  assert.equal(logout.status, 200);
  assert.match(logout.headers.get("set-cookie") || "", /Max-Age=0/);

  // The admin-only management API and setup wizard remain FastAPI paths.
  const adminUsers = await fetch(`${base}/api/auth/admin/users`);
  assert.equal(adminUsers.status, 503);
  const setup = await fetch(`${base}/api/setup/status`);
  assert.equal(setup.status, 503);
});

test("registers pending users and revalidates approval and suspension from SQLite", async () => {
  const { base, dataDir } = await authFixture();
  const email = "operator@example.com";
  const password = "operator-password";

  const register = await jsonRequest(base, "/api/auth/register", { email, password });
  assert.equal(register.status, 200);
  assert.deepEqual(await register.json(), {
    ok: true,
    message: "注册成功，待管理员审批后即可登录",
  });

  const pendingLogin = await jsonRequest(base, "/api/auth/login", { username: email, password });
  assert.equal(pendingLogin.status, 401);
  assert.match((await pendingLogin.json()).detail, /待管理员审批/);

  const database = new DatabaseSync(join(dataDir, "users.sqlite3"));
  database.prepare("UPDATE users SET status='active', approved_at=? WHERE email=?").run(Date.now(), email);
  database.close();

  const activeLogin = await jsonRequest(base, "/api/auth/login", { username: email, password });
  assert.equal(activeLogin.status, 200);
  const cookie = cookieFrom(activeLogin);
  const me = await fetch(`${base}/api/auth/me`, { headers: { cookie } });
  assert.equal(me.status, 200);
  assert.deepEqual(await me.json(), {
    username: email,
    role: "user",
    permissions: [],
    position: "",
  });

  const suspendedDatabase = new DatabaseSync(join(dataDir, "users.sqlite3"));
  suspendedDatabase.prepare("UPDATE users SET status='suspended' WHERE email=?").run(email);
  suspendedDatabase.close();

  const suspendedMe = await fetch(`${base}/api/auth/me`, { headers: { cookie } });
  assert.equal(suspendedMe.status, 403);
  const suspendedLogin = await jsonRequest(base, "/api/auth/login", { username: email, password });
  assert.equal(suspendedLogin.status, 401);
  assert.match((await suspendedLogin.json()).detail, /已被停用/);
});

test("rejects tampered or expired sessions, enforces origins, and throttles failures", async () => {
  const { base, auth } = await authFixture({ allowedOrigins: ["https://allowed.example"] });
  const blocked = await jsonRequest(base, "/api/auth/login", {
    username: "admin",
    password: "admin-password",
  }, { headers: { origin: "https://blocked.example" } });
  assert.equal(blocked.status, 403);

  const allowed = await jsonRequest(base, "/api/auth/login", {
    username: "admin",
    password: "admin-password",
  }, { headers: { origin: "https://allowed.example" } });
  assert.equal(allowed.status, 200);

  const issuedToken = issueSession("admin", "admin", "fixture-secret");
  const tokenParts = issuedToken.split(".");
  const signatureIndex = tokenParts.length - 1;
  tokenParts[signatureIndex] = `${tokenParts[signatureIndex].startsWith("A") ? "B" : "A"}${tokenParts[signatureIndex].slice(1)}`;
  const tamperedToken = tokenParts.join(".");
  const tampered = await fetch(`${base}/api/auth/me`, {
    headers: { cookie: `ivyea_ops_session=${tamperedToken}` },
  });
  assert.equal(tampered.status, 401);

  const expiredToken = issueSession("admin", "admin", "fixture-secret", {
    issuedAt: Math.floor(Date.now() / 1000) - SESSION_MAX_AGE_SECONDS - 2,
  });
  const expired = await fetch(`${base}/api/auth/me`, {
    headers: { cookie: `ivyea_ops_session=${expiredToken}` },
  });
  assert.equal(expired.status, 401);

  assert.ok(auth);
  const throttled = await authFixture({ adminPasswordHash: "" });
  for (let attempt = 1; attempt <= 9; attempt += 1) {
    const response = await jsonRequest(throttled.base, "/api/auth/login", {
      username: "missing@example.com",
      password: "wrong-password",
    });
    assert.equal(response.status, attempt === 9 ? 429 : 401);
  }
});

test("shares the users SQLite boundary and transaction semantics", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-sqlite-test-"));
  temporaryDirectories.push(dataDir);
  const database = openUsersDatabase({ dataDir });
  assert.equal(database.prepare("PRAGMA journal_mode").get().journal_mode, "wal");
  assert.equal(database.prepare("PRAGMA busy_timeout").get().timeout, 10_000);
  const columns = database.prepare("PRAGMA table_info(users)").all().map((row) => row.name);
  assert.deepEqual(columns, [
    "id", "email", "password_hash", "role", "status", "created_at", "approved_at", "position", "permissions",
  ]);
  transaction(database, (db) => {
    db.prepare("INSERT INTO users (email,password_hash,created_at) VALUES (?,?,?)").run(
      "sqlite-boundary@example.com", "fixture", Date.now(),
    );
  });
  assert.equal(database.prepare("SELECT COUNT(*) AS count FROM users").get().count, 1);
  database.close();
});

test("matches Python AES-GCM vectors and compatibility failure modes", async () => {
  const vectorDir = await mkdtemp(join(tmpdir(), "ivyea-ops-aes-vector-"));
  temporaryDirectories.push(vectorDir);
  await writeFile(join(vectorDir, ".master.key"), "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=");
  const known = "enc:v1:AAECAwQFBgcICQoLJHC5aLbIrnrjJuLq1oxYC-qu80GCHrQNom5cslfwAXCLPvaoQi0=";
  assert.equal(decrypt(known, { dataDir: vectorDir }), "cross-language fixture");

  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-aes-test-"));
  temporaryDirectories.push(dataDir);
  const created = masterKey({ dataDir });
  assert.equal(created.length, 32);
  const mode = (await stat(join(dataDir, ".master.key"))).mode & 0o777;
  assert.equal(mode, 0o600);
  const secret = "sk-livekey1234567890ABCDEFghijklmnop";
  const first = encrypt(secret, { dataDir });
  const second = encrypt(secret, { dataDir });
  assert.match(first, /^enc:v1:/);
  assert.notEqual(first, second);
  assert.equal(decrypt(first, { dataDir }), secret);
  assert.equal(encrypt("", { dataDir }), "");
  assert.equal(decrypt("legacy plaintext", { dataDir }), "legacy plaintext");
  assert.equal(decrypt(`${first.slice(0, -4)}AAAA`, { dataDir }), "");

  await rm(join(dataDir, ".master.key"));
  assert.equal(decrypt(first, { dataDir }), "");
  assert.notEqual(masterKey({ dataDir }).toString("hex"), created.toString("hex"));
});

test("saves encrypted settings atomically and runs the retired-slot migration once", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-settings-migration-"));
  temporaryDirectories.push(dataDir);
  await writeFile(join(dataDir, "hub_settings.json"), JSON.stringify({
    apimart_key: "old-image-key",
    apimart_base: "https://relay.example/v1",
    assistant_provider: "openrouter",
    assistant_api_key: "old-vision-key",
    assistant_vision_model: "qwen-vl",
    unknown_key: "discard me",
  }), "utf8");

  assert.equal(runSettingsMigration({ dataDir }), true);
  let settings = loadSettings({ dataDir });
  assert.deepEqual(
    [settings.image_base_url, settings.image_api_key, settings.image_model],
    ["https://relay.example/v1", "old-image-key", "gpt-image-2"],
  );
  assert.deepEqual(
    [settings.vision_provider, settings.vision_api_key, settings.vision_model],
    ["openrouter", "old-vision-key", "qwen-vl"],
  );
  let raw = readSettingsFile(dataDir);
  assert.equal(raw.models_migrated, true);
  assert.equal(raw.unknown_key, undefined);
  assert.match(raw.apimart_key, /^enc:v1:/);
  assert.match(raw.assistant_api_key, /^enc:v1:/);
  assert.match(raw.image_api_key, /^enc:v1:/);

  saveSettings({ image_api_key: "later-key", assistant_api_key: "ignored-update", unknown_key: "ignored" }, { dataDir });
  saveSettings({ image_api_key: "", vision_api_key: "" }, { dataDir });
  assert.equal(runSettingsMigration({ dataDir }), false);
  settings = loadSettings({ dataDir });
  assert.equal(settings.image_api_key, "");
  assert.equal(settings.vision_api_key, "");
  raw = readSettingsFile(dataDir);
  assert.match(raw.apimart_key, /^enc:v1:/);
  assert.equal(raw.unknown_key, undefined);
  assert.match(raw.assistant_api_key, /^enc:v1:/);
});

test("preserves the existing settings file when serialization or temp write fails", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-settings-atomic-failure-"));
  temporaryDirectories.push(dataDir);
  const path = join(dataDir, "hub_settings.json");
  const original = JSON.stringify({ setup_done: false, alert_webhook: "old-webhook" });
  await writeFile(path, original, "utf8");

  assert.throws(
    () => saveSettings({ custom_data_sources: 1n }, { dataDir }),
    (error) => error instanceof TypeError,
  );
  assert.equal(await readFile(path, "utf8"), original);
  await assert.rejects(access(`${path}.tmp`), (error) => error?.code === "ENOENT");

  await mkdir(`${path}.tmp`);
  assert.throws(
    () => saveSettings({ setup_done: true }, { dataDir }),
    (error) => error?.code === "EISDIR",
  );
  assert.equal(await readFile(path, "utf8"), original);
  assert.equal((await stat(`${path}.tmp`)).isDirectory(), true);
});

test("isolates a failed settings migration and retries on a later startup", async () => {
  const blocked = join(tmpdir(), `ivyea-ops-blocked-${Date.now()}-${Math.random()}`);
  temporaryDirectories.push(blocked);
  await writeFile(blocked, "not a directory", "utf8");
  assert.equal(runSettingsMigration({ dataDir: blocked }), false);
  await rm(blocked, { force: true });
  await mkdir(blocked);
  assert.equal(runSettingsMigration({ dataDir: blocked }), true);
  assert.equal(loadSettings({ dataDir: blocked }).models_migrated, true);
});

test("enforces admin-only settings and data-source routes while allowing connections reads", async () => {
  const { base, dataDir } = await authFixture();
  const unauthenticatedSettings = await fetch(`${base}/api/settings`);
  assert.equal(unauthenticatedSettings.status, 401);
  const unauthenticatedSources = await fetch(`${base}/api/data-sources`);
  assert.equal(unauthenticatedSources.status, 401);

  const adminLogin = await jsonRequest(base, "/api/auth/login", { username: "admin", password: "admin-password" });
  const adminCookie = cookieFrom(adminLogin);
  const email = "settings-user@example.com";
  const register = await jsonRequest(base, "/api/auth/register", { email, password: "user-password" });
  assert.equal(register.status, 200);
  const database = new DatabaseSync(join(dataDir, "users.sqlite3"));
  database.prepare("UPDATE users SET status='active', approved_at=? WHERE email=?").run(Date.now(), email);
  database.close();
  const userLogin = await jsonRequest(base, "/api/auth/login", { username: email, password: "user-password" });
  const userCookie = cookieFrom(userLogin);

  for (const path of ["/api/settings", "/api/data-sources", "/api/data-sources/configured"]) {
    const response = await fetch(`${base}${path}`, { headers: { cookie: userCookie } });
    assert.equal(response.status, 403, path);
    assert.equal((await response.json()).detail, "需要管理员权限");
  }
  const connections = await fetch(`${base}/api/connections/sources`, { headers: { cookie: userCookie } });
  assert.equal(connections.status, 200);

  const missingSettings = await fetch(`${base}/api/settings`, {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ settings: { setup_done: true } }),
  });
  assert.equal(missingSettings.status, 401);
  const userPatch = await fetch(`${base}/api/settings`, {
    method: "PATCH",
    headers: { cookie: userCookie, "content-type": "application/json" },
    body: JSON.stringify({ settings: { setup_done: true } }),
  });
  assert.equal(userPatch.status, 403);

  for (const body of [{}, { settings: null }, { settings: [] }]) {
    const invalid = await fetch(`${base}/api/settings`, {
      method: "PATCH",
      headers: { cookie: adminCookie, "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    assert.equal(invalid.status, 422);
  }
  const patch = await fetch(`${base}/api/settings`, {
    method: "PATCH",
    headers: { cookie: adminCookie, "content-type": "application/json" },
    body: JSON.stringify({ settings: { setup_done: true, unknown_key: "ignored" } }),
  });
  assert.equal(patch.status, 200);
  assert.equal((await patch.json()).settings.setup_done, true);
  const raw = readSettingsFile(dataDir);
  assert.equal(raw.setup_done, true);
  assert.equal(raw.unknown_key, undefined);
});

test("applies the same Origin guard to the local settings write", async () => {
  const { base } = await authFixture({ allowedOrigins: ["https://allowed.example"] });
  const login = await jsonRequest(base, "/api/auth/login", {
    username: "admin",
    password: "admin-password",
  }, { headers: { origin: "https://allowed.example" } });
  const cookie = cookieFrom(login);
  const missingOrigin = await fetch(`${base}/api/settings`, {
    method: "PATCH",
    headers: { cookie, "content-type": "application/json" },
    body: JSON.stringify({ settings: { setup_done: true } }),
  });
  assert.equal(missingOrigin.status, 403);
  const wrongOrigin = await fetch(`${base}/api/settings`, {
    method: "PATCH",
    headers: { cookie, origin: "https://evil.example", "content-type": "application/json" },
    body: JSON.stringify({ settings: { setup_done: true } }),
  });
  assert.equal(wrongOrigin.status, 403);
  const allowed = await fetch(`${base}/api/settings`, {
    method: "PATCH",
    headers: { cookie, origin: "https://allowed.example", "content-type": "application/json" },
    body: JSON.stringify({ settings: { setup_done: true } }),
  });
  assert.equal(allowed.status, 200);
});

test("serves local settings and data-source reads with redaction and cached state", async () => {
  const { base, dataDir } = await authFixture();
  const mcpHome = await mkdtemp(join(tmpdir(), "ivyea-ops-mcp-test-"));
  temporaryDirectories.push(mcpHome);
  const previousHome = process.env.IVYEA_HOME;
  process.env.IVYEA_HOME = mcpHome;
  try {
    const encryptedSellerKey = encrypt("encrypted-sellersprite-key", { dataDir });
    const encryptedWebhook = encrypt("encrypted-webhook", { dataDir });
    await writeFile(join(dataDir, "hub_settings.json"), JSON.stringify({
      setup_done: true,
      sorftime_key: "legacy-sorftime-key",
      sellersprite_key: encryptedSellerKey,
      alert_webhook: encryptedWebhook,
      password_hash: bcrypt.hashSync("admin-password", 4),
      custom_data_sources: JSON.stringify([
        {
          id: "fixture-market",
          name: "Fixture Market",
          enabled: true,
          transport: "http",
          url: "https://mcp.fixture.example",
          auth: { mode: "header", name: "Authorization", value: "custom-secret" },
          headers: { "X-Fixture": "header-secret" },
          surfaces: ["market", "home"],
          capabilities: {
            keyword_pipeline: { steps: [{ tool: "search" }] },
            home_keyword_pulse: { tool: "keyword-pulse" },
            home_asin_pulse: { tool: "pulse" },
          },
        },
        { id: "fixture-off", name: "Disabled", enabled: false, auth: { mode: "none" }, surfaces: ["market"] },
      ]),
    }), "utf8");
    await writeFile(join(dataDir, "connections_state.json"), JSON.stringify({
      market: {
        checked_at: "2026-12-19T00:00:00Z",
        extra: { sources: [{ key: "sorftime_key", ok: true }] },
      },
    }), "utf8");
    await writeFile(join(mcpHome, "mcp.json"), JSON.stringify({
      mcpServers: {
        sorftime: { url: "https://mcp.example/?key=must-not-return" },
        "ivyea-ops": { headers: { Authorization: "Bearer must-not-return" } },
      },
    }), "utf8");

    const unauthenticated = await fetch(`${base}/api/settings`);
    assert.equal(unauthenticated.status, 401);

    const login = await jsonRequest(base, "/api/auth/login", { username: "admin", password: "admin-password" });
    const cookie = cookieFrom(login);
    const settingsResponse = await fetch(`${base}/api/settings`, { headers: { cookie } });
    assert.equal(settingsResponse.status, 200);
    const settingsBody = await settingsResponse.json();
    assert.equal(settingsBody.settings.setup_done, true);
    assert.equal(settingsBody.settings.sorftime_key, "legacy-sorftime-key");
    assert.equal(settingsBody.settings.sellersprite_key, "encrypted-sellersprite-key");
    assert.equal(settingsBody.settings.alert_webhook, "encrypted-webhook");
    assert.equal(settingsBody.settings.password_hash, "");
    assert.ok(settingsBody.secret_keys.includes("sorftime_key"));
    assert.doesNotMatch(JSON.stringify(settingsBody), /custom-secret|header-secret/);

    const catalogResponse = await fetch(`${base}/api/connections/sources`, { headers: { cookie } });
    assert.equal(catalogResponse.status, 200);
    const catalogBody = await catalogResponse.json();
    assert.deepEqual(catalogBody.checking, []);
    const sorftime = catalogBody.items.find((item) => item.id === "sorftime");
    assert.deepEqual({ configured: sorftime.configured, status: sorftime.status, agent: sorftime.agent }, {
      configured: true,
      status: "ok",
      agent: { ivyea: "direct:sorftime", others: "relay" },
    });
    const fixture = catalogBody.items.find((item) => item.id === "custom:fixture-market");
    assert.equal(fixture.status, "set");
    assert.deepEqual(fixture.agent, { ivyea: "relay", others: "relay" });
    assert.doesNotMatch(JSON.stringify(catalogBody), /custom-secret|header-secret|must-not-return/);

    const sourcesResponse = await fetch(`${base}/api/data-sources`, { headers: { cookie } });
    assert.equal(sourcesResponse.status, 200);
    const sourcesBody = await sourcesResponse.json();
    const source = sourcesBody.sources.find((item) => item.id === "fixture-market");
    assert.equal(source.auth.value, "");
    assert.equal(source.auth.value_set, true);
    assert.deepEqual(source.headers, { "X-Fixture": "" });
    assert.deepEqual(source.headers_set, ["X-Fixture"]);
    assert.deepEqual(sourcesBody.surfaces, ["home", "market", "playbook"]);

    const configured = await fetch(`${base}/api/data-sources/configured?surface=market`, { headers: { cookie } });
    assert.equal(configured.status, 200);
    const configuredBody = await configured.json();
    assert.deepEqual(configuredBody.sources, [
      { id: "sorftime", label: "Sorftime", modes: ["keyword", "asin"] },
      { id: "sellersprite", label: "卖家精灵", modes: ["keyword", "asin"] },
      { id: "custom:fixture-market", label: "Fixture Market", modes: ["keyword", "asin"] },
    ]);
    const invalidSurface = await fetch(`${base}/api/data-sources/configured?surface=unknown`, { headers: { cookie } });
    assert.equal(invalidSurface.status, 400);
    assert.equal((await invalidSurface.json()).detail, "surface 只能是 market / playbook / home");

    assert.equal(getSetting("sorftime_key", { dataDir, env: { SORFTIME_KEY: "fallback" } }), "legacy-sorftime-key");
    const emptyDir = await mkdtemp(join(tmpdir(), "ivyea-ops-config-test-"));
    temporaryDirectories.push(emptyDir);
    assert.equal(getSetting("sorftime_key", { dataDir: emptyDir, env: { SORFTIME_KEY: "env-fallback" } }), "env-fallback");
    assert.equal(listDataSources({ dataDir: emptyDir }).sources.length, 0);
    assert.deepEqual(catalog({ dataDir: emptyDir }).map((item) => item.id), ["sorftime", "sellersprite", "sif", "lingxing", "amazon"]);
  } finally {
    if (previousHome === undefined) delete process.env.IVYEA_HOME;
    else process.env.IVYEA_HOME = previousHome;
  }
});

test("owns settings and custom-source probes locally while keeping unmigrated actions on FastAPI", async () => {
  const backend = createServer((request, response) => {
    response.writeHead(418, { "content-type": "application/json" });
    response.end(JSON.stringify({ sidecar: true, method: request.method, url: request.url }));
  });
  const backendBase = await listen(backend);
  const { base, dataDir } = await authFixture({}, { backendUrl: backendBase });
  const login = await jsonRequest(base, "/api/auth/login", { username: "admin", password: "admin-password" });
  const cookie = cookieFrom(login);
  const patch = await fetch(`${base}/api/settings`, {
    method: "PATCH",
    headers: { cookie, "content-type": "application/json" },
    body: JSON.stringify({ settings: { setup_done: true } }),
  });
  assert.equal(patch.status, 200);
  assert.equal((await patch.json()).settings.setup_done, true);
  assert.equal(JSON.parse(await readFile(join(dataDir, "hub_settings.json"), "utf8")).setup_done, true);
  const probe = await fetch(`${base}/api/data-sources/probe`, {
    method: "POST",
    headers: { cookie, "content-type": "application/json" },
    body: JSON.stringify({ source: {
      id: "fixture-probe", url: "http://127.0.0.1:1/mcp", auth: { mode: "none" },
    } }),
  });
  assert.equal(probe.status, 200);
  assert.equal((await probe.json()).ok, false);
  const autoconfig = await fetch(`${base}/api/data-sources/autoconfig`, {
    method: "POST",
    headers: { cookie, "content-type": "application/json" },
    body: JSON.stringify({ source: {} }),
  });
  assert.equal(autoconfig.status, 418);
  assert.deepEqual(await autoconfig.json(), { sidecar: true, method: "POST", url: "/api/data-sources/autoconfig" });
});

test("delegates managed relay changes to the sidecar by default", async () => {
  const mcpHome = await mkdtemp(join(tmpdir(), "ivyea-ops-relay-home-"));
  temporaryDirectories.push(mcpHome);
  const previousHome = process.env.IVYEA_HOME;
  process.env.IVYEA_HOME = mcpHome;
  try {
    const backend = createServer((request, response) => {
      response.writeHead(200, { "content-type": "application/json" });
      response.end(JSON.stringify({ jsonrpc: "2.0", id: 1, result: {} }));
    });
    const backendBase = await listen(backend);
    const { base, dataDir } = await authFixture({}, { backendUrl: backendBase });
    const cookie = await adminCookie(base);
    const source = simpleSource("http://127.0.0.1:1", {
      auth: { mode: "none" },
      capabilities: { home_asin_pulse: { tool: "pulse" } },
    });

    const saved = await jsonRequest(base, "/api/data-sources", { source }, { headers: { cookie } });
    assert.equal(saved.status, 200);
    const savedBody = await saved.json();
    assert.doesNotMatch(JSON.stringify(savedBody), /ivmcp_|Bearer|Authorization/);

    assert.equal(savedBody.side_effects.status, "sidecar_required");
    assert.equal(savedBody.side_effects.actions[0].boundary, "fastapi_sidecar");
    await assert.rejects(access(join(mcpHome, "mcp.json")), (error) => error?.code === "ENOENT");
    await assert.rejects(access(join(dataDir, "shared_layer_tokens.json")), (error) => error?.code === "ENOENT");
    await assert.rejects(access(join(dataDir, "mcp_tokens.sqlite3")), (error) => error?.code === "ENOENT");

    const deleted = await fetch(`${base}/api/data-sources/fixture-source`, { method: "DELETE", headers: { cookie } });
    assert.equal(deleted.status, 200);
    const deletedBody = await deleted.json();
    assert.equal(deletedBody.ok, true);
    assert.equal(deletedBody.side_effects.status, "sidecar_required");
  } finally {
    if (previousHome === undefined) delete process.env.IVYEA_HOME;
    else process.env.IVYEA_HOME = previousHome;
  }
});

test("fails closed for relay setup without a sidecar and preserves user-owned names", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-relay-no-sidecar-"));
  const mcpHome = await mkdtemp(join(tmpdir(), "ivyea-ops-relay-user-home-"));
  temporaryDirectories.push(dataDir, mcpHome);
  const previousHome = process.env.IVYEA_HOME;
  process.env.IVYEA_HOME = mcpHome;
  try {
    saveSettings({ custom_data_sources: JSON.stringify([{ id: "fixture-source", enabled: true, auth: { mode: "none" } }]) }, { dataDir });
    assert.deepEqual(syncRelay({ dataDir, relayUrl: null }), { changed: false, reason: "sidecar-unavailable" });
    await assert.rejects(access(join(mcpHome, "mcp.json")), (error) => error?.code === "ENOENT");
    await assert.rejects(access(join(dataDir, "shared_layer_tokens.json")), (error) => error?.code === "ENOENT");
    await assert.rejects(access(join(dataDir, "mcp_tokens.sqlite3")), (error) => error?.code === "ENOENT");

    const userConfig = { mcpServers: { "ivyea-ops": {
      transport: "http", url: "https://user-owned.example/api/mcp", headers: { Authorization: "Bearer user-owned" },
    } } };
    await writeFile(join(mcpHome, "mcp.json"), JSON.stringify(userConfig), "utf8");
    assert.deepEqual(syncRelay({ dataDir, relayUrl: "https://sidecar.example/api/mcp" }), {
      changed: false, reason: "user-owned",
    });
    assert.deepEqual(JSON.parse(await readFile(join(mcpHome, "mcp.json"))), userConfig);
  } finally {
    if (previousHome === undefined) delete process.env.IVYEA_HOME;
    else process.env.IVYEA_HOME = previousHome;
  }
});

test("fails closed when the existing MCP config is malformed", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-relay-invalid-config-"));
  const mcpHome = await mkdtemp(join(tmpdir(), "ivyea-ops-relay-invalid-home-"));
  temporaryDirectories.push(dataDir, mcpHome);
  const previousHome = process.env.IVYEA_HOME;
  process.env.IVYEA_HOME = mcpHome;
  try {
    saveSettings({ custom_data_sources: JSON.stringify([{ id: "fixture-source", enabled: true }]) }, { dataDir });
    const relayPath = join(mcpHome, "mcp.json");
    await writeFile(relayPath, "{not-json", "utf8");
    assert.throws(
      () => syncRelay({ dataDir, relayUrl: "https://sidecar.example/api/mcp" }),
      /无法解析/,
    );
    assert.equal(await readFile(relayPath, "utf8"), "{not-json");
    await assert.rejects(access(join(dataDir, "shared_layer_tokens.json")), (error) => error?.code === "ENOENT");
  } finally {
    if (previousHome === undefined) delete process.env.IVYEA_HOME;
    else process.env.IVYEA_HOME = previousHome;
  }
});

test("keeps settings relay side effects explicit and sidecar-owned", async () => {
  const mcpHome = await mkdtemp(join(tmpdir(), "ivyea-ops-settings-relay-home-"));
  temporaryDirectories.push(mcpHome);
  const previousHome = process.env.IVYEA_HOME;
  process.env.IVYEA_HOME = mcpHome;
  try {
    const backend = createServer((request, response) => {
      response.writeHead(200, { "content-type": "application/json" });
      response.end(JSON.stringify({ jsonrpc: "2.0", id: 1, result: {} }));
    });
    const backendBase = await listen(backend);
    const { base, dataDir } = await authFixture({}, { backendUrl: backendBase });
    saveSettings({ custom_data_sources: JSON.stringify([{ id: "settings-source", enabled: true, auth: { mode: "none" } }]) }, { dataDir });
    const cookie = await adminCookie(base);
    const patch = await jsonRequest(base, "/api/settings", { settings: { setup_done: true } }, { method: "PATCH", headers: { cookie } });
    assert.equal(patch.status, 200);
    const patchBody = await patch.json();
    assert.doesNotMatch(JSON.stringify(patchBody), /ivmcp_|Bearer/);
    assert.equal(patchBody.settings_saved, true);
    assert.equal(patchBody.side_effects.status, "noop");
    await assert.rejects(access(join(mcpHome, "mcp.json")), (error) => error?.code === "ENOENT");
  } finally {
    if (previousHome === undefined) delete process.env.IVYEA_HOME;
    else process.env.IVYEA_HOME = previousHome;
  }
});

test("guards custom data-source writes with authentication and administrator role", async () => {
  const fixture = await mcpFixture();
  const { base } = await authFixture();
  const source = simpleSource(fixture.base, {
    capabilities: { home_asin_pulse: { tool: "pulse" } },
  });
  const requests = [
    () => jsonRequest(base, "/api/data-sources", { source }),
    () => jsonRequest(base, "/api/data-sources/probe", { source }),
    () => jsonRequest(base, "/api/data-sources/test", { source, capability: "home_asin_pulse", query: "B000FIXTURE" }),
    () => fetch(`${base}/api/data-sources/fixture-source`, { method: "DELETE" }),
  ];
  for (const makeRequest of requests) {
    const response = await makeRequest();
    assert.equal(response.status, 401);
    await response.arrayBuffer();
  }
});

test("rejects ordinary users on every custom data-source write route", async () => {
  const fixture = await mcpFixture();
  const { base, dataDir } = await authFixture();
  const email = "data-source-user@example.com";
  const register = await jsonRequest(base, "/api/auth/register", { email, password: "user-password" });
  assert.equal(register.status, 200);
  const database = new DatabaseSync(join(dataDir, "users.sqlite3"));
  database.prepare("UPDATE users SET status='active', approved_at=? WHERE email=?").run(Date.now(), email);
  database.close();
  const login = await jsonRequest(base, "/api/auth/login", { username: email, password: "user-password" });
  const cookie = cookieFrom(login);
  const source = simpleSource(fixture.base, { capabilities: { home_asin_pulse: { tool: "pulse" } } });
  const requests = [
    () => jsonRequest(base, "/api/data-sources", { source }, { headers: { cookie } }),
    () => jsonRequest(base, "/api/data-sources/probe", { source }, { headers: { cookie } }),
    () => jsonRequest(base, "/api/data-sources/test", { source, capability: "home_asin_pulse", query: "B000FIXTURE" }, { headers: { cookie } }),
    () => fetch(`${base}/api/data-sources/fixture-source`, { method: "DELETE", headers: { cookie } }),
  ];
  for (const makeRequest of requests) {
    const response = await makeRequest();
    assert.equal(response.status, 403);
    assert.equal((await response.json()).detail, "需要管理员权限");
  }
});

test("enforces the Origin allow-list before custom data-source writes", async () => {
  const { base } = await authFixture({ allowedOrigins: ["https://allowed.example"] });
  const cookie = await adminCookie(base, { origin: "https://allowed.example" });
  const source = simpleSource("http://127.0.0.1:1");
  const missing = await jsonRequest(base, "/api/data-sources", { source }, { headers: { cookie } });
  assert.equal(missing.status, 403);
  assert.equal((await missing.json()).detail, "origin not allowed");
  const wrong = await jsonRequest(base, "/api/data-sources", { source }, { headers: { cookie, origin: "https://evil.example" } });
  assert.equal(wrong.status, 403);
  assert.equal((await wrong.json()).detail, "origin not allowed");
  const allowed = await jsonRequest(base, "/api/data-sources", { source }, { headers: { cookie, origin: "https://allowed.example" } });
  assert.equal(allowed.status, 200);
});

test("persists custom sources atomically with encrypted credentials and restores blank updates", async () => {
  const fixture = await mcpFixture();
  const { base, dataDir } = await authFixture();
  const cookie = await adminCookie(base);
  const source = {
    id: "custom:fixture-source",
    name: "Fixture Source",
    transport: "http",
    url: `${fixture.base}/mcp`,
    auth: { mode: "header", name: "X-Api-Key", value: "first-secret" },
    headers: { "X-Trace": "first-header" },
    surfaces: ["playbook"],
    capabilities: {
      home_asin_pulse: { tool: "pulse", fields: { title: "title", price: { path: "price", type: "number" } } },
      ignored_capability: { tool: "ignored" },
    },
    timeout: 2,
  };
  const saved = await jsonRequest(base, "/api/data-sources", { source }, { headers: { cookie } });
  assert.equal(saved.status, 200);
  const savedBody = await saved.json();
  assert.equal(savedBody.source.id, "fixture-source");
  assert.equal(savedBody.source.auth.value, "");
  assert.equal(savedBody.source.auth.value_set, true);
  assert.deepEqual(savedBody.source.headers, { "X-Trace": "" });
  assert.deepEqual(savedBody.source.headers_set, ["X-Trace"]);
  assert.deepEqual(savedBody.source.surfaces, ["home"]);

  const raw = JSON.parse(await readFile(join(dataDir, "hub_settings.json"), "utf8"));
  const rawSources = JSON.parse(raw.custom_data_sources);
  assert.equal(rawSources.length, 1);
  assert.match(rawSources[0].auth.value, /^enc:v1:/);
  assert.match(rawSources[0].headers["X-Trace"], /^enc:v1:/);
  assert.doesNotMatch(JSON.stringify(raw), /first-secret|first-header/);
  assert.equal((await stat(join(dataDir, ".master.key"))).mode & 0o777, 0o600);
  assert.equal(decrypt(rawSources[0].auth.value, { dataDir }), "first-secret");
  assert.equal(decrypt(rawSources[0].headers["X-Trace"], { dataDir }), "first-header");

  const listed = await fetch(`${base}/api/data-sources`, { headers: { cookie } });
  assert.equal(listed.status, 200);
  const listedSource = (await listed.json()).sources[0];
  assert.equal(listedSource.auth.value, "");
  assert.equal(listedSource.auth.value_set, true);
  assert.deepEqual(listedSource.headers, { "X-Trace": "" });

  const updated = await jsonRequest(base, "/api/data-sources", {
    source: {
      ...source,
      name: "Fixture Source Updated",
      auth: { mode: "header", name: "X-Api-Key", value: "" },
      headers: { "X-Trace": "" },
      capabilities: { home_asin_pulse: { tool: "pulse" } },
      surfaces: ["market", "playbook"],
    },
  }, { headers: { cookie } });
  assert.equal(updated.status, 200);
  const updatedBody = await updated.json();
  assert.equal(updatedBody.source.name, "Fixture Source Updated");
  assert.equal(updatedBody.source.auth.value_set, true);
  const updatedRaw = JSON.parse(await readFile(join(dataDir, "hub_settings.json"), "utf8"));
  const updatedSource = JSON.parse(updatedRaw.custom_data_sources)[0];
  assert.equal(decrypt(updatedSource.auth.value, { dataDir }), "first-secret");
  assert.equal(decrypt(updatedSource.headers["X-Trace"], { dataDir }), "first-header");

  const deleted = await fetch(`${base}/api/data-sources/${encodeURIComponent("custom:fixture-source")}`, { method: "DELETE", headers: { cookie } });
  assert.equal(deleted.status, 200);
  const deletedBody = await deleted.json();
  assert.equal(deletedBody.ok, true);
  assert.equal(deletedBody.side_effects.status, "sidecar_required");
  const missing = await fetch(`${base}/api/data-sources/fixture-source`, { method: "DELETE", headers: { cookie } });
  assert.equal(missing.status, 404);
  assert.equal((await missing.json()).detail, "该数据源不存在");
});

test("probes local MCP fixtures with JSON, SSE, query, and header auth", async () => {
  const queryFixture = await mcpFixture();
  const headerFixture = await mcpFixture();
  const failingFixture = await mcpFixture({ listError: "fixture list failed" });
  const { base } = await authFixture();
  const cookie = await adminCookie(base);
  const queryProbe = await jsonRequest(base, "/api/data-sources/probe", {
    source: simpleSource(queryFixture.base, { auth: { mode: "query", name: "key", value: "query-secret" } }),
  }, { headers: { cookie } });
  assert.equal(queryProbe.status, 200);
  const queryBody = await queryProbe.json();
  assert.equal(queryBody.ok, true);
  assert.equal(queryBody.count, 2);
  assert.deepEqual(queryBody.tools[0], { name: "pulse", description: "fixture pulse", params: ["asin", "marketplace"], required: ["asin"] });
  assert.equal(queryFixture.calls.every((call) => call.url.searchParams.get("key") === "query-secret"), true);
  assert.match(queryBody.note, /能列出工具不代表密钥有效/);

  const headerProbe = await jsonRequest(base, "/api/data-sources/probe", {
    source: simpleSource(headerFixture.base, { auth: { mode: "header", name: "X-Api-Key", value: "header-secret" } }),
  }, { headers: { cookie } });
  assert.equal(headerProbe.status, 200);
  assert.equal((await headerProbe.json()).ok, true);
  assert.equal(headerFixture.calls.every((call) => call.headers["x-api-key"] === "header-secret"), true);

  const failedProbe = await jsonRequest(base, "/api/data-sources/probe", {
    source: simpleSource(failingFixture.base),
  }, { headers: { cookie } });
  assert.equal(failedProbe.status, 200);
  const failedBody = await failedProbe.json();
  assert.equal(failedBody.ok, false);
  assert.equal(failedBody.count, 0);
  assert.deepEqual(failedBody.tools, []);
  assert.match(failedBody.error, /服务器返回错误/);
});

test("tests configured capabilities and returns business failures without 500", async () => {
  const fixture = await mcpFixture();
  const toolError = await mcpFixture({ toolError: true });
  const codeError = await mcpFixture({ toolCodeError: true });
  const textError = await mcpFixture({ toolTextError: true });
  const { base } = await authFixture();
  const cookie = await adminCookie(base);
  const source = simpleSource(fixture.base, {
    capabilities: {
      home_asin_pulse: {
        tool: "pulse",
        args: { asin: "{asin}", marketplace: "{marketplace}" },
        fields: {
          title: "title",
          brand: "brand",
          price: { path: "price", type: "number" },
          bsr: { path: "bsr", type: "number" },
          rating: { path: "rating", type: "number" },
          review_count: { path: "review_count", type: "number" },
        },
      },
    },
  });
  const success = await jsonRequest(base, "/api/data-sources/test", {
    source, capability: "home_asin_pulse", query: "B000FIXTURE", marketplace: "US",
  }, { headers: { cookie } });
  assert.equal(success.status, 200);
  const successBody = await success.json();
  assert.equal(successBody.ok, true);
  assert.deepEqual(successBody.errors, []);
  assert.equal(successBody.result.title, "Fixture product");
  assert.equal(successBody.result.price, 19.99);
  assert.ok(successBody.filled_fields > 3);

  for (const [server, expected] of [[toolError, /fixture tool failed/], [codeError, /fixture code failed/], [textError, /Please specify/]]) {
    const response = await jsonRequest(base, "/api/data-sources/test", {
      source: { ...source, url: `${server.base}/mcp` }, capability: "home_asin_pulse", query: "B000FIXTURE",
    }, { headers: { cookie } });
    assert.equal(response.status, 200);
    const body = await response.json();
    assert.equal(body.ok, false);
    assert.equal(body.result, null);
    assert.equal(body.errors.length, 1);
    assert.match(body.errors[0], expected);
  }

  const unknown = await jsonRequest(base, "/api/data-sources/test", {
    source, capability: "not-a-capability", query: "B000FIXTURE",
  }, { headers: { cookie } });
  assert.equal(unknown.status, 400);
  assert.match((await unknown.json()).detail, /未知能力/);
  const notConfigured = await jsonRequest(base, "/api/data-sources/test", {
    source: simpleSource(fixture.base), capability: "home_asin_pulse", query: "B000FIXTURE",
  }, { headers: { cookie } });
  assert.equal(notConfigured.status, 400);
  assert.match((await notConfigured.json()).detail, /没有配置/);
  const emptyQuery = await jsonRequest(base, "/api/data-sources/test", {
    source, capability: "home_asin_pulse", query: "   ", marketplace: "US",
  }, { headers: { cookie } });
  assert.equal(emptyQuery.status, 400);
  assert.equal((await emptyQuery.json()).detail, "请填一个用于试跑的关键词或 ASIN");
});

test("forwards autoconfig and remap bodies and response shapes to the FastAPI sidecar", async () => {
  const seen = [];
  const backend = createServer((request, response) => {
    const chunks = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => {
      const body = JSON.parse(Buffer.concat(chunks).toString("utf8"));
      seen.push({ url: request.url, method: request.method, body, cookie: request.headers.cookie || "" });
      const payload = request.url === "/api/data-sources/autoconfig"
        ? { source: { id: "fixture-source", auth: { value: "", value_set: true } }, report: { ok: true, tools: 1, capabilities: [], surfaces: [] } }
        : { ok: true, spec: { tool: "pulse", fields: { title: "title" } }, matched: 1, missing: [], error: null };
      response.writeHead(200, { "content-type": "application/json" });
      response.end(JSON.stringify(payload));
    });
  });
  const backendBase = await listen(backend);
  const { base } = await authFixture({}, { backendUrl: backendBase });
  const cookie = await adminCookie(base);
  const autoconfigBody = {
    source: { id: "fixture-source", url: "http://127.0.0.1:1/mcp", auth: { mode: "header", name: "X-Key", value: "secret" } },
    sample_keyword: "fixture keyword", sample_asin: "B000FIXTURE", marketplace: "US",
  };
  const remapBody = {
    source: autoconfigBody.source, capability: "home_asin_pulse", tool: "pulse",
    sample_keyword: "fixture keyword", sample_asin: "B000FIXTURE", marketplace: "US",
  };
  const autoconfig = await jsonRequest(base, "/api/data-sources/autoconfig", autoconfigBody, { headers: { cookie } });
  assert.equal(autoconfig.status, 200);
  assert.deepEqual(await autoconfig.json(), {
    source: { id: "fixture-source", auth: { value: "", value_set: true } },
    report: { ok: true, tools: 1, capabilities: [], surfaces: [] },
  });
  const remap = await jsonRequest(base, "/api/data-sources/remap", remapBody, { headers: { cookie } });
  assert.equal(remap.status, 200);
  assert.deepEqual(await remap.json(), {
    ok: true, spec: { tool: "pulse", fields: { title: "title" } }, matched: 1, missing: [], error: null,
  });
  assert.deepEqual(seen.map((item) => ({ url: item.url, method: item.method, body: item.body })), [
    { url: "/api/data-sources/autoconfig", method: "POST", body: autoconfigBody },
    { url: "/api/data-sources/remap", method: "POST", body: remapBody },
  ]);
  assert.ok(seen.every((item) => item.cookie.includes("ivyea_ops_session=")));
});

test("keeps autoconfig and remap as explicit no-sidecar diagnostics", async () => {
  const { base } = await authFixture();
  const cookie = await adminCookie(base);
  for (const [path, body] of [
    ["/api/data-sources/autoconfig", { source: {} }],
    ["/api/data-sources/remap", { source: {}, capability: "home_asin_pulse", tool: "pulse" }],
  ]) {
    const response = await jsonRequest(base, path, body, { headers: { cookie } });
    assert.equal(response.status, 503, path);
    const payload = await response.json();
    assert.equal(payload.runtime, "node-edge");
    assert.match(payload.hint, /IVYEA_OPS_BACKEND_URL/);
  }
});

test("keeps OAuth origin, state, token redaction, and callback XSS boundaries", async () => {
  const oauthUrl = "https://oauth.fixture.example/mcp";
  const { base, dataDir } = await authFixture();
  const cookie = await adminCookie(base);
  const invalidOrigin = await jsonRequest(base, "/api/data-sources/oauth/start", {
    url: oauthUrl, origin: "https://ops.example/path",
  }, { headers: { cookie } });
  assert.equal(invalidOrigin.status, 400);
  assert.match((await invalidOrigin.json()).detail, /回调地址/);

  const xss = await fetch(`${base}/api/data-sources/oauth/callback?error=access_denied&error_description=${encodeURIComponent('</div><script>alert("x")</script>&evil')}`, { headers: { cookie } });
  assert.equal(xss.status, 400);
  const xssHtml = await xss.text();
  assert.match(xssHtml, /&lt;\/div&gt;&lt;script&gt;alert/);
  assert.doesNotMatch(xssHtml, /<script>alert/);
  assert.match(xssHtml, /\\u003c\/div\\u003e/);
  assert.match(xssHtml, /postMessage/);
  assert.match(xssHtml, /location.origin/);

  const originalFetch = globalThis.fetch;
  const fetchCalls = [];
  const jsonResponse = (body, status = 200, headers = {}) => new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
  globalThis.fetch = async (input, options = {}) => {
    const url = String(input);
    const method = options.method || "GET";
    if (url.startsWith(base)) return originalFetch(input, options);
    fetchCalls.push({ url, method, body: options.body || "" });
    if (url === oauthUrl && method === "POST") {
      return new Response("", { status: 401, headers: { "www-authenticate": 'Bearer resource_metadata="https://oauth.fixture.example/resource"' } });
    }
    if (url === "https://oauth.fixture.example/resource" && method === "GET") {
      return jsonResponse({ resource: oauthUrl, authorization_servers: ["https://auth.fixture.example"], scopes_supported: ["mcp"] });
    }
    if (url === "https://auth.fixture.example/.well-known/oauth-authorization-server" && method === "GET") {
      return jsonResponse({
        authorization_endpoint: "https://auth.fixture.example/authorize",
        token_endpoint: "https://auth.fixture.example/token",
        registration_endpoint: "https://auth.fixture.example/register",
        code_challenge_methods_supported: ["S256"],
      });
    }
    if (url === "https://auth.fixture.example/register" && method === "POST") {
      return jsonResponse({ client_id: "fixture-client", client_secret: "fixture-client-secret", token_endpoint_auth_method: "none" }, 201);
    }
    if (url === "https://auth.fixture.example/token" && method === "POST") {
      return jsonResponse({ access_token: "fixture-access-token", refresh_token: "fixture-refresh-token", expires_in: 3600, scope: "mcp" });
    }
    throw new Error(`unexpected OAuth fixture request: ${method} ${url}`);
  };
  try {
    const beforePending = pendingCount();
    const firstStart = await jsonRequest(base, "/api/data-sources/oauth/start", { url: oauthUrl, origin: "https://ops.example" }, { headers: { cookie } });
    const firstStartText = await firstStart.text();
    assert.equal(firstStart.status, 200, firstStartText);
    const firstBody = JSON.parse(firstStartText);
    assert.match(firstBody.authorize_url, /^https:\/\/auth\.fixture\.example\/authorize\\?/);
    assert.equal(new URL(firstBody.authorize_url).searchParams.get("code_challenge_method"), "S256");
    assert.equal(pendingCount(), beforePending + 1);
    await assert.rejects(() => oauthFinish(firstBody.state, "fixture-code", "different-user", { dataDir }), /当前用户/);
    assert.equal(pendingCount(), beforePending);

    const started = await jsonRequest(base, "/api/data-sources/oauth/start", { url: oauthUrl, origin: "https://ops.example" }, { headers: { cookie } });
    assert.equal(started.status, 200);
    const startBody = await started.json();
    assert.equal(pendingCount(), beforePending + 1);
    assert.equal(fetchCalls.filter((call) => call.url.endsWith("/register")).length, 1);

    const callback = await fetch(`${base}/api/data-sources/oauth/callback?state=${encodeURIComponent(startBody.state)}&code=fixture-code`, { headers: { cookie } });
    assert.equal(callback.status, 200);
    assert.match(await callback.text(), /已经连上了/);
    assert.equal(pendingCount(), beforePending);

    const oauthRaw = await readFile(join(dataDir, "mcp_oauth.json"), "utf8");
    assert.doesNotMatch(oauthRaw, /fixture-access-token|fixture-refresh-token|fixture-client-secret/);
    assert.equal((await stat(join(dataDir, "mcp_oauth.json"))).mode & 0o777, 0o600);
    const status = await fetch(`${base}/api/data-sources/oauth/status?url=${encodeURIComponent(oauthUrl)}`, { headers: { cookie } });
    assert.equal(status.status, 200);
    const statusBody = await status.json();
    assert.equal(statusBody.connected, true);
    assert.equal(statusBody.can_refresh, true);
    assert.equal(statusBody.access_token, undefined);
    const logout = await jsonRequest(base, "/api/data-sources/oauth/logout", { url: oauthUrl, origin: "https://ops.example" }, { headers: { cookie } });
    assert.equal(logout.status, 200);
    assert.deepEqual(await logout.json(), { ok: true });
    const secondStatus = await fetch(`${base}/api/data-sources/oauth/status?url=${encodeURIComponent(oauthUrl)}`, { headers: { cookie } });
    assert.equal((await secondStatus.json()).connected, false);
    const reused = await fetch(`${base}/api/data-sources/oauth/callback?state=${encodeURIComponent(startBody.state)}&code=fixture-code`, { headers: { cookie } });
    assert.equal(reused.status, 400);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("rejects business WebSocket traffic without a FastAPI sidecar", async () => {
  const edge = createEdgeServer({ distDir: await fixtureDist(), auth: false });
  const edgeBase = await listen(edge);
  const target = new URL(edgeBase);
  const response = await new Promise((resolve, reject) => {
    const socket = netConnect(Number(target.port), target.hostname);
    let data = "";
    socket.once("error", reject);
    socket.once("connect", () => {
      socket.write(
        "GET /api/agents/ws HTTP/1.1\r\n" +
          `Host: ${target.host}\r\n` +
          "Connection: Upgrade\r\n" +
          "Upgrade: websocket\r\n\r\n",
      );
    });
    socket.on("data", (chunk) => {
      data += chunk.toString();
      if (data.includes("\r\n\r\n")) {
        socket.destroy();
        resolve(data);
      }
    });
  });
  assert.match(response, /^HTTP\/1\.1 503 Service Unavailable/m);
});

test("proxies WebSocket upgrades to the FastAPI sidecar", async () => {
  const backend = createServer();
  let backendPath = "";
  let backendSocket;
  backend.on("upgrade", (request, socket) => {
    backendPath = request.url;
    backendSocket = socket;
    socket.write("HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n");
  });
  const backendBase = await listen(backend);
  const edge = createEdgeServer({ distDir: await fixtureDist(), backendUrl: backendBase, auth: false });
  const edgeBase = await listen(edge);
  const edgeUrl = new URL(edgeBase);
  const socket = await new Promise((resolve, reject) => {
    const client = netConnect(Number(edgeUrl.port), edgeUrl.hostname, () => resolve(client));
    client.once("error", reject);
  });
  const handshake = new Promise((resolve, reject) => {
    let data = "";
    socket.on("data", (chunk) => {
      data += chunk.toString();
      if (data.includes("\r\n\r\n")) resolve(data);
    });
    socket.once("error", reject);
  });
  socket.write(
    "GET /api/agents/ws?session=fixture HTTP/1.1\r\n" +
      `Host: ${edgeUrl.host}\r\n` +
      "Connection: Upgrade\r\n" +
      "Upgrade: websocket\r\n" +
      "Sec-WebSocket-Version: 13\r\n" +
      "Sec-WebSocket-Key: Zml4dHVyZS1rZXk=\r\n\r\n",
  );
  const response = await handshake;
  assert.match(response, /^HTTP\/1\.1 101 Switching Protocols/m);
  assert.equal(backendPath, "/api/agents/ws?session=fixture");
  backendSocket.destroy();
  socket.destroy();
});

test("proxies method, query, body, and cookies to the FastAPI sidecar", async () => {
  const backend = createServer((request, response) => {
    const chunks = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => {
      response.writeHead(201, { "content-type": "application/json", "x-sidecar": "fixture" });
      response.end(
        JSON.stringify({
          method: request.method,
          url: request.url,
          body: Buffer.concat(chunks).toString(),
          cookie: request.headers.cookie,
        }),
      );
    });
  });
  const backendBase = await listen(backend);
  const edge = createEdgeServer({ distDir: await fixtureDist(), backendUrl: backendBase, auth: false });
  const edgeBase = await listen(edge);

  const response = await fetch(`${edgeBase}/api/echo?source=test`, {
    method: "POST",
    headers: { cookie: "ivyea_ops_session=fixture" },
    body: "read-only fixture payload",
  });
  assert.equal(response.status, 201);
  assert.equal(response.headers.get("x-sidecar"), "fixture");
  assert.deepEqual(await response.json(), {
    method: "POST",
    url: "/api/echo?source=test",
    body: "read-only fixture payload",
    cookie: "ivyea_ops_session=fixture",
  });
});

test("resolves DeepSeek and OpenAI-compatible provider configuration without exposing credentials", () => {
  const deepseek = resolveProviderConfig({ env: {
    IVYEA_AGENT_PROVIDER: "deepseek", DEEPSEEK_API_KEY: "deepseek-secret", IVYEA_AGENT_EXTERNAL_ENABLED: "1",
  } });
  assert.deepEqual({ provider: deepseek.provider, model: deepseek.model, base_url: deepseek.base_url, available: deepseek.available }, {
    provider: "deepseek", model: "deepseek-chat", base_url: "https://api.deepseek.com/v1", available: true,
  });
  const compatible = resolveProviderConfig({ env: {
    IVYEA_AGENT_PROVIDER: "openai-compatible", IVYEA_AGENT_MODEL: "fixture-model",
    IVYEA_AGENT_API_KEY: "compatible-secret", IVYEA_AGENT_BASE_URL: "https://llm.example.test/v1", IVYEA_AGENT_EXTERNAL_ENABLED: "1",
  } });
  assert.equal(compatible.provider, "openai-compatible");
  assert.equal(compatible.base_url, "https://llm.example.test/v1");
  assert.equal(compatible.model, "fixture-model");
  assert.equal(compatible.available, true);
});

test("keeps external providers disabled and avoids fetch until explicitly enabled", async () => {
  let fetchCalls = 0;
  const provider = new ChatCompletionsProvider({
    settings: {
      ivyea_agent_provider: "deepseek",
      ivyea_agent_api_key: "fixture-secret",
      ivyea_agent_external_enabled: false,
    },
    fetchImpl: async () => {
      fetchCalls += 1;
      throw new Error("external fetch must stay disabled");
    },
  });
  const health = provider.health();
  assert.equal(health.available, false);
  assert.equal(health.reason, "external_disabled");
  await assert.rejects(
    () => provider.complete({ messages: [{ role: "user", content: "no network" }] }),
    (error) => error.code === "external_disabled" && !error.message.includes("fixture-secret"),
  );
  assert.equal(fetchCalls, 0);
});

test("serves the native runtime facade with provider-neutral health, chat, sessions, and checkpoints", async () => {
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: { chat: true, stream: true } }),
    async complete({ messages }) {
      assert.equal(messages.at(-1).role, "user");
      return { text: "fixture answer", model: "fixture-chat", usage: { total_tokens: 3 } };
    },
    async *stream() {
      yield { type: "token", text: "fixture " };
      yield { type: "token", text: "stream" };
      yield { type: "meta", usage: { total_tokens: 2 } };
    },
  };
  const { base } = await authFixture({}, { provider });
  const cookie = await adminCookie(base);

  const health = await fetch(`${base}/v1/health`);
  assert.equal(health.status, 200);
  const healthBody = await health.json();
  assert.equal(healthBody.runtime, "node-native");
  assert.equal(healthBody.provider.available, true);
  assert.equal(healthBody.model.model, "fixture-chat");
  assert.equal(healthBody.provider.api_key, undefined);

  const chat = await jsonRequest(base, "/v1/chat", { message: "hello" }, { headers: { cookie } });
  assert.equal(chat.status, 200);
  const chatBody = await chat.json();
  assert.deepEqual(chatBody.text, "fixture answer");
  assert.match(chatBody.session_id, /^[0-9a-f-]{36}$/);
  assert.equal(chatBody.model.provider, "fixture");

  const session = await fetch(`${base}/v1/chat/sessions/${encodeURIComponent(chatBody.session_id)}`, { headers: { cookie } });
  assert.equal(session.status, 200);
  const sessionBody = await session.json();
  assert.deepEqual(sessionBody.session.messages.map((item) => item.role), ["user", "assistant"]);

  const checkpoint = await jsonRequest(base, `/v1/chat/sessions/${chatBody.session_id}/checkpoint`, {
    seq: 2, state: { note: "fixture checkpoint" },
  }, { headers: { cookie } });
  assert.equal(checkpoint.status, 200);
  assert.equal((await checkpoint.json()).checkpoint.state.note, "fixture checkpoint");

  const stream = await jsonRequest(base, "/v1/chat/stream", { message: "stream me" }, { headers: { cookie } });
  assert.equal(stream.status, 200);
  const streamText = await stream.text();
  assert.match(streamText, /event: start/);
  assert.match(streamText, /event: token/);
  assert.match(streamText, /fixture stream/);
  assert.match(streamText, /event: final/);
});

test("keeps native runtime unavailable instead of faking a provider answer", async () => {
  const unavailable = {
    health: () => ({ provider: "deepseek", configured: false, available: false, model: "deepseek-chat", reason: "api_key_missing", capabilities: {} }),
  };
  const { base } = await authFixture({}, { provider: unavailable });
  const cookie = await adminCookie(base);
  const health = await fetch(`${base}/v1/health`);
  const healthBody = await health.json();
  assert.equal(healthBody.available, false);
  assert.equal(healthBody.provider.reason, "api_key_missing");
  const response = await jsonRequest(base, "/v1/chat", { message: "must fail" }, { headers: { cookie } });
  assert.equal(response.status, 503);
  const body = await response.json();
  assert.equal(body.ok, false);
  assert.equal(body.text, undefined);
  assert.equal(body.api_key, undefined);
});

test("enforces the in-process MCP registry scope gate and interrupt state transitions", async () => {
  const { base, edge } = await authFixture({}, {
    provider: {
      health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture", capabilities: {} }),
      async complete() { return { text: "ok" }; },
    },
    mcpTools: [{
      name: "fixture.read",
      description: "read-only fixture",
      scopes: ["read"],
      inputSchema: { type: "object" },
      fixture: true,
      async handler(args) { return { value: args.value || "default" }; },
    }, {
      name: "fixture.write",
      scopes: ["write"],
      fixture: true,
      async handler() { return { changed: true }; },
    }],
  });
  const cookie = await adminCookie(base);
  const tools = await fetch(`${base}/v1/mcp/tools`, { headers: { cookie } });
  assert.equal(tools.status, 200);
  assert.deepEqual((await tools.json()).tools.map((tool) => tool.name), ["fixture.read"]);

  const read = await jsonRequest(base, "/v1/mcp/tools/call", {
    name: "fixture.read", arguments: { value: "ok" },
  }, { headers: { cookie } });
  assert.equal(read.status, 200);
  assert.equal((await read.json()).result.value, "ok");

  const write = await jsonRequest(base, "/v1/mcp/tools/call", {
    name: "fixture.write", scope: "write", arguments: {},
  }, { headers: { cookie } });
  assert.equal(write.status, 200);
  assert.equal((await write.json()).result.changed, true);

  const sessionResponse = await jsonRequest(base, "/v1/chat/sessions", {}, { headers: { cookie } });
  const sessionId = (await sessionResponse.json()).session_id;
  const principal = edge.ivyeaConfig.authService.principal({ headers: { cookie } });
  const directSessionCall = await jsonRequest(base, "/v1/mcp/tools/call", {
    name: "fixture.read", arguments: { value: "evented" }, session_id: sessionId, idempotency_key: "direct-event-1",
  }, { headers: { cookie } });
  assert.equal(directSessionCall.status, 200);
  const directEvents = edge.ivyeaConfig.runtime.store.listEvents(sessionId);
  assert.ok(directEvents.some((event) => event.event === "tool_use"));
  assert.ok(directEvents.some((event) => event.event === "tool_result"));
  assert.ok(directEvents.some((event) => event.event === "audit"));
  assert.equal(edge.ivyeaConfig.runtime.mcp.auditLog({ sessionId }).length, 1);
  const interrupt = edge.ivyeaConfig.runtime.createInterrupt({
    sessionId, principal, kind: "permission", payload: { title: "fixture approval" },
  });
  const pending = await fetch(`${base}/v1/chat/permissions/pending`, { headers: { cookie } });
  assert.equal(pending.status, 200);
  assert.equal((await pending.json()).pending[0].request_id, interrupt.request_id);
  const decision = await jsonRequest(base, "/v1/chat/permission", {
    request_id: interrupt.request_id, session_id: sessionId, choice: "approve",
  }, { headers: { cookie } });
  assert.equal(decision.status, 200);
  assert.equal((await decision.json()).resolved, true);
  const duplicate = await jsonRequest(base, "/v1/chat/permission", {
    request_id: interrupt.request_id, session_id: sessionId, choice: "approve",
  }, { headers: { cookie } });
  assert.equal(duplicate.status, 409);

  const unknown = await jsonRequest(base, "/v1/chat/permission", {
    request_id: "missing-request", session_id: sessionId, choice: "approve",
  }, { headers: { cookie } });
  assert.equal(unknown.status, 404);

  const expired = edge.ivyeaConfig.runtime.createInterrupt({
    sessionId, principal, kind: "permission", expiresAt: Date.now() - 1,
  });
  const expiredResponse = await jsonRequest(base, "/v1/chat/permission", {
    request_id: expired.request_id, session_id: sessionId, choice: "approve",
  }, { headers: { cookie } });
  assert.equal(expiredResponse.status, 409);

  const question = edge.ivyeaConfig.runtime.createInterrupt({
    sessionId, principal, kind: "question", payload: { questions: [{ id: "site" }] },
  });
  const waiter = edge.ivyeaConfig.runtime._waitForInterrupt(question, new AbortController().signal);
  const questionResponse = await jsonRequest(base, "/v1/chat/question", {
    request_id: question.request_id, session_id: sessionId, answers: { site: "US" },
  }, { headers: { cookie } });
  assert.equal(questionResponse.status, 200);
  assert.equal((await questionResponse.json()).resumed, true);
  assert.deepEqual(await waiter, { answers: { site: "US" } });

  const invalidScope = await fetch(`${base}/v1/mcp/tools?scope=unknown`, { headers: { cookie } });
  assert.equal(invalidScope.status, 400);
  const invalidArguments = await jsonRequest(base, "/v1/mcp/tools/call", {
    name: "fixture.read", arguments: [],
  }, { headers: { cookie } });
  assert.equal(invalidArguments.status, 400);
});

test("uses the real Chat Completions request and SSE wire shape without leaking the key", async () => {
  const calls = [];
  let fail = false;
  const provider = new ChatCompletionsProvider({
    settings: {
      ivyea_agent_provider: "openai-compatible",
      ivyea_agent_model: "fixture-model",
      ivyea_agent_api_key: "fixture-secret",
      ivyea_agent_base_url: "https://llm.fixture.test/v1",
      ivyea_agent_external_enabled: true,
    },
    fetchImpl: async (input, options = {}) => {
      calls.push({ url: String(input), headers: options.headers, body: JSON.parse(options.body) });
      if (fail) return new Response(JSON.stringify({ error: { message: "fixture-secret should stay private" } }), {
        status: 429, headers: { "content-type": "application/json" },
      });
      if (calls.at(-1).body.stream) {
        const separator = String.fromCharCode(10, 10);
        const sse = [
          `data: ${JSON.stringify({ choices: [{ delta: { content: "hello " } }] })}`,
          `data: ${JSON.stringify({ choices: [{ delta: { content: "stream" }, finish_reason: "stop" }], usage: { total_tokens: 2 } })}`,
          "data: [DONE]",
        ].join(separator) + separator;
        return new Response(sse, { status: 200, headers: { "content-type": "text/event-stream" } });
      }
      return new Response(JSON.stringify({
        id: "fixture-completion", model: "fixture-model",
        choices: [{ message: { role: "assistant", content: "hello complete" }, finish_reason: "stop" }],
        usage: { total_tokens: 3 },
      }), { status: 200, headers: { "content-type": "application/json" } });
    },
  });

  const completion = await provider.complete({ messages: [{ role: "user", content: "hello" }] });
  assert.equal(completion.text, "hello complete");
  assert.equal(calls[0].url, "https://llm.fixture.test/v1/chat/completions");
  assert.equal(calls[0].headers.authorization, "Bearer fixture-secret");
  assert.equal(calls[0].body.stream, false);

  const events = [];
  for await (const event of provider.stream({ messages: [{ role: "user", content: "stream" }] })) events.push(event);
  assert.deepEqual(events.filter((event) => event.type === "token").map((event) => event.text), ["hello ", "stream"]);
  assert.equal(events.at(-1).usage.total_tokens, 2);
  assert.doesNotMatch(JSON.stringify(provider.health()), /fixture-secret/);

  fail = true;
  await assert.rejects(
    () => provider.complete({ messages: [{ role: "user", content: "error" }] }),
    (error) => error.code === "provider_rate_limited" && !error.message.includes("fixture-secret"),
  );
});

test("aggregates streamed Chat Completions tool-call deltas by index", async () => {
  const separator = String.fromCharCode(10, 10);
  const sse = [
    `data: ${JSON.stringify({ choices: [{ delta: { tool_calls: [{ index: 0, id: "call-1", type: "function", function: { name: "amazon." } }] } }] })}`,
    `data: ${JSON.stringify({ choices: [{ delta: { tool_calls: [{ index: 0, function: { name: "write", arguments: '{"asin":' } }] } }] })}`,
    `data: ${JSON.stringify({ choices: [{ delta: { tool_calls: [{ index: 0, function: { arguments: '"B000FIXTURE"}' } }] }, finish_reason: "tool_calls" }] })}`,
    "data: [DONE]",
  ].join(separator) + separator;
  const provider = new ChatCompletionsProvider({
    settings: {
      ivyea_agent_provider: "openai-compatible",
      ivyea_agent_model: "fixture-model",
      ivyea_agent_api_key: "fixture-secret",
      ivyea_agent_base_url: "https://llm.fixture.test/v1",
      ivyea_agent_external_enabled: true,
    },
    fetchImpl: async () => new Response(sse, { status: 200, headers: { "content-type": "text/event-stream" } }),
  });
  const events = [];
  for await (const event of provider.stream({ messages: [{ role: "user", content: "write" }] })) events.push(event);
  const meta = events.filter((event) => event.type === "meta").at(-1);
  assert.equal(meta.finish_reason, "tool_calls");
  assert.deepEqual(meta.tool_calls, [{
    id: "call-1",
    type: "function",
    name: "amazon.write",
    arguments: '{"asin":"B000FIXTURE"}',
  }]);
});

test("removes a disconnected SSE subscriber while the background task completes", async () => {
  let release;
  let startedResolve;
  const started = new Promise((resolve) => { startedResolve = resolve; });
  const gate = new Promise((resolve) => { release = resolve; });
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture", capabilities: { stream: true } }),
    async *stream({ signal }) {
      startedResolve();
      yield { type: "token", text: "first" };
      await gate;
      if (signal.aborted) throw Object.assign(new Error("cancelled"), { name: "AbortError" });
      yield { type: "token", text: " second" };
    },
  };
  const { base, edge } = await authFixture({}, { provider });
  const cookie = await adminCookie(base);
  try {
    const response = await jsonRequest(base, "/v1/chat/stream", { message: "background" }, { headers: { cookie } });
    assert.equal(response.status, 200);
    const reader = response.body.getReader();
    let received = "";
    while (!received.includes("event: token")) {
      const next = await reader.read();
      if (next.done) break;
      received += Buffer.from(next.value).toString("utf8");
    }
    await started;
    const match = received.match(/"session_id":"([0-9a-f-]{36})"/);
    assert.ok(match, received);
    await reader.cancel();
    release();

    let sessionBody;
    for (let attempt = 0; attempt < 30; attempt += 1) {
      const sessionResponse = await fetch(`${base}/v1/chat/sessions/${match[1]}`, { headers: { cookie } });
      sessionBody = await sessionResponse.json();
      if (sessionBody.session.messages.some((message) => message.role === "assistant")) break;
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
    assert.deepEqual(sessionBody.session.messages.map((message) => message.role), ["user", "assistant"]);
    assert.equal(edge.ivyeaConfig.runtime.live.get(match[1]).running, false);
  } finally {
    release();
  }
});

test("explicit cancel aborts the provider task and reports the real cancelled state", async () => {
  let startedResolve;
  const started = new Promise((resolve) => { startedResolve = resolve; });
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture", capabilities: {} }),
    complete({ signal }) {
      startedResolve();
      return new Promise((resolve, reject) => {
        const abort = () => reject(Object.assign(new Error("cancelled"), { name: "AbortError" }));
        if (signal.aborted) abort();
        else signal.addEventListener("abort", abort, { once: true });
        void resolve;
      });
    },
  };
  const { base } = await authFixture({}, { provider });
  const cookie = await adminCookie(base);
  const sessionResponse = await jsonRequest(base, "/v1/chat/sessions", {}, { headers: { cookie } });
  const sessionId = (await sessionResponse.json()).session_id;
  const chatPromise = jsonRequest(base, "/v1/chat", { session_id: sessionId, message: "cancel me" }, { headers: { cookie } });
  await started;
  const cancel = await jsonRequest(base, "/v1/chat/cancel", { session_id: sessionId }, { headers: { cookie } });
  assert.equal(cancel.status, 200);
  assert.equal((await cancel.json()).cancelled, true);
  const chat = await chatPromise;
  assert.equal(chat.status, 200);
  assert.equal((await chat.json()).cancelled, true);
});

test("projects the Python ChatBody contract, preserves continuation, and cleans up non-persistent turns", async () => {
  const calls = [];
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: { chat: true, stream: true } }),
    async complete({ messages }) {
      calls.push(messages);
      return { text: `reply-${calls.length}`, model: "fixture-chat", usage: { total_tokens: calls.length } };
    },
  };
  const { base } = await authFixture({}, { provider });
  const cookie = await adminCookie(base);
  const first = await jsonRequest(base, "/v1/chat", {
    message: "hello",
    workspace: "ops",
    asin: "B000FIXTURE",
    ops_context: { source: "fixture" },
    max_steps: 4,
    persist: true,
    plan_mode: true,
    inject_retrieval: false,
    skill: "fixture.skill",
    model: "fixture-chat",
    auto_skill: false,
    use_tools: false,
    turn_id: "turn-one",
    task_id: "client-task",
    system: "system context",
    attachments: [{ kind: "document", name: "brief.txt", text: "attached context" }],
    defer_citation_text: true,
    stream_reasoning: false,
    stream_cards: false,
    approval: "none",
    source: "console",
    interactive: false,
    goal_mode: false,
  }, { headers: { cookie } });
  assert.equal(first.status, 200);
  const firstBody = await first.json();
  assert.equal(firstBody.persisted, true);
  assert.equal(firstBody.turn_id, "turn-one");
  assert.match(calls[0].at(-1).content, /hello/);
  assert.match(calls[0].at(-1).content, /attached context/);
  assert.equal(calls[0][0].content, "system context");

  const second = await jsonRequest(base, "/v1/chat", {
    session_id: firstBody.session_id,
    message: "continue",
    turn_id: "turn-two",
  }, { headers: { cookie } });
  assert.equal(second.status, 200);
  assert.deepEqual(calls[1].map((message) => message.role), ["user", "assistant", "user"]);
  assert.equal((await (await fetch(`${base}/v1/chat/sessions/${firstBody.session_id}?turns=1`, { headers: { cookie } })).json()).session.turns.has_more, true);

  const temporary = await jsonRequest(base, "/v1/chat", { message: "one shot", persist: false }, { headers: { cookie } });
  assert.equal(temporary.status, 200);
  const temporaryBody = await temporary.json();
  assert.equal(temporaryBody.persisted, false);
  const missing = await fetch(`${base}/v1/chat/sessions/${temporaryBody.session_id}`, { headers: { cookie } });
  assert.equal(missing.status, 404);
});

test("waits for provider question interrupts and resumes the same stream", async () => {
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: { stream: true } }),
    async *stream() {
      yield { type: "question_request", questions: [{ question: "Which marketplace?", options: [{ label: "US" }] }], timeout_s: 10 };
      yield { type: "token", text: "answered" };
      yield { type: "meta", finish_reason: "stop" };
    },
  };
  const { base } = await authFixture({}, { provider });
  const cookie = await adminCookie(base);
  const pendingPromise = fetch(`${base}/v1/chat/stream`, {
    method: "POST",
    headers: { cookie, "content-type": "application/json" },
    body: JSON.stringify({ message: "choose", interactive: true }),
  });
  let question;
  for (let attempt = 0; attempt < 50 && !question; attempt += 1) {
    const pending = await fetch(`${base}/v1/chat/questions/pending`, { headers: { cookie } });
    const body = await pending.json();
    question = body.pending?.[0];
    if (!question) await new Promise((resolve) => setTimeout(resolve, 5));
  }
  assert.ok(question);
  const decision = await jsonRequest(base, "/v1/chat/question", {
    request_id: question.request_id,
    session_id: question.session_id,
    answers: { marketplace: "US" },
  }, { headers: { cookie } });
  assert.equal(decision.status, 200);
  assert.equal((await decision.json()).resumed, true);
  const stream = await pendingPromise;
  assert.equal(stream.status, 200);
  const body = await stream.text();
  assert.match(body, /event: live_begin/);
  assert.match(body, /event: question_request/);
  assert.match(body, /event: question_resolved/);
  assert.match(body, /event: token/);
  assert.match(body, /answered/);
  assert.match(body, /event: final/);
  assert.match(body, /event: live_end/);
});

test("fails closed on streamed provider tool calls even after approval", async () => {
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: { stream: true, tools: true } }),
    async *stream() {
      yield { type: "meta", finish_reason: "tool_calls", tool_calls: [{ id: "call-1", name: "amazon.write", arguments: "{}" }] };
    },
  };
  const { base } = await authFixture({}, { provider });
  const cookie = await adminCookie(base);
  const streamPromise = fetch(`${base}/v1/chat/stream`, {
    method: "POST",
    headers: { cookie, "content-type": "application/json" },
    body: JSON.stringify({ message: "write", use_tools: true, approval: "remote" }),
  });
  let permission;
  for (let attempt = 0; attempt < 50 && !permission; attempt += 1) {
    const pending = await fetch(`${base}/v1/chat/permissions/pending`, { headers: { cookie } });
    permission = (await pending.json()).pending?.[0];
    if (!permission) await new Promise((resolve) => setTimeout(resolve, 5));
  }
  assert.ok(permission);
  const decision = await jsonRequest(base, "/v1/chat/permission", {
    request_id: permission.request_id,
    session_id: permission.session_id,
    choice: "approve",
  }, { headers: { cookie } });
  assert.equal(decision.status, 200);
  const stream = await streamPromise;
  const body = await stream.text();
  assert.match(body, /tool_execution_not_migrated/);
  assert.doesNotMatch(body, /event: final/);
});

test("persists the MCP catalog, enforces schema/origin gates, and replays idempotent fixture calls", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-mcp-catalog-"));
  temporaryDirectories.push(dataDir);
  let calls = 0;
  const registry = new RuntimeMcpRegistry({ dataDir, tools: [{
    name: "fixture.echo",
    description: "local echo fixture",
    fixture: true,
    source: "node-fixture",
    scopes: ["read"],
    risk: "R0",
    inputSchema: { type: "object", properties: { value: { type: "string" } }, required: ["value"], additionalProperties: false },
    async handler(args) { calls += 1; return { echoed: args.value, token: "token=fixture-secret" }; },
  }] });
  const metadata = registry.metadata("fixture.echo");
  assert.equal(metadata.source, "node-fixture");
  assert.equal(metadata.schema_version, 1);
  assert.equal(metadata.read, true);
  assert.equal(metadata.write, false);
  assert.throws(() => registry.register({ name: "fixture.bad", fixture: true, inputSchema: { type: "future" }, handler() {} }), (error) => error.code === "schema_unknown_type");
  await assert.rejects(() => registry.call("fixture.echo", { value: "ok" }, { principal: { id: "admin" }, origin: "https://evil.example" }), (error) => error.code === "origin_denied");
  const first = await registry.call("fixture.echo", { value: "ok" }, { principal: { id: "admin" }, idempotencyKey: "fixture-call-1" });
  const second = await registry.call("fixture.echo", { value: "ok" }, { principal: { id: "admin" }, idempotencyKey: "fixture-call-1" });
  assert.equal(calls, 1);
  assert.equal(second.replayed, true);
  assert.equal(first.result.echoed, "ok");
  await assert.rejects(() => registry.call("fixture.echo", { value: 3 }, { principal: { id: "admin" } }), (error) => error.code === "schema_mismatch");
  registry.registerSidecar({ name: "amazon.lookup", description: "FastAPI-owned lookup", source: "fastapi-sidecar", scopes: ["read"], inputSchema: { type: "object" }, sidecarRoute: "/api/ivyea-agent/ops-tools" });
  await assert.rejects(() => registry.call("amazon.lookup", {}, { principal: { id: "admin" } }), (error) => error.code === "sidecar_required");
  assert.match(JSON.stringify(registry.auditLog()), /(?:^|$)/);
  registry.close();
  const reopened = new RuntimeMcpRegistry({ dataDir });
  assert.equal(reopened.metadata("fixture.echo").status, "unavailable");
  reopened.close();
});

test("runs a local MCP tool loop with durable redacted events and no synthetic final on failure", async () => {
  const calls = [];
  let round = 0;
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: { chat: true, stream: true, tools: true } }),
    async complete({ messages, tools }) {
      calls.push({ messages, tools });
      round += 1;
      if (round === 1) return { tool_calls: [{ id: "echo-1", name: "fixture.echo", arguments: JSON.stringify({ value: "token=fixture-secret" }) }], finish_reason: "tool_calls" };
      return { text: `tool-result:${messages.at(-1)?.content || ""}`, finish_reason: "stop" };
    },
  };
  const { base, edge } = await authFixture({}, {
    provider,
    mcpTools: [{
      name: "fixture.echo",
      description: "local echo",
      fixture: true,
      scopes: ["read"],
      risk: "R0",
      inputSchema: { type: "object", properties: { value: { type: "string" } }, required: ["value"] },
      async handler(args) { return { echoed: args.value, secret: "Bearer fixture-token" }; },
    }],
  });
  const cookie = await adminCookie(base);
  const response = await jsonRequest(base, "/v1/chat", { message: "use fixture", use_tools: true, approval: "auto" }, { headers: { cookie } });
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.ok, true);
  assert.match(body.text, /tool-result/);
  assert.equal(calls.length, 2);
  assert.equal(calls[0].tools[0].function.name, "fixture.echo");
  assert.equal(calls[1].messages.at(-1).role, "tool");
  assert.doesNotMatch(JSON.stringify(calls[1].messages.at(-1)), /fixture-token/);
  const events = edge.ivyeaConfig.runtime.store.listEvents(body.session_id, { taskId: body.task_id });
  assert.ok(events.some((event) => event.event === "tool_use"));
  assert.ok(events.some((event) => event.event === "tool_result"));
  assert.ok(events.some((event) => event.event === "audit"));
  assert.doesNotMatch(JSON.stringify(events), /fixture-secret|fixture-token/);
});

test("requires approval for write tools and cancels a timed-out fixture call without a final event", async () => {
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: { stream: true, tools: true } }),
    async *stream() { yield { type: "meta", finish_reason: "tool_calls", tool_calls: [{ id: "slow-1", name: "fixture.slow", arguments: "{}" }] }; },
  };
  const { base, edge } = await authFixture({}, {
    provider,
    mcpTools: [{ name: "fixture.slow", fixture: true, scopes: ["write"], access: "write", risk: "R2", inputSchema: { type: "object" }, timeoutMs: 15, async handler() { await new Promise((resolve) => setTimeout(resolve, 100)); return { changed: true }; } }],
  });
  const cookie = await adminCookie(base);
  const streamPromise = fetch(`${base}/v1/chat/stream`, { method: "POST", headers: { cookie, "content-type": "application/json" }, body: JSON.stringify({ message: "write", use_tools: true, approval: "remote" }) });
  let permission;
  for (let attempt = 0; attempt < 80 && !permission; attempt += 1) {
    const pending = await fetch(`${base}/v1/chat/permissions/pending`, { headers: { cookie } });
    permission = (await pending.json()).pending?.[0];
    if (!permission) await new Promise((resolve) => setTimeout(resolve, 5));
  }
  assert.ok(permission);
  const decision = await jsonRequest(base, "/v1/chat/permission", { request_id: permission.request_id, session_id: permission.session_id, choice: "approve" }, { headers: { cookie } });
  assert.equal(decision.status, 200);
  const stream = await streamPromise;
  const body = await stream.text();
  assert.match(body, /tool_timeout/);
  assert.doesNotMatch(body, /event: final/);
  const task = edge.ivyeaConfig.runtime.store.latestTask(permission.session_id);
  assert.equal(task.status, "failed");
});

test("persists durable sessions, checkpoints, events, and recovery across store instances", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-runtime-store-durable-"));
  temporaryDirectories.push(dataDir);
  const first = new RuntimeStore({ dataDir });
  const session = first.createSession({ id: "durable-session", owner: "admin", provider: "fixture", model: "fixture-chat" });
  const user = first.addMessage(session.id, {
    role: "user",
    content: "recover this turn",
    metadata: { task_id: "durable-task", turn_id: "turn-durable" },
  });
  const checkpoint = first.createCheckpoint(session.id, {
    seq: user.seq,
    version: 2,
    expiresAt: Date.now() + 60_000,
    state: { marker: "durable" },
  });
  const task = first.createTask({
    id: "durable-task",
    sessionId: session.id,
    owner: "admin",
    request: { message: "recover this turn", session_id: session.id, persist: true },
    turnId: "turn-durable",
    checkpointId: checkpoint.id,
  });
  assert.equal(first.claimTask(task.id, { processId: "process-a", leaseMs: 60_000 }).state, "claimed");
  first.appendEvent({ sessionId: session.id, taskId: task.id, event: "start", data: { source: "fixture" } });
  first.appendEvent({ sessionId: session.id, taskId: task.id, event: "permission_request", data: { request_id: "permission-1" } });
  first.close();

  const second = new RuntimeStore({ dataDir });
  try {
    assert.deepEqual(second.getSession(session.id).id, session.id);
    assert.equal(second.listMessages(session.id)[0].content, "recover this turn");
    assert.equal(second.getCheckpoint(session.id, checkpoint.id).state.marker, "durable");
    assert.deepEqual(second.listEvents(session.id, { taskId: task.id }).map((event) => event.event), ["start", "permission_request"]);

    second.updateTask(task.id, { lease_expires_at: Date.now() - 1 });
    const recovered = second.recoverTask(task.id, { processId: "process-b", owner: "admin", leaseMs: 60_000 });
    assert.equal(recovered.state, "recovered");
    assert.equal(recovered.task.parent_task_id, task.id);
    assert.equal(recovered.previous.recovery_state, "consumed");
    assert.equal(second.recoverTask(task.id, { processId: "process-c", owner: "admin" }).state, "duplicate");
    assert.equal(second.getTask(recovered.task.id).process_id, "process-b");
  } finally {
    second.close();
  }
});

test("serializes same-session recovery and fails closed on corrupt or newer stores", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-runtime-store-lock-"));
  temporaryDirectories.push(dataDir);
  const storeA = new RuntimeStore({ dataDir });
  const storeB = new RuntimeStore({ dataDir });
  const session = storeA.createSession({ id: "lock-session", owner: "admin" });
  const taskA = storeA.createTask({ id: "lock-task-a", sessionId: session.id, request: { message: "a" } });
  const taskB = storeA.createTask({ id: "lock-task-b", sessionId: session.id, request: { message: "b" } });
  storeA.updateTask(taskA.id, { status: "running", process_id: "dead-a", lease_expires_at: Date.now() - 1, recovery_state: "claimed" });
  storeA.updateTask(taskB.id, { status: "running", process_id: "dead-b", lease_expires_at: Date.now() - 1, recovery_state: "claimed" });
  const firstRecovery = storeA.recoverTask(taskA.id, { processId: "recovery-a", owner: "admin" });
  const secondRecovery = storeB.recoverTask(taskB.id, { processId: "recovery-b", owner: "admin" });
  assert.equal(firstRecovery.state, "recovered");
  assert.equal(secondRecovery.state, "session_busy");
  storeA.close();
  storeB.close();

  const corruptDir = await mkdtemp(join(tmpdir(), "ivyea-ops-runtime-store-corrupt-"));
  temporaryDirectories.push(corruptDir);
  const corruptStore = new RuntimeStore({ dataDir: corruptDir });
  corruptStore.createSession({ id: "corrupt-session", owner: "admin" });
  corruptStore.close();
  const corruptDb = new DatabaseSync(join(corruptDir, "ivyea_runtime.sqlite3"));
  corruptDb.prepare("UPDATE runtime_sessions SET meta_json=? WHERE id=?").run("{not-json", "corrupt-session");
  corruptDb.close();
  const reopenedCorrupt = new RuntimeStore({ dataDir: corruptDir });
  assert.throws(() => reopenedCorrupt.getSession("corrupt-session"), (error) => error instanceof RuntimeStoreCorruptionError && error.code === "runtime_store_corrupt");
  reopenedCorrupt.close();

  const newerDir = await mkdtemp(join(tmpdir(), "ivyea-ops-runtime-store-newer-"));
  temporaryDirectories.push(newerDir);
  const newerStore = new RuntimeStore({ dataDir: newerDir });
  newerStore.createSession({ id: "newer-session", owner: "admin" });
  newerStore.close();
  const newerDb = new DatabaseSync(join(newerDir, "ivyea_runtime.sqlite3"));
  newerDb.exec(`PRAGMA user_version = ${RUNTIME_SCHEMA_VERSION + 1}`);
  newerDb.close();
  const reopenedNewer = new RuntimeStore({ dataDir: newerDir });
  assert.throws(() => reopenedNewer.getSession("newer-session"), (error) => error instanceof RuntimeStoreSchemaError && error.code === "runtime_store_schema_unsupported");
  reopenedNewer.close();
});

test("creates a non-destructive rewind branch with durable lineage", async () => {
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: {} }),
    async complete({ messages }) { return { text: `answer-${messages.filter((message) => message.role === "user").length}` }; },
  };
  const { base } = await authFixture({}, { provider });
  const cookie = await adminCookie(base);
  const first = await jsonRequest(base, "/v1/chat", { message: "first" }, { headers: { cookie } });
  const firstBody = await first.json();
  const second = await jsonRequest(base, "/v1/chat", { session_id: firstBody.session_id, message: "second" }, { headers: { cookie } });
  assert.equal(second.status, 200);

  const missing = await jsonRequest(base, "/v1/chat/rewind", { session_id: "missing", turn: 1 }, { headers: { cookie } });
  assert.equal(missing.status, 404);
  assert.equal((await missing.json()).error, "session_not_found");

  const dryRun = await jsonRequest(base, "/v1/chat/rewind", {
    session_id: firstBody.session_id,
    turn: 1,
    expect: "second",
    dry_run: true,
    files: true,
  }, { headers: { cookie } });
  assert.equal(dryRun.status, 200);
  const dryBody = await dryRun.json();
  assert.equal(dryBody.dry_run, true);
  assert.equal(dryBody.branch_session_id, undefined);
  assert.equal(dryBody.restore.files, false);
  assert.deepEqual(dryBody.skipped, ["file_restore_not_migrated", "listing_erp_external_writes_disabled"]);

  const branch = await jsonRequest(base, `/v1/chat/sessions/${firstBody.session_id}/branch`, {
    turn: 1,
    expect: "second",
    title: "fixture branch",
    files: true,
  }, { headers: { cookie } });
  assert.equal(branch.status, 200);
  const branchBody = await branch.json();
  assert.match(branchBody.branch_session_id, /^[0-9a-f-]{36}$/);
  assert.deepEqual(branchBody.lineage, { parent_session_id: firstBody.session_id, anchor_seq: 2 });
  assert.equal(branchBody.branch_session.parent_session_id, firstBody.session_id);
  assert.equal(branchBody.branch_session.branch_anchor_seq, 2);

  const branchRead = await fetch(`${base}/v1/chat/sessions/${branchBody.branch_session_id}`, { headers: { cookie } });
  assert.equal(branchRead.status, 200);
  const branchSession = await branchRead.json();
  assert.deepEqual(branchSession.session.messages.map((message) => message.content), ["first", "answer-1"]);
  assert.ok(branchSession.events.some((event) => event.event === "branch_created"));
});

test("records provider failure without a final event or completed task", async () => {
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture", capabilities: {} }),
    async complete() { throw Object.assign(new Error("fixture failure"), { code: "fixture_provider_failed" }); },
  };
  const { base } = await authFixture({}, { provider });
  const cookie = await adminCookie(base);
  const response = await jsonRequest(base, "/v1/chat", { message: "fail clearly" }, { headers: { cookie } });
  assert.equal(response.status, 502);
  const body = await response.json();
  assert.equal(body.ok, false);
  const session = await (await fetch(`${base}/v1/chat/sessions/${body.session_id}`, { headers: { cookie } })).json();
  const task = session.tasks.find((item) => item.id === body.task_id);
  assert.equal(task.status, "failed");
  assert.equal(task.error.code, "runtime_error");
  assert.ok(session.events.some((event) => event.event === "error"));
  assert.equal(session.events.some((event) => event.event === "final"), false);
});

test("keeps durable lifecycle events after an SSE subscriber disconnects", async () => {
  let release;
  let startedResolve;
  const started = new Promise((resolve) => { startedResolve = resolve; });
  const gate = new Promise((resolve) => { release = resolve; });
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture", capabilities: { stream: true } }),
    async *stream({ signal }) {
      startedResolve();
      yield { type: "token", text: "first" };
      await gate;
      if (signal.aborted) throw Object.assign(new Error("cancelled"), { name: "AbortError" });
      yield { type: "token", text: "second" };
    },
  };
  const { base } = await authFixture({}, { provider });
  const cookie = await adminCookie(base);
  try {
    const response = await jsonRequest(base, "/v1/chat/stream", { message: "disconnect" }, { headers: { cookie } });
    const reader = response.body.getReader();
    let received = "";
    while (!received.includes("event: token")) {
      const next = await reader.read();
      if (next.done) break;
      received += Buffer.from(next.value).toString("utf8");
    }
    await started;
    const match = received.match(/"session_id":"([0-9a-f-]{36})"/);
    assert.ok(match, received);
    await reader.cancel();
    release();
    let session;
    for (let attempt = 0; attempt < 40; attempt += 1) {
      session = await (await fetch(`${base}/v1/chat/sessions/${match[1]}`, { headers: { cookie } })).json();
      if (session.events.some((event) => event.event === "final")) break;
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
    assert.ok(session.events.some((event) => event.event === "final"));
    assert.ok(session.events.some((event) => event.event === "live_end"));
  } finally {
    release();
  }
});

test("exposes Listing and SellerSprite safety boundaries and durable rewind", async () => {
  const { base } = await authFixture({}, {
    runtimeEnv: { SELLERSPRITE_BROWSER_ENABLED: "1", LISTING_PUBLISH_EXECUTION_ENABLED: "1" },
    provider: {
      health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: {} }),
      async complete() { return { text: "ok" }; },
    },
  });
  const health = await (await fetch(`${base}/v1/health`)).json();
  assert.equal(health.boundaries.listing_sellersprite.sellersprite_browser_enabled, true);
  assert.equal(health.boundaries.listing_sellersprite.sellersprite_browser_requested, true);
  assert.equal(health.boundaries.listing_sellersprite.sellersprite.api_proxy, false);
  assert.equal(health.boundaries.listing_sellersprite.listing.publish_execution, false);
  assert.equal(health.boundaries.listing_sellersprite.listing.erp_evidence, "candidate_only_preview");
  for (const path of ["/v1/sellersprite/search", "/v1/listing/publish", "/v1/erp/orders"]) {
    const response = await fetch(`${base}${path}`);
    assert.equal(response.status, 501, path);
  }
  const cookie = await adminCookie(base);
  const rewind = await jsonRequest(base, "/v1/chat/rewind", { session_id: "missing", turn: 1 }, { headers: { cookie } });
  assert.equal(rewind.status, 404);
  assert.equal((await rewind.json()).error, "session_not_found");
});

test("adapts the Phase 9 SellerSprite and Listing read-only contracts with isolation and fail-closed writes", async () => {
  const disabled = await authFixture();
  const disabledCookie = await adminCookie(disabled.base);
  const disabledStatus = await fetch(`${disabled.base}/v1/sellersprite-browser/status`, { headers: { cookie: disabledCookie } });
  assert.equal(disabledStatus.status, 200);
  assert.equal((await disabledStatus.json()).enabled, false);
  const disabledPair = await jsonRequest(disabled.base, "/v1/sellersprite-browser/pair", { mode: "keyword", query: "fixture" }, { headers: { cookie: disabledCookie } });
  assert.equal(disabledPair.status, 403);
  assert.equal((await disabledPair.json()).error, "BRIDGE_DISABLED");
  const unauthenticated = await fetch(`${disabled.base}/v1/listing/publish/capability`);
  assert.equal(unauthenticated.status, 401);

  const fixtures = {
    product_search: {
      "123:SKU-1": {
        response: { info: {
          attributes: [{ sku: "SKU-1", attributes: { opaque_title: "Fixture title", brand_name: "Fixture" } }],
          summaries: [{ sku: "SKU-1", asin: "B000FIXT01", product_type: "WIRE", marketplace_id: "US", price: 19.99, currency: "USD", fulfillment_channel: "MFN" }],
        } },
      },
    },
    product_type: {
      "US:WIRE": { response: { data: { productType: { properties: { item_name: { type: "string" }, bullet_point: { type: "array" } }, required: ["item_name"] } } } },
    },
    erp_evidence: {
      "SKU-1": { response: [{ msku: "SKU-1", store_id: "123", asin: "B000FIXT01", marketplace_id: "US", amz_product_type: "WIRE", seller_brand: "Fixture", title: "ERP title", listing_price: 19.99, listing_price_currency_code: "USD", fulfillment_channel_type: "MFN", fnsku: "FN-DO-NOT-EXPOSE", internal_margin: "secret" }] },
    },
    stores: { rows: [{ sid: "123", name: "Fixture store", seller_id: "A123" }] },
  };
  const edge = await authFixture({}, {
    runtimeEnv: { SELLERSPRITE_BROWSER_ENABLED: "1", LISTING_PUBLISH_EXECUTION_ENABLED: "1" },
    listingFixtures: fixtures,
  });
  const cookie = await adminCookie(edge.base);
  const status = await fetch(`${edge.base}/v1/sellersprite-browser/status`, { headers: { cookie } });
  assert.equal(status.status, 200);
  assert.equal((await status.json()).enabled, true);
  const oversizedIngest = await fetch(`${edge.base}/v1/sellersprite-browser/ingest`, {
    method: "POST",
    headers: { origin: "https://www.sellersprite.com", "content-type": "application/json" },
    body: JSON.stringify({ pairing_token: "x".repeat(32), snapshot: { title: "keyword", url: "https://www.sellersprite.com/keyword", text: "x".repeat(MAX_INGEST_BYTES) } }),
  });
  assert.equal(oversizedIngest.status, 413);

  const badOrigin = await fetch(`${edge.base}/v1/sellersprite-browser/ingest`, {
    method: "POST",
    headers: { origin: "https://evil.example", "content-type": "application/json" },
    body: JSON.stringify({ pairing_token: "x".repeat(32), snapshot: {} }),
  });
  assert.equal(badOrigin.status, 403);
  assert.equal(badOrigin.headers.get("access-control-allow-origin"), null);
  const preflight = await fetch(`${edge.base}/v1/sellersprite-browser/ingest`, {
    method: "OPTIONS", headers: { origin: "https://www.sellersprite.com" },
  });
  assert.equal(preflight.status, 204);
  assert.equal(preflight.headers.get("access-control-allow-origin"), "https://www.sellersprite.com");

  const sessionHeaders = { cookie, "x-ivyea-session": "phase9-a" };
  const pair = await jsonRequest(edge.base, "/v1/sellersprite-browser/pair", {
    mode: "asin", query: "B000FIXT01", marketplace: "US", device_label: "Fixture browser",
  }, { headers: sessionHeaders });
  assert.equal(pair.status, 200);
  const pairing = await pair.json();
  assert.match(pairing.pairing_token, /^[A-Za-z0-9_-]{20,}$/);
  assert.equal(pairing.mode, "asin");
  const invalidEnvelope = await fetch(`${edge.base}/v1/sellersprite-browser/ingest`, {
    method: "POST",
    headers: { origin: "https://www.sellersprite.com", "content-type": "application/json" },
    body: JSON.stringify({ pairing_token: pairing.pairing_token, snapshot: { title: "ASIN competitor", url: "https://www.sellersprite.com/asin", text: "ASIN\tTitle", localStorage: "must reject" } }),
  });
  assert.equal(invalidEnvelope.status, 422);
  assert.equal((await invalidEnvelope.json()).detail.code, "DOM_INVALID");
  const ingested = await fetch(`${edge.base}/v1/sellersprite-browser/ingest`, {
    method: "POST",
    headers: { origin: "https://www.sellersprite.com", "content-type": "application/json" },
    body: JSON.stringify({ pairing_token: pairing.pairing_token, snapshot: {
      title: "ASIN competitor analysis", url: "https://www.sellersprite.com/asin/B000FIXT01", text: "ASIN\tTitle\nB000FIXT01\tFixture product",
    } }),
  });
  assert.equal(ingested.status, 200);
  const ingestedBody = await ingested.json();
  assert.equal(ingestedBody.source, "bookmarklet");
  assert.equal(ingestedBody.text.includes("Fixture product"), true);
  assert.equal(ingestedBody.rows[0].ASIN, "B000FIXT01");
  const duplicateIngest = await fetch(`${edge.base}/v1/sellersprite-browser/ingest`, {
    method: "POST", headers: { origin: "https://www.sellersprite.com", "content-type": "application/json" },
    body: JSON.stringify({ pairing_token: pairing.pairing_token, snapshot: { title: "ASIN competitor", url: "https://www.sellersprite.com/asin", text: "ASIN\\tTitle\\nB000FIXT01\\tDuplicate" } }),
  });
  assert.equal(duplicateIngest.status, 409);
  assert.equal((await duplicateIngest.json()).detail.code, "pairing_used");

  const imports = await fetch(`${edge.base}/v1/sellersprite-browser/imports?limit=20`, { headers: sessionHeaders });
  assert.equal(imports.status, 200);
  const importsBody = await imports.json();
  assert.equal(importsBody.imports.length, 1);
  assert.equal(importsBody.imports[0].text, "");
  assert.equal(importsBody.imports[0].page.url.includes("sellersprite.com"), true);
  const otherSession = await fetch(`${edge.base}/v1/sellersprite-browser/imports`, { headers: { cookie, "x-ivyea-session": "phase9-b" } });
  assert.equal((await otherSession.json()).imports.length, 0);

  const csv = multipartFixture({ mode: "keyword", query: "fixture keyword", marketplace: "US" }, "fixture.csv", "asin,title\nB000CSV001,CSV fixture\n");
  const csvUpload = await fetch(`${edge.base}/v1/sellersprite-browser/upload`, { method: "POST", headers: { ...sessionHeaders, "content-type": `multipart/form-data; boundary=${csv.boundary}` }, body: csv.body });
  assert.equal(csvUpload.status, 200);
  assert.equal((await csvUpload.json()).source, "upload");
  const json = multipartFixture({ mode: "keyword", query: "fixture json", marketplace: "US" }, "fixture.json", JSON.stringify([{ asin: "B000JSON01", title: "JSON fixture" }]));
  const jsonUpload = await fetch(`${edge.base}/v1/sellersprite-browser/upload`, { method: "POST", headers: { ...sessionHeaders, "content-type": `multipart/form-data; boundary=${json.boundary}` }, body: json.body });
  assert.equal(jsonUpload.status, 200);
  const xlsx = multipartFixture({ mode: "keyword", query: "fixture xlsx", marketplace: "US" }, "fixture.xlsx", xlsxFixture());
  const xlsxUpload = await fetch(`${edge.base}/v1/sellersprite-browser/upload`, { method: "POST", headers: { ...sessionHeaders, "content-type": `multipart/form-data; boundary=${xlsx.boundary}` }, body: xlsx.body });
  assert.equal(xlsxUpload.status, 200);
  const traversal = multipartFixture({ mode: "keyword", query: "bad filename", marketplace: "US" }, "../escape.csv", "asin,title\\nB000BAD001,bad\\n");
  const traversalUpload = await fetch(`${edge.base}/v1/sellersprite-browser/upload`, { method: "POST", headers: { ...sessionHeaders, "content-type": `multipart/form-data; boundary=${traversal.boundary}` }, body: traversal.body });
  assert.equal(traversalUpload.status, 400);
  const sensitive = multipartFixture({ mode: "keyword", query: "sensitive", marketplace: "US" }, "sensitive.json", JSON.stringify([{ asin: "B000BAD002", token: "do-not-store" }]));
  const sensitiveUpload = await fetch(`${edge.base}/v1/sellersprite-browser/upload`, { method: "POST", headers: { ...sessionHeaders, "content-type": `multipart/form-data; boundary=${sensitive.boundary}` }, body: sensitive.body });
  assert.equal(sensitiveUpload.status, 422);

  const capability = await fetch(`${edge.base}/v1/listing/publish/capability`, { headers: { cookie } });
  assert.equal(capability.status, 200);
  assert.equal((await capability.json()).available, false);
  const product = await jsonRequest(edge.base, "/v1/listing/publish/products/search", {
    sid: "123", sku: "SKU-1", asin: "B000FIXT01", marketplace_id: "US", product_type: "WIRE",
  }, { headers: { cookie, "x-ivyea-session": "listing-a" } });
  assert.equal(product.status, 200);
  const productBody = await product.json();
  assert.match(productBody.query_id, /^[0-9a-f-]{36}$/);
  assert.equal(productBody.attributes.opaque_title, "Fixture title");
  assert.equal(productBody.provenance.query_id, productBody.query_id);
  const schema = await jsonRequest(edge.base, "/v1/listing/publish/product-type", {
    sid: "123", marketplace_id: "US", product_type: "WIRE",
  }, { headers: { cookie, "x-ivyea-session": "listing-a" } });
  assert.equal(schema.status, 200);
  const schemaBody = await schema.json();
  assert.equal(schemaBody.summary.properties_count, 2);
  const evidence = await jsonRequest(edge.base, "/v1/listing/publish/erp-evidence", {
    sid: "123", sku: "SKU-1", asin: "B000FIXT01", marketplace_id: "US", product_type: "WIRE",
  }, { headers: { cookie, "x-ivyea-session": "listing-a" } });
  assert.equal(evidence.status, 200);
  const evidenceBody = await evidence.json();
  assert.match(evidenceBody.query_id, /^[0-9a-f-]{36}$/);
  assert.equal(evidenceBody.evidence.fnsku, undefined);
  assert.equal(evidenceBody.evidence.internal_margin, undefined);
  const stores = await fetch(`${edge.base}/v1/listing/publish/stores`, { headers: { cookie } });
  assert.equal(stores.status, 200);
  assert.equal((await stores.json()).stores[0].name, "Fixture store");
  const preview = await jsonRequest(edge.base, "/v1/listing/publish/preview", {
    draft: { payload: {
      title: "Candidate title", bullets: ["Candidate bullet"], description: "Candidate description", images: ["https://images.example/1"],
      attributes: { item_name: "verified opaque value" }, product_type_schema: schemaBody.schema,
      existing_product_query_id: productBody.query_id, product_type_schema_query_id: schemaBody.query_id, erp_evidence_query_id: evidenceBody.query_id,
      erp_evidence: evidenceBody.evidence,
    } },
  }, { headers: { cookie, "x-ivyea-session": "listing-a" } });
  assert.equal(preview.status, 200);
  const previewBody = await preview.json();
  assert.equal(previewBody.write_gate.ready, false);
  assert.equal(previewBody.official_request, null);
  assert.ok(previewBody.mapping_report.entries.some((entry) => entry.status === "candidate_only"));
  const foreignPreview = await jsonRequest(edge.base, "/v1/listing/publish/preview", {
    draft: { payload: { existing_product_query_id: productBody.query_id } },
  }, { headers: { cookie, "x-ivyea-session": "listing-b" } });
  assert.equal(foreignPreview.status, 404);
  assert.equal((await foreignPreview.json()).error, "listing_query_not_found");
  const blockedPublish = await fetch(`${edge.base}/v1/listing/publish`, { headers: { cookie } });
  assert.equal(blockedPublish.status, 501);
  const blockedProductPublish = await fetch(`${edge.base}/v1/product/publish`, { headers: { cookie } });
  assert.equal(blockedProductPublish.status, 501);
});

test("enforces SellerSprite visible-import limits, one-use pairing, revocation, expiry and redaction", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-sellersprite-negative-"));
  temporaryDirectories.push(dataDir);
  const store = new BusinessStore({ dataDir });
  const baseRequest = { owner: "owner-negative", email: "owner-negative@example.test", sessionId: "negative-session" };
  try {
    assert.throws(() => parseVisibleSnapshot({ title: "Keyword research", url: "https://www.sellersprite.com/keyword", text: `keyword ${"x".repeat(MAX_TEXT_LENGTH)}` }, "keyword", "fixture"), (error) => error?.code === "TEXT_TOO_LARGE" && error.status === 413);
    assert.throws(() => parseVisibleSnapshot({ title: "Keyword research", url: "https://www.sellersprite.com/keyword", text: "keyword", tables: [{ headers: ["asin"], rows: Array.from({ length: MAX_ROWS + 1 }, () => ["B000000001"]) }] }, "keyword", "fixture"), (error) => error?.code === "ROWS_TOO_LARGE" && error.status === 413);
    assert.throws(() => parseVisibleSnapshot({ title: "Keyword research", url: "https://user:pass@www.sellersprite.com/keyword", text: "keyword: x" }, "keyword", "fixture"), (error) => error?.code === "NOT_SELLERSPRITE");
    assert.throws(() => parseVisibleSnapshot({ title: "Keyword research", url: "https://www.sellersprite.com/keyword?token=secret", text: "keyword: x" }, "keyword", "fixture"), (error) => error?.code === "NOT_SELLERSPRITE");
    assert.throws(() => parseVisibleSnapshot({ title: "Keyword research", url: "https://www.sellersprite.com/keyword", text: "keyword", tables: [{ headers: ["asin", "token"], rows: [["B000000001", "must reject"]] }] }, "keyword", "fixture"), (error) => error?.code === "SENSITIVE_FIELD");
    assert.throws(() => validateExportName("../escape.csv"), (error) => error?.code === "INVALID_DOWNLOAD_PATH");
    assert.throws(() => parseExportBytes("fixture.csv", Buffer.alloc(MAX_DOWNLOAD_BYTES + 1), "keyword", "fixture", "US"), (error) => error?.code === "EXPORT_TOO_LARGE" && error.status === 413);
    assert.throws(() => parseMultipartBody(Buffer.alloc(MAX_UPLOAD_BODY_BYTES + 1), "multipart/form-data; boundary=fixture"), (error) => error?.code === "EXPORT_TOO_LARGE" && error.status === 413);

    const duplicatePairing = createPairing(store, { ...baseRequest, mode: "keyword", query: "duplicate", marketplace: "US" });
    const duplicateSnapshot = { title: "Keyword research", url: "https://www.sellersprite.com/keyword", text: "keyword\tasin\nB000000001\tDuplicate" };
    ingestBookmarklet(store, { pairingToken: duplicatePairing.pairing_token, snapshot: duplicateSnapshot, origin: "https://www.sellersprite.com" });
    assert.throws(() => ingestBookmarklet(store, { pairingToken: duplicatePairing.pairing_token, snapshot: duplicateSnapshot, origin: "https://www.sellersprite.com" }), (error) => error?.code === "pairing_used" && error.status === 409);

    const revoked = createPairing(store, { ...baseRequest, sessionId: "revoke-session", mode: "keyword", query: "revoke", marketplace: "US" });
    assert.deepEqual(store.revokePairing({ owner: baseRequest.owner, sessionId: "revoke-session", pairingId: revoked.pairing_id }), { ok: true });
    assert.throws(() => store.pairingForToken(revoked.pairing_token), (error) => error?.code === "pairing_revoked" && error.status === 401);
    const expired = store.createPairing({ ...baseRequest, pairingId: "expired-pairing", pairingCode: "EXPIRED", token: "expired-token", mode: "keyword", query: "expired", marketplace: "US", expiresAt: Date.now() - 1 });
    assert.equal(expired.pairing_id, "expired-pairing");
    assert.throws(() => store.pairingForToken(expired.pairing_token), (error) => error?.code === "pairing_expired" && error.status === 401);

    for (let index = 0; index < 10; index += 1) {
      store.storeImport({ owner: baseRequest.owner, sessionId: baseRequest.sessionId, result: { mode: "keyword", query: "rate", marketplace: "US", source: "upload", page: { title: "", url: "" }, rows: [{ asin: `B0000000${String(index).padStart(2, "0")}` }] } });
    }
    assert.throws(() => persistUpload(store, { owner: baseRequest.owner, email: baseRequest.email, sessionId: baseRequest.sessionId, result: { mode: "keyword", query: "rate", marketplace: "US", source: "upload", page: { title: "", url: "" }, rows: [{ asin: "B000000099" }] } }), (error) => error?.code === "IMPORT_RATE_LIMIT" && error.status === 429);
  } finally {
    store.close();
  }
});

test("keeps Listing fixture failures, invalid schemas and identity gaps explicit", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-listing-negative-"));
  temporaryDirectories.push(dataDir);
  const store = new BusinessStore({ dataDir });
  try {
    const unavailable = new ListingReadonly({ store, fixtures: {} }).searchProduct({ owner: "owner-a", sessionId: "session-a", body: { sid: "123", sku: "SKU-1", asin: "B000FIXT01", marketplace_id: "US", product_type: "WIRE" } });
    assert.equal(unavailable.status, 503);
    assert.equal(unavailable.body.query_id, "");
    assert.equal(unavailable.body.data_gap.code, "sidecar_required");
    assert.equal(unavailable.body.provenance.fixture, false);

    const failed = new ListingReadonly({ store, fixtures: { product_search: { "123:SKU-1": { response: { authorization: "Bearer secret" }, error: { code: "upstream_failed", message: "fixture unavailable", status: 502 } } } } }).searchProduct({ owner: "owner-a", sessionId: "session-a", body: { sid: "123", sku: "SKU-1" } });
    assert.equal(failed.status, 502);
    assert.equal(failed.body.query_id, "");
    assert.equal(failed.body.data_gap.code, "upstream_failed");
    assert.equal(JSON.stringify(failed.body.response).includes("Bearer secret"), false);

    const mismatch = new ListingReadonly({ store, fixtures: { product_search: { "123:SKU-1": { response: { info: { attributes: [{ sku: "SKU-OTHER", attributes: { opaque_title: "wrong" } }], summaries: [{ sku: "SKU-OTHER", asin: "B000WRONG01" }] } } } } } }).searchProduct({ owner: "owner-a", sessionId: "session-a", body: { sid: "123", sku: "SKU-1", asin: "B000EXPECTED" } });
    assert.equal(mismatch.status, 200);
    assert.equal(mismatch.body.query_id, "");
    assert.equal(mismatch.body.data_gap.code, "identity_mismatch");
    assert.ok(mismatch.body.identity_mismatches.includes("sku"));

    const invalidSchema = new ListingReadonly({ store, fixtures: { product_type: { "US:WIRE": { response: { data: { productType: { required: ["item_name"] } } } } } } }).productType({ owner: "owner-a", sessionId: "session-a", body: { sid: "123", marketplace_id: "US", product_type: "WIRE" } });
    assert.equal(invalidSchema.status, 422);
    assert.equal(invalidSchema.body.query_id, "");
    assert.equal(invalidSchema.body.data_gap.code, "invalid_schema");
    assert.throws(() => new ListingReadonly({ store, fixtures: [] }), /listingFixtures must be an object/);
  } finally {
    store.close();
  }
});

test("serves local retrieval, knowledge, memory, and redacted chat context without crossing sidecar boundaries", async () => {
  const calls = [];
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: {} }),
    async complete({ messages }) {
      calls.push(messages);
      return { text: "fixture context answer", model: "fixture-chat" };
    },
  };
  const { base } = await authFixture({}, { provider });
  const cookie = await adminCookie(base);
  const status = await fetch(`${base}/v1/retrieval/status`, { headers: { cookie } });
  assert.equal(status.status, 200);
  const statusBody = await status.json();
  assert.equal(statusBody.index.backend, "node-sqlite-lexical");
  assert.equal(statusBody.index.semantic_enabled, false);
  assert.equal(statusBody.capability.vector_index, false);

  const draft = await jsonRequest(base, "/v1/knowledge/update/draft", {
    id: "fixture-card", title: "Fixture Amazon policy", body: "Keyword policy token=do-not-leak", source_url: "https://docs.fixture.test/policy", tags: ["amazon", "keyword"],
  }, { headers: { cookie } });
  assert.equal(draft.status, 200);
  assert.equal((await draft.json()).review_required, true);
  const applied = await jsonRequest(base, "/v1/knowledge/update/apply", {
    id: "fixture-card", title: "Fixture Amazon policy", body: "Keyword policy token=do-not-leak", source_url: "https://docs.fixture.test/policy", tags: ["amazon", "keyword"], confirm: true,
  }, { headers: { cookie } });
  assert.equal(applied.status, 200);
  assert.equal((await applied.json()).result.card.migration_marker, "node-local-knowledge-v1");

  const sessionResponse = await jsonRequest(base, "/v1/chat/sessions", {}, { headers: { cookie } });
  const sessionId = (await sessionResponse.json()).session_id;
  const memory = await jsonRequest(base, "/v1/memory/write", {
    operation: "add", name: "keyword rule", category: "ops", content: "Use the fixture keyword policy token=memory-secret", session_id: sessionId,
  }, { headers: { cookie } });
  assert.equal(memory.status, 200);
  assert.equal((await memory.json()).entry.scope, "session");

  const search = await fetch(`${base}/v1/retrieval/search?q=fixture%20keyword&session_id=${sessionId}`, { headers: { cookie } });
  assert.equal(search.status, 200);
  const searchBody = await search.json();
  assert.equal(searchBody.results.length, 2);
  assert.ok(searchBody.results.every((row) => row.capability.ranking === "deterministic_lexical"));
  assert.ok(searchBody.results.every((row) => row.provenance.migration_marker));
  assert.ok(searchBody.results.some((row) => row.source === "memory"));
  assert.doesNotMatch(JSON.stringify(searchBody), /memory-secret|do-not-leak/);

  const knowledgeSearch = await fetch(`${base}/v1/knowledge/search?q=amazon%20keyword`, { headers: { cookie } });
  assert.equal(knowledgeSearch.status, 200);
  assert.equal((await knowledgeSearch.json()).results[0].source, "knowledge");
  const files = await fetch(`${base}/v1/knowledge/files`, { headers: { cookie } });
  assert.equal((await files.json()).cards[0].path, "cards/fixture-card.md");
  const file = await fetch(`${base}/v1/knowledge/file?path=cards%2Ffixture-card.md`, { headers: { cookie } });
  assert.match((await file.json()).file.content, /token=do-not-leak/);
  const versions = await fetch(`${base}/v1/knowledge/versions?card_id=fixture-card`, { headers: { cookie } });
  assert.equal((await versions.json()).versions.length, 1);

  const chat = await jsonRequest(base, "/v1/chat", { session_id: sessionId, message: "What is the fixture keyword policy?", inject_retrieval: true }, { headers: { cookie } });
  assert.equal(chat.status, 200);
  assert.match(calls[0][0].content, /Fixture Amazon policy/);
  assert.doesNotMatch(calls[0][0].content, /do-not-leak|memory-secret/);

  for (const path of ["/v1/retrieval/sync", "/v1/knowledge/governance", "/v1/knowledge/import-directory", "/v1/memory/reflect", "/v1/memory/prune"]) {
    const response = await (path.endsWith("import-directory") ? jsonRequest(base, path, {}, { headers: { cookie } }) : fetch(`${base}${path}`, { method: path.includes("sync") || path.includes("reflect") || path.includes("prune") ? "POST" : "GET", headers: { cookie } }));
    const body = await response.json();
    assert.equal(response.status, path.endsWith("import-directory") ? 422 : 200, path);
    if (path.endsWith("import-directory")) assert.equal(body.error, "invalid_import_root");
    else assert.equal(body.ok, true, path);
  }
});

test("serves Phase 14 native upload, governance, reindex, memory, and permission contracts over HTTP", async () => {
  const { auth, base, dataDir } = await authFixture();
  const admin = await adminCookie(base);

  const unauthenticated = await jsonRequest(base, "/v1/knowledge/upload", {
    filename: "unauthorized.md", content: "should not write", confirm: true,
  });
  assert.equal(unauthenticated.status, 401);

  auth.allowedOrigins.add("http://allowed.example");
  const originDenied = await jsonRequest(base, "/v1/knowledge/upload", {
    filename: "origin-denied.md", content: "should not write", confirm: true,
  }, { headers: { cookie: admin, origin: "https://evil.example" } });
  assert.equal(originDenied.status, 403);
  auth.allowedOrigins.clear();

  const multipart = new FormData();
  multipart.append("file", new Blob(["# HTTP fixture\\nfixture upload alpha"], { type: "text/markdown" }), "http-fixture.md");
  multipart.append("id", "http-fixture");
  multipart.append("title", "HTTP fixture");
  multipart.append("source_type", "fixture");
  multipart.append("tags", "phase14,fixture");
  multipart.append("confirm", "true");
  const uploaded = await fetch(`${base}/v1/knowledge/upload`, { method: "POST", headers: { cookie: admin }, body: multipart });
  assert.equal(uploaded.status, 200, await uploaded.clone().text());
  const uploadedBody = await uploaded.json();
  assert.equal(uploadedBody.apply.applied, true);
  assert.equal(uploadedBody.apply.document.format, "markdown");
  assert.equal(uploadedBody.apply.document.owner, "admin");

  const unsupported = await jsonRequest(base, "/v1/knowledge/upload", {
    filename: "unsupported.pdf", content_base64: Buffer.from("%PDF-1.7").toString("base64"), confirm: true,
  }, { headers: { cookie: admin } });
  assert.equal(unsupported.status, 415);
  const unsupportedBody = await unsupported.json();
  assert.equal(unsupportedBody.delegation, "fastapi_sidecar");
  assert.equal(unsupportedBody.upload.parser_status, "unsupported");

  const draft = await jsonRequest(base, "/v1/knowledge/upload", {
    filename: "json-fixture.json", content: JSON.stringify({ phase: 14, kind: "draft" }), title: "JSON draft",
  }, { headers: { cookie: admin } });
  assert.equal(draft.status, 200);
  const draftBody = await draft.json();
  assert.equal(draftBody.draft.review_required, true);
  const appliedDraft = await jsonRequest(base, "/v1/knowledge/uploads/apply", { upload_id: draftBody.upload.id, confirm: true }, { headers: { cookie: admin } });
  assert.equal(appliedDraft.status, 200);
  assert.equal((await appliedDraft.json()).applied, true);

  const importRoot = await mkdtemp(join(tmpdir(), "ivyea-ops-phase14-http-import-"));
  temporaryDirectories.push(importRoot);
  await writeFile(join(importRoot, "directory.md"), "directory phase fourteen fixture");
  const importDraft = await jsonRequest(base, "/v1/knowledge/import-directory", { root: importRoot, namespace: "phase14-http" }, { headers: { cookie: admin } });
  assert.equal(importDraft.status, 200);
  assert.equal((await importDraft.json()).import.confirm, false);
  const importApply = await jsonRequest(base, "/v1/knowledge/import-directory", { root: importRoot, namespace: "phase14-http", confirm: true }, { headers: { cookie: admin } });
  assert.equal(importApply.status, 200);
  assert.equal((await importApply.json()).import.summary.imported, 1);

  const sync = await jsonRequest(base, "/v1/retrieval/sync", {}, { headers: { cookie: admin } });
  assert.equal(sync.status, 200);
  assert.equal((await sync.json()).status, "complete");

  const versionOne = await jsonRequest(base, "/v1/knowledge/upload", {
    filename: "governed.md", id: "http-governed", content: "governed version one", confirm: true,
  }, { headers: { cookie: admin } });
  assert.equal(versionOne.status, 200);
  const versionTwo = await jsonRequest(base, "/v1/knowledge/upload", {
    filename: "governed.md", id: "http-governed", content: "governed version two", confirm: true,
  }, { headers: { cookie: admin } });
  assert.equal(versionTwo.status, 200);
  const versions = await fetch(`${base}/v1/knowledge/versions?card_id=http-governed`, { headers: { cookie: admin } });
  const versionRows = (await versions.json()).versions;
  const rollback = await jsonRequest(base, "/v1/knowledge/versions/rollback", {
    card_id: "http-governed", version_id: versionRows.find((row) => row.version === 1).id, confirm: true,
  }, { headers: { cookie: admin } });
  assert.equal(rollback.status, 200, await rollback.clone().text());
  assert.equal((await rollback.json()).applied, true);
  const governedFile = await fetch(`${base}/v1/knowledge/file?path=uploads%2F${encodeURIComponent("http-governed.md")}`, { headers: { cookie: admin } });
  assert.ok([200, 404].includes(governedFile.status));

  const governance = await fetch(`${base}/v1/knowledge/governance`, { headers: { cookie: admin } });
  assert.equal(governance.status, 200);
  assert.equal((await governance.json()).ok, true);
  const changes = await fetch(`${base}/v1/knowledge/changes`, { headers: { cookie: admin } });
  const rollbackEvent = (await changes.json()).changes.find((row) => row.kind === "rollback");
  const reviewDraft = await jsonRequest(base, "/v1/knowledge/changes/review", { event_id: rollbackEvent.event_id, decision: "approved" }, { headers: { cookie: admin } });
  assert.equal(reviewDraft.status, 200);
  assert.equal((await reviewDraft.json()).review_required, true);
  const reviewed = await jsonRequest(base, "/v1/knowledge/changes/review", { event_id: rollbackEvent.event_id, decision: "approved", confirm: true }, { headers: { cookie: admin } });
  assert.equal(reviewed.status, 200);
  assert.equal((await reviewed.json()).applied, true);

  const memory = await jsonRequest(base, "/v1/memory/write", {
    operation: "add", name: "http-phase14-memory", category: "facts", content: "token=http-memory-secret phase fourteen",
  }, { headers: { cookie: admin } });
  assert.equal(memory.status, 200);
  const episodes = await fetch(`${base}/v1/memory/episodes?query=phase%20fourteen`, { headers: { cookie: admin } });
  assert.equal(episodes.status, 200);
  assert.doesNotMatch(JSON.stringify(await episodes.json()), /http-memory-secret/);
  const reflect = await jsonRequest(base, "/v1/memory/reflect", {}, { headers: { cookie: admin } });
  assert.equal(reflect.status, 200);
  assert.equal((await reflect.json()).local, true);
  const prune = await jsonRequest(base, "/v1/memory/prune", { dry_run: true }, { headers: { cookie: admin } });
  assert.equal(prune.status, 200);
  assert.equal((await prune.json()).dry_run, true);

  const files = await fetch(`${base}/v1/knowledge/files`, { headers: { cookie: admin } });
  const fileRows = (await files.json()).uploads;
  const governedPath = fileRows.find((row) => row.name === "governed.md")?.path;
  assert.ok(governedPath);
  const deleted = await fetch(`${base}/v1/knowledge/file?path=${encodeURIComponent(governedPath)}`, { method: "DELETE", headers: { cookie: admin } });
  assert.equal(deleted.status, 200);
  assert.equal((await deleted.json()).deleted, true);

  const register = await jsonRequest(base, "/api/auth/register", { email: "phase14-http-user@example.com", password: "phase14-user-password" });
  assert.equal(register.status, 200);
  const users = new DatabaseSync(join(dataDir, "users.sqlite3"));
  users.prepare("UPDATE users SET status='active', approved_at=? WHERE email=?").run(Date.now(), "phase14-http-user@example.com");
  users.close();
  const userLogin = await jsonRequest(base, "/api/auth/login", { username: "phase14-http-user@example.com", password: "phase14-user-password" });
  const userCookie = cookieFrom(userLogin);
  const hidden = await fetch(`${base}/v1/knowledge/search?q=fixture`, { headers: { cookie: userCookie } });
  assert.equal(hidden.status, 200);
  assert.equal((await hidden.json()).results.some((row) => row.id.startsWith("http-fixture")), false);
});

test("isolates memory ownership and rejects non-admin writes and foreign sessions", async () => {
  const { base, dataDir } = await authFixture();
  const admin = await adminCookie(base);
  const sessionResponse = await jsonRequest(base, "/v1/chat/sessions", {}, { headers: { cookie: admin } });
  const sessionId = (await sessionResponse.json()).session_id;
  const write = await jsonRequest(base, "/v1/memory/write", { name: "private", category: "ops", content: "admin only", session_id: sessionId }, { headers: { cookie: admin } });
  assert.equal(write.status, 200);

  const email = "local-memory-user@example.com";
  const register = await jsonRequest(base, "/api/auth/register", { email, password: "user-password" });
  assert.equal(register.status, 200);
  const users = new DatabaseSync(join(dataDir, "users.sqlite3"));
  users.prepare("UPDATE users SET status='active', approved_at=? WHERE email=?").run(Date.now(), email);
  users.close();
  const login = await jsonRequest(base, "/api/auth/login", { username: email, password: "user-password" });
  const userCookie = cookieFrom(login);
  const denied = await jsonRequest(base, "/v1/memory/write", { name: "blocked", category: "ops", content: "no" }, { headers: { cookie: userCookie } });
  assert.equal(denied.status, 403);
  assert.equal((await denied.json()).error, "admin_required");
  const hidden = await fetch(`${base}/v1/memory/list`, { headers: { cookie: userCookie } });
  assert.equal(hidden.status, 200);
  assert.equal((await hidden.json()).total, 0);
  const foreign = await fetch(`${base}/v1/memory/list?session_id=${sessionId}`, { headers: { cookie: userCookie } });
  assert.equal(foreign.status, 403);
  assert.equal((await foreign.json()).error, "session_forbidden");
});

test("persists knowledge versions atomically and fails closed on limits, traversal, corruption, and future schema", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-knowledge-store-"));
  temporaryDirectories.push(dataDir);
  const first = new KnowledgeStore({ dataDir });
  first.upsertKnowledge({ id: "persisted", title: "First", body: "one" });
  first.upsertKnowledge({ id: "persisted", title: "Second", body: "two" });
  assert.equal(first.knowledgeVersions("persisted").length, 2);
  assert.throws(() => first.getKnowledgeByPath("../outside.md"), /traversal/);
  assert.throws(() => first.upsertKnowledge({ id: "too-large", title: "Too large", body: "x".repeat(50_001) }), /limit/);
  const second = new KnowledgeStore({ dataDir });
  second.upsertKnowledge({ id: "parallel-a", title: "A", body: "alpha" });
  second.upsertKnowledge({ id: "parallel-b", title: "B", body: "beta" });
  assert.equal(first.listKnowledge().length, 3);
  first.close();
  second.close();
  assert.equal((await stat(join(dataDir, "ivyea_knowledge.sqlite3"))).mode & 0o777, 0o600);

  const corruptDb = new DatabaseSync(join(dataDir, "ivyea_knowledge.sqlite3"));
  corruptDb.prepare("UPDATE knowledge_entries SET tags_json=? WHERE id=?").run("{bad-json", "persisted");
  corruptDb.close();
  const corrupt = new KnowledgeStore({ dataDir });
  assert.throws(() => corrupt.status(), (error) => error instanceof KnowledgeStoreCorruptionError && error.code === "knowledge_store_corrupt");
  corrupt.close();

  const newerDir = await mkdtemp(join(tmpdir(), "ivyea-ops-knowledge-newer-"));
  temporaryDirectories.push(newerDir);
  const newer = new KnowledgeStore({ dataDir: newerDir });
  newer.status();
  newer.close();
  const newerDb = new DatabaseSync(join(newerDir, "ivyea_knowledge.sqlite3"));
  newerDb.exec(`PRAGMA user_version = ${KNOWLEDGE_SCHEMA_VERSION + 1}`);
  newerDb.close();
  const unsupported = new KnowledgeStore({ dataDir: newerDir });
  assert.throws(() => unsupported.status(), (error) => error instanceof KnowledgeStoreSchemaError && error.code === "knowledge_store_schema_unsupported");
  unsupported.close();
});

test("exposes the Phase 11 read capability catalog and preserves source fields with scoped metadata", async () => {
  const fixtures = {
    "lingxing.status": {
      scope: { owner: "admin" },
      response: { enabled: true, connection: "fixture" },
    },
    "lingxing.read:fba_stock": {
      scope: { owner: "admin", session_id: "inventory-session" },
      response: ({ request }) => ({
        dataset: "fba_stock",
        rows: [{ asin: "B000FIXT01", available: 0, title: "Bearer secret" }],
        count: 1,
        synced_at: "2026-12-19T00:00:00Z",
        cached: true,
        params: request.body.params,
      }),
    },
    "store.inventory": {
      scope: { owner: "admin" },
      response: ({ request }) => ({
        rows: [],
        stores: [],
        summary: { total: 0, authorization: "should-not-escape" },
        params: request.params,
        synced_at: "2026-12-19T00:00:00Z",
        stale: "",
      }),
    },
  };
  const { base } = await authFixture({}, { businessFixtures: fixtures });
  const cookie = await adminCookie(base);

  const catalogResponse = await fetch(`${base}/v1/business/capabilities`, { headers: { cookie } });
  assert.equal(catalogResponse.status, 200);
  const catalogBody = await catalogResponse.json();
  assert.equal(catalogBody.fixture_only, true);
  assert.ok(catalogBody.capabilities.some((item) => item.capability === "lingxing.read" && item.sidecar_path === "/api/lingxing/read/{dataset}"));
  assert.equal(catalogBody.capabilities.find((item) => item.capability === "asin.inspect").risk, "R1");

  const read = await jsonRequest(base, "/v1/lingxing/read/fba_stock", {
    params: { sid: "123", offset: "0", length: "50" },
    force: false,
  }, { headers: { cookie, "x-ivyea-session": "inventory-session" } });
  assert.equal(read.status, 200);
  const readBody = await read.json();
  assert.equal(readBody.rows.length, 1);
  assert.equal(readBody.params.offset, 0);
  assert.equal(readBody.params.length, 50);
  assert.equal(readBody.capability, "lingxing.read");
  assert.equal(readBody.surface, "read");
  assert.match(readBody.query_id, /^[0-9a-f]{64}$/);
  assert.equal(readBody.provenance.query_id, readBody.query_id);
  assert.equal(readBody.provenance.sidecar_path, "/api/lingxing/read/{dataset}");
  assert.equal(readBody.provenance.scope.session_id, "inventory-session");
  assert.equal(readBody.rows[0].authorization, undefined);
  assert.equal(readBody.rows[0].title, "Bearer [redacted]");

  const inventory = await fetch(`${base}/v1/store/inventory?sids=123,456&target_days=60&warn_days=21&force=0`, { headers: { cookie } });
  assert.equal(inventory.status, 200);
  const inventoryBody = await inventory.json();
  assert.deepEqual(inventoryBody.rows, []);
  assert.deepEqual(inventoryBody.params, { sids: [123, 456], target_days: 60, warn_days: 21, force: false });
  assert.equal(inventoryBody.summary.authorization, undefined);
});

test("keeps Phase 11 upstream gaps, empty data, timeout, row, payload and response limits explicit", async () => {
  const missing = await authFixture();
  const missingCookie = await adminCookie(missing.base);
  const missingResponse = await fetch(`${missing.base}/v1/lingxing/status`, { headers: { cookie: missingCookie } });
  assert.equal(missingResponse.status, 503);
  const missingBody = await missingResponse.json();
  assert.equal(missingBody.error, "sidecar_required");
  assert.equal(missingBody.query_id, "");
  assert.equal(missingBody.data_gap.code, "sidecar_required");
  assert.equal(missingBody.provenance.fixture, false);

  const timeout = await authFixture({}, {
    businessFixtures: {
      "lingxing.status": {
        scope: { owner: "admin" },
        response: async () => {
          await new Promise((resolve) => setTimeout(resolve, 40));
          return { enabled: true };
        },
      },
    },
    businessReadonlyOptions: { timeoutMs: 5 },
  });
  const timeoutCookie = await adminCookie(timeout.base);
  const timeoutResponse = await fetch(`${timeout.base}/v1/lingxing/status`, { headers: { cookie: timeoutCookie } });
  assert.equal(timeoutResponse.status, 504);
  assert.equal((await timeoutResponse.json()).error, "upstream_timeout");

  const gaps = await authFixture({}, {
    businessFixtures: {
      "lingxing.status": {
        scope: { owner: "admin" },
        error: { code: "permission", detail: "provider denied secret access" },
      },
      "lingxing.read:sellers": {
        scope: { owner: "admin" },
        response: { dataset: "sellers", rows: [], count: 0, synced_at: "now", cached: true, params: {} },
      },
      "asin.inspect": {
        scope: { owner: "admin" },
        response: { asin: "B000FIXT01" },
      },
      "cockpit.ads": {
        scope: { owner: "admin" },
        response: {
          generated_at: "now", source: "fixture", scope: {}, totals: {}, prev_totals: null, delta: {},
          by_store: [], by_campaign: [], campaign_count: 0, configured_campaigns: 0, trend: [],
          anomalies: [], errors: [{ code: "store_unavailable", detail: "one store is stale" }],
        },
      },
    },
    businessReadonlyOptions: { maxRows: 1, maxResponseBytes: 1024 },
  });
  const gapsCookie = await adminCookie(gaps.base);
  const forbidden = await fetch(`${gaps.base}/v1/lingxing/status`, { headers: { cookie: gapsCookie } });
  assert.equal(forbidden.status, 403);
  assert.equal((await forbidden.json()).error, "upstream_forbidden");
  const partial = await fetch(`${gaps.base}/v1/cockpit/ads`, { headers: { cookie: gapsCookie } });
  assert.equal(partial.status, 200);
  const partialBody = await partial.json();
  assert.equal(partialBody.data_gap.code, "partial_upstream");
  assert.equal(partialBody.errors.length, 1);
  const incomplete = await jsonRequest(gaps.base, "/v1/amazon/asin/inspect", { asin: "B000FIXT01" }, { headers: { cookie: gapsCookie } });
  assert.equal(incomplete.status, 502);
  assert.equal((await incomplete.json()).error, "incomplete_payload");

  const rows = await jsonRequest(gaps.base, "/v1/lingxing/read/sellers", { params: {} }, { headers: { cookie: gapsCookie } });
  assert.equal(rows.status, 200);
  const rowsBody = await rows.json();
  assert.deepEqual(rowsBody.rows, []);

  const rowLimited = await authFixture({}, {
    businessFixtures: {
      "lingxing.read:sellers": {
        scope: { owner: "admin" },
        response: { dataset: "sellers", rows: [{ sid: 1 }, { sid: 2 }], count: 2, synced_at: "now", cached: false, params: {} },
      },
    },
    businessReadonlyOptions: { maxRows: 1 },
  });
  const rowCookie = await adminCookie(rowLimited.base);
  const rowResponse = await jsonRequest(rowLimited.base, "/v1/lingxing/read/sellers", { params: {} }, { headers: { cookie: rowCookie } });
  assert.equal(rowResponse.status, 413);
  assert.equal((await rowResponse.json()).error, "response_rows_too_large");

  const largeBody = "x".repeat(256 * 1024);
  const bodyResponse = await jsonRequest(rowLimited.base, "/v1/amazon/asin/inspect", { asin: "B000FIXT01", padding: largeBody }, { headers: { cookie: rowCookie } });
  assert.equal(bodyResponse.status, 413);
  assert.equal((await bodyResponse.json()).error, "request_too_large");

  const responseLimit = await authFixture({}, {
    businessFixtures: {
      "asin.inspect": {
        scope: { owner: "admin" },
        response: { asin: "B000FIXT01", valid: true, marketplace_hint: "US", note: "x".repeat(2_000) },
      },
    },
    businessReadonlyOptions: { maxResponseBytes: 1_024 },
  });
  const responseCookie = await adminCookie(responseLimit.base);
  const responseLimited = await jsonRequest(responseLimit.base, "/v1/amazon/asin/inspect", { asin: "B000FIXT01" }, { headers: { cookie: responseCookie } });
  assert.equal(responseLimited.status, 413);
  assert.equal((await responseLimited.json()).error, "response_too_large");
});

test("enforces Phase 11 authentication, admin scope, Origin, owner/session isolation and rate limits", async () => {
  const email = "phase11-user@example.com";
  const fixtures = {
    "lingxing.status": { scope: { owner: "admin" }, response: { enabled: true } },
    "asin.inspect": {
      scope: { owner: email, session_id: "user-session" },
      response: { asin: "B000FIXT01", valid: true, marketplace_hint: "US", note: "fixture" },
    },
  };
  const edge = await authFixture({ allowedOrigins: ["https://allowed.example"] }, {
    businessFixtures: fixtures,
    businessReadonlyOptions: { rateLimit: { max: 1, windowMs: 60_000 } },
  });
  const admin = await adminCookie(edge.base, { origin: "https://allowed.example" });
  const unauthenticated = await fetch(`${edge.base}/v1/asin/B000FIXT01`);
  assert.equal(unauthenticated.status, 401);

  const blockedOrigin = await fetch(`${edge.base}/v1/business/capabilities`, { headers: { cookie: admin, origin: "https://blocked.example" } });
  assert.equal(blockedOrigin.status, 403);
  assert.equal((await blockedOrigin.json()).detail, "origin not allowed");
  const adminRouteDenied = await fetch(`${edge.base}/v1/lingxing/status`, { headers: { cookie: admin, origin: "https://allowed.example" } });
  assert.equal(adminRouteDenied.status, 200);

  const register = await jsonRequest(edge.base, "/api/auth/register", { email, password: "user-password" }, { headers: { origin: "https://allowed.example" } });
  assert.equal(register.status, 200);
  const users = new DatabaseSync(join(edge.dataDir, "users.sqlite3"));
  users.prepare("UPDATE users SET status='active', approved_at=? WHERE email=?").run(Date.now(), email);
  users.close();
  const userLogin = await jsonRequest(edge.base, "/api/auth/login", { username: email, password: "user-password" }, { headers: { origin: "https://allowed.example" } });
  const user = cookieFrom(userLogin);
  const userAdminRoute = await fetch(`${edge.base}/v1/lingxing/status`, { headers: { cookie: user, origin: "https://allowed.example" } });
  assert.equal(userAdminRoute.status, 403);
  assert.equal((await userAdminRoute.json()).error, "admin_required");

  const userRead = await jsonRequest(edge.base, "/v1/amazon/asin/inspect", { asin: "B000FIXT01" }, { headers: { cookie: user, origin: "https://allowed.example", "x-ivyea-session": "user-session" } });
  assert.equal(userRead.status, 200);
  const foreignSession = await jsonRequest(edge.base, "/v1/amazon/asin/inspect", { asin: "B000FIXT01" }, { headers: { cookie: user, origin: "https://allowed.example", "x-ivyea-session": "other-session" } });
  assert.equal(foreignSession.status, 503);
  assert.equal((await foreignSession.json()).error, "sidecar_required");
  const foreignOwner = await jsonRequest(edge.base, "/v1/amazon/asin/inspect", { asin: "B000FIXT01" }, { headers: { cookie: admin, origin: "https://allowed.example", "x-ivyea-session": "user-session" } });
  assert.equal(foreignOwner.status, 503);

  const first = await fetch(`${edge.base}/v1/lingxing/status`, { headers: { cookie: admin, origin: "https://allowed.example", "x-ivyea-session": "rate-session" } });
  assert.equal(first.status, 200);
  const limited = await fetch(`${edge.base}/v1/lingxing/status`, { headers: { cookie: admin, origin: "https://allowed.example", "x-ivyea-session": "rate-session" } });
  assert.equal(limited.status, 429);
  assert.equal((await limited.json()).error, "upstream_rate_limited");
});

test("keeps selected domain writes and method mismatches explicitly sidecar-owned", async () => {
  const { base } = await authFixture();
  const cookie = await adminCookie(base);
  const wrongMethod = await jsonRequest(base, "/v1/lingxing/status", {}, { headers: { cookie } });
  assert.equal(wrongMethod.status, 405);
  assert.equal(wrongMethod.headers.get("allow"), "GET");
  for (const path of [
    "/v1/lingxing/probe",
    "/v1/lingxing/operate",
    "/v1/lingxing/optimizer",
    "/v1/cockpit/ads/adjust",
    "/v1/cockpit/sync",
    "/v1/amazon/audit",
    "/v1/inventory/update",
    "/v1/orders/update",
    "/v1/automation/run",
    "/v1/erp/product/publish",
  ]) {
    const response = await fetch(`${base}${path}`, { method: "POST", headers: { cookie } });
    assert.equal(response.status, 501, path);
    assert.equal((await response.json()).boundary, path.startsWith("/v1/erp") ? "candidate_only_preview" : "fastapi_sidecar");
  }
  const sidecarApi = await fetch(`${base}/api/lingxing/status`, { headers: { cookie } });
  assert.equal(sidecarApi.status, 503);
});
