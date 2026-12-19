import assert from "node:assert/strict";
import { createServer } from "node:http";
import { connect as netConnect } from "node:net";
import { DatabaseSync } from "node:sqlite";
import { mkdtemp, mkdir, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";
import bcrypt from "bcryptjs";

import { AuthService, SESSION_MAX_AGE_SECONDS, decodeSession, issueSession } from "./auth.mjs";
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
