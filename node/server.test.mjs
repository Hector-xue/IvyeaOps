import assert from "node:assert/strict";
import { createServer } from "node:http";
import { connect as netConnect } from "node:net";
import { mkdtemp, mkdir, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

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
  const edge = createEdgeServer({ distDir: await fixtureDist() });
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

test("reports a clear 503 when the Node edge has no FastAPI sidecar", async () => {
  const edge = createEdgeServer({ distDir: await fixtureDist() });
  const base = await listen(edge);
  const response = await fetch(`${base}/api/auth/me`);
  assert.equal(response.status, 503);
  const body = await response.json();
  assert.equal(body.runtime, "node-edge");
  assert.match(body.hint, /IVYEA_OPS_BACKEND_URL/);
});

test("rejects business WebSocket traffic without a FastAPI sidecar", async () => {
  const edge = createEdgeServer({ distDir: await fixtureDist() });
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
  const edge = createEdgeServer({ distDir: await fixtureDist(), backendUrl: backendBase });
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
  const edge = createEdgeServer({ distDir: await fixtureDist(), backendUrl: backendBase });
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
