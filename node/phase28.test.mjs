import assert from "node:assert/strict";
import { createServer as createHttpServer } from "node:http";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { FixtureProvider } from "./runtime-provider.mjs";
import { RuntimeService } from "./runtime.mjs";

const directories = [];
const servers = [];
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
};

async function dataDir(prefix = "ivyea-ops-phase28-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    principal(request) {
      const user = String(request.headers["x-phase28-user"] || "alice");
      const role = String(request.headers["x-phase28-role"] || "user");
      const tenant = String(request.headers["x-phase28-tenant"] || "tenant-a");
      return { id: user, email: `${user}@example.test`, role, tenant_id: tenant, permissions: [] };
    },
    ensureOrigin() {},
  };
}

function fixtureProvider(dataDir) {
  return new FixtureProvider({
    dataDir,
    env: runtimeEnv,
    settings: { ivyea_agent_provider: "fixture", ivyea_agent_model: "fixture-chat" },
  });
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
    env: runtimeEnv,
    provider: options.provider || fixtureProvider(directory),
    mcpTools: options.mcpTools,
    jobOptions: { autoStart: false, ...(options.jobOptions || {}) },
    leaseMs: options.leaseMs,
  });
  const server = createHttpServer(async (request, response) => {
    const pathname = new URL(request.url || "/", "http://phase28.local").pathname;
    try {
      if (!(await runtime.handle(request, response, pathname))) {
        response.writeHead(404, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: "not_found" }));
      }
    } catch (error) {
      if (!response.headersSent) {
        response.writeHead(error.status || 500, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: error.code || "phase28_runtime_error", detail: error.detail || error.message }));
      } else response.destroy(error);
    }
  });
  const base = await listen(server);
  return { runtime, server, base };
}

async function stop(runtime, server) {
  runtime?.close();
  if (server?.listening) await new Promise((resolve) => server.close(resolve));
}

function headers(options = {}) {
  return {
    "x-phase28-user": options.user || "alice",
    "x-phase28-tenant": options.tenant || "tenant-a",
    ...(options.role ? { "x-phase28-role": options.role } : {}),
    ...(options.headers || {}),
  };
}

async function request(base, path, options = {}) {
  const response = await fetch(`${base}${path}`, {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: { ...(options.body === undefined ? {} : { "content-type": "application/json" }), ...headers(options) },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, body, raw };
}

async function wait(ms) {
  await new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(read, predicate = (value) => Boolean(value), timeoutMs = 5_000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const value = await read();
    if (await predicate(value)) return value;
    await wait(10);
  }
  throw new Error(`phase28 wait timed out after ${timeoutMs}ms`);
}

function eventNames(raw) {
  return [...String(raw).matchAll(/^event: ([^\r\n]+)$/gm)].map((match) => match[1]);
}

function assertOrdered(values, expected) {
  let cursor = -1;
  for (const value of expected) {
    const next = values.indexOf(value, cursor + 1);
    assert.notEqual(next, -1, `missing or out-of-order event ${value}: ${values.join(",")}`);
    cursor = next;
  }
}

afterEach(async () => {
  for (const server of servers.splice(0)) {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("Phase 28 exposes the IvyeAgent v1 compatibility surface and runs offline FixtureProvider chat", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const health = await request(base, "/v1/health");
    assert.equal(health.response.status, 200);
    assert.equal(health.body.runtime, "node-native");
    assert.equal(health.body.provider.provider, "fixture");
    assert.equal(health.body.provider.external_enabled, false);
    assert.equal(health.body.compatibility.complete, false);
    assert.equal(health.body.compatibility.provider_boundary.default, "fixture-only");
    assert.equal(health.body.capabilities.chat_stream, true);
    assert.equal(health.body.capabilities.mcp_idempotency, true);
    assert.equal(health.body.capabilities.external_mcp, false);
    assert.equal(health.body.boundaries.runtime_compatibility.complete, false);

    const bootstrap = await request(base, "/v1/system/bootstrap");
    assert.equal(bootstrap.response.status, 200);
    assert.equal(bootstrap.body.complete, false);
    assert.equal(bootstrap.body.not_complete, true);
    assert.equal(bootstrap.body.runtime_compatibility.lifecycle.durable_store, "RuntimeStore");
    assert.ok(bootstrap.body.runtime_compatibility.routes.native.includes("/v1/chat/stream"));
    assert.equal(bootstrap.body.safety.no_external_network, true);

    const manifest = await request(base, "/v1/manifest");
    assert.equal(manifest.response.status, 200);
    assert.equal(manifest.body.complete, false);
    assert.ok(manifest.body.routes.runtime_native.includes("/v1/chat"));
    assert.ok(manifest.body.routes.runtime_fixture_only.some((route) => route.includes("fixture")));
    assert.ok(manifest.body.routes.sidecar_required.some((route) => route.includes("service/start")));

    const skills = await request(base, "/v1/skills");
    assert.equal(skills.response.status, 200);
    assert.equal(skills.body.source, "node_fixture");
    const providers = await request(base, "/v1/model/providers");
    assert.equal(providers.response.status, 200);
    assert.ok(providers.body.providers.some((provider) => provider.id === "fixture"));
    assert.equal((await request(base, "/v1/retrieval/status")).response.status, 200);
    assert.equal((await request(base, "/v1/knowledge/search?q=fixture")).response.status, 200);
    assert.equal((await request(base, "/v1/memory/list")).response.status, 200);

    const chat = await request(base, "/v1/chat", { body: { message: "compatibility chat" } });
    assert.equal(chat.response.status, 200);
    assert.equal(chat.body.ok, true);
    assert.match(chat.body.text, /^fixture:/);
    const sessionId = chat.body.session_id;
    const session = await request(base, `/v1/chat/sessions/${sessionId}`);
    assert.deepEqual(session.body.session.messages.map((message) => message.role), ["user", "assistant"]);
    assert.equal(session.body.session.checkpoint.state.status, "completed");

    const stream = await request(base, "/v1/chat/stream", { body: { message: "compatibility stream" } });
    assert.equal(stream.response.status, 200);
    assertOrdered(eventNames(stream.raw), ["live_begin", "start", "token", "final", "live_end"]);
    assert.match(stream.raw, /fixture: compatibility stream/);

    const status = await request(base, "/v1/system/service/status");
    assert.equal(status.response.status, 200);
    assert.equal(status.body.sidecar_required, true);
    assert.equal(status.body.controls.start, false);
    const start = await request(base, "/v1/system/service/start", { method: "POST", role: "admin", body: {} });
    assert.equal(start.response.status, 501);
    assert.equal(start.body.executed, false);
    assert.equal((await request(base, "/v1/auth", { role: "admin" })).body.providers[0].status, "sidecar_required");
    assert.equal(runtime.health().compatibility.complete, false);
  } finally {
    await stop(runtime, server);
  }
});

test("normalizes text, token, vision, tool and result chunks through a durable MCP lifecycle", async () => {
  const directory = await dataDir();
  let rounds = 0;
  let attempts = 0;
  const provider = {
    health: () => ({
      provider: "fixture", configured: true, available: true, model: "fixture-chat", external_enabled: false,
      capabilities: { chat: true, stream: true, tools: true, vision: true },
    }),
    async *stream({ messages }) {
      rounds += 1;
      if (messages.some((message) => message.role === "tool")) {
        yield { type: "text", text: "after-tool" };
        yield { type: "meta", finish_reason: "stop", usage: { total_tokens: 4 }, model: "fixture-chat" };
        return;
      }
      yield { type: "vision_tier", data: { tier: "T1", secret: "token=vision-secret" } };
      yield { type: "text", text: "before-" };
      yield { type: "token", text: "chunk-" };
      yield { type: "tool_use", id: "call-28", name: "fixture.echo", arguments: { value: "token=provider-secret" } };
      yield { type: "tool_result", tool_use_id: "provider-result", name: "fixture.echo", result: { secret: "Bearer provider-token" } };
    },
  };
  const { runtime, server, base } = await runtimeServer(directory, {
    provider,
    mcpTools: [{
      name: "fixture.echo",
      description: "Phase 28 echo fixture",
      fixture: true,
      source: "node-fixture",
      scopes: ["read"],
      risk: "R0",
      maxRetries: 1,
      inputSchema: { type: "object", properties: { value: { type: "string" } }, required: ["value"] },
      async handler(args) {
        attempts += 1;
        if (attempts === 1) throw new Error("transient fixture failure");
        return { echoed: args.value, secret: "Bearer tool-token" };
      },
    }],
  });
  try {
    const streamed = await request(base, "/v1/chat/stream", {
      body: { message: "run the fixture loop", use_tools: true, approval: "auto", tool_retry: true, idempotency_key: "phase28-turn" },
    });
    assert.equal(streamed.response.status, 200);
    assert.match(streamed.raw, /after-tool/);
    assertOrdered(eventNames(streamed.raw), ["start", "vision_tier", "text", "token", "tool_call", "tool_result", "final", "live_end"]);
    assert.equal(rounds, 2);
    assert.equal(attempts, 2);
    assert.doesNotMatch(streamed.raw, /vision-secret|provider-secret|provider-token|tool-token/);

    const sessionId = streamed.raw.match(/"session_id":"([A-Za-z0-9_-]+)"/)?.[1];
    assert.ok(sessionId);
    const task = runtime.store.latestTask(sessionId);
    assert.equal(task.status, "completed");
    const events = runtime.store.listEvents(sessionId, { taskId: task.id });
    assertOrdered(events.map((event) => event.event), ["start", "vision_tier", "text", "token", "tool_use", "tool_result", "audit", "final", "live_end"]);
    assert.doesNotMatch(JSON.stringify(events), /vision-secret|provider-secret|provider-token|tool-token/);
    const assistant = runtime.store.listMessages(sessionId).at(-1);
    assert.equal(assistant.role, "assistant");
    assert.equal(assistant.metadata.vision_tier.tier, "T1");
    assert.equal(assistant.metadata.vision_tier.secret, "[REDACTED]");
    assert.equal(runtime.store.getCheckpoint(sessionId).state.status, "completed");

    const replay = await request(base, `/v1/chat/sessions/${sessionId}/live?from=0`);
    assert.equal(replay.response.status, 200);
    assert.match(replay.raw, /event: final/);
    assert.match(replay.raw, /event: live_end/);
    assert.doesNotMatch(replay.raw, /provider-token|tool-token/);

    const firstCall = await request(base, "/v1/mcp/tools/call", {
      body: { name: "fixture.echo", arguments: { value: "idempotent" }, idempotency_key: "phase28-direct-call", session_id: sessionId },
    });
    const secondCall = await request(base, "/v1/mcp/tools/call", {
      body: { name: "fixture.echo", arguments: { value: "idempotent" }, idempotency_key: "phase28-direct-call", session_id: sessionId },
    });
    assert.equal(firstCall.response.status, 200);
    assert.equal(secondCall.response.status, 200);
    assert.equal(secondCall.body.replayed, true);
    assert.doesNotMatch(JSON.stringify(secondCall.body), /tool-token/);
    assert.ok(runtime.mcp.auditLog({ sessionId }).length >= 2);
  } finally {
    await stop(runtime, server);
  }
});

test("persists permission/question interrupts, resumes the same turn, and isolates rewind branches", async () => {
  const directory = await dataDir();
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: { stream: true } }),
    async *stream() {
      yield { type: "permission_request", payload: { title: "Approve fixture" } };
      yield { type: "question_request", questions: [{ id: "marketplace", options: ["US"] }] };
      yield { type: "token", text: "resumed" };
      yield { type: "meta", finish_reason: "stop" };
    },
  };
  const { runtime, server, base } = await runtimeServer(directory, { provider });
  try {
    const streamPromise = fetch(`${base}/v1/chat/stream`, {
      method: "POST",
      headers: { "content-type": "application/json", ...headers() },
      body: JSON.stringify({ message: "interrupt me", interactive: true }),
    });
    const permission = await waitFor(async () => (await request(base, "/v1/chat/permissions/pending")).body.pending?.[0]);
    assert.equal(permission.title, "Approve fixture");
    const approved = await request(base, "/v1/chat/permission", {
      body: { request_id: permission.request_id, session_id: permission.session_id, choice: "approve" },
    });
    assert.equal(approved.response.status, 200);

    const question = await waitFor(async () => (await request(base, "/v1/chat/questions/pending")).body.pending?.[0]);
    assert.equal(question.questions[0].id, "marketplace");
    const answered = await request(base, "/v1/chat/question", {
      body: { request_id: question.request_id, session_id: question.session_id, answers: { marketplace: "US" } },
    });
    assert.equal(answered.response.status, 200);
    assert.equal((await answered.body).resumed, true);

    const stream = await streamPromise;
    const raw = await stream.text();
    assert.equal(stream.status, 200);
    assertOrdered(eventNames(raw), ["permission_request", "permission_resolved", "question_request", "question_resolved", "token", "final", "live_end"]);
    const sessionId = raw.match(/"session_id":"([A-Za-z0-9_-]+)"/)?.[1];
    assert.ok(sessionId);
    assert.equal((await request(base, `/v1/chat/sessions/${sessionId}`, { user: "bob" })).response.status, 403);

    const rewind = await request(base, "/v1/chat/rewind", {
      body: { session_id: sessionId, turn: 0, expect: "interrupt me", files: true },
    });
    assert.equal(rewind.response.status, 200);
    assert.equal(rewind.body.restore.files, false);
    assert.ok(rewind.body.skipped.includes("file_restore_not_migrated"));
    assert.ok(rewind.body.branch_session_id);
    const branch = await request(base, `/v1/chat/sessions/${rewind.body.branch_session_id}`);
    assert.equal(branch.response.status, 200);
    assert.equal(branch.body.session.parent_session_id, sessionId);
    const original = await request(base, `/v1/chat/sessions/${sessionId}`);
    assert.deepEqual(original.body.session.messages.map((message) => message.role), ["user", "assistant"]);
    assert.ok(runtime.store.listEvents(sessionId).some((event) => event.event === "branch_created"));
  } finally {
    await stop(runtime, server);
  }
});

test("keeps cancellation and provider protocol failures durable and fail-closed", async () => {
  const cancelDirectory = await dataDir("ivyea-ops-phase28-cancel-");
  let startedResolve;
  const started = new Promise((resolve) => { startedResolve = resolve; });
  const cancelProvider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: { chat: true } }),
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
  const cancelRuntime = await runtimeServer(cancelDirectory, { provider: cancelProvider });
  try {
    const session = await request(cancelRuntime.base, "/v1/chat/sessions", { body: {} });
    const sessionId = session.body.session_id;
    const chatPromise = request(cancelRuntime.base, "/v1/chat", { body: { session_id: sessionId, message: "cancel" } });
    await started;
    const cancelled = await request(cancelRuntime.base, "/v1/chat/cancel", { body: { session_id: sessionId } });
    assert.equal(cancelled.response.status, 200);
    assert.equal(cancelled.body.cancelled, true);
    const chat = await chatPromise;
    assert.equal(chat.body.cancelled, true);
    assert.equal(cancelRuntime.runtime.store.latestTask(sessionId).status, "cancelled");
    assert.equal(cancelRuntime.runtime.store.listEvents(sessionId).some((event) => event.event === "final"), false);
  } finally {
    await stop(cancelRuntime.runtime, cancelRuntime.server);
  }

  const errorDirectory = await dataDir("ivyea-ops-phase28-error-");
  const errorProvider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: { stream: true } }),
    async *stream() {
      yield { type: "error", error: { code: "upstream_http2_stream_error", status: 503, detail: "token=provider-secret" } };
    },
  };
  const errorRuntime = await runtimeServer(errorDirectory, { provider: errorProvider });
  try {
    const streamed = await request(errorRuntime.base, "/v1/chat/stream", { body: { message: "protocol failure" } });
    assert.equal(streamed.response.status, 200);
    assert.match(streamed.raw, /event: error/);
    assert.match(streamed.raw, /upstream_http2_stream_error/);
    assert.doesNotMatch(streamed.raw, /provider-secret/);
    assert.doesNotMatch(streamed.raw, /event: final/);
    const sessionId = streamed.raw.match(/"session_id":"([A-Za-z0-9_-]+)"/)?.[1];
    assert.equal(errorRuntime.runtime.store.latestTask(sessionId).status, "failed");
  } finally {
    await stop(errorRuntime.runtime, errorRuntime.server);
  }
});
