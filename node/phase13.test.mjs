import assert from "node:assert/strict";
import { createServer } from "node:http";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import bcrypt from "bcryptjs";
import { afterEach, test } from "node:test";

import { AuthService } from "./auth.mjs";
import { loadSettings, readSettingsFile } from "./config.mjs";
import { createServer as createEdgeServer } from "./server.mjs";
import {
  ChatCompletionsProvider,
  ProviderError,
  resolveProviderConfig,
} from "./runtime-provider.mjs";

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

async function close(server) {
  if (!server?.listening) return;
  await new Promise((resolve) => server.close(resolve));
}

async function fixtureDist() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase13-dist-"));
  directories.push(root);
  return root;
}

async function edgeFixture(options = {}) {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase13-data-"));
  directories.push(dataDir);
  const auth = new AuthService({
    dataDir,
    secret: "phase13-secret",
    adminUser: "admin",
    adminPasswordHash: bcrypt.hashSync("admin-password", 4),
    ...(options.authOptions || {}),
  });
  const edge = createEdgeServer({
    dataDir,
    distDir: await fixtureDist(),
    auth,
    runtimeSettings: options.runtimeSettings,
    provider: options.provider,
    fetchImpl: options.fetchImpl,
  });
  return { edge, base: await listen(edge), dataDir };
}

function cookieFrom(response) {
  return (response.headers.get("set-cookie") || "").split(";", 1)[0];
}

async function adminCookie(base, origin) {
  const response = await fetch(`${base}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json", ...(origin ? { origin } : {}) },
    body: JSON.stringify({ username: "admin", password: "admin-password" }),
  });
  assert.equal(response.status, 200);
  return cookieFrom(response);
}

async function json(base, path, body, options = {}) {
  return fetch(`${base}${path}`, {
    method: options.method || "POST",
    headers: { "content-type": "application/json", ...(options.headers || {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

function completionResponse(text = "fixture answer") {
  return new Response(JSON.stringify({
    id: "fixture-completion",
    model: "fixture-model",
    choices: [{ message: { role: "assistant", content: text }, finish_reason: "stop" }],
    usage: { prompt_tokens: 1, completion_tokens: 2, total_tokens: 3 },
  }), { status: 200, headers: { "content-type": "application/json" } });
}

function providerSettings(overrides = {}) {
  return {
    ivyea_agent_provider: "openai-compatible",
    ivyea_agent_model: "fixture-model",
    ivyea_agent_api_key: "phase13-secret-key",
    ivyea_agent_base_url: "https://llm.fixture.test/v1",
    ivyea_agent_external_enabled: true,
    ivyea_agent_timeout_ms: 1_000,
    ivyea_agent_retry_max: 0,
    ivyea_agent_retry_base_ms: 0,
    ...overrides,
  };
}

function provider(options = {}) {
  return new ChatCompletionsProvider({
    settings: providerSettings(),
    timeoutMs: options.timeoutMs,
    retryMax: options.retryMax,
    retryBaseMs: options.retryBaseMs,
    sleepImpl: options.sleepImpl,
    fetchImpl: options.fetchImpl,
  });
}

afterEach(async () => {
  while (servers.length) await close(servers.pop());
  while (directories.length) await rm(directories.pop(), { recursive: true, force: true });
});

test("model catalog and status require auth, expose only safe metadata, and configure through the effect ledger", async () => {
  const { base, dataDir } = await edgeFixture({
    runtimeSettings: { ivyea_agent_provider: "fixture", ivyea_agent_model: "fixture-chat" },
  });
  const missing = await fetch(`${base}/v1/model/providers`);
  assert.equal(missing.status, 401);
  const cookie = await adminCookie(base);

  const catalog = await fetch(`${base}/v1/model/providers`, { headers: { cookie } });
  assert.equal(catalog.status, 200);
  const catalogBody = await catalog.json();
  assert.deepEqual(catalogBody.supported, ["fixture", "deepseek", "openai", "openai-compatible"]);
  assert.equal(catalogBody.active.provider, "fixture");
  assert.equal(catalogBody.active.key_status, "not_required");
  assert.equal(JSON.stringify(catalogBody).includes("phase13-secret-key"), false);

  const sidecarModels = await fetch(`${base}/v1/model/providers/openrouter/models`, { headers: { cookie } });
  assert.equal(sidecarModels.status, 501);
  assert.equal((await sidecarModels.json()).error, "sidecar_required");

  const configured = await json(base, "/v1/model/configure", {
    provider: "openai-compatible",
    model: "fixture-model",
    base_url: "https://llm.fixture.test/v1",
    api_key: "phase13-secret-key",
    headers: { "x-fixture-route": "phase13" },
    external_enabled: false,
    idempotency_key: "phase13-config-1",
  }, { headers: { cookie } });
  assert.equal(configured.status, 200);
  const configuredBody = await configured.json();
  assert.equal(configuredBody.side_effects.status, "sidecar_required");
  assert.equal(configuredBody.delegation.boundary, "fastapi_sidecar");
  assert.equal(configuredBody.model.reason, "external_disabled");
  assert.deepEqual(configuredBody.model.header_names, ["x-fixture-route"]);
  assert.equal(JSON.stringify(configuredBody).includes("phase13-secret-key"), false);
  assert.equal(JSON.stringify(configuredBody).includes("Authorization"), false);

  const raw = JSON.stringify(readSettingsFile(dataDir));
  assert.equal(raw.includes("phase13-secret-key"), false);
  assert.equal(loadSettings({ dataDir }).ivyea_agent_api_key, "phase13-secret-key");
  const status = await fetch(`${base}/v1/model/status`, { headers: { cookie } });
  assert.equal(status.status, 200);
  const statusBody = await status.json();
  assert.equal(statusBody.active.reason, "external_disabled");
  assert.equal(statusBody.active.key_status, "configured");
  assert.equal(JSON.stringify(statusBody).includes("phase13-secret-key"), false);
});

test("model configure enforces administrator and Origin boundaries", async () => {
  const { base } = await edgeFixture({ authOptions: { allowedOrigins: ["https://allowed.fixture.test"] } });
  const cookie = await adminCookie(base, "https://allowed.fixture.test");
  const blocked = await json(base, "/v1/model/configure", { provider: "fixture" }, {
    headers: { cookie, origin: "https://blocked.fixture.test" },
  });
  assert.equal(blocked.status, 403);
  const missingOrigin = await json(base, "/v1/model/configure", { provider: "fixture" }, { headers: { cookie } });
  assert.equal(missingOrigin.status, 403);
});

test("resolves an env key reference and custom headers without exposing either in health", async () => {
  const calls = [];
  const instance = new ChatCompletionsProvider({
    env: { IVYEA_AGENT_EXTERNAL_ENABLED: "1", FIXTURE_PROVIDER_KEY: "reference-secret" },
    settings: {
      ivyea_agent_provider: "openai-compatible",
      ivyea_agent_model: "fixture-model",
      ivyea_agent_api_key_ref: "env:FIXTURE_PROVIDER_KEY",
      ivyea_agent_base_url: "https://llm.fixture.test/v1",
      ivyea_agent_headers: JSON.stringify({ "x-tenant": "fixture-tenant" }),
      ivyea_agent_external_enabled: true,
    },
    fetchImpl: async (url, options) => {
      calls.push({ url: String(url), headers: options.headers });
      return completionResponse();
    },
  });
  const config = resolveProviderConfig({
    env: { IVYEA_AGENT_EXTERNAL_ENABLED: "1", FIXTURE_PROVIDER_KEY: "reference-secret" },
    settings: instance.settings,
  });
  assert.equal(config.key_status, "configured");
  assert.equal(config.key_source, "environment_reference");
  assert.equal(instance.health().key_source, "environment_reference");
  assert.equal(JSON.stringify(instance.health()).includes("reference-secret"), false);
  const result = await instance.complete({ messages: [{ role: "user", content: "hello" }] });
  assert.equal(result.text, "fixture answer");
  assert.equal(calls[0].headers.authorization, "Bearer reference-secret");
  assert.equal(calls[0].headers["x-tenant"], "fixture-tenant");
});

test("retries only retryable upstream failures with bounded backoff", async () => {
  let calls = 0;
  const instance = provider({
    retryMax: 2,
    retryBaseMs: 0,
    fetchImpl: async () => {
      calls += 1;
      if (calls < 3) return new Response(JSON.stringify({ error: { message: "private upstream detail" } }), { status: 503 });
      return completionResponse("retried successfully");
    },
  });
  const result = await instance.complete({ messages: [{ role: "user", content: "retry" }] });
  assert.equal(result.text, "retried successfully");
  assert.equal(calls, 3);

  const authFailure = new ChatCompletionsProvider({
    settings: providerSettings(),
    retryMax: 2,
    retryBaseMs: 0,
    fetchImpl: async () => new Response(JSON.stringify({ error: { message: "phase13-secret-key" } }), { status: 401 }),
  });
  await assert.rejects(
    () => authFailure.complete({ messages: [{ role: "user", content: "auth" }] }),
    (error) => error.code === "provider_auth_failed" && error.status === 401 && !JSON.stringify(error).includes("phase13-secret-key"),
  );
});

test("timeout and caller cancellation are distinct and cancellation prevents retry", async () => {
  let timeoutCalls = 0;
  const timeoutProvider = provider({
    timeoutMs: 1_000,
    fetchImpl: async () => {
      timeoutCalls += 1;
      return new Promise(() => {});
    },
  });
  await assert.rejects(
    () => timeoutProvider.complete({ messages: [{ role: "user", content: "timeout" }] }),
    (error) => error.code === "provider_timeout" && error.status === 504,
  );
  assert.equal(timeoutCalls, 1);

  let cancelCalls = 0;
  const controller = new AbortController();
  const cancelProvider = provider({
    retryMax: 2,
    retryBaseMs: 0,
    fetchImpl: async (_url, options) => {
      cancelCalls += 1;
      return new Promise((resolve, reject) => {
        const abort = () => reject(Object.assign(new Error("cancelled"), { name: "AbortError" }));
        if (options.signal.aborted) abort();
        else options.signal.addEventListener("abort", abort, { once: true });
        void resolve;
      });
    },
  });
  const pending = cancelProvider.complete({ messages: [{ role: "user", content: "cancel" }], signal: controller.signal });
  setTimeout(() => controller.abort(), 10).unref?.();
  await assert.rejects(pending, (error) => error.name === "AbortError");
  assert.equal(cancelCalls, 1);
});

test("parses fragmented SSE, preserves usage, finish reason and tool-call events, and rejects malformed protocol data", async () => {
  const sse = (payload) => `data: ${JSON.stringify(payload)}\n\n`;
  const frames = [
    sse({ choices: [{ delta: { content: "hello " } }] }),
    sse({ choices: [{ delta: { tool_calls: [{ index: 0, id: "call-13", function: { name: "fixture." } }] } }] }),
    sse({ choices: [{ delta: { content: "stream", tool_calls: [{ index: 0, function: { name: "tool", arguments: '{"x":' } }] }, finish_reason: "tool_calls" }], usage: { total_tokens: 8 } }),
    "data: [DONE]\n\n",
  ];
  const bytes = Buffer.from(frames.join(""));
  const body = new ReadableStream({
    start(controller) {
      controller.enqueue(bytes.subarray(0, 17));
      controller.enqueue(bytes.subarray(17, 71));
      controller.enqueue(bytes.subarray(71));
      controller.close();
    },
  });
  const instance = provider({
    fetchImpl: async () => new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } }),
  });
  const events = [];
  for await (const event of instance.stream({ messages: [{ role: "user", content: "stream" }] })) events.push(event);
  assert.deepEqual(events.filter((item) => item.type === "token").map((item) => item.text), ["hello ", "stream"]);
  const meta = events.filter((item) => item.type === "meta").at(-1);
  assert.equal(meta.finish_reason, "tool_calls");
  assert.equal(meta.usage.total_tokens, 8);
  assert.deepEqual(meta.tool_calls[0], {
    id: "call-13", type: "function", name: "fixture.tool", arguments: "{\"x\":" ,
  });

  const malformed = provider({
    fetchImpl: async () => new Response("data: {malformed}\n\n", { status: 200, headers: { "content-type": "text/event-stream" } }),
  });
  await assert.rejects(
    async () => { for await (const _event of malformed.stream({ messages: [] })) {} },
    (error) => error.code === "provider_protocol_error" && !JSON.stringify(error).includes("malformed"),
  );
});

test("routes provider meta into the live SSE and durable runtime event rail", async () => {
  const provider = {
    health: () => ({
      provider: "fixture",
      configured: true,
      available: true,
      model: "fixture-chat",
      capabilities: { chat: true, stream: true, json: true, sse: true },
    }),
    async *stream() {
      yield { type: "token", text: "runtime " };
      yield { type: "meta", model: "fixture-chat", usage: { total_tokens: 7 }, finish_reason: "stop" };
    },
  };
  const { edge, base } = await edgeFixture({ provider });
  const cookie = await adminCookie(base);
  const response = await json(base, "/v1/chat/stream", { message: "runtime event" }, { headers: { cookie } });
  assert.equal(response.status, 200);
  const body = await response.text();
  assert.match(body, /event: token/);
  assert.match(body, /runtime/);
  assert.match(body, /event: meta/);
  assert.match(body, /\"total_tokens\":7/);
  assert.match(body, /\"finish_reason\":\"stop\"/);
  assert.match(body, /event: final/);
  const sessionId = JSON.parse(body.match(/event: live_begin\ndata: (.+?)\n\n/)?.[1] || "{}").session_id;
  assert.ok(sessionId);
  const events = edge.ivyeaConfig.runtime.store.listEvents(sessionId);
  const meta = events.find((event) => event.event === "meta");
  assert.deepEqual(meta?.data?.usage, { total_tokens: 7 });
  assert.equal(meta?.data?.finish_reason, "stop");
});

test("serializes concurrent provider streams independently and keeps external disabled offline", async () => {
  let calls = 0;
  const instance = new ChatCompletionsProvider({
    settings: {
      ivyea_agent_provider: "deepseek",
      ivyea_agent_api_key: "phase13-secret-key",
      ivyea_agent_external_enabled: false,
    },
    fetchImpl: async () => { calls += 1; throw new Error("network must remain disabled"); },
  });
  assert.equal(instance.health().reason, "external_disabled");
  await assert.rejects(() => instance.complete({ messages: [] }), (error) => error.code === "external_disabled");
  assert.equal(calls, 0);

  const streams = new ChatCompletionsProvider({
    settings: providerSettings(),
    fetchImpl: async () => new Response(
      "data: {\"choices\":[{\"delta\":{\"content\":\"ok\"}}]}\n\ndata: [DONE]\n\n",
      { status: 200, headers: { "content-type": "text/event-stream" } },
    ),
  });
  const [one, two] = await Promise.all([
    (async () => { const values = []; for await (const event of streams.stream({ messages: [{ role: "user", content: "one" }] })) values.push(event); return values; })(),
    (async () => { const values = []; for await (const event of streams.stream({ messages: [{ role: "user", content: "two" }] })) values.push(event); return values; })(),
  ]);
  assert.equal(one.find((item) => item.type === "token").text, "ok");
  assert.equal(two.find((item) => item.type === "token").text, "ok");
});
