import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { RuntimeMcpError, RuntimeMcpRegistry } from "./runtime-mcp.mjs";
import { BusinessReadonlyAdapter, FixtureReadonlyTransport } from "./business-readonly.mjs";
import { ListingReadonly } from "./listing-readonly.mjs";
import { registerIvyeaBusinessTools } from "./ivyea-business-tools.mjs";
import {
  FixtureStdioTransport,
  McpTransportRegistry,
  SseJsonRpcParser,
  StreamableHttpFixtureTransport,
  handleJsonRpc,
  parseJsonRpcFrames,
} from "./runtime-mcp-transport.mjs";

const directories = [];
const admin = { id: "admin", email: "admin@example.com", role: "admin", permissions: ["mcp:write"] };

async function dataDir() {
  const directory = await mkdtemp(join(tmpdir(), "ivyea-ops-phase16-"));
  directories.push(directory);
  return directory;
}

function registryOptions(directory, tools = [], options = {}) {
  return new RuntimeMcpRegistry({ dataDir: directory, tools, ...options });
}

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

afterEach(async () => {
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("speaks MCP JSON-RPC initialize/list/call and preserves redaction/error boundaries", async () => {
  const directory = await dataDir();
  const registry = registryOptions(directory, [{
    name: "fixture.echo",
    description: "safe fixture echo",
    fixture: true,
    inputSchema: { type: "object", additionalProperties: false, required: ["value"], properties: { value: { type: "string" } } },
    async handler(args) { return { value: args.value, token: "Bearer fixture-secret", nested: { password: "hidden" } }; },
  }]);
  const initialized = await handleJsonRpc({ jsonrpc: "2.0", id: 1, method: "initialize", params: {} }, { registry, principal: admin });
  assert.equal(initialized.result.protocolVersion, "2025-06-18");
  assert.deepEqual(initialized.result.capabilities, { tools: { listChanged: false } });
  const listed = await handleJsonRpc({ jsonrpc: "2.0", id: 2, method: "tools/list", params: {} }, { registry, principal: admin });
  assert.equal(listed.result.tools[0].name, "fixture.echo");
  const called = await handleJsonRpc({ jsonrpc: "2.0", id: 3, method: "tools/call", params: { name: "fixture.echo", arguments: { value: "hello" } } }, { registry, principal: admin, context: { owner: "admin", session_id: "rpc-session" } });
  assert.equal(called.result.isError, false);
  assert.equal(called.result.structuredContent.value, "hello");
  assert.doesNotMatch(JSON.stringify(called), /fixture-secret|hidden/);
  const mismatch = await handleJsonRpc({ jsonrpc: "2.0", id: 4, method: "tools/call", params: { name: "fixture.echo", arguments: {} } }, { registry, principal: admin, context: { owner: "admin", session_id: "rpc-session" } });
  assert.equal(mismatch.error.code, -32602);
  assert.equal(mismatch.error.data.code, "schema_mismatch");
  const unknown = await handleJsonRpc({ jsonrpc: "2.0", id: 5, method: "tools/call", params: { name: "fixture.missing", arguments: {} } }, { registry, principal: admin });
  assert.equal(unknown.error.code, -32601);
  registry.close();
});

test("parses chunked SSE and line-delimited stdio without spawning a process", async () => {
  const parser = new SseJsonRpcParser();
  assert.deepEqual(parser.push("data: {\"jsonrpc\":\"2.0\",\"id\":1,"), []);
  assert.deepEqual(parser.push("\"result\":{\"ok\":true}}\n\n"), [{ jsonrpc: "2.0", id: 1, result: { ok: true } }]);
  assert.deepEqual(parseJsonRpcFrames('{"jsonrpc":"2.0","id":2,"result":{}}\n{"jsonrpc":"2.0","id":3,"result":{}}'), [
    { jsonrpc: "2.0", id: 2, result: {} }, { jsonrpc: "2.0", id: 3, result: {} },
  ]);
  const directory = await dataDir();
  const registry = registryOptions(directory, [{ name: "fixture.stdio", fixture: true, inputSchema: { type: "object", properties: {} }, async handler() { return { via: "stdio" }; } }]);
  const transport = new FixtureStdioTransport({ registry, principal: admin, context: { owner: "admin", session_id: "stdio-session" } });
  assert.deepEqual(await transport.handleChunk('{"jsonrpc":"2.0","id":1,"method":"ping"'), []);
  const frames = await transport.handleChunk('}\n{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"fixture.stdio","arguments":{}}}\n');
  assert.equal(frames.length, 2);
  assert.match(frames[0], /"id":1/);
  assert.match(frames[1], /stdio/);
  registry.close();
});

test("uses injected Streamable HTTP fixtures and refuses external transport by default", async () => {
  const calls = [];
  const transport = new StreamableHttpFixtureTransport({
    fixture: true,
    fetchImpl: async (_url, options) => {
      const request = JSON.parse(options.body);
      calls.push(request.method);
      const result = request.method === "initialize"
        ? { protocolVersion: "2025-06-18", capabilities: { tools: {} }, serverInfo: { name: "fixture", version: "1" } }
        : request.method === "tools/list"
          ? { tools: [{ name: "fixture.http", inputSchema: { type: "object" } }] }
          : { content: [{ type: "text", text: "{\"ok\":true}" }], structuredContent: { ok: true }, isError: false };
      const frame = JSON.stringify({ jsonrpc: "2.0", id: request.id, result });
      const chunks = [frame.slice(0, 20), frame.slice(20)];
      return { ok: true, status: 200, headers: { get: () => "application/json" }, body: (async function* () { for (const chunk of chunks) yield chunk; })() };
    },
  });
  const initialized = await transport.initialize();
  assert.equal(initialized.protocolVersion, "2025-06-18");
  assert.equal((await transport.listTools()).length, 1);
  assert.equal((await transport.callTool("fixture.http", {})).structuredContent.ok, true);
  assert.deepEqual(calls, ["initialize", "tools/list", "tools/call"]);
  const external = new StreamableHttpFixtureTransport({ fixture: false, externalEnabled: false, fetchImpl: async () => { throw new Error("network must not run"); } });
  await assert.rejects(() => external.initialize(), (error) => error.code === "external_transport_disabled");
  const transports = new McpTransportRegistry();
  transports.register("fixture-http", transport);
  transports.register("external-http", external, { fixture: false, external: true });
  assert.equal(transports.describe("external-http").status, "external_transport_disabled");
  await assert.rejects(() => transports.call("external-http", "ping", {}), (error) => error.code === "external_transport_disabled");
});

test("enforces trust, owner/session idempotency, approval, retry, cancellation and resource limits", async () => {
  const directory = await dataDir();
  let attempts = 0;
  const registry = registryOptions(directory, [{
    name: "fixture.retry",
    fixture: true,
    isolation: "owner_session",
    inputSchema: { type: "object", properties: {} },
    async handler() { attempts += 1; if (attempts === 1) throw new Error("transient fixture failure"); return { attempts }; },
  }, {
    name: "fixture.untrusted",
    source: "remote-fixture",
    trust: "untrusted",
    inputSchema: { type: "object", properties: {} },
    async handler() { return { ok: true }; },
  }, {
    name: "fixture.approval",
    fixture: true,
    approvalRequired: true,
    inputSchema: { type: "object", properties: {} },
    async handler() { return { approved: true }; },
  }, {
    name: "fixture.slow",
    fixture: true,
    inputSchema: { type: "object", properties: {} },
    async handler(_args, { signal }) { await new Promise((resolve, reject) => { const timer = setTimeout(resolve, 200); signal.addEventListener("abort", () => { clearTimeout(timer); reject(Object.assign(new Error("aborted"), { name: "AbortError" })); }, { once: true }); }); return { done: true }; },
  }], { maxConcurrent: 1, maxConcurrentPerPrincipal: 1 });
  await assert.rejects(() => registry.call("fixture.untrusted", {}, { principal: admin }), (error) => error.code === "untrusted_scope_denied");
  const approved = await registry.call("fixture.approval", {}, { principal: admin, approval: async () => true, context: { owner: "admin", session_id: "approval" } });
  assert.equal(approved.result.approved, true);
  const retried = await registry.call("fixture.retry", {}, { principal: admin, retry: true, context: { owner: "admin", session_id: "retry" } });
  assert.equal(retried.result.attempts, 2);
  const a = await registry.call("fixture.retry", {}, { principal: admin, idempotencyKey: "same-key", context: { owner: "admin", session_id: "a" } });
  const b = await registry.call("fixture.retry", {}, { principal: admin, idempotencyKey: "same-key", context: { owner: "admin", session_id: "b" } });
  assert.equal(a.replayed, undefined);
  assert.equal(b.replayed, undefined);
  const replay = await registry.call("fixture.retry", {}, { principal: admin, idempotencyKey: "same-key", context: { owner: "admin", session_id: "a" } });
  assert.equal(replay.replayed, true);
  const controller = new AbortController();
  const pending = registry.call("fixture.slow", {}, { principal: admin, context: { owner: "admin", session_id: "cancel" }, signal: controller.signal });
  await wait(10);
  controller.abort();
  await assert.rejects(pending, (error) => error.code === "cancelled");
  const blockerController = new AbortController();
  const blocker = registry.call("fixture.slow", {}, { principal: admin, context: { owner: "admin", session_id: "blocker" }, signal: blockerController.signal });
  await wait(10);
  await assert.rejects(() => registry.call("fixture.retry", {}, { principal: admin, context: { owner: "admin", session_id: "resource" } }), (error) => error.code === "resource_limit");
  blockerController.abort();
  await assert.rejects(blocker, (error) => error.code === "cancelled");
  registry.close();
});

test("registers read-only Amazon/LingXing/Listing/SellerSprite adapters with provenance and gaps", async () => {
  const directory = await dataDir();
  const businessReadonly = new BusinessReadonlyAdapter({
    transport: new FixtureReadonlyTransport({ fixtures: {
      "asin.inspect": { scope: { owner: "admin@example.com", session_id: "business" }, response: { asin: "B000FIXT01", valid: true, marketplace_hint: "US", note: "fixture" } },
    } }),
  });
  const listing = new ListingReadonly({ fixtures: {} });
  const registry = registryOptions(directory);
  registerIvyeaBusinessTools(registry, { businessReadonly, listing, sellerspriteEnabled: false });
  const result = await registry.call("amazon.asin.inspect", { asin: "B000FIXT01" }, { principal: { ...admin, email: "admin@example.com" }, context: { owner: "admin@example.com", session_id: "business" } });
  assert.equal(result.result.asin, "B000FIXT01");
  assert.equal(result.result.http_status, 200);
  assert.equal(result.result.provenance.fixture, true);
  assert.match(result.result.query_id, /^[0-9a-f]{64}$/);
  const foreign = await registry.call("amazon.asin.inspect", { asin: "B000FIXT01" }, { principal: { ...admin, email: "admin@example.com" }, context: { owner: "admin@example.com", session_id: "foreign" } });
  assert.equal(foreign.result.error, "sidecar_required");
  const capability = await registry.call("listing.capability", {}, { principal: admin, context: { owner: "admin", session_id: "listing" } });
  assert.equal(capability.result.execution_enabled, false);
  assert.match(capability.result.block_reason, /product\/publish/);
  const seller = await registry.call("sellersprite.evidence.query", { mode: "keyword", query: "phone case", marketplace: "US", snapshot: { url: "https://www.sellersprite.com/keyword", text: "phone case keywords" } }, { principal: admin, context: { owner: "admin", session_id: "seller" } });
  assert.equal(seller.result.error, "browser_bridge_disabled");
  assert.equal(seller.result.provenance.fixture, true);
  registry.close();
});
