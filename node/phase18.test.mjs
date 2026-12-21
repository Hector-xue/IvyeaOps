import assert from "node:assert/strict";
import { createServer } from "node:http";
import { connect as netConnect } from "node:net";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { RuntimeService } from "./runtime.mjs";
import { TerminalService, TerminalStore, parseCliEvents } from "./runtime-terminal.mjs";

const directories = [];
const servers = [];

async function dataDir(prefix = "ivyea-ops-phase18-") {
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
  throw new Error(`phase18 wait timed out after ${timeoutMs}ms`);
}

function fixtureAuth() {
  return {
    principal(request) {
      const user = String(request.headers["x-phase18-user"] || "alice");
      return { id: user, email: `${user}@example.test`, role: "user", tenant_id: String(request.headers["x-phase18-tenant"] || "tenant-a") };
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

async function runtimeServer(directory, options = {}) {
  const runtime = new RuntimeService({
    dataDir: directory,
    authService: fixtureAuth(),
    provider: fixtureProvider(),
    jobOptions: { autoStart: false, tickMs: 10 },
    terminalOptions: { tickMs: 10, ...(options.terminalOptions || {}) },
  });
  const server = createServer(async (request, response) => {
    const pathname = new URL(request.url || "/", "http://phase18.local").pathname;
    try {
      if (!(await runtime.handle(request, response, pathname))) {
        response.writeHead(404, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: "not_found" }));
      }
    } catch (error) {
      if (!response.headersSent) {
        response.writeHead(error.status || 500, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: error.code || "phase18_runtime_error", detail: error.detail || error.message }));
      } else response.destroy(error);
    }
  });
  server.on("upgrade", (request, socket, head) => {
    if (!runtime.handleUpgrade(request, socket, head)) socket.destroy();
  });
  const base = await listen(server);
  return { runtime, server, base };
}

async function closeServer(server, runtime) {
  runtime?.close();
  if (!server?.listening) return;
  await new Promise((resolve) => server.close(resolve));
}

async function jsonRequest(base, path, options = {}) {
  const response = await fetch(`${base}${path}`, {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: { ...(options.body === undefined ? {} : { "content-type": "application/json" }), "x-phase18-user": options.user || "alice", "x-phase18-tenant": options.tenant || "tenant-a", ...(options.headers || {}) },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const body = await response.json();
  return { response, body };
}

function streamResponse(writeResult = true) {
  const chunks = [];
  const listeners = new Map();
  return {
    chunks,
    writableEnded: false,
    writeHead() {},
    write(chunk) { chunks.push(Buffer.from(chunk)); return writeResult; },
    end(chunk = "") { if (chunk) this.write(chunk); this.writableEnded = true; listeners.get("close")?.(); },
    once(name, listener) { listeners.set(name, listener); },
    close() { listeners.get("close")?.(); },
    body() { return Buffer.concat(chunks).toString("utf8"); },
  };
}

function clientFrame(value) {
  const body = Buffer.from(JSON.stringify(value), "utf8");
  const mask = Buffer.from([0x13, 0x37, 0x42, 0x99]);
  let header;
  if (body.length < 126) header = Buffer.from([0x81, 0x80 | body.length]);
  else { header = Buffer.alloc(4); header[0] = 0x81; header[1] = 0xfe; header.writeUInt16BE(body.length, 2); }
  const encoded = Buffer.alloc(body.length);
  for (let index = 0; index < body.length; index += 1) encoded[index] = body[index] ^ mask[index % 4];
  return Buffer.concat([header, mask, encoded]);
}

function parseServerFrame(buffer) {
  if (buffer.length < 2) return null;
  const opcode = buffer[0] & 0x0f;
  let length = buffer[1] & 0x7f;
  let offset = 2;
  if (length === 126) { if (buffer.length < 4) return null; length = buffer.readUInt16BE(2); offset = 4; }
  else if (length === 127) { if (buffer.length < 10) return null; length = Number(buffer.readBigUInt64BE(2)); offset = 10; }
  if (buffer.length < offset + length) return null;
  return { opcode, payload: buffer.subarray(offset, offset + length), rest: buffer.subarray(offset + length) };
}

async function openWebSocket(base, sessionId, user = "alice") {
  const url = new URL(base);
  const key = Buffer.from("phase18-websocket-key").toString("base64");
  const socket = netConnect(Number(url.port), url.hostname);
  let buffer = Buffer.alloc(0);
  const frames = [];
  const waiters = [];
  let handshake = "";
  let settled = false;
  const consume = () => {
    const marker = buffer.indexOf(Buffer.from("\r\n\r\n"));
    if (!handshake && marker >= 0) {
      handshake = buffer.subarray(0, marker + 4).toString("utf8");
      buffer = buffer.subarray(marker + 4);
    }
    if (!handshake) return;
    while (true) {
      const frame = parseServerFrame(buffer);
      if (!frame) break;
      buffer = frame.rest;
      if (frame.opcode === 1) {
        const value = JSON.parse(frame.payload.toString("utf8"));
        if (waiters.length) waiters.shift()(value);
        else frames.push(value);
      }
    }
  };
  socket.on("data", (chunk) => { buffer = Buffer.concat([buffer, chunk]); consume(); });
  const connected = new Promise((resolve, reject) => {
    socket.once("connect", () => {
      socket.write(`GET /v1/terminal/sessions/${sessionId}/ws HTTP/1.1\r\nHost: ${url.host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: ${key}\r\nSec-WebSocket-Version: 13\r\nX-Phase18-User: ${user}\r\nX-Phase18-Tenant: tenant-a\r\n\r\n`);
    });
    const timer = setTimeout(() => reject(new Error("websocket handshake timed out")), 2_000);
    const check = () => {
      if (!handshake) return;
      clearTimeout(timer);
      if (!handshake.includes("101 Switching Protocols")) reject(new Error(`unexpected handshake: ${handshake}`));
      else resolve();
    };
    socket.on("data", check);
    socket.once("error", reject);
  });
  await connected;
  return {
    socket,
    handshake,
    frames,
    next(timeoutMs = 2_000) {
      if (frames.length) return Promise.resolve(frames.shift());
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error("websocket frame timed out")), timeoutMs);
        waiters.push((value) => { clearTimeout(timer); resolve(value); });
      });
    },
    send(value) { socket.write(clientFrame(value)); },
    close() { if (!settled) { settled = true; socket.end(clientFrame({ type: "close" })); } },
  };
}

afterEach(async () => {
  for (const server of servers.splice(0)) await closeServer(server, null);
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("terminal HTTP lifecycle, owner isolation, durable audit and SSE replay", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const created = await jsonRequest(base, "/v1/terminal/sessions", { body: { command: "fixture.sleep", payload: { ms: 500 }, title: "Fixture shell" } });
    assert.equal(created.response.status, 201);
    const sessionId = created.body.session.id;
    const processId = created.body.process.id;
    assert.equal(created.body.session.status, "live");
    const foreign = await jsonRequest(base, `/v1/terminal/sessions/${sessionId}`, { user: "bob" });
    assert.equal(foreign.response.status, 404);

    const resized = await jsonRequest(base, `/v1/terminal/sessions/${sessionId}/resize`, { body: { cols: 120, rows: 40 } });
    assert.equal(resized.body.session.cols, 120);
    const input = await jsonRequest(base, `/v1/terminal/sessions/${sessionId}/input`, { body: { data: "hello" } });
    assert.equal(input.response.status, 200);
    assert.equal(input.body.event.event, "input");
    const audit = await jsonRequest(base, `/v1/terminal/sessions/${sessionId}/audit`);
    assert.ok(audit.body.audit.some((entry) => entry.action === "terminal_input"));

    const closed = await jsonRequest(base, `/v1/processes/${processId}/stop`, { method: "POST", body: {} });
    assert.equal(closed.response.status, 200);
    const stopped = await waitFor(async () => (await jsonRequest(base, `/v1/processes/${processId}`)).body.process, (process) => process.status === "cancelled");
    assert.equal(stopped.signal, "SIGTERM");

    const progress = await jsonRequest(base, "/v1/terminal/sessions", { body: { command: "fixture.progress", payload: { steps: 4, delay_ms: 2 } } });
    const progressId = progress.body.session.id;
    await waitFor(async () => (await jsonRequest(base, `/v1/terminal/sessions/${progressId}`)).body.session, (session) => session.status === "closed");
    const stream = await fetch(`${base}/v1/terminal/sessions/${progressId}/events?from=0`, { headers: { "x-phase18-user": "alice", "x-phase18-tenant": "tenant-a" } });
    const body = await stream.text();
    assert.equal(stream.status, 200);
    assert.match(body, /event: created/);
    assert.match(body, /event: progress/);
    assert.match(body, /event: exit/);
    assert.match(body, /seq/);
  } finally {
    await closeServer(server, runtime);
  }
});

test("SSE heartbeat, bounded backpressure, seq resume and idle cleanup", async () => {
  const directory = await dataDir();
  const service = new TerminalService({ dataDir: directory, autoStart: false, tickMs: 10, idleMs: 1_000 });
  try {
    const replay = service.createSession({ id: "phase18-sse", owner: "alice@example.test", tenantId: "tenant-a", command: "fixture.progress", payload: { steps: 3, delay_ms: 2 }, autoStart: false });
    const live = streamResponse();
    assert.equal(service.subscribe(replay.session.id, live, { from: 0 }), true);
    service.startProcess(replay.process.id);
    const final = await waitFor(() => service.getProcess(replay.process.id), (process) => process.status === "succeeded");
    assert.equal(final.exit_code, 0);
    live.close();
    const events = service.listEvents(replay.session.id);
    const exit = events.find((event) => event.event === "exit");
    const resumed = streamResponse();
    assert.equal(service.subscribe(replay.session.id, resumed, { from: Math.max(0, exit.seq - 2) }), true);
    assert.match(resumed.body(), /event: progress/);
    assert.match(resumed.body(), /event: exit/);
    assert.match(resumed.body(), /seq/);

    const heartbeat = service.createSession({ id: "phase18-heartbeat", owner: "alice@example.test", tenantId: "tenant-a", command: "fixture.sleep", autoStart: false });
    const heartbeatResponse = streamResponse();
    service.subscribe(heartbeat.session.id, heartbeatResponse, { from: 0 });
    await wait(560);
    assert.match(heartbeatResponse.body(), /: heartbeat/);
    heartbeatResponse.close();

    const bounded = service.createSession({ id: "phase18-backpressure", owner: "alice@example.test", tenantId: "tenant-a", command: "fixture.progress", payload: { steps: 20, delay_ms: 1 }, autoStart: false });
    service.startProcess(bounded.process.id);
    await waitFor(() => service.getProcess(bounded.process.id), (process) => process.status === "succeeded");
    const slow = streamResponse(false);
    service.subscribe(bounded.session.id, slow, { from: 0, maxQueue: 8 });
    assert.equal(slow.writableEnded, true);

    const idle = service.createSession({ id: "phase18-idle", owner: "alice@example.test", tenantId: "tenant-a", command: "fixture.echo", autoStart: false });
    service.clock = () => Date.now() + 2_000;
    assert.ok(service.cleanup().some((session) => session.id === idle.session.id));
    assert.equal(service.getSession(idle.session.id).status, "closed");
  } finally {
    service.close();
  }
});

test("allowlist, cwd/env policy, approval, timeout, output limit and process management", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory, { terminalOptions: { maxConcurrent: 2 } });
  try {
    const command = await jsonRequest(base, "/v1/terminal/sessions", { body: { command: "bash" } });
    assert.equal(command.response.status, 403);
    assert.equal(command.body.error, "command_not_allowed");
    const cwd = await jsonRequest(base, "/v1/terminal/sessions", { body: { cwd: "/tmp" } });
    assert.equal(cwd.response.status, 422);
    assert.equal(cwd.body.error, "cwd_not_allowed");
    const env = await jsonRequest(base, "/v1/terminal/sessions", { body: { env: { TOKEN: "secret" } } });
    assert.equal(env.response.status, 422);
    assert.equal(env.body.error, "environment_not_allowed");

    const pending = await jsonRequest(base, "/v1/terminal/sessions", { body: { command: "fixture.echo", approval_required: true } });
    assert.equal(pending.body.process.status, "waiting_approval");
    const approved = await jsonRequest(base, `/v1/terminal/sessions/${pending.body.session.id}/approve`, { body: { approved: true } });
    assert.equal(approved.body.process.status, "running");
    const approvedFinal = await waitFor(async () => (await jsonRequest(base, `/v1/processes/${pending.body.process.id}`)).body.process, (process) => process.status === "succeeded");
    assert.equal(approvedFinal.exit_code, 0);

    const truncated = await jsonRequest(base, "/v1/terminal/sessions", { body: { command: "fixture.progress", payload: { steps: 100, delay_ms: 1 }, max_output_bytes: 256 } });
    const truncatedFinal = await waitFor(async () => (await jsonRequest(base, `/v1/processes/${truncated.body.process.id}`)).body.process, (process) => ["failed", "succeeded"].includes(process.status));
    assert.equal(truncatedFinal.status, "failed");
    assert.equal(truncatedFinal.error.code, "output_limit");

    const timeout = await jsonRequest(base, "/v1/processes", { body: { command: "fixture.sleep", payload: { ms: 500 }, max_runtime_ms: 50 } });
    const timeoutFinal = await waitFor(async () => (await jsonRequest(base, `/v1/processes/${timeout.body.process.id}`)).body.process, (process) => ["timed_out", "succeeded"].includes(process.status));
    assert.equal(timeoutFinal.status, "timed_out");

    const long = await jsonRequest(base, "/v1/processes", { body: { command: "fixture.sleep", payload: { ms: 500 } } });
    const second = await jsonRequest(base, "/v1/processes", { body: { command: "fixture.sleep", payload: { ms: 500 } } });
    const third = await jsonRequest(base, "/v1/processes", { body: { command: "fixture.sleep", payload: { ms: 500 } } });
    assert.equal(long.response.status, 202);
    assert.equal(second.response.status, 202);
    assert.equal(third.response.status, 429);
    await jsonRequest(base, `/v1/processes/${long.body.process.id}/kill`, { method: "POST", body: {} });
    await jsonRequest(base, `/v1/processes/${second.body.process.id}/kill`, { method: "POST", body: {} });
    await waitFor(async () => (await jsonRequest(base, `/v1/processes/${long.body.process.id}`)).body.process, (process) => process.status === "killed");
    await waitFor(async () => (await jsonRequest(base, `/v1/processes/${second.body.process.id}`)).body.process, (process) => process.status === "killed");
    const restarted = await jsonRequest(base, `/v1/processes/${timeout.body.process.id}/restart`, { method: "POST", body: {} });
    assert.equal(restarted.response.status, 202);
    assert.equal(restarted.body.restarted.session.id, timeout.body.session.id);
  } finally {
    await closeServer(server, runtime);
  }
});

test("durable orphan recovery and CLI event parser keep secrets out of records", async () => {
  const directory = await dataDir();
  const store = new TerminalStore({ dataDir: directory });
  const created = store.createSession({ owner: "alice@example.test", tenantId: "tenant-a", command: "fixture.sleep", payload: { ms: 1000 }, autoStart: false });
  store.startProcess(created.process.id);
  store.close();
  const service = new TerminalService({ dataDir: directory, autoStart: false, tickMs: 10 });
  try {
    assert.equal(service.getProcess(created.process.id).status, "orphaned");
    assert.ok(service.auditLog({ sessionId: created.session.id }).some((entry) => entry.action === "process_orphaned"));
    const events = parseCliEvents('{"type":"tool","content":{"token":"fixture-secret"}}\n{"type":"permission","content":"Bearer abc"}\n{"type":"usage","usage":{"input_tokens":2}}');
    assert.deepEqual(events.map((event) => event.type), ["tool", "permission", "usage"]);
    assert.doesNotMatch(JSON.stringify(events), /fixture-secret|Bearer abc/);
  } finally {
    service.close();
  }
});

test("native terminal websocket handshake, ping, input and close framing", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const created = await jsonRequest(base, "/v1/terminal/sessions", { body: { command: "fixture.sleep", payload: { ms: 500 } } });
    const ws = await openWebSocket(base, created.body.session.id);
    try {
      assert.match(ws.handshake, /101 Switching Protocols/);
      const first = await ws.next();
      assert.ok(["system", "output"].includes(first.type));
      ws.send({ type: "ping" });
      const pong = await waitFor(() => ws.frames.find((frame) => frame.type === "pong") || null, (frame) => Boolean(frame));
      ws.frames.splice(ws.frames.indexOf(pong), 1);
      assert.equal(pong.type, "pong");
      ws.send({ type: "resize", cols: 100, rows: 30 });
      ws.send({ type: "input", data: "hello" });
      const output = await waitFor(() => ws.frames.find((frame) => frame.type === "output") || null, (frame) => Boolean(frame));
      assert.match(output.data, /fixture\.input hello/);
      ws.send({ type: "close" });
      const process = await waitFor(async () => (await jsonRequest(base, `/v1/terminal/sessions/${created.body.session.id}/process`)).body.process, (value) => value.status === "cancelled");
      assert.equal(process.signal, "SIGTERM");
    } finally {
      ws.close();
    }
  } finally {
    await closeServer(server, runtime);
  }
});

test("CLI runtime route parses fixture JSONL while real CLI remains delegated", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const parsed = await jsonRequest(base, "/v1/cli/parse", { body: { text: '{"type":"text","content":"hello"}\n{"type":"tool","name":"fixture"}' } });
    assert.equal(parsed.response.status, 200);
    assert.deepEqual(parsed.body.events.map((event) => event.type), ["text", "tool"]);
    const delegated = await jsonRequest(base, "/v1/cli/sessions", { body: {} });
    assert.equal(delegated.response.status, 503);
    assert.equal(delegated.body.error, "sidecar_required");
    assert.equal(delegated.body.delegation, "fastapi_sidecar");
  } finally {
    await closeServer(server, runtime);
  }
});
