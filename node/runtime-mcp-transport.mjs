import { RuntimeMcpError, redactText, redactValue } from "./runtime-mcp.mjs";

export const MCP_PROTOCOL_VERSION = "2025-06-18";
export const MCP_SERVER_INFO = Object.freeze({ name: "ivyea-ops", version: "1" });
export const MCP_TRANSPORT_MAX_FRAME_BYTES = 256 * 1024;
export const MCP_TRANSPORT_MAX_FRAMES = 256;
export const MCP_TRANSPORT_DEFAULT_TIMEOUT_MS = 10_000;

function plain(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function boundedText(value, max = 300) {
  return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max);
}

function frameBytes(value) {
  return Buffer.byteLength(String(value ?? ""), "utf8");
}

function rpcResponse(id, result) {
  return { jsonrpc: "2.0", id: id === undefined ? null : id, result };
}

function rpcError(id, code, message, data = {}) {
  return {
    jsonrpc: "2.0",
    id: id === undefined ? null : id,
    error: { code, message, data: redactValue(data) },
  };
}

function rpcCode(error) {
  if (error?.code === "schema_mismatch" || error?.code === "invalid_arguments") return -32602;
  if (error?.code === "tool_not_found") return -32601;
  if (error?.code === "invalid_jsonrpc") return -32600;
  return -32000;
}

function publicRpcError(error) {
  const status = Number(error?.status);
  const code = boundedText(error?.code || "mcp_error", 80) || "mcp_error";
  const message = code === "sidecar_required"
    ? "MCP capability remains on the FastAPI sidecar"
    : code === "external_transport_disabled"
      ? "external MCP transport is disabled"
      : code === "tool_timeout"
        ? "MCP tool call timed out"
        : code === "cancelled"
          ? "MCP tool call cancelled"
          : "MCP request failed";
  return { code: rpcCode(error), message, data: { code, status: Number.isInteger(status) ? status : 500 } };
}

function requestIdValid(id) {
  return id === null || typeof id === "string" || typeof id === "number";
}

function normalizeRequest(value) {
  if (!plain(value) || value.jsonrpc !== "2.0" || !requestIdValid(value.id)) {
    throw new RuntimeMcpError(400, "invalid JSON-RPC request", "invalid_jsonrpc");
  }
  if (typeof value.method !== "string" || !/^[A-Za-z0-9_./:-]{1,160}$/.test(value.method)) {
    throw new RuntimeMcpError(400, "invalid JSON-RPC method", "invalid_jsonrpc");
  }
  if (value.params !== undefined && !plain(value.params)) {
    throw new RuntimeMcpError(400, "JSON-RPC params must be an object", "invalid_jsonrpc");
  }
  return value;
}

function contextFor(principal, context = {}, params = {}) {
  const source = plain(context) ? context : {};
  const owner = boundedText(source.owner || principal?.email || principal?.id || "anonymous", 200) || "anonymous";
  const session = boundedText(source.session_id || source.sessionId || params.session_id || "mcp-default", 160) || "mcp-default";
  return { ...source, owner, session_id: session, sessionId: session };
}

export async function handleJsonRpc(request, {
  registry,
  principal = null,
  scope = "read",
  context = {},
  origin = "",
  taskId = "",
  signal,
  idempotencyKey = "",
  retry = false,
} = {}) {
  if (!registry || typeof registry.list !== "function" || typeof registry.call !== "function") {
    throw new TypeError("a RuntimeMcpRegistry is required");
  }
  let message;
  try {
    message = normalizeRequest(request);
  } catch (error) {
    const failure = publicRpcError(error);
    return rpcError(null, failure.code, failure.message, failure.data);
  }
  const notification = message.id === undefined;
  const params = message.params || {};
  try {
    if (message.method === "notifications/initialized" || message.method === "notifications/cancelled") {
      return notification ? null : rpcResponse(message.id, {});
    }
    if (message.method === "initialize") {
      return rpcResponse(message.id, {
        protocolVersion: MCP_PROTOCOL_VERSION,
        capabilities: { tools: { listChanged: false } },
        serverInfo: MCP_SERVER_INFO,
      });
    }
    if (message.method === "ping") return rpcResponse(message.id, {});
    if (message.method === "tools/list") {
      const requestedScope = boundedText(params.scope || scope || "read", 20);
      const tools = registry.list({ principal, scope: requestedScope });
      return rpcResponse(message.id, { tools: tools.map((tool) => ({ name: tool.name, description: redactText(tool.description), inputSchema: tool.inputSchema, annotations: { readOnlyHint: tool.access === "read", destructiveHint: tool.access === "write", openWorldHint: false }, "x-ivyea": { source: tool.source, status: tool.status, trust: tool.trust, ownership: tool.ownership } })) });
    }
    if (message.method === "tools/call") {
      const name = boundedText(params.name || "", 160);
      if (!name) throw new RuntimeMcpError(422, "tool name is required", "invalid_tool");
      const args = params.arguments === undefined ? {} : params.arguments;
      const result = await registry.call(name, args, {
        principal,
        scope: boundedText(params.scope || scope || "read", 20),
        context: contextFor(principal, context, params),
        origin,
        taskId,
        sessionId: contextFor(principal, context, params).session_id,
        signal,
        idempotencyKey: boundedText(params.idempotency_key || idempotencyKey, 200),
        retry: retry || params.retry === true,
        approved: params.approved === true,
        approval: params.approval,
        audit: true,
      });
      const value = result.result;
      const text = JSON.stringify(redactValue(value));
      return rpcResponse(message.id, {
        content: [{ type: "text", text: text.length > MCP_TRANSPORT_MAX_FRAME_BYTES ? `${text.slice(0, MCP_TRANSPORT_MAX_FRAME_BYTES)}...[TRUNCATED]` : text }],
        structuredContent: redactValue(value),
        isError: Boolean(value && value.ok === false && value.error),
        "x-ivyea": { replayed: Boolean(result.replayed), idempotency_key: result.idempotency_key || "" },
      });
    }
    throw new RuntimeMcpError(404, "JSON-RPC method not found", "method_not_found");
  } catch (error) {
    const failure = publicRpcError(error);
    return notification ? null : rpcError(message.id, failure.code, failure.message, failure.data);
  }
}

export function encodeJsonRpcFrame(message) {
  const serialized = JSON.stringify(message);
  if (frameBytes(serialized) > MCP_TRANSPORT_MAX_FRAME_BYTES) throw new RuntimeMcpError(413, "JSON-RPC frame is too large", "frame_too_large");
  return `${serialized}\n`;
}

function parseJsonValue(value) {
  try {
    return JSON.parse(String(value));
  } catch {
    throw new RuntimeMcpError(400, "invalid JSON-RPC frame", "invalid_jsonrpc");
  }
}

export class SseJsonRpcParser {
  constructor({ maxFrameBytes = MCP_TRANSPORT_MAX_FRAME_BYTES, maxFrames = MCP_TRANSPORT_MAX_FRAMES } = {}) {
    this.buffer = "";
    this.maxFrameBytes = Math.max(1, Number(maxFrameBytes) || MCP_TRANSPORT_MAX_FRAME_BYTES);
    this.maxFrames = Math.max(1, Number(maxFrames) || MCP_TRANSPORT_MAX_FRAMES);
    this.frames = 0;
  }

  push(chunk) {
    this.buffer += Buffer.from(chunk || "").toString("utf8");
    if (Buffer.byteLength(this.buffer, "utf8") > this.maxFrameBytes * 2) throw new RuntimeMcpError(413, "MCP stream buffer is too large", "frame_too_large");
    const output = [];
    let boundary;
    while ((boundary = this.buffer.indexOf("\n\n")) >= 0 || (boundary = this.buffer.indexOf("\r\n\r\n")) >= 0) {
      const separatorLength = this.buffer.slice(boundary).startsWith("\r\n\r\n") ? 4 : 2;
      const block = this.buffer.slice(0, boundary);
      this.buffer = this.buffer.slice(boundary + separatorLength);
      if (!block.trim()) continue;
      const data = block.split(/\r?\n/).filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trim()).join("\n");
      if (!data || data === "[DONE]") continue;
      if (frameBytes(data) > this.maxFrameBytes) throw new RuntimeMcpError(413, "MCP stream frame is too large", "frame_too_large");
      output.push(parseJsonValue(data));
      this.frames += 1;
      if (this.frames > this.maxFrames) throw new RuntimeMcpError(413, "MCP stream contains too many frames", "frame_limit");
    }
    return output;
  }

  finish() {
    const tail = this.buffer.trim();
    this.buffer = "";
    if (!tail) return [];
    if (tail.startsWith("data:")) {
      const data = tail.split(/\r?\n/).filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trim()).join("\n");
      if (!data || data === "[DONE]") return [];
      return [parseJsonValue(data)];
    }
    return [parseJsonValue(tail)];
  }
}

export function parseJsonRpcFrames(raw, options = {}) {
  const source = Buffer.from(raw || "").toString("utf8");
  if (!source.trim()) return [];
  if (/^\s*(?:event\s*:[^\n]*\n)?data\s*:/m.test(source)) {
    const parser = new SseJsonRpcParser(options);
    return [...parser.push(source.replaceAll("\r\n", "\n")), ...parser.finish()];
  }
  const lines = source.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  if (lines.length === 1) return [parseJsonValue(lines[0])];
  if (lines.length > MCP_TRANSPORT_MAX_FRAMES) throw new RuntimeMcpError(413, "MCP stream contains too many frames", "frame_limit");
  return lines.map(parseJsonValue);
}

async function responseFrames(response, options = {}) {
  const parser = new SseJsonRpcParser(options);
  const contentType = String(response?.headers?.get?.("content-type") || "").toLowerCase();
  if (response?.body && typeof response.body[Symbol.asyncIterator] === "function") {
    const output = [];
    for await (const chunk of response.body) output.push(...parser.push(chunk));
    output.push(...parser.finish());
    if (output.length) return output;
  }
  const text = await response.text();
  if (contentType.includes("text/event-stream")) return parseJsonRpcFrames(text, options);
  return parseJsonRpcFrames(text, options);
}

function transportError(code, detail, status = 503) {
  return new RuntimeMcpError(status, detail, code);
}

export class StreamableHttpFixtureTransport {
  constructor({ url = "http://fixture.invalid/mcp", fetchImpl = null, fixture = true, externalEnabled = false, headers = {}, timeoutMs = MCP_TRANSPORT_DEFAULT_TIMEOUT_MS } = {}) {
    this.kind = "streamable-http";
    this.url = boundedText(url, 2_000);
    this.fetchImpl = fetchImpl;
    this.fixture = fixture === true;
    this.external = !this.fixture;
    this.externalEnabled = externalEnabled === true;
    this.headers = plain(headers) ? Object.fromEntries(Object.entries(headers).filter(([key]) => !/(authorization|cookie|token|secret|password)/i.test(key)).map(([key, value]) => [boundedText(key, 120), boundedText(value, 500)])) : {};
    this.timeoutMs = Math.max(1, Math.min(Number(timeoutMs) || MCP_TRANSPORT_DEFAULT_TIMEOUT_MS, 120_000));
    this.sequence = 0;
  }

  status() {
    return { kind: this.kind, fixture: this.fixture, external: this.external, external_enabled: this.externalEnabled, available: this.fixture || this.externalEnabled, url: this.url.replace(/([?&](?:key|token|api_key)=[^&]*)/gi, "$1=[REDACTED]") };
  }

  async request(method, params = {}, { signal } = {}) {
    if (this.external && !this.externalEnabled) throw transportError("external_transport_disabled", "external MCP transport is disabled", 503);
    if (typeof this.fetchImpl !== "function") throw transportError("fixture_transport_missing", "fixture HTTP fetch is not configured", 503);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    timer.unref?.();
    const onAbort = () => controller.abort();
    signal?.addEventListener("abort", onAbort, { once: true });
    try {
      const id = ++this.sequence;
      const response = await this.fetchImpl(this.url, {
        method: "POST",
        headers: { accept: "application/json, text/event-stream", "content-type": "application/json", ...this.headers },
        body: JSON.stringify({ jsonrpc: "2.0", id, method, params: plain(params) ? params : {} }),
        signal: controller.signal,
        redirect: "error",
      });
      if (!response?.ok) throw transportError("transport_http_error", "MCP transport returned an HTTP error", Number(response?.status) || 502);
      const frames = await responseFrames(response);
      const frame = frames.find((item) => item && (item.id === id || item.id === String(id))) || frames.at(-1);
      if (!frame) throw transportError("transport_empty_response", "MCP transport returned no JSON-RPC response", 502);
      if (frame.error) throw transportError(boundedText(frame.error.data?.code || "remote_rpc_error", 80), "MCP transport returned a JSON-RPC error", 502);
      return frame.result || {};
    } catch (error) {
      if (error instanceof RuntimeMcpError) throw error;
      if (error?.name === "AbortError") throw transportError(signal?.aborted ? "cancelled" : "transport_timeout", signal?.aborted ? "MCP transport call cancelled" : "MCP transport timed out", signal?.aborted ? 499 : 504);
      throw transportError("transport_failed", "MCP transport request failed", 502);
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", onAbort);
    }
  }

  initialize(options = {}) { return this.request("initialize", { protocolVersion: MCP_PROTOCOL_VERSION, capabilities: {}, clientInfo: { name: "ivyea-ops-node", version: "1" } }, options); }
  listTools(options = {}) { return this.request("tools/list", {}, options).then((result) => Array.isArray(result.tools) ? result.tools : []); }
  callTool(name, argumentsValue = {}, options = {}) { return this.request("tools/call", { name: boundedText(name, 160), arguments: argumentsValue }, options); }
}

export class FixtureStdioTransport {
  constructor({ registry, principal = null, scope = "read", context = {}, origin = "", taskId = "", signal } = {}) {
    if (!registry) throw new TypeError("a RuntimeMcpRegistry is required");
    this.kind = "stdio";
    this.registry = registry;
    this.principal = principal;
    this.scope = scope;
    this.context = context;
    this.origin = origin;
    this.taskId = taskId;
    this.signal = signal;
    this.buffer = "";
  }

  async handleChunk(chunk) {
    this.buffer += Buffer.from(chunk || "").toString("utf8");
    if (Buffer.byteLength(this.buffer, "utf8") > MCP_TRANSPORT_MAX_FRAME_BYTES * 2) throw transportError("frame_too_large", "stdio MCP buffer is too large", 413);
    const output = [];
    let index;
    while ((index = this.buffer.indexOf("\n")) >= 0) {
      const line = this.buffer.slice(0, index).trim();
      this.buffer = this.buffer.slice(index + 1);
      if (!line) continue;
      const request = parseJsonValue(line);
      const response = await handleJsonRpc(request, { registry: this.registry, principal: this.principal, scope: this.scope, context: this.context, origin: this.origin, taskId: this.taskId, signal: this.signal });
      if (response) output.push(encodeJsonRpcFrame(response).trimEnd());
    }
    return output;
  }

  async request(request) {
    const response = await handleJsonRpc(request, { registry: this.registry, principal: this.principal, scope: this.scope, context: this.context, origin: this.origin, taskId: this.taskId, signal: this.signal });
    return response;
  }
}

export function createStdioServer({ input, output, ...options } = {}) {
  if (!input || typeof input.on !== "function" || !output || typeof output.write !== "function") throw new TypeError("stdio server requires readable input and writable output");
  const transport = new FixtureStdioTransport(options);
  const onData = (chunk) => {
    transport.handleChunk(chunk).then((frames) => { for (const frame of frames) output.write(`${frame}\n`); }).catch(() => {});
  };
  input.on("data", onData);
  return { transport, close() { input.off?.("data", onData); } };
}

export class McpTransportRegistry {
  constructor({ externalEnabled = false } = {}) {
    this.externalEnabled = externalEnabled === true;
    this.transports = new Map();
  }

  register(name, transport, { fixture = transport?.fixture === true, external = transport?.external === true, owner = "node-native" } = {}) {
    const key = boundedText(name, 160);
    if (!/^[A-Za-z0-9_.:-]{1,160}$/.test(key) || !transport || typeof transport.request !== "function") throw new TypeError("invalid MCP transport");
    if (this.transports.has(key)) throw new TypeError("MCP transport already registered");
    this.transports.set(key, { name: key, transport, fixture: fixture === true, external: external === true, owner: boundedText(owner, 120) || "node-native" });
    return this.describe(key);
  }

  describe(name) {
    const item = this.transports.get(String(name || ""));
    if (!item) return null;
    return { name: item.name, kind: item.transport.kind || "custom", fixture: item.fixture, external: item.external, owner: item.owner, available: item.fixture || (item.external && this.externalEnabled), status: item.external && !this.externalEnabled ? "external_transport_disabled" : "active", transport: item.transport.status?.() || {} };
  }

  list() { return [...this.transports.keys()].sort().map((name) => this.describe(name)); }

  async call(name, method, params = {}, options = {}) {
    const item = this.transports.get(String(name || ""));
    if (!item) throw transportError("transport_not_found", "MCP transport not found", 404);
    if (item.external && !this.externalEnabled) throw transportError("external_transport_disabled", "external MCP transport is disabled", 503);
    return item.transport.request(method, params, options);
  }

  status() {
    return { external_enabled: this.externalEnabled, transports: this.list(), fixture_only: !this.externalEnabled };
  }
}

export function createMcpTransportRegistry(options = {}) {
  return new McpTransportRegistry(options);
}

export { rpcError, rpcResponse, contextFor };
