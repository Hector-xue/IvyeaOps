import { createHash } from "node:crypto";
import { McpStore, McpStoreError, MCP_SCHEMA_VERSION } from "./runtime-mcp-store.mjs";

export const MCP_TOOL_SCHEMA_VERSION = MCP_SCHEMA_VERSION;
export const MCP_DEFAULT_TIMEOUT_MS = 10_000;
export const MCP_MAX_PAYLOAD_BYTES = 64 * 1024;
export const MCP_MAX_RESULT_BYTES = 128 * 1024;

const SCHEMA_TYPES = new Set(["object", "array", "string", "number", "integer", "boolean", "null"]);
const SCHEMA_KEYS = new Set([
  "$schema", "title", "description", "type", "properties", "required", "additionalProperties", "items", "enum",
  "const", "minLength", "maxLength", "pattern", "minimum", "maximum", "minItems", "maxItems",
]);
const RISK_LEVELS = new Set(["R0", "R1", "R2", "R3", "R4"]);
const ACCESS_LEVELS = new Set(["read", "write"]);
const TRUST_LEVELS = new Set(["builtin_fixture", "trusted", "untrusted"]);
const ISOLATION_LEVELS = new Set(["none", "owner", "owner_session"]);
const TRANSIENT_ERROR_CODES = new Set(["handler_error", "tool_timeout", "upstream_timeout", "upstream_rate_limited", "transport_failed"]);

export class RuntimeMcpError extends Error {
  constructor(status, detail, code = "mcp_error", options = {}) {
    super(detail, options);
    this.name = "RuntimeMcpError";
    this.status = status;
    this.code = code;
  }
}

function isPlainObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function safeObject(value, fallback = {}) {
  return isPlainObject(value) ? value : fallback;
}

function text(value, max = 200) {
  const result = String(value ?? "").trim();
  return result.length <= max ? result : result.slice(0, max);
}

function safeJson(value, fallback = {}) {
  if (!isPlainObject(value)) return fallback;
  try { JSON.stringify(value); return value; } catch { return fallback; }
}

function redactText(value) {
  let result = String(value ?? "");
  result = result.replace(/\bBearer\s+[A-Za-z0-9._~+\/-]+=*/gi, "Bearer [REDACTED]");
  result = result.replace(/\b(api[_-]?key|access[_-]?token|refresh[_-]?token|token|password|secret|cookie|session[_-]?id|localStorage|sessionStorage|authorization)\s*[:=]\s*[^\s,;]+/gi, "$1=[REDACTED]");
  result = result.replace(/\b(?:sk|rk)-[A-Za-z0-9_-]{8,}\b/g, "[REDACTED_KEY]");
  result = result.replace(/\bAKIA[0-9A-Z]{12,}\b/g, "[REDACTED_KEY]");
  result = result.replace(/\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/g, "[REDACTED_JWT]");
  return result.length > 600 ? `${result.slice(0, 600)}...[TRUNCATED]` : result;
}

function redactValue(value, depth = 0) {
  if (depth > 5) return "[TRUNCATED]";
  if (typeof value === "string") return redactText(value);
  if (typeof value === "number" || typeof value === "boolean" || value === null) return value;
  if (Array.isArray(value)) return value.slice(0, 50).map((item) => redactValue(item, depth + 1));
  if (isPlainObject(value)) {
    const output = {};
    for (const [key, item] of Object.entries(value).slice(0, 100)) {
      const lower = key.toLowerCase();
      if (/(?:token|secret|password|cookie|authorization|api[_-]?key|localstorage|sessionstorage)/.test(lower)) {
        output[key] = "[REDACTED]";
      } else {
        output[key] = redactValue(item, depth + 1);
      }
    }
    return output;
  }
  return String(value);
}

function schemaError(detail, code = "invalid_schema") {
  return new RuntimeMcpError(422, detail, code);
}

function validateSchemaDefinition(schema, path = "inputSchema", depth = 0) {
  if (!isPlainObject(schema)) throw schemaError(`${path} must be a JSON Schema object`);
  if (depth > 10) throw schemaError(`${path} is too deeply nested`, "schema_depth");
  for (const key of Object.keys(schema)) {
    if (!SCHEMA_KEYS.has(key)) throw schemaError(`${path}.${key} is not supported`, "schema_unknown_keyword");
  }
  if (schema.$schema !== undefined && typeof schema.$schema !== "string") throw schemaError(`${path}.$schema is invalid`);
  if (schema.type !== undefined) {
    const types = Array.isArray(schema.type) ? schema.type : [schema.type];
    if (!types.length || types.some((item) => !SCHEMA_TYPES.has(String(item)))) throw schemaError(`${path}.type is unsupported`, "schema_unknown_type");
  }
  if (schema.properties !== undefined) {
    if (!isPlainObject(schema.properties)) throw schemaError(`${path}.properties must be an object`);
    for (const [key, child] of Object.entries(schema.properties)) {
      if (!/^[^\u0000]{1,160}$/.test(key)) throw schemaError(`${path}.properties contains an invalid name`);
      validateSchemaDefinition(child, `${path}.properties.${key}`, depth + 1);
    }
  }
  if (schema.required !== undefined) {
    if (!Array.isArray(schema.required) || schema.required.some((item) => typeof item !== "string")) throw schemaError(`${path}.required must be an array of names`);
  }
  if (schema.additionalProperties !== undefined && schema.additionalProperties !== false && schema.additionalProperties !== true && !isPlainObject(schema.additionalProperties)) {
    throw schemaError(`${path}.additionalProperties is invalid`);
  }
  if (isPlainObject(schema.additionalProperties)) validateSchemaDefinition(schema.additionalProperties, `${path}.additionalProperties`, depth + 1);
  if (schema.items !== undefined) validateSchemaDefinition(schema.items, `${path}.items`, depth + 1);
  if (schema.enum !== undefined && !Array.isArray(schema.enum)) throw schemaError(`${path}.enum must be an array`);
  for (const key of ["minLength", "maxLength", "minItems", "maxItems"]) {
    if (schema[key] !== undefined && (!Number.isInteger(schema[key]) || schema[key] < 0)) throw schemaError(`${path}.${key} is invalid`);
  }
  for (const key of ["minimum", "maximum"]) {
    if (schema[key] !== undefined && (typeof schema[key] !== "number" || !Number.isFinite(schema[key]))) throw schemaError(`${path}.${key} is invalid`);
  }
  if (schema.pattern !== undefined) {
    if (typeof schema.pattern !== "string") throw schemaError(`${path}.pattern is invalid`);
    try { new RegExp(schema.pattern); } catch { throw schemaError(`${path}.pattern is invalid`); }
  }
  return schema;
}

function cleanSchema(value) {
  const schema = isPlainObject(value) ? value : null;
  if (!schema) throw schemaError("MCP inputSchema is required and must be an object");
  return validateSchemaDefinition(schema);
}

function validateValue(schema, value, path = "arguments") {
  const expected = schema.type === undefined ? [] : (Array.isArray(schema.type) ? schema.type : [schema.type]);
  const matches = (kind) => {
    if (kind === "object") return isPlainObject(value);
    if (kind === "array") return Array.isArray(value);
    if (kind === "string") return typeof value === "string";
    if (kind === "number") return typeof value === "number" && Number.isFinite(value);
    if (kind === "integer") return Number.isInteger(value);
    if (kind === "boolean") return typeof value === "boolean";
    if (kind === "null") return value === null;
    return true;
  };
  if (expected.length && !expected.some(matches)) throw new RuntimeMcpError(422, `${path} does not match the MCP schema`, "schema_mismatch");
  if (schema.enum && !schema.enum.some((item) => JSON.stringify(item) === JSON.stringify(value))) throw new RuntimeMcpError(422, `${path} is not an allowed value`, "schema_mismatch");
  if (schema.const !== undefined && JSON.stringify(schema.const) !== JSON.stringify(value)) throw new RuntimeMcpError(422, `${path} does not match the MCP schema`, "schema_mismatch");
  if (typeof value === "string") {
    if (schema.minLength !== undefined && value.length < schema.minLength) throw new RuntimeMcpError(422, `${path} is too short`, "schema_mismatch");
    if (schema.maxLength !== undefined && value.length > schema.maxLength) throw new RuntimeMcpError(422, `${path} is too long`, "schema_mismatch");
    if (schema.pattern !== undefined && !new RegExp(schema.pattern).test(value)) throw new RuntimeMcpError(422, `${path} does not match the MCP schema`, "schema_mismatch");
  }
  if (typeof value === "number") {
    if (schema.minimum !== undefined && value < schema.minimum) throw new RuntimeMcpError(422, `${path} is below the minimum`, "schema_mismatch");
    if (schema.maximum !== undefined && value > schema.maximum) throw new RuntimeMcpError(422, `${path} is above the maximum`, "schema_mismatch");
  }
  if (Array.isArray(value)) {
    if (schema.minItems !== undefined && value.length < schema.minItems) throw new RuntimeMcpError(422, `${path} has too few items`, "schema_mismatch");
    if (schema.maxItems !== undefined && value.length > schema.maxItems) throw new RuntimeMcpError(422, `${path} has too many items`, "schema_mismatch");
    if (schema.items) value.forEach((item, index) => validateValue(schema.items, item, `${path}[${index}]`));
  }
  if (isPlainObject(value)) {
    const properties = safeObject(schema.properties);
    for (const required of schema.required || []) {
      if (!Object.hasOwn(value, required)) throw new RuntimeMcpError(422, `${path}.${required} is required`, "schema_mismatch");
    }
    for (const [key, item] of Object.entries(value)) {
      if (Object.hasOwn(properties, key)) validateValue(properties[key], item, `${path}.${key}`);
      else if (schema.additionalProperties === false) throw new RuntimeMcpError(422, `${path}.${key} is not allowed`, "schema_mismatch");
      else if (isPlainObject(schema.additionalProperties)) validateValue(schema.additionalProperties, item, `${path}.${key}`);
    }
  }
}

function cleanScopes(value) {
  const scopes = Array.isArray(value) ? value : [value || "read"];
  const normalized = scopes.map((scope) => text(scope, 20)).filter((scope) => ACCESS_LEVELS.has(scope));
  if (!normalized.length || normalized.length !== scopes.length) throw new RuntimeMcpError(422, "MCP tool scopes must be read or write", "invalid_scope");
  return [...new Set(normalized)];
}

function isAdmin(principal) {
  return String(principal?.role || "").toLowerCase() === "admin";
}

function hasWritePermission(principal) {
  if (isAdmin(principal)) return true;
  const permissions = Array.isArray(principal?.permissions) ? principal.permissions : [];
  return permissions.some((permission) => ["mcp:write", "runtime:write", "tools:write"].includes(String(permission)));
}

function principalKey(principal) {
  if (typeof principal === "string") return text(principal, 200) || "anonymous";
  return text(principal?.email || principal?.id || "anonymous", 200) || "anonymous";
}

function argumentsHash(value) {
  return createHash("sha256").update(JSON.stringify(value)).digest("hex");
}

function byteLength(value, field) {
  let encoded;
  try { encoded = JSON.stringify(value); } catch { throw new RuntimeMcpError(422, `${field} is not serializable`, "invalid_payload"); }
  if (!encoded) encoded = "null";
  return Buffer.byteLength(encoded, "utf8");
}

function schemaVersion(value) {
  const version = Number(value === undefined ? MCP_TOOL_SCHEMA_VERSION : value);
  if (!Number.isInteger(version) || version !== MCP_TOOL_SCHEMA_VERSION) throw new RuntimeMcpError(422, `unsupported MCP tool schema ${version}`, "schema_unsupported");
  return version;
}

function metadataFor(tool) {
  return {
    name: tool.name,
    description: redactText(tool.description),
    inputSchema: tool.inputSchema,
    schema_version: tool.schemaVersion,
    scopes: [...tool.scopes],
    source: redactText(tool.source),
    ownership: tool.ownership,
    risk: tool.risk,
    capability: [...tool.capability],
    access: tool.access,
    read: tool.access === "read",
    write: tool.access === "write",
    fixture: tool.fixture,
    available: Boolean(tool.handler) && tool.status === "active",
    status: tool.status,
    provenance: redactValue(tool.provenance),
    sidecar_route: tool.sidecarRoute ? redactText(tool.sidecarRoute) : null,
    schema_expires_at: tool.schemaExpiresAt || null,
    trust: tool.trust,
    isolation: tool.isolation,
    approval_required: tool.approvalRequired,
    max_retries: tool.maxRetries,
  };
}

function normalizeTool(tool, { handlerRequired = true } = {}) {
  if (!isPlainObject(tool)) throw new TypeError("MCP tool metadata must be an object");
  const name = text(tool.name, 160);
  if (!/^[A-Za-z0-9_.:-]{1,160}$/.test(name)) throw new TypeError("invalid MCP tool name");
  const handler = tool.handler;
  if (handlerRequired && typeof handler !== "function") throw new TypeError("MCP tool handler must be a function");
  const version = schemaVersion(tool.schemaVersion ?? tool.schema_version);
  const rawSchema = tool.inputSchema ?? tool.input_schema;
  const inputSchema = rawSchema === undefined && tool.fixture
    ? { type: "object", properties: {} }
    : cleanSchema(rawSchema);
  const scopes = cleanScopes(tool.scopes ?? tool.scope ?? (tool.access || "read"));
  const access = text(tool.access || tool.readWrite || tool.read_write || (scopes.includes("write") && !scopes.includes("read") ? "write" : "read"), 20);
  if (!ACCESS_LEVELS.has(access)) throw new RuntimeMcpError(422, "MCP tool access must be read or write", "invalid_access");
  const risk = text(tool.risk || (access === "write" ? "R2" : "R0"), 10).toUpperCase();
  if (!RISK_LEVELS.has(risk)) throw new RuntimeMcpError(422, "MCP tool risk is invalid", "invalid_risk");
  const expires = tool.schemaExpiresAt ?? tool.schema_expires_at ?? null;
  const schemaExpiresAt = expires === null || expires === undefined ? null : Number(expires);
  if (schemaExpiresAt !== null && (!Number.isFinite(schemaExpiresAt) || schemaExpiresAt <= Date.now())) throw new RuntimeMcpError(409, "MCP tool schema is expired", "schema_expired");
  const source = text(tool.source || (tool.fixture ? "node-fixture" : "node-runtime"), 120);
  const ownership = text(tool.ownership || (source === "fastapi-sidecar" || source === "sidecar" ? "fastapi_sidecar" : "node_native"), 80);
  const sidecar = ownership === "fastapi_sidecar" || source === "fastapi-sidecar" || source === "sidecar";
  const trust = text(tool.trust || tool.trust_scope || (tool.fixture ? "builtin_fixture" : "untrusted"), 40);
  if (!TRUST_LEVELS.has(trust)) throw new RuntimeMcpError(422, "MCP tool trust scope is invalid", "invalid_trust_scope");
  const isolation = text(tool.isolation || (tool.ownerScoped || tool.owner_scoped ? "owner_session" : "none"), 40);
  if (!ISOLATION_LEVELS.has(isolation)) throw new RuntimeMcpError(422, "MCP tool isolation scope is invalid", "invalid_isolation_scope");
  return {
    name,
    description: text(tool.description, 600),
    inputSchema,
    schemaVersion: version,
    schemaExpiresAt,
    scopes,
    access,
    risk,
    capability: [...new Set((Array.isArray(tool.capability) ? tool.capability : [tool.capability || "tool"]).map((item) => text(item, 100)).filter(Boolean))],
    source,
    ownership,
    provenance: safeObject(tool.provenance, { source, runtime: "node-native" }),
    fixture: Boolean(tool.fixture || source === "node-fixture"),
    trust,
    isolation,
    allowedOrigins: Array.isArray(tool.allowedOrigins || tool.allowed_origins) ? (tool.allowedOrigins || tool.allowed_origins).map((item) => text(item, 300)).filter(Boolean) : [],
    authRequired: Boolean(tool.authRequired ?? tool.auth_required ?? access === "write"),
    approvalRequired: Boolean(tool.approvalRequired ?? tool.approval_required ?? false),
    sidecarRoute: text(tool.sidecarRoute || tool.sidecar_route, 300),
    status: sidecar ? "sidecar_required" : String(tool.status || "active"),
    handler: typeof handler === "function" ? handler : null,
    question: safeObject(tool.question, null),
    timeoutMs: Math.max(1, Math.min(Number(tool.timeoutMs || MCP_DEFAULT_TIMEOUT_MS) || MCP_DEFAULT_TIMEOUT_MS, 120_000)),
    maxPayloadBytes: Math.max(1, Math.min(Number(tool.maxPayloadBytes || MCP_MAX_PAYLOAD_BYTES) || MCP_MAX_PAYLOAD_BYTES, MCP_MAX_PAYLOAD_BYTES)),
    maxResultBytes: Math.max(1, Math.min(Number(tool.maxResultBytes || MCP_MAX_RESULT_BYTES) || MCP_MAX_RESULT_BYTES, MCP_MAX_RESULT_BYTES)),
    maxRetries: Math.max(0, Math.min(Number(tool.maxRetries ?? tool.max_retries ?? 1) || 0, 2)),
  };
}

function errorForCall(error) {
  if (error instanceof RuntimeMcpError) return error;
  if (error?.name === "AbortError") return new RuntimeMcpError(499, "MCP tool call cancelled", "cancelled", { cause: error });
  return new RuntimeMcpError(502, "MCP tool handler failed", "handler_error", { cause: error });
}

async function runWithTimeout(handler, args, context, timeoutMs) {
  const parentSignal = context.signal;
  const controller = new AbortController();
  let timer;
  let rejectCancelled;
  const onAbort = () => {
    controller.abort();
    rejectCancelled?.(new RuntimeMcpError(499, "MCP tool call cancelled", "cancelled"));
  };
  if (parentSignal?.aborted) throw new RuntimeMcpError(499, "MCP tool call cancelled", "cancelled");
  parentSignal?.addEventListener("abort", onAbort, { once: true });
  const handlerPromise = Promise.resolve().then(() => handler(args, { ...context, signal: controller.signal }));
  const timeoutPromise = new Promise((_, reject) => {
    timer = setTimeout(() => {
      controller.abort();
      reject(new RuntimeMcpError(504, "MCP tool call timed out", "tool_timeout"));
    }, timeoutMs);
    timer.unref?.();
  });
  const cancelledPromise = new Promise((_, reject) => { rejectCancelled = reject; });
  try {
    return await Promise.race([handlerPromise, timeoutPromise, cancelledPromise]);
  } catch (error) {
    if (parentSignal?.aborted || error?.code === "cancelled") {
      throw new RuntimeMcpError(499, "MCP tool call cancelled", "cancelled", { cause: error });
    }
    throw error;
  } finally {
    if (timer) clearTimeout(timer);
    parentSignal?.removeEventListener("abort", onAbort);
  }
}

export class RuntimeMcpRegistry {
  constructor({ tools = [], sidecarTools = [], dataDir, store, timeoutMs = MCP_DEFAULT_TIMEOUT_MS, maxPayloadBytes = MCP_MAX_PAYLOAD_BYTES, maxResultBytes = MCP_MAX_RESULT_BYTES, maxConcurrent = 32, maxConcurrentPerPrincipal = 8 } = {}) {
    this.tools = new Map();
    this.timeoutMs = Math.max(1, Math.min(Number(timeoutMs) || MCP_DEFAULT_TIMEOUT_MS, 120_000));
    this.maxPayloadBytes = Math.max(1, Math.min(Number(maxPayloadBytes) || MCP_MAX_PAYLOAD_BYTES, MCP_MAX_PAYLOAD_BYTES));
    this.maxResultBytes = Math.max(1, Math.min(Number(maxResultBytes) || MCP_MAX_RESULT_BYTES, MCP_MAX_RESULT_BYTES));
    this.maxConcurrent = Math.max(1, Math.min(Number(maxConcurrent) || 32, 128));
    this.maxConcurrentPerPrincipal = Math.max(1, Math.min(Number(maxConcurrentPerPrincipal) || 8, this.maxConcurrent));
    this.activeCalls = 0;
    this.activeByPrincipal = new Map();
    this.store = store || (dataDir ? new McpStore({ dataDir }) : null);
    this.inflight = new Map();
    if (this.store) {
      for (const persisted of this.store.listTools()) {
        const metadata = persisted.metadata;
        const normalized = normalizeTool({ ...metadata, schemaVersion: persisted.schema_version, status: persisted.status }, { handlerRequired: false });
        normalized.handler = null;
        normalized.status = persisted.status === "active" ? "unavailable" : persisted.status;
        this.tools.set(normalized.name, normalized);
      }
    }
    for (const tool of sidecarTools) this.registerSidecar(tool);
    for (const tool of tools) this.register(tool);
  }

  register(tool) {
    const normalized = normalizeTool(tool, { handlerRequired: true });
    if (this.tools.has(normalized.name) && this.tools.get(normalized.name).handler) throw new TypeError("MCP tool already registered");
    normalized.status = "active";
    this.tools.set(normalized.name, normalized);
    this._persist(normalized);
    return this.metadata(normalized.name);
  }

  registerSidecar(tool) {
    const normalized = normalizeTool({ ...tool, source: tool?.source || "fastapi-sidecar", ownership: "fastapi_sidecar" }, { handlerRequired: false });
    normalized.handler = null;
    normalized.status = "sidecar_required";
    this.tools.set(normalized.name, normalized);
    this._persist(normalized);
    return this.metadata(normalized.name);
  }

  _persist(tool) {
    this.store?.upsertTool({ name: tool.name, schemaVersion: tool.schemaVersion, status: tool.status, metadata: metadataFor(tool) });
  }

  unregister(name) {
    const key = String(name || "");
    const removed = this.tools.delete(key);
    return removed;
  }

  metadata(name) {
    const tool = this.tools.get(String(name || ""));
    return tool ? metadataFor(tool) : null;
  }

  describe(name) {
    return this.tools.get(String(name || "")) || null;
  }

  catalog() {
    return [...this.tools.values()].map((tool) => metadataFor(tool));
  }

  list({ principal, scope = "read" } = {}) {
    const requested = String(scope || "read");
    if (!ACCESS_LEVELS.has(requested)) throw new RuntimeMcpError(400, "invalid MCP scope", "invalid_scope");
    return [...this.tools.values()]
      .filter((tool) => tool.scopes.includes(requested))
      .filter((tool) => requested !== "write" || hasWritePermission(principal))
      .map((tool) => metadataFor(tool));
  }

  _check(tool, principal, scope, { origin = "", context = {} } = {}) {
    const requested = String(scope || "read");
    if (!ACCESS_LEVELS.has(requested)) throw new RuntimeMcpError(400, "invalid MCP scope", "invalid_scope");
    if (!tool.scopes.includes(requested) || (tool.access === "write" && requested !== "write")) throw new RuntimeMcpError(403, "MCP tool scope denied", "scope_denied");
    if (requested === "write" && !hasWritePermission(principal)) throw new RuntimeMcpError(403, "MCP write scope requires administrator permission", "scope_denied");
    if (tool.authRequired && (!principal || !principal.id || String(principal.id) === "anonymous")) throw new RuntimeMcpError(401, "MCP tool requires an authenticated principal", "auth_required");
    if (tool.status === "sidecar_required" || tool.ownership === "fastapi_sidecar") {
      throw new RuntimeMcpError(501, "This MCP tool remains owned by the FastAPI sidecar", "sidecar_required");
    }
    if (tool.trust === "untrusted" && context.allow_untrusted !== true && !(Array.isArray(principal?.permissions) && principal.permissions.includes("mcp:untrusted"))) {
      throw new RuntimeMcpError(403, "untrusted MCP tool scope requires an explicit policy grant", "untrusted_scope_denied");
    }
    if (tool.isolation !== "none" && !text(context.owner, 200)) {
      throw new RuntimeMcpError(403, "MCP tool requires an owner-scoped context", "owner_scope_required");
    }
    if (origin) {
      const allowed = tool.allowedOrigins;
      if (!allowed.length || !allowed.includes(origin)) throw new RuntimeMcpError(403, "MCP tool origin denied", "origin_denied");
    }
    if (tool.status === "sidecar_required" || tool.ownership === "fastapi_sidecar") {
      throw new RuntimeMcpError(501, "This MCP tool remains owned by the FastAPI sidecar", "sidecar_required");
    }
    if (tool.status !== "active" || typeof tool.handler !== "function") throw new RuntimeMcpError(503, "MCP tool is unavailable in the Node runtime", "tool_unavailable");
  }

  async call(name, argumentsValue = {}, { principal, scope = "read", context = {}, signal, origin = "", idempotencyKey = "", retry = false, sessionId = "", taskId = "", approved = false, approval = null, audit = false } = {}) {
    const tool = this.tools.get(String(name || ""));
    if (!tool) throw new RuntimeMcpError(404, "MCP tool not found", "tool_not_found");
    const callContext = safeObject(context);
    this._check(tool, principal, scope, { origin, context: callContext });
    if (!isPlainObject(argumentsValue)) throw new RuntimeMcpError(400, "MCP tool arguments must be an object", "invalid_arguments");
    const payloadLimit = Math.min(this.maxPayloadBytes, tool.maxPayloadBytes);
    if (byteLength(argumentsValue, "MCP tool arguments") > payloadLimit) throw new RuntimeMcpError(413, "MCP tool arguments exceed the payload limit", "payload_too_large");
    validateValue(tool.inputSchema, argumentsValue);
    if (tool.approvalRequired && !approved) {
      if (typeof approval !== "function") throw new RuntimeMcpError(409, "MCP tool call requires approval", "approval_required");
      const decision = await approval({ tool: metadataFor(tool), arguments: redactValue(argumentsValue), principal: principalKey(principal), context: redactValue(callContext) });
      if (decision !== true && decision?.approved !== true) throw new RuntimeMcpError(403, "MCP tool call was not approved", "approval_denied");
    }
    const key = text(idempotencyKey, 200);
    const basePrincipal = principalKey(principal);
    const owner = text(callContext.owner, 200);
    const scopedPrincipal = tool.isolation === "none"
      ? basePrincipal
      : `${basePrincipal}|owner:${owner}|session:${text(sessionId || callContext.session_id || callContext.sessionId || "mcp-default", 160)}`;
    const hash = argumentsHash(argumentsValue);
    const currentCount = this.activeByPrincipal.get(scopedPrincipal) || 0;
    if (this.activeCalls >= this.maxConcurrent || currentCount >= this.maxConcurrentPerPrincipal) {
      throw new RuntimeMcpError(429, "MCP resource concurrency limit exceeded", "resource_limit");
    }
    let started = null;
    if (key && this.store) {
      started = this.store.beginCall({ idempotencyKey: key, principal: scopedPrincipal, toolName: tool.name, argumentsHash: hash, retry });
      if (started.state === "replay") return { ok: true, tool: tool.name, result: started.call.result, replayed: true, idempotency_key: key };
      if (started.state === "duplicate") throw new RuntimeMcpError(409, "an identical MCP call is already running", "duplicate_call");
      if (started.state === "retry_denied") throw new RuntimeMcpError(409, "MCP call failed and retry is not allowed", "retry_not_allowed");
    }
    const inflightKey = key ? `${scopedPrincipal}:${key}` : "";
    if (inflightKey && this.inflight.has(inflightKey)) throw new RuntimeMcpError(409, "an identical MCP call is already running", "duplicate_call");
    if (inflightKey) this.inflight.set(inflightKey, true);
    this.activeCalls += 1;
    this.activeByPrincipal.set(scopedPrincipal, currentCount + 1);
    const timeoutMs = Math.min(this.timeoutMs, tool.timeoutMs);
    const effectiveSessionId = text(sessionId || callContext.session_id || callContext.sessionId, 160);
    try {
      const maxAttempts = retry ? Math.min(1 + tool.maxRetries, 3) : 1;
      let result;
      let failure;
      for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
        try {
          result = await runWithTimeout(tool.handler, argumentsValue, {
            principal: principal || null,
            context: callContext,
            metadata: metadataFor(tool),
            signal,
            session_id: effectiveSessionId,
            task_id: text(taskId, 160),
          }, timeoutMs);
          failure = null;
          break;
        } catch (error) {
          failure = errorForCall(error);
          if (attempt + 1 >= maxAttempts || !TRANSIENT_ERROR_CODES.has(failure.code) || signal?.aborted) throw failure;
        }
      }
      if (failure) throw failure;
      if (byteLength(result, "MCP tool result") > Math.min(this.maxResultBytes, tool.maxResultBytes)) throw new RuntimeMcpError(502, "MCP tool result exceeds the payload limit", "result_too_large");
      if (key && this.store) this.store.finishCall({ idempotencyKey: key, principal: scopedPrincipal, status: "completed", result: redactValue(result) });
      if (audit) this.audit({ principal, sessionId: effectiveSessionId, taskId, toolName: tool.name, action: "mcp_call", status: "ok", detail: { retry: Boolean(retry), isolation: tool.isolation } });
      return { ok: true, tool: tool.name, result, ...(key ? { idempotency_key: key } : {}) };
    } catch (error) {
      const failure = errorForCall(error);
      if (key && this.store) this.store.finishCall({ idempotencyKey: key, principal: scopedPrincipal, status: "failed", error: { code: failure.code } });
      if (audit) this.audit({ principal, sessionId: effectiveSessionId, taskId, toolName: tool.name, action: "mcp_call", status: "error", detail: { code: failure.code, retry: Boolean(retry), isolation: tool.isolation } });
      throw failure;
    } finally {
      this.activeCalls = Math.max(0, this.activeCalls - 1);
      const nextCount = Math.max(0, (this.activeByPrincipal.get(scopedPrincipal) || 1) - 1);
      if (nextCount) this.activeByPrincipal.set(scopedPrincipal, nextCount);
      else this.activeByPrincipal.delete(scopedPrincipal);
      if (inflightKey) this.inflight.delete(inflightKey);
    }
  }

  audit(event = {}) {
    if (!this.store) return null;
    return this.store.appendAudit({
      principal: principalKey(event.principal),
      sessionId: event.sessionId,
      taskId: event.taskId,
      toolName: event.toolName,
      action: event.action,
      status: event.status,
      detail: redactValue(event.detail || {}),
    });
  }

  auditLog(options = {}) {
    if (!this.store) return [];
    const scoped = { ...options };
    if (options && Object.hasOwn(options, "principal")) scoped.principal = principalKey(options.principal);
    return this.store.listAudit(scoped);
  }

  close() {
    this.store?.close();
  }

  status() {
    return {
      schema_version: MCP_TOOL_SCHEMA_VERSION,
      node_native: [...this.tools.values()].filter((tool) => tool.ownership === "node_native" && tool.status === "active").length,
      sidecar_required: [...this.tools.values()].filter((tool) => tool.ownership === "fastapi_sidecar" || tool.status === "sidecar_required").length,
      persistent: Boolean(this.store),
      active_calls: this.activeCalls,
      max_concurrent: this.maxConcurrent,
      max_concurrent_per_principal: this.maxConcurrentPerPrincipal,
      ...(this.store ? this.store.status() : {}),
    };
  }
}

export function createRuntimeMcpRegistry(options = {}) {
  return options instanceof RuntimeMcpRegistry ? options : new RuntimeMcpRegistry(options);
}

export { hasWritePermission, redactText, redactValue, validateValue, cleanSchema };
