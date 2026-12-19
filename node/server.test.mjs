import assert from "node:assert/strict";
import { createServer } from "node:http";
import { connect as netConnect } from "node:net";
import { DatabaseSync } from "node:sqlite";
import { access, mkdtemp, mkdir, readFile, stat, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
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

afterEach(async () => {
  while (servers.length) await close(servers.pop());
  while (temporaryDirectories.length) await rm(temporaryDirectories.pop(), { recursive: true, force: true });
});

test("rejects backend URLs that could hide credentials or queries", () => {
  assert.throws(() => parseBackendUrl("ftp://localhost:8001"), /http/);
  assert.throws(() => parseBackendUrl("http://user:pass@localhost:8001"), /only scheme/);
  assert.throws(() => parseBackendUrl("http://localhost:8001?token=secret"), /only scheme/);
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

  const tamperedToken = issueSession("admin", "admin", "fixture-secret").slice(0, -1) + "x";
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

test("owns core settings writes locally while keeping probes on FastAPI boundary", async () => {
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
    body: JSON.stringify({ source: {} }),
  });
  assert.equal(probe.status, 418);
  assert.deepEqual(await probe.json(), { sidecar: true, method: "POST", url: "/api/data-sources/probe" });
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
