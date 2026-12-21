import { createHash, randomUUID } from "node:crypto";
import { AuthError, readJson, writeJson } from "./auth.mjs";
import { getSetting } from "./config.mjs";
import { RuntimeMcpError, createRuntimeMcpRegistry, redactValue } from "./runtime-mcp.mjs";
import { handleJsonRpc, createMcpTransportRegistry } from "./runtime-mcp-transport.mjs";
import { registerIvyeaBusinessTools } from "./ivyea-business-tools.mjs";
import { ProviderError, ProviderUnavailable, createProvider } from "./runtime-provider.mjs";
import {
  DEFAULT_TASK_LEASE_MS,
  RuntimeStore,
  RuntimeStoreError,
} from "./runtime-store.mjs";
import {
  KnowledgeStore,
  KnowledgeStoreError,
  KnowledgeStoreValidationError,
  LOCAL_RETRIEVAL_CAPABILITY,
  redactText,
} from "./knowledge-store.mjs";
import {
  NativeKnowledgeError,
  NativeKnowledgeService,
  NATIVE_RETRIEVAL_CAPABILITY,
  memoryStorageOwner,
} from "./knowledge-native.mjs";
import { LiveStreamRegistry } from "./runtime-stream.mjs";
import {
  BackgroundJobService,
  BackgroundJobStoreError,
  TERMINAL_JOB_STATUSES,
  automationScopeMatches,
  jobScopeMatches,
} from "./runtime-jobs.mjs";
import {
  TerminalError,
  TerminalService,
  TerminalStore,
  parseCliEvents,
  rejectWebSocketUpgrade,
  terminalScopeMatches,
} from "./runtime-terminal.mjs";
import { blockedBusinessRoute, runtimeSafety } from "./runtime-safety.mjs";
import { BusinessStore, BusinessStoreError, BusinessStoreCorruptionError, BusinessStoreSchemaError } from "./business-store.mjs";
import {
  BUSINESS_READONLY_MAX_BODY_BYTES,
  BusinessReadonlyAdapter,
  BusinessReadonlyError,
  businessReadonlyCapabilities,
  businessReadonlyRoute,
  normalizeBusinessReadonlyRequest,
} from "./business-readonly.mjs";
import {
  MAX_INGEST_BYTES,
  MAX_UPLOAD_BODY_BYTES,
  SellerSpriteError,
  ingestBookmarklet,
  isAllowedBookmarkletOrigin,
  normalizeError as normalizeSellerSpriteError,
  parseExportBytes,
  parseMultipartBody,
  persistUpload,
  createPairing,
  status as sellerSpriteStatus,
  uploadBodyLimit,
} from "./sellersprite-browser.mjs";
import { ListingReadonly } from "./listing-readonly.mjs";
import { SettingsEffectService } from "./settings-side-effects.mjs";
import { CompatibilityError, IvyeaCompatibilityService, ivyeaRuntimeCompatibility } from "./ivyea-compat.mjs";
import { SearchConfigError } from "./search-config.mjs";
import { MediaExportError, MediaExportService, MAX_MEDIA_REQUEST_BYTES, MEDIA_PROCESS_RUN_KIND, parseMediaUpload, mediaScope } from "./media-exports.mjs";
import { DesktopCompatibilityService, desktopRoute } from "./desktop-compat.mjs";
import { InsightFixtureError, InsightFixtureService } from "./insight-fixtures.mjs";
import { Phase23FixtureError, Phase23FixtureService, phase23Route } from "./phase23-fixtures.mjs";
import {
  ResultArchiveError, ResultArchiveService, RESULT_ARCHIVE_MAX_REQUEST_BYTES, resultFixtureHeaders, resultScope,
} from "./result-archive.mjs";
import {
  ModelConfigError,
  modelProviderCatalog,
  modelProviderModels,
  normalizeModelConfiguration,
  publicConfiguredModel,
} from "./model-config.mjs";

const SESSION_RE = /^(?:|[A-Za-z0-9_-]{1,120})$/;
const MESSAGE_MAX = 20_000;
const INJECT_MAX = 8_000;
const KEEP_TASK_MS = 10 * 60 * 1000;
const TASK_LEASE_MS = 60 * 1000;
const ATTACHMENT_MAX = 4;
const ATTACHMENT_TEXT_MAX = 8_000;
const TURN_ID_MAX = 120;
const TASK_ID_MAX = 120;
const WORKSPACE_MAX = 1_000;
const ASIN_MAX = 80;
const SKILL_MAX = 200;
const MODEL_MAX = 200;
const TERMINAL_TASK_STATUSES = new Set(["completed", "failed", "cancelled", "restart_failed", "recovered"]);
const CONSOLE_SOURCES = new Set(["console", "assistant", "brain", "cli"]);
const CONSOLE_IMPORT_SOURCES = new Set(["assistant", "brain"]);
const CONSOLE_APPROVALS = new Set(["none", "remote", "auto"]);
const CONSOLE_METADATA_MAX = 120;
const CONSOLE_IMPORT_MAX_BYTES = 25 * 1024 * 1024;

function principalOwner(principal) {
  return String(principal?.email || principal?.id || "anonymous");
}

function principalTenant(principal) {
  return String(principal?.tenant_id || principal?.tenant || principal?.organization_id || "");
}

function isAdmin(principal) {
  return String(principal?.role || "").toLowerCase() === "admin";
}

function safeJson(value, fallback = {}) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : fallback;
}

function consoleRedactText(value, max = CONSOLE_METADATA_MAX) {
  const redacted = String(redactValue(redactText(String(value ?? ""))) || "");
  return redacted.slice(0, max);
}

function isPlainObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function requestMcpOrigin(request) {
  const headerOrigin = String(request?.headers?.origin || "").trim();
  const host = String(request?.headers?.host || "").trim();
  if (!headerOrigin || headerOrigin === `http://${host}` || headerOrigin === `https://${host}`) return "";
  return headerOrigin;
}

function requestSessionId(request) {
  const value = String(request?.headers?.["x-ivyea-session"] || "").trim();
  if (!value) return "";
  if (!/^[A-Za-z0-9_-]{1,160}$/.test(value)) {
    throw new RuntimeHttpError(400, "invalid x-ivyea-session", "invalid_session_context");
  }
  return value;
}

function readRawBody(request, maxBytes) {
  return new Promise((resolveBody, reject) => {
    let size = 0;
    const chunks = [];
    let settled = false;
    const fail = (error) => {
      if (settled) return;
      settled = true;
      reject(error);
    };
    request.on("data", (chunk) => {
      if (settled) return;
      size += chunk.length;
      if (size > maxBytes) {
        fail(new RuntimeHttpError(413, "请求体过大", "request_too_large"));
        return;
      }
      chunks.push(chunk);
    });
    request.on("error", fail);
    request.on("end", () => {
      if (settled) return;
      settled = true;
      resolveBody(Buffer.concat(chunks));
    });
  });
}

function parseKnowledgeMultipart(raw, contentType) {
  const match = String(contentType || "").match(/^multipart\/form-data\s*;\s*boundary=(?:"([^"]+)"|([^;]+))/i);
  if (!match) throw new RuntimeHttpError(422, "knowledge upload must use multipart/form-data", "invalid_multipart");
  const boundary = Buffer.from(`--${(match[1] || match[2] || "").trim()}`);
  const body = Buffer.from(raw || []);
  const parts = [];
  let cursor = 0;
  while (cursor < body.length) {
    const start = body.indexOf(boundary, cursor);
    if (start < 0) break;
    const after = start + boundary.length;
    if (body.subarray(after, after + 2).toString() === "--") break;
    const crlf = Buffer.from([13, 10]);
    const headerStart = after + (body.subarray(after, after + 2).equals(crlf) ? 2 : 0);
    const headerEnd = body.indexOf(Buffer.from([13, 10, 13, 10]), headerStart);
    if (headerEnd < 0) throw new RuntimeHttpError(422, "knowledge upload multipart headers are invalid", "invalid_multipart");
    const dataStart = headerEnd + 4;
    const dataEnd = body.indexOf(boundary, dataStart);
    if (dataEnd < 0) throw new RuntimeHttpError(422, "knowledge upload multipart boundary is invalid", "invalid_multipart");
    const dispositionLine = body.subarray(headerStart, headerEnd).toString("latin1").split(String.fromCharCode(13, 10)).find((line) => line.toLocaleLowerCase().startsWith("content-disposition:")) || "";
    const disposition = dispositionLine.replace(/^content-disposition:[ \t]*form-data;[ \t]*/i, "");
    const name = disposition.match(/(?:^|;)[ \t]*name="([^"]*)"/i)?.[1] || "";
    const filename = disposition.match(/(?:^|;)[ \t]*filename="([^"]*)"/i)?.[1] || "";
    if (!name) throw new RuntimeHttpError(422, "knowledge upload multipart field has no name", "invalid_multipart");
    parts.push({ name, filename, data: body.subarray(dataStart, Math.max(dataStart, dataEnd - 2)) });
    cursor = dataEnd;
  }
  const fields = {};
  let file = null;
  for (const part of parts) {
    if (part.name === "file") file = part;
    else fields[part.name] = part.data.toString("utf8");
  }
  if (!file || !file.filename) throw new RuntimeHttpError(422, "knowledge upload is missing file", "invalid_multipart");
  return { fields, file };
}

function sellerSpriteCorsHeaders(origin) {
  if (!isAllowedBookmarkletOrigin(origin)) return { "cache-control": "no-store" };
  return {
    "access-control-allow-origin": origin,
    vary: "Origin",
    "cache-control": "no-store",
  };
}

function invalidBusinessPath(value, label) {
  const decoded = decodeURIComponent(String(value || ""));
  if (!/^[A-Za-z0-9_-]{1,160}$/.test(decoded)) {
    throw new RuntimeHttpError(400, `invalid ${label}`, "invalid_path");
  }
  return decoded;
}

function persistedCheckpoint(store, sessionId, taskId, turnId, toolCalls) {
  try {
    return store.createCheckpoint(sessionId, {
      seq: Number(store.listMessages(sessionId, { limit: 2000 }).at(-1)?.seq || 0),
      state: { task_id: taskId, turn_id: turnId, status: "tool_wait", tool_calls: redactValue(toolCalls) },
    });
  } catch {
    return null;
  }
}

function safeError(error) {
  if (error instanceof ProviderUnavailable) {
    return { status: 503, code: error.reason || "provider_unavailable", detail: "Node runtime provider is unavailable" };
  }
  if (error instanceof ProviderError) {
    return { status: error.status >= 400 && error.status < 600 ? error.status : 502, code: error.code || "provider_error", detail: "Node runtime provider request failed" };
  }
  if (error instanceof RuntimeMcpError) {
    return { status: error.status >= 400 && error.status < 600 ? error.status : 502, code: error.code || "mcp_error", detail: "Node runtime MCP tool call failed" };
  }
  if (error?.name === "AbortError") return { status: 499, code: "cancelled", detail: "runtime task cancelled" };
  return { status: 502, code: "runtime_error", detail: "Node runtime task failed" };
}

function publicProviderHealth(provider) {
  let health = {};
  try { health = safeJson(provider?.health?.(), {}); } catch { health = {}; }
  const capabilities = safeJson(health.capabilities, {});
  const keyStatus = ["configured", "missing", "invalid_ref", "not_required"].includes(String(health.key_status))
    ? String(health.key_status) : "unknown";
  const keySource = ["settings", "environment", "environment_reference", "reference", "none"].includes(String(health.key_source))
    ? String(health.key_source) : "unknown";
  const headerNames = Array.isArray(health.header_names)
    ? health.header_names.filter((item) => /^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}$/.test(String(item))).map(String).sort()
    : [];
  return {
    provider: typeof health.provider === "string" && health.provider ? health.provider : null,
    configured: Boolean(health.configured),
    available: Boolean(health.available),
    model: typeof health.model === "string" && health.model ? health.model : null,
    reason: typeof health.reason === "string" && /^[a-z0-9_.-]{1,80}$/i.test(health.reason) ? health.reason : null,
    external_enabled: Boolean(health.external_enabled),
    key_status: keyStatus,
    key_source: keySource,
    header_names: headerNames,
    timeout_ms: Number.isInteger(health.timeout_ms) ? health.timeout_ms : null,
    retry_max: Number.isInteger(health.retry_max) ? health.retry_max : null,
    capabilities: {
      chat: Boolean(capabilities.chat ?? true),
      stream: Boolean(capabilities.stream ?? true),
      sessions: true,
      tools: Boolean(capabilities.tools),
      vision: Boolean(capabilities.vision),
      json: Boolean(capabilities.json),
      sse: Boolean(capabilities.sse),
      cancellation: Boolean(capabilities.cancellation),
      retry: Boolean(capabilities.retry),
    },
  };
}

function completionText(completion) {
  if (typeof completion === "string") return completion;
  return String(completion?.text || completion?.content || "");
}

function completionMeta(completion, model) {
  const value = safeJson(completion, {});
  const metadata = {
    usage: safeJson(value.usage, {}),
    finish_reason: String(value.finish_reason || ""),
    model: String(value.model || model || ""),
  };
  if (value.vision_tier && typeof value.vision_tier === "object" && !Array.isArray(value.vision_tier)) {
    metadata.vision_tier = redactValue(value.vision_tier);
  }
  return metadata;
}

function messagesForProvider(store, sessionId, system, message, context = "") {
  const history = store.listMessages(sessionId, { limit: 500 }).map((row) => ({ role: row.role, content: row.content }));
  const messages = [];
  const systemParts = [system, context].map((item) => String(item || "").trim()).filter(Boolean);
  if (systemParts.length) messages.push({ role: "system", content: systemParts.join("\n\n---\n\n").slice(0, MESSAGE_MAX) });
  messages.push(...history);
  if (!history.length || history[history.length - 1]?.role !== "user" || history[history.length - 1]?.content !== message) {
    messages.push({ role: "user", content: message });
  }
  return messages;
}

function retrievalQuery(value) {
  return String(value || "").slice(0, 600).replace(/[\\#*`>{}\\[\\]"|]+/g, " ").trim();
}

function unsupportedCapability(name, detail = "This capability remains on the FastAPI sidecar") {
  return {
    ok: false,
    error: "sidecar_required",
    delegation: "fastapi_sidecar",
    capability: name,
    detail,
    runtime: "node-native",
    boundary: "fastapi_sidecar",
  };
}

function chatMessageContent(body) {
  const attachments = Array.isArray(body.attachments) ? body.attachments : [];
  const parts = [String(body.message || "")];
  for (const attachment of attachments) {
    const text = String(attachment?.text || "").trim();
    if (!text) continue;
    const kind = attachment?.kind === "document" ? "附件" : "附图";
    const name = String(attachment?.name || "").trim();
    parts.push(`[${kind}${name ? `：${name}` : ""}]\n${text}`);
  }
  return parts.join("\n\n");
}

function hasOwn(body, key) {
  return Object.prototype.hasOwnProperty.call(body, key);
}

function validateBoolean(body, key) {
  if (hasOwn(body, key) && typeof body[key] !== "boolean") {
    throw new RuntimeHttpError(422, `${key} must be a boolean`, `invalid_${key}`);
  }
}

function validateString(body, key, max) {
  if (!hasOwn(body, key)) return;
  if (typeof body[key] !== "string" || body[key].length > max) {
    throw new RuntimeHttpError(422, `${key} must be a string of at most ${max} characters`, `invalid_${key}`);
  }
}

function validateInteger(body, key, { min = -Infinity, max = Infinity } = {}) {
  if (!hasOwn(body, key)) return;
  if (typeof body[key] !== "number" || !Number.isInteger(body[key]) || body[key] < min || body[key] > max) {
    throw new RuntimeHttpError(422, `${key} must be an integer between ${min} and ${max}`, `invalid_${key}`);
  }
}

function validateObject(body, key) {
  if (!hasOwn(body, key)) return;
  if (!body[key] || typeof body[key] !== "object" || Array.isArray(body[key])) {
    throw new RuntimeHttpError(422, `${key} must be an object`, `invalid_${key}`);
  }
}

function validateChatAttachments(body) {
  if (!hasOwn(body, "attachments")) return;
  if (!Array.isArray(body.attachments) || body.attachments.length > ATTACHMENT_MAX) {
    throw new RuntimeHttpError(422, `attachments must contain at most ${ATTACHMENT_MAX} items`, "invalid_attachments");
  }
  for (const attachment of body.attachments) {
    if (!attachment || typeof attachment !== "object" || Array.isArray(attachment)) {
      throw new RuntimeHttpError(422, "attachments must contain objects", "invalid_attachments");
    }
    const kind = attachment.kind === undefined ? "image" : attachment.kind;
    if (typeof kind !== "string" || !["image", "document"].includes(kind)) {
      throw new RuntimeHttpError(422, "attachment kind must be image or document", "invalid_attachments");
    }
    for (const [key, max] of [["name", 200], ["ref", 200], ["by", 120], ["text", ATTACHMENT_TEXT_MAX]]) {
      if (attachment[key] !== undefined && (typeof attachment[key] !== "string" || attachment[key].length > max)) {
        throw new RuntimeHttpError(422, `attachment ${key} is invalid`, "invalid_attachments");
      }
    }
  }
}

export class RuntimeService {
  constructor({ dataDir, authService = null, provider, fetchImpl, env, settings, store, mcpRegistry, mcpTools, mcpSidecarTools, live, leaseMs, businessStore, listingFixtures, businessFixtures, businessTransport, businessReadonlyOptions, insightFixtures, marketFixtures, playbookFixtures, homeFixtures, resultFixtures, effectService, jobs, jobOptions, terminal, terminalOptions, media, mediaOptions, desktop, desktopOptions } = {}) {
    this.dataDir = dataDir;
    this.authService = authService;
    this.settings = settings;
    this.fetchImpl = fetchImpl;
    this.providerEnv = env;
    this.effectService = effectService || new SettingsEffectService({ dataDir });
    this.ownsEffectService = !effectService;
    this.ownsProvider = !provider;
    this.provider = provider || createProvider({ dataDir, fetchImpl, env, settings });
    this.store = store || new RuntimeStore({ dataDir });
    this.knowledge = new KnowledgeStore({ dataDir });
    this.nativeKnowledge = new NativeKnowledgeService({ dataDir, store: this.knowledge });
    this.mcp = mcpRegistry || createRuntimeMcpRegistry({ dataDir, tools: mcpTools || [], sidecarTools: mcpSidecarTools || [] });
    this.businessStore = businessStore || new BusinessStore({ dataDir });
    const jobEnv = env || process.env;
    const externalJobsEnabled = ["1", "true", "yes", "on"].includes(String(jobEnv?.IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED || "").toLowerCase());
    this.jobs = jobs || new BackgroundJobService({ dataDir, externalEnabled: externalJobsEnabled, ...(jobOptions || {}) });
    this.media = media || new MediaExportService({ dataDir, ...(mediaOptions || {}), audit: (event) => this.mcp?.audit?.(event) });
    this.desktop = desktop || new DesktopCompatibilityService({ ...(desktopOptions || {}) });
    this.jobs.registerAdapter("export.native", (payload, context) => this.media.exportJob(payload, context), { fixture: true });
    this.jobs.registerAdapter(MEDIA_PROCESS_RUN_KIND, (payload, context) => this.media.processJob(payload, { ...context, resultArchive: this.resultArchive }), { fixture: true });
    this.terminal = terminal || new TerminalService({ dataDir, ...(terminalOptions || {}) });
    this.businessReadonly = new BusinessReadonlyAdapter({
      ...(businessReadonlyOptions || {}),
      fixtures: businessFixtures,
      transport: businessTransport,
    });
    this.businessApiFixtureEnabled = businessFixtures !== undefined || businessTransport !== undefined;
    this.insightFixtureEnabled = insightFixtures !== undefined;
    this.insightFixtures = this.insightFixtureEnabled
      ? new InsightFixtureService({ jobs: this.jobs, fixtures: insightFixtures })
      : null;
    this.phase23FixtureEnabled = marketFixtures !== undefined || playbookFixtures !== undefined || homeFixtures !== undefined;
    this.phase23Fixtures = this.phase23FixtureEnabled
      ? new Phase23FixtureService({ jobs: this.jobs, marketFixtures, playbookFixtures, homeFixtures })
      : null;
    this.resultFixtureEnabled = resultFixtures !== undefined;
    this.resultArchive = this.resultFixtureEnabled
      ? new ResultArchiveService({ dataDir, jobs: this.jobs, media: this.media, fixtures: resultFixtures, audit: (event) => this.mcp?.audit?.(event) })
      : null;
    this.listing = new ListingReadonly({ store: this.businessStore, fixtures: listingFixtures });
    this.live = live || new LiveStreamRegistry();
    const safetyEnv = env || process.env;
    const browserEnvSet = safetyEnv?.SELLERSPRITE_BROWSER_ENABLED !== undefined || safetyEnv?.sellersprite_browser_enabled !== undefined;
    const publishEnvSet = safetyEnv?.LISTING_PUBLISH_EXECUTION_ENABLED !== undefined || safetyEnv?.listing_publish_execution_enabled !== undefined;
    const safetySettings = settings === undefined
      ? {
        sellersprite_browser_enabled: browserEnvSet ? undefined : getSetting("sellersprite_browser_enabled", { dataDir, env: safetyEnv }),
        listing_publish_execution_enabled: publishEnvSet ? undefined : getSetting("listing_publish_execution_enabled", { dataDir, env: safetyEnv }),
      }
      : settings;
    this.safety = runtimeSafety({ env, settings: safetySettings });
    const externalMcpEnabled = ["1", "true", "yes", "on"].includes(String(safetyEnv?.IVYEA_MCP_EXTERNAL_ENABLED || "").toLowerCase());
    this.mcpTransports = createMcpTransportRegistry({ externalEnabled: externalMcpEnabled });
    const hasCustomMcp = Boolean(mcpRegistry || mcpTools || mcpSidecarTools);
    if (!hasCustomMcp) {
      registerIvyeaBusinessTools(this.mcp, {
        businessReadonly: this.businessReadonly,
        listing: this.listing,
        sellerspriteEnabled: this.safety.sellersprite_browser_enabled === true,
      });
    }
    this.compat = new IvyeaCompatibilityService({
      dataDir,
      safety: this.safety,
      insightFixtureEnabled: this.insightFixtureEnabled,
      resultFixtureEnabled: this.resultFixtureEnabled,
      phase23FixtureCapabilities: {
        market: Boolean(this.phase23Fixtures?.marketEnabled),
        playbook: Boolean(this.phase23Fixtures?.playbookEnabled),
        home: Boolean(this.phase23Fixtures?.homeEnabled),
      },
      audit: (event) => this.mcp?.audit?.(event),
      auditLog: (options = {}) => this.mcp?.auditLog?.(options) || [],
    });
    this.tasks = new Map();
    this.waiters = new Map();
    this.closed = false;
    this.processId = `node-${randomUUID()}`;
    this.leaseMs = Math.max(10_000, Number(leaseMs) || TASK_LEASE_MS || DEFAULT_TASK_LEASE_MS);
  }

  close() {
    if (this.closed) return;
    this.closed = true;
    for (const task of this.tasks.values()) {
      const durable = this.store.getTask(task.taskId);
      task.controller.abort();
      if (durable && !TERMINAL_TASK_STATUSES.has(durable.status)) {
        this.store.updateTask(task.taskId, {
          status: "running",
          error: { code: "process_closed_before_terminal" },
          process_id: "",
          lease_expires_at: null,
        });
      }
      if (task.heartbeat) clearInterval(task.heartbeat);
    }
    this.tasks.clear();
    for (const waiter of this.waiters.values()) waiter.resolve({ choice: "abort", reason: "runtime_closed" });
    this.waiters.clear();
    this.live.close();
    this.resultArchive?.close?.();
    this.jobs?.close?.();
    this.terminal?.close?.();
    this.media?.close?.();
    this.desktop?.close?.();
    this.store.close();
    this.nativeKnowledge.close();
    this.knowledge.close();
    this.businessStore.close();
    this.compat.close();
    this.mcp.close?.();
    if (this.ownsEffectService) this.effectService?.close();
  }

  health() {
    const provider = publicProviderHealth(this.provider);
    const runtimeCompatibility = ivyeaRuntimeCompatibility({ externalProviderEnabled: provider.external_enabled });
    return {
      status: provider.available ? "ok" : "unavailable",
      runtime: "node-native",
      provider,
      compatibility: runtimeCompatibility,
      configured: provider.configured,
      available: provider.available,
      model: provider.model ? { provider: provider.provider, model: provider.model } : null,
      capabilities: {
        ...runtimeCompatibility.capabilities,
        chat: true,
        stream: true,
        sessions: true,
        checkpoints: true,
        cancel: true,
        resume: true,
        resume_scope: "durable_cross_process_claimed_recovery",
        mcp_registry: true,
        mcp_discovery: true,
        mcp_tool_loop: true,
        mcp_transport: true,
        background_jobs: true,
        automation_triggers: true,
        progress_sse: true,
        terminal_sessions: true,
        terminal_sse: true,
        terminal_websocket: true,
        process_management: true,
        cli_fixture_parser: true,
        mcp_protocol_version: "2025-06-18",
        mcp_external: this.mcpTransports?.externalEnabled === true,
        business_readonly: true,
        business_api_readonly_aliases: true,
        business_api_fixture_only: true,
        business_read_contracts_phase27: true,
        feishu_config_status_only: true,
        sif_config_status_only: true,
        feishu_external_transport: false,
        sif_external_transport: false,
        business_writes: false,
        insight_fixture_jobs: this.insightFixtureEnabled,
        insight_fixture_sse_replay: this.insightFixtureEnabled,
        insight_external_transport: false,
        result_fixture_archive: this.resultFixtureEnabled,
        result_fixture_index: this.resultFixtureEnabled,
        result_read_pagination: this.resultFixtureEnabled,
        result_sse_replay: this.resultFixtureEnabled,
        result_native_exports: this.resultFixtureEnabled,
        result_external_transport: false,
        market_fixture_jobs: Boolean(this.phase23Fixtures?.capabilityFlags?.().market.jobs),
        market_fixture_sse_replay: Boolean(this.phase23Fixtures?.capabilityFlags?.().market.jobs),
        market_fixture_structured_reads: Boolean(this.phase23Fixtures?.capabilityFlags?.().market.pulse),
        playbook_fixture_jobs: Boolean(this.phase23Fixtures?.capabilityFlags?.().playbook.jobs),
        playbook_fixture_sse_replay: Boolean(this.phase23Fixtures?.capabilityFlags?.().playbook.jobs),
        home_fixture_structured_reads: Boolean(this.phase23Fixtures?.homeEnabled),
        market_playbook_external_transport: false,
        permission_interrupts: true,
        question_interrupts: true,
        model_catalog: true,
        model_configure: true,
        provider_transport: "chat_completions_json_sse",
        media_files: true,
        native_exports: true,
        desktop_compatibility: true,
        settings_effects: true,
        settings_effects_schema_version: Number(this.effectService.capabilities?.().schema_version || 2),
      },
      boundaries: {
        runtime_compatibility: runtimeCompatibility,
        process_restart_live_tasks: "recoverable_from_durable_request",
        production_mcp_commands: "disabled",
        business_tools: "fastapi_sidecar",
        business_readonly: {
          surface: "read",
          fixture_only: true,
          capabilities: businessReadonlyCapabilities(),
          api_aliases: {
            enabled: this.businessApiFixtureEnabled,
            fixture_only: true,
            contract: "same_route_registry_as_v1",
            missing_fixture: "fastapi_sidecar",
          },
          missing_fixture: "fastapi_sidecar",
          phase27: {
            fixture_only: true,
            missing_fixture: "fastapi_sidecar",
            dynamic_ids: "bounded_decoded_path_component",
            scope: "owner_session",
            writes: false,
            downloads: "fastapi_sidecar",
          },
        },
        insight: {
          fixture_lifecycle: this.insightFixtureEnabled,
          fixture_only: true,
          real_transport: "fastapi_sidecar",
          missing_fixture: "fastapi_sidecar",
          sse_replay: this.insightFixtureEnabled,
          xlsx: "explicit_fixture_bytes_or_sidecar_required",
        },
        phase23: {
          market: { fixture_lifecycle: Boolean(this.phase23Fixtures?.marketEnabled), fixture_only: true, real_transport: "fastapi_sidecar", sse_replay: Boolean(this.phase23Fixtures?.marketEnabled) },
          playbook: { fixture_lifecycle: Boolean(this.phase23Fixtures?.playbookEnabled), fixture_only: true, real_transport: "fastapi_sidecar", sse_replay: Boolean(this.phase23Fixtures?.playbookEnabled) },
          home: { structured_fixture_reads: Boolean(this.phase23Fixtures?.homeEnabled), fixture_only: true, real_transport: "fastapi_sidecar" },
          missing_fixture: "fastapi_sidecar",
          external_transport: false,
        },
        compatibility_core: this.compat.status(),
        settings_effects: this.effectService.capabilities?.() || {
          schema_version: 2,
          default_boundary: "fastapi_sidecar",
          fixture_adapter_injection: true,
          real_side_effects: false,
        },
        local_compatibility: {
          retrieval: "node-sqlite-hybrid (legacy lexical fields remain compatible)",
          knowledge: "owner-scoped parsed documents, cards and local governance",
          memory: "owner/session-scoped local store with deterministic episodes/conflict/expiry",
          semantic_search: "node-local deterministic embedding fixture",
          vector_index: "node-sqlite-json vectors",
          external_embeddings: "disabled by default",
        },
        background_jobs: {
          fixture_only: !this.jobs.externalEnabled,
          external_enabled: this.jobs.externalEnabled,
          store: "background_jobs.sqlite3",
          statuses: ["queued", "running", "succeeded", "failed", "cancelled", "timed_out", "skipped", "orphaned", "delegated"],
          sidecar_routes: ["/api/automation", "/api/schedules", "/api/insight"],
          child_process: "disabled",
        },
        terminal: {
          fixture_only: true,
          store: "terminal_runtime.sqlite3",
          adapters: ["fixture.echo", "fixture.progress", "fixture.sleep", "fixture.fail"],
          child_process: false,
          pty: "fastapi_sidecar",
          websocket: "/v1/terminal/sessions/:id/ws",
          sse: "/v1/terminal/sessions/:id/events",
          cli: "fixture_parser_or_fastapi_sidecar",
        },
        media_exports: {
          ...this.media.capabilities(),
          storage_root: "private_opaque_ids",
          downloadable: true,
          resumable_ranges: true,
          native_formats: this.media.exportFormats().native,
          delegated_formats: this.media.exportFormats().delegated,
          video_processing: "fastapi_sidecar",
          thumbnail_conversion: "unsupported",
        },
        desktop: this.desktop.capabilities(),
        business_integrations: {
          amazon: { surface: "read", fixture_only: true, real_transport: "fastapi_sidecar", writes: false, audit_download: "fastapi_sidecar" },
          lingxing: { surface: "read", fixture_only: true, real_transport: "fastapi_sidecar", writes: false, operation_writes: "disabled" },
          erp: { surface: "read", fixture_only: true, real_transport: "fastapi_sidecar", writes: false, listing_evidence: "candidate_only_preview" },
          feishu: { surface: "status_only", fixture_only: false, real_transport: "fastapi_sidecar", writes: false, status_only: true, redacted: true, oauth: false, probe: false },
          sif: { surface: "status_only", fixture_only: false, real_transport: "fastapi_sidecar", writes: false, status_only: true, redacted: true, oauth: false, probe: false },
          sellersprite: { surface: "visible_dom_read_only", fixture_only: true, real_transport: "fastapi_sidecar", browser_enabled: false, credential_access: false, api_proxy: false },
          listing: { surface: "read_preview", fixture_only: true, real_transport: "fastapi_sidecar", publish_execution_enabled: false, candidate_only_preview: true },
        },
        unmigrated: [
          "/api/ivyea-agent/* outside the explicit /v1 Node facade",
          "remote watchlists, evidence workflows and full IvyeaAgent governance",
          "PDF, legacy binary office formats and remote semantic providers (explicit delegation)",
          "vision T1/T2/T3",
          "Amazon audit jobs, real Amazon transports, LingXing/ERP transports and business writes",
          "real report/insight provider generation, non-fixture downloads and market/playbook research SSE",
          "home pulses, category/market backfills, keyword pulses and all business mutations",
          "CLI/PTY",
          "real PTY/child processes and IvyeaAgent/Hermes CLI (fixture adapter only)",
          "production MCP",
          "video/audio ffmpeg processing, thumbnails and PSD/PDF/Office parsing (explicit sidecar delegation)",
          "desktop and Windows installation/update execution (plan-only compatibility facade)",
        ],
        listing_sellersprite: this.safety,
        mcp: this.mcp.status(),
        mcp_transports: this.mcpTransports?.status() || { fixture_only: true, external_enabled: false, transports: [] },
      },
    };
  }

  _principal(request) {
    if (!this.authService) return { id: "anonymous", email: "anonymous", role: "anonymous", permissions: [] };
    try {
      return this.authService.principal(request);
    } catch (error) {
      if (error instanceof AuthError) throw error;
      throw new AuthError(401, "not authenticated");
    }
  }

  _assertAccess(sessionId, principal) {
    const session = this.store.getSession(sessionId);
    if (!session) throw new RuntimeHttpError(404, "session not found", "session_not_found");
    if (!isAdmin(principal) && session.owner !== principalOwner(principal)) {
      throw new RuntimeHttpError(403, "session access denied", "session_forbidden");
    }
    return session;
  }

  _consoleWorkspaceValue(value, field = "workspace") {
    if (value === null || value === undefined) return "";
    if (typeof value !== "string" || value.length > CONSOLE_METADATA_MAX) {
      throw new RuntimeHttpError(422, `${field} must be a string of at most ${CONSOLE_METADATA_MAX} characters`, `invalid_${field}`);
    }
    if (/[\\/]/.test(value)) throw new RuntimeHttpError(422, `${field} must be a workspace name, not a filesystem path`, "workspace_path_not_allowed");
    return consoleRedactText(value);
  }

  _consoleMetadata(body, { sourceDefault = "console", imported = false } = {}) {
    const metadata = { runtime: "node-native", persist: body?.persist !== false };
    if (body && hasOwn(body, "title")) {
      if (body.title !== null && (typeof body.title !== "string" || body.title.length > CONSOLE_METADATA_MAX)) {
        throw new RuntimeHttpError(422, `title must be a string of at most ${CONSOLE_METADATA_MAX} characters`, "invalid_title");
      }
      metadata.title = consoleRedactText(body.title || "");
    }
    if (body && hasOwn(body, "workspace")) metadata.workspace = this._consoleWorkspaceValue(body.workspace);
    const source = body && hasOwn(body, "source") ? body.source : sourceDefault;
    if (typeof source !== "string" || !CONSOLE_SOURCES.has(source)) throw new RuntimeHttpError(422, "invalid source", "invalid_source");
    metadata.source = source;
    if (imported) metadata.imported = true;
    return metadata;
  }

  _consoleSessionRunning(sessionId) {
    if (this.live.get(sessionId)?.running) return true;
    return this.store.listTasks(sessionId, { limit: 100 }).some((task) => ["queued", "running", "live", "waiting", "recovering"].includes(task.status));
  }

  _consoleSessionRow(session) {
    const messages = this.store.listMessages(session.id, { limit: 500 });
    const firstUser = messages.find((message) => message.role === "user");
    const rawPreview = String(firstUser?.content || "");
    const meta = safeJson(session.meta, {});
    const preview = consoleRedactText(rawPreview, 160);
    const title = consoleRedactText(meta.title || preview || session.id, CONSOLE_METADATA_MAX);
    const source = CONSOLE_SOURCES.has(String(meta.source || "")) ? String(meta.source) : "";
    return {
      id: session.id,
      title,
      preview,
      turns: messages.filter((message) => message.role === "user").length,
      updated: Math.floor(Math.max(0, Number(session.updated || 0)) / 1000),
      workspace: this._consoleWorkspaceValue(meta.workspace || ""),
      owner: consoleRedactText(session.owner, 240),
      source,
      indexed: true,
      cwd: "",
      running: this._consoleSessionRunning(session.id),
    };
  }

  _consoleRows(principal, { workspace = "", source = "", q = "", offset = 0, limit = 60 } = {}) {
    const rows = this.store.listSessions({ owner: isAdmin(principal) ? "" : principalOwner(principal), limit: 500 })
      .map((session) => this._consoleSessionRow(session))
      .filter((row) => (!workspace || row.workspace === workspace) && (!source || row.source === source));
    const needle = String(q || "").trim().toLocaleLowerCase();
    const filtered = needle
      ? rows.filter((row) => [row.title, row.preview].some((value) => String(value || "").toLocaleLowerCase().includes(needle)))
      : rows;
    filtered.sort((a, b) => Number(b.updated || 0) - Number(a.updated || 0));
    const total = filtered.length;
    const page = filtered.slice(offset, offset + limit);
    const counts = new Map();
    for (const row of filtered) {
      const key = row.workspace || "默认工作区";
      counts.set(key, (counts.get(key) || 0) + 1);
    }
    const workspaces = (this.compat?.consoleWorkspaces?.(principal) || [{ name: "默认工作区", path: "", builtin: true }])
      .map((row) => ({ ...row, count: counts.get(row.name) || 0 }));
    return { page, total, workspaces, hasMore: offset + page.length < total };
  }

  _consoleAgent(request, response, principal) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const sessionId = String(url.searchParams.get("session_id") || "");
    if (sessionId) this._assertAccess(sessionId, principal);
    const health = publicProviderHealth(this.provider);
    const chip = health.model || "fixture-chat";
    writeJson(response, 200, {
      ok: true,
      agent: "ivyea",
      label: "IvyeaAgent",
      chip,
      display: `IvyeaAgent · ${chip}`,
      per_turn_model: true,
      ready: Boolean(health.available),
      source: "node_fixture",
      fixture_only: true,
      real_ivyea_agent: false,
      external_transport: false,
      sidecar_required: true,
      owner_scoped: true,
      tenant_scoped: false,
      session_scoped: true,
      data_gap: "FastAPI IvyeaAgent registry and console index are not read by Node",
      provenance: { runtime: "node-native", source: "fixture_provider_health", external_network: false },
    });
    return true;
  }

  consoleAgent(request, response, principal, options = {}) {
    if (options.fastapiCompatible !== false) {
      const url = new URL(request.url || "/", "http://ivyea-ops.local");
      const sessionId = String(url.searchParams.get("session_id") || "");
      if (Array.from(sessionId).length > 200) {
        throw new RuntimeHttpError(422, "session_id must be at most 200 characters", "invalid_session_id");
      }
    }
    return this._consoleAgent(request, response, principal);
  }

  _consoleApprovalRow(row) {
    const payload = safeJson(row.payload, {});
    const result = safeJson(row.response, {});
    let decision = "";
    if (row.status === "expired" || result.reason === "expired") decision = "timeout";
    else if (result.reason === "cancelled") decision = "abort";
    else if (typeof result.choice === "string") decision = result.choice;
    else if (typeof result.decision === "string") decision = result.decision;
    return {
      request_id: row.request_id,
      session_id: row.session_id,
      principal: consoleRedactText(row.owner, 240),
      title: consoleRedactText(payload.title || "", 300),
      op_type: consoleRedactText(payload.op_type || "", 80),
      decision,
      status: row.status,
      requested_at: Math.floor(Number(row.created || 0) / 1000),
      decided_at: row.resolved_at ? Math.floor(Number(row.resolved_at) / 1000) : 0,
    };
  }

  _consoleApprovals(principal, sessionId = "", { pendingOnly = false } = {}) {
    let owner = isAdmin(principal) ? "" : principalOwner(principal);
    if (sessionId) {
      const session = this._assertAccess(sessionId, principal);
      owner = session.owner;
    }
    return this.store.listInterrupts({ owner, kind: "permission", status: pendingOnly ? "pending" : "" }).map((row) => this._consoleApprovalRow(row))
      .filter((row) => !sessionId || row.session_id === sessionId);
  }

  _consolePresetView(row) {
    return {
      name: consoleRedactText(row.name, 120),
      skill: consoleRedactText(row.skill, 200),
      approval: CONSOLE_APPROVALS.has(row.approval) ? row.approval : "none",
      workspace: this._consoleWorkspaceValue(row.workspace || ""),
      system: consoleRedactText(row.system, 4000),
      note: consoleRedactText(row.note, 500),
      created: Math.floor(Number(row.created || 0) / 1000),
      updated: Math.floor(Number(row.updated || row.created || 0) / 1000),
    };
  }

  _consoleUnknownFields(body, allowed) {
    for (const key of Object.keys(body || {})) {
      if (!allowed.has(key)) throw new RuntimeHttpError(422, `unsupported console field: ${key}`, "unknown_console_field");
    }
  }

  async _consoleImport(request, response, principal) {
    const body = await readJson(request, CONSOLE_IMPORT_MAX_BYTES);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    this._consoleUnknownFields(body, new Set(["source", "sessions"]));
    const source = body.source === undefined ? "assistant" : body.source;
    if (typeof source !== "string" || !CONSOLE_IMPORT_SOURCES.has(source)) throw new RuntimeHttpError(422, "source must be assistant or brain", "invalid_source");
    const sessions = body.sessions === undefined ? [] : body.sessions;
    if (!Array.isArray(sessions) || sessions.length > 100) throw new RuntimeHttpError(422, "sessions must contain at most 100 items", "invalid_sessions");
    const owner = principalOwner(principal);
    const imported = [];
    let skipped = 0;
    for (const item of sessions) {
      if (!isPlainObject(item)) throw new RuntimeHttpError(422, "invalid imported session", "invalid_sessions");
      this._consoleUnknownFields(item, new Set(["id", "created", "messages"]));
      if (typeof item.id !== "string" || !/^[A-Za-z0-9_-]{1,80}$/.test(item.id)) throw new RuntimeHttpError(422, "invalid imported session id", "invalid_session_id");
      const created = item.created === undefined ? 0 : item.created;
      if (typeof created !== "number" || !Number.isFinite(created) || created < 0) throw new RuntimeHttpError(422, "invalid imported session created time", "invalid_created");
      const messages = item.messages === undefined ? [] : item.messages;
      if (!Array.isArray(messages) || messages.length > 200) throw new RuntimeHttpError(422, "messages must contain at most 200 items", "invalid_messages");
      const normalized = messages.map((message) => {
        if (!isPlainObject(message)) throw new RuntimeHttpError(422, "invalid imported message", "invalid_messages");
        this._consoleUnknownFields(message, new Set(["role", "content"]));
        if (!["user", "assistant"].includes(message.role)) throw new RuntimeHttpError(422, "invalid imported message role", "invalid_messages");
        if (typeof message.content !== "string" || message.content.length < 1 || message.content.length > 100000) throw new RuntimeHttpError(422, "invalid imported message content", "invalid_messages");
        return { role: message.role, content: message.content, created: created > 0 ? Math.floor(created * 1000) : Date.now() };
      });
      if (!normalized.length) { skipped += 1; continue; }
      const sessionId = `imp-${source}-${item.id}`;
      const existing = this.store.getSession(sessionId);
      if (existing && existing.owner !== owner) {
        if (!isAdmin(principal)) this._assertAccess(sessionId, principal);
        throw new RuntimeHttpError(409, "import id belongs to another owner", "import_owner_conflict");
      }
      if (existing) {
        this.store.updateSessionMeta(sessionId, { source, imported: true, runtime: "node-native" });
      } else {
        this.store.createSession({ id: sessionId, owner, meta: { source, imported: true, runtime: "node-native", persist: true } });
      }
      this.store.replaceMessages(sessionId, normalized);
      imported.push(sessionId);
    }
    writeJson(response, 200, {
      ok: true, imported, count: imported.length, skipped,
      runtime: "node-native", source: "node_fixture",
      provenance: { runtime: "node-native", source: "runtime_store", fixture_only: true, external_transport: false },
      data_gap: "IvyeaAgent console index remains on the FastAPI sidecar",
    });
    return true;
  }

  async _consolePatch(request, response, principal, sessionId) {
    const session = this._assertAccess(sessionId, principal);
    const body = await readJson(request);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    this._consoleUnknownFields(body, new Set(["title", "workspace"]));
    const patch = {};
    if (hasOwn(body, "title")) {
      if (body.title !== null && (typeof body.title !== "string" || body.title.length > CONSOLE_METADATA_MAX)) throw new RuntimeHttpError(422, "title must be at most 120 characters", "invalid_title");
      patch.title = consoleRedactText(body.title || "");
    }
    if (hasOwn(body, "workspace")) patch.workspace = this._consoleWorkspaceValue(body.workspace);
    const updated = Object.keys(patch).length ? this.store.updateSessionMeta(session.id, patch) : session;
    writeJson(response, 200, {
      ok: true, session_id: session.id, session: this._consoleSessionRow(updated), runtime: "node-native",
      source: "node_fixture", provenance: { runtime: "node-native", source: "runtime_store", fixture_only: true },
    });
    return true;
  }

  _consoleDelete(request, response, principal, sessionId) {
    this._assertAccess(sessionId, principal);
    const active = [...this.tasks.values()].filter((task) => task.sessionId === sessionId);
    for (const task of active) task.controller.abort();
    const deleted = this.store.deleteSession(sessionId);
    this.live.end(sessionId);
    writeJson(response, deleted ? 200 : 404, {
      ok: deleted, deleted: deleted ? sessionId : "", runtime: "node-native", source: "node_fixture",
      provenance: { runtime: "node-native", source: "runtime_store", fixture_only: true },
    });
    return true;
  }

  async _consolePresetSave(request, response, principal) {
    const body = await readJson(request);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    this._consoleUnknownFields(body, new Set(["name", "skill", "approval", "workspace", "system", "note"]));
    if (typeof body.name !== "string" || body.name.length < 1 || body.name.length > 120) throw new RuntimeHttpError(422, "name must be 1..120 characters", "invalid_name");
    for (const [key, max] of [["skill", 200], ["system", 4000], ["note", 500]]) {
      if (body[key] !== undefined && (typeof body[key] !== "string" || body[key].length > max)) throw new RuntimeHttpError(422, `${key} is invalid`, `invalid_${key}`);
    }
    const approval = body.approval === undefined ? "none" : body.approval;
    if (typeof approval !== "string" || !CONSOLE_APPROVALS.has(approval)) throw new RuntimeHttpError(422, "approval must be none, remote, or auto", "invalid_approval");
    const row = this.store.upsertConsolePreset({
      name: consoleRedactText(body.name, 120), owner: principalOwner(principal), skill: consoleRedactText(body.skill || "", 200),
      approval, workspace: this._consoleWorkspaceValue(body.workspace || ""), system: consoleRedactText(body.system || "", 4000), note: consoleRedactText(body.note || "", 500),
    });
    writeJson(response, 200, { ok: true, preset: this._consolePresetView(row), runtime: "node-native", source: "node_fixture", provenance: { runtime: "node-native", source: "runtime_store", fixture_only: true } });
    return true;
  }

  _consolePresetDelete(request, response, principal, name) {
    if (!name || name.length > 120) throw new RuntimeHttpError(422, "invalid preset name", "invalid_name");
    const deleted = this.store.deleteConsolePreset(name, principalOwner(principal));
    writeJson(response, deleted ? 200 : 404, { ok: deleted, deleted: deleted ? name : "", runtime: "node-native", source: "node_fixture" });
    return true;
  }

  _consolePresetList(response, principal) {
    const presets = this.store.listConsolePresets({ owner: principalOwner(principal), limit: 500 }).map((row) => this._consolePresetView(row));
    writeJson(response, 200, { ok: true, presets, runtime: "node-native", source: "node_fixture", provenance: { runtime: "node-native", source: "runtime_store", fixture_only: true }, data_gap: "FastAPI console presets are not read by Node" });
    return true;
  }

  _consoleSessionList(request, response, principal, { fastapiCompatible = false } = {}) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const rawLimit = url.searchParams.get("limit") || "60";
    const rawOffset = url.searchParams.get("offset") || "0";
    if (!/^\d+$/.test(rawLimit) || !/^\d+$/.test(rawOffset)) {
      throw new RuntimeHttpError(422, "limit and offset must be non-negative integers", "invalid_pagination");
    }
    const parsedLimit = Number(rawLimit);
    const parsedOffset = Number(rawOffset);
    if (!Number.isSafeInteger(parsedLimit) || !Number.isSafeInteger(parsedOffset)) {
      throw new RuntimeHttpError(422, "limit and offset must be safe integers", "invalid_pagination");
    }
    if (fastapiCompatible && (parsedLimit < 1 || parsedLimit > 200)) {
      throw new RuntimeHttpError(422, "limit must be between 1 and 200", "invalid_limit");
    }
    if (fastapiCompatible && (parsedOffset < 0 || parsedOffset > 5000)) {
      throw new RuntimeHttpError(422, "offset must be between 0 and 5000", "invalid_offset");
    }
    const limit = fastapiCompatible ? parsedLimit : Math.max(1, Math.min(parsedLimit, 500));
    const offset = fastapiCompatible ? parsedOffset : Math.min(parsedOffset, 100000);
    const rawWorkspace = url.searchParams.get("workspace") || "";
    const rawSource = url.searchParams.get("source") || "";
    const rawQuery = String(url.searchParams.get("q") || "");
    if (fastapiCompatible) {
      if (rawWorkspace.length > 120) throw new RuntimeHttpError(422, "workspace must be at most 120 characters", "invalid_workspace");
      if (rawSource.length > 20) throw new RuntimeHttpError(422, "source must be at most 20 characters", "invalid_source");
      if (rawQuery.length > 120) throw new RuntimeHttpError(422, "q must be at most 120 characters", "invalid_q");
    }
    const workspace = fastapiCompatible ? rawWorkspace : this._consoleWorkspaceValue(rawWorkspace);
    const source = rawSource;
    if (!fastapiCompatible && source && !CONSOLE_SOURCES.has(source)) {
      throw new RuntimeHttpError(422, "invalid source", "invalid_source");
    }
    const q = fastapiCompatible ? rawQuery : rawQuery.slice(0, 500);
    const result = this._consoleRows(principal, { workspace, source, q, offset, limit });
    const health = publicProviderHealth(this.provider);
    writeJson(response, 200, {
      ok: true, sessions: result.page, agent_available: Boolean(health.available), total: result.total, offset, has_more: result.hasMore,
      workspaces: result.workspaces, runtime: "node-native", source: "node_fixture",
      owner_scoped: true, tenant_scoped: false, session_scoped: false,
      provenance: { runtime: "node-native", source: "runtime_store", fixture_only: true, external_transport: false },
      data_gap: "FastAPI shared IvyeaAgent console index is not read by Node",
    });
    return true;
  }

  consoleSessionList(request, response, principal, options = {}) {
    return this._consoleSessionList(request, response, principal, {
      ...options,
      fastapiCompatible: true,
    });
  }

  async _consoleCreateSession(request, response, principal) {
    const body = await readJson(request);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    this._consoleUnknownFields(body, new Set(["title", "workspace", "source", "message", "persist"]));
    validateBoolean(body, "persist");
    if (hasOwn(body, "message") && (typeof body.message !== "string" || body.message.length > 2_000)) {
      throw new RuntimeHttpError(422, "message must be at most 2000 characters", "invalid_message");
    }
    const metadata = this._consoleMetadata(body, { sourceDefault: "console" });
    const health = publicProviderHealth(this.provider);
    const session = this.store.createSession({
      id: randomUUID(), owner: principalOwner(principal), provider: health.provider || "", model: health.model || "", meta: metadata,
    });
    if (body.message) this.store.addMessage(session.id, { role: "user", content: body.message });
    const current = this.store.getSession(session.id);
    writeJson(response, 200, {
      ok: true, session_id: session.id, session: this._consoleSessionRow(current), runtime: "node-native", source: "node_fixture",
      provenance: { runtime: "node-native", source: "runtime_store", fixture_only: true, external_transport: false },
      data_gap: "FastAPI shared IvyeaAgent console index is not read by Node",
    });
    return true;
  }

  _createOrGetSession(body, principal) {
    const requested = String(body.session_id || "").trim();
    if (requested && !SESSION_RE.test(requested)) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    if (requested) return this._assertAccess(requested, principal);
    const health = publicProviderHealth(this.provider);
    const metadata = this._consoleMetadata({
      persist: body.persist !== false,
      source: body.source || "console",
      ...(typeof body.title === "string" ? { title: body.title.slice(0, CONSOLE_METADATA_MAX) } : {}),
    });
    // Chat workspaces may be resolved by callers before reaching this facade. Only
    // keep a safe display name here; never bind a filesystem path into metadata.
    if (typeof body.workspace === "string" && body.workspace.length <= CONSOLE_METADATA_MAX && !/[\\/]/.test(body.workspace)) {
      metadata.workspace = this._consoleWorkspaceValue(body.workspace);
    }
    return this.store.createSession({
      id: randomUUID(),
      owner: principalOwner(principal),
      provider: health.provider || "",
      model: health.model || "",
      meta: metadata,
    });
  }

  _sessionSummary(session) {
    const messages = this.store.listMessages(session.id, { limit: 500 });
    const firstUser = messages.find((message) => message.role === "user");
    return {
      id: session.id,
      created: session.created,
      updated: session.updated,
      status: session.status,
      provider: session.provider,
      model: session.model,
      parent_session_id: session.parent_session_id,
      branch_anchor_seq: session.branch_anchor_seq,
      version: session.version,
      turns: messages.filter((message) => message.role === "user").length,
      preview: String(firstUser?.content || "").slice(0, 160),
    };
  }

  _taskState(taskId) {
    return this.tasks.get(taskId) || null;
  }

  _publish(sessionId, event, data = {}, turnId = "", taskId = "") {
    // A delete aborts in-flight work before removing its durable session. The
    // cancellation continuation may still publish on the next microtask; once
    // the session is gone, there is no durable or live destination left.
    if (!this.store.getSession(sessionId)) return null;
    const payload = safeJson(data);
    if (turnId && !hasOwn(payload, "turn_id")) payload.turn_id = turnId;
    const state = taskId ? this.tasks.get(taskId) : [...this.tasks.values()].find((item) => item.sessionId === sessionId);
    const durableTaskId = taskId || state?.taskId || "";
    const terminal = ["final", "error", "cancelled"].includes(String(event));
    const durable = this.store.appendEvent({ sessionId, taskId: durableTaskId, event, data: payload, terminal });
    const frame = this.live.publish(sessionId, event, { ...payload, durable_seq: durable.seq });
    return frame || durable;
  }

  async _providerInterrupt({ sessionId, principal, taskId, turnId, kind, payload, signal } = {}) {
    const interrupt = this.createInterrupt({ sessionId, principal, kind, payload, turnId });
    this.store.updateTask(taskId, { status: "waiting" });
    const response = await this._waitForInterrupt(interrupt, signal, turnId);
    if (signal?.aborted || response?.reason === "cancelled") {
      throw Object.assign(new Error("cancelled"), { name: "AbortError" });
    }
    if (response?.reason === "expired") {
      const code = kind === "question" ? "question_timeout" : "permission_timeout";
      throw new ProviderError(`${kind} interrupt expired`, { status: 408, code });
    }
    this.store.updateTask(taskId, { status: "running" });
    if (kind === "question") {
      if (!response?.answers || typeof response.answers !== "object" || Array.isArray(response.answers) || !Object.keys(response.answers).length) {
        throw new ProviderError("question answers are required", { status: 400, code: "invalid_question" });
      }
    } else if (!["approve", "session"].includes(response?.choice)) {
      throw new ProviderError("provider tool call was not approved", { status: 409, code: "permission_not_approved" });
    }
    return response;
  }

  _providerComplete(messages, body, signal, tools = []) {
    if (typeof this.provider.complete === "function") return this.provider.complete({
      messages,
      signal,
      model: body.model,
      temperature: body.temperature,
      max_tokens: body.max_tokens,
      tools,
    });
    if (typeof this.provider.chat === "function") return this.provider.chat({ messages, signal, body, tools });
    throw new ProviderUnavailable("provider_chat_missing");
  }

  async *_providerStream(messages, body, signal, tools = []) {
    if (typeof this.provider.stream === "function") {
      yield* this.provider.stream({ messages, signal, model: body.model, temperature: body.temperature, max_tokens: body.max_tokens, tools });
      return;
    }
    if (typeof this.provider.chatStream === "function") {
      yield* this.provider.chatStream({ messages, signal, body, tools });
      return;
    }
    const completion = await this._providerComplete(messages, body, signal, tools);
    yield { type: "completion", completion };
  }

  createInterrupt({ sessionId, principal, kind, payload = {}, expiresAt = Date.now() + 5 * 60_000, turnId = "" } = {}) {
    const session = this._assertAccess(sessionId, principal || { id: "anonymous", role: "anonymous" });
    const interrupt = this.store.createInterrupt({
      requestId: randomUUID(),
      sessionId: session.id,
      owner: session.owner,
      kind,
      payload: safeJson(payload),
      expiresAt,
    });
    const event = kind === "permission" ? "permission_request" : "question_request";
    this._publish(session.id, event, {
      request_id: interrupt.request_id,
      session_id: session.id,
      ...(safeJson(payload)),
      expires_at: interrupt.expires_at,
    }, turnId);
    return interrupt;
  }

  async _waitForInterrupt(interrupt, signal, turnId = "") {
    const requestId = interrupt.request_id;
    return await new Promise((resolve) => {
      let timer;
      const finish = (value) => {
        if (timer) clearTimeout(timer);
        this.waiters.delete(requestId);
        signal?.removeEventListener("abort", onAbort);
        resolve(value);
      };
      const onAbort = () => {
        this.store.resolveInterrupt(requestId, {
          expectedKind: interrupt.kind,
          sessionId: interrupt.session_id,
          response: interrupt.kind === "question"
            ? { answers: {}, reason: "cancelled" }
            : { choice: "abort", reason: "cancelled" },
        });
        finish(interrupt.kind === "question"
          ? { answers: {}, reason: "cancelled" }
          : { choice: "abort", reason: "cancelled" });
      };
      this.waiters.set(requestId, { resolve: finish });
      const timeout = Math.max(1, Number(interrupt.expires_at || Date.now() + 300_000) - Date.now());
      timer = setTimeout(() => {
        const current = this.store.getInterrupt(requestId);
        if (current?.status === "pending") {
          this.store.resolveInterrupt(requestId, {
            expectedKind: interrupt.kind,
            sessionId: interrupt.session_id,
            response: interrupt.kind === "question"
              ? { answers: {}, reason: "expired" }
              : { choice: "deny", reason: "expired" },
          });
        }
        this._publish(interrupt.session_id, `${interrupt.kind}_timeout`, {
          request_id: requestId,
          reason: "expired",
        }, turnId);
        finish(interrupt.kind === "question"
          ? { answers: {}, reason: "expired" }
          : { choice: "deny", reason: "expired" });
      }, timeout);
      timer.unref?.();
      signal?.addEventListener("abort", onAbort, { once: true });
    });
  }

  _requireAdmin(principal) {
    if (!isAdmin(principal)) throw new RuntimeHttpError(403, "administrator permission is required", "admin_required");
    return principal;
  }

  _optionalSessionAccess(sessionId, principal) {
    const value = String(sessionId || "").trim();
    if (!value) return "";
    if (!SESSION_RE.test(value)) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    return this._assertAccess(value, principal).id;
  }

  _retrievalStatus(request, response) {
    if (request.method !== "GET") throw new RuntimeHttpError(405, "Method Not Allowed", "method_not_allowed");
    const legacy = this.knowledge.status();
    const native = this.nativeKnowledge.status();
    writeJson(response, 200, {
      ...legacy,
      index: { ...legacy.index, native_backend: native.index.backend, native_documents: native.index.documents, native_chunks: native.index.chunks, native_semantic_enabled: native.index.semantic_enabled, native_vector_index: native.index.vector_index },
      native_index: native.index,
      native_capability: native.capability,
      native_embedding: native.embedding,
    });
    return true;
  }

  _retrievalEmbeddings(request, response) {
    if (request.method !== "GET") throw new RuntimeHttpError(405, "Method Not Allowed", "method_not_allowed");
    writeJson(response, 200, this.nativeKnowledge.embeddings());
    return true;
  }

  _mergedKnowledgeResults(query, principal, { sessionId = "", limit = 8, filters = {} } = {}) {
    const owner = principalOwner(principal);
    const tenantId = principalTenant(principal);
    const native = this.nativeKnowledge.search(query, { owner, tenantId, sessionId, limit, filters });
    const nativeCards = new Set(native.map((item) => String(item.id).split("#", 1)[0]));
    const hiddenLegacyCards = this.nativeKnowledge.legacyCardIdsOutsideScope({ owner, tenantId });
    const legacy = this.knowledge.search(query, { owner: memoryStorageOwner(owner, tenantId), sessionId, limit, includeMemory: true })
      .filter((item) => item.source === "memory" || (!nativeCards.has(item.id) && !hiddenLegacyCards.has(item.id)));
    return [...native, ...legacy].sort((a, b) => Number(b.score || 0) - Number(a.score || 0)).slice(0, Math.max(1, Math.min(Number(limit) || 8, 50)));
  }

  _retrievalSearch(request, response, principal) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const query = String(url.searchParams.get("q") ?? url.searchParams.get("query") ?? "");
    const sessionId = this._optionalSessionAccess(url.searchParams.get("session_id"), principal);
    const limit = Number.parseInt(url.searchParams.get("limit") || "8", 10);
    const results = this._mergedKnowledgeResults(query, principal, {
      sessionId,
      limit,
      filters: { format: url.searchParams.get("format") || "", source_type: url.searchParams.get("source_type") || "", tags: url.searchParams.getAll("tag") },
    });
    writeJson(response, 200, { ok: true, query: retrievalQuery(query), results, capability: NATIVE_RETRIEVAL_CAPABILITY, legacy_capability: LOCAL_RETRIEVAL_CAPABILITY, ranking: "hybrid_lexical_semantic" });
    return true;
  }

  _knowledgeSearch(request, response, principal) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const query = String(url.searchParams.get("q") || "");
    const limit = Number.parseInt(url.searchParams.get("limit") || "8", 10);
    const results = this._mergedKnowledgeResults(query, principal, { limit, filters: { format: url.searchParams.get("format") || "", source_type: url.searchParams.get("source_type") || "", tags: url.searchParams.getAll("tag") } }).filter((item) => item.source === "knowledge");
    writeJson(response, 200, {
      ok: true,
      query: retrievalQuery(query),
      results,
      capability: NATIVE_RETRIEVAL_CAPABILITY,
      legacy_capability: LOCAL_RETRIEVAL_CAPABILITY,
      source_boundary: "Node-local lexical and deterministic semantic documents; remote IvyeaAgent knowledge is not silently imported",
      principal: isAdmin(principal) ? "admin" : "user",
    });
    return true;
  }

  _knowledgeCards(request, response) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const cards = this.knowledge.listKnowledge(url.searchParams.get("limit") || 200);
    writeJson(response, 200, {
      ok: true,
      cards: cards.map((card) => ({
        id: card.id, title: card.title, path: card.path, tags: card.tags,
        source_type: card.source_type, source_url: card.source_url, body_hash: "",
        version: card.version, review_status: card.review_status, published: card.published,
        migration_marker: card.migration_marker,
      })),
      total: cards.length,
      capability: LOCAL_RETRIEVAL_CAPABILITY,
    });
    return true;
  }

  _knowledgeFiles(request, response, principal) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const limit = Number.parseInt(url.searchParams.get("limit") || "500", 10);
    const cards = this.knowledge.listKnowledge(limit);
    const nativeFiles = this.nativeKnowledge.listFiles({ owner: principalOwner(principal), tenantId: principalTenant(principal), limit });
    const nativeUploads = this.nativeKnowledge.listUploads({ owner: principalOwner(principal), tenantId: principalTenant(principal), limit });
    writeJson(response, 200, {
      ok: true,
      uploads: [...this.knowledge.listFiles(limit), ...nativeFiles],
      cards: cards.map((card) => ({
        id: card.id, title: card.title, path: card.path, tags: card.tags,
        source_type: card.source_type, source_url: card.source_url, body_hash: "",
        version: card.version, review_status: card.review_status, published: card.published,
        migration_marker: card.migration_marker,
      })),
      history: nativeUploads,
      capability: NATIVE_RETRIEVAL_CAPABILITY,
      legacy_capability: LOCAL_RETRIEVAL_CAPABILITY,
      source_boundary: "Node-local knowledge entries and deterministic parsed documents only",
    });
    return true;
  }

  _knowledgeFile(request, response, principal) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const path = url.searchParams.get("path") || "";
    const native = this.nativeKnowledge.file(path, { owner: principalOwner(principal), tenantId: principalTenant(principal) });
    if (native) {
      writeJson(response, 200, { ok: true, file: native, capability: NATIVE_RETRIEVAL_CAPABILITY });
      return true;
    }
    const card = this.knowledge.getKnowledgeByPath(path);
    if (!card) throw new RuntimeHttpError(404, "knowledge file not found", "knowledge_file_not_found");
    writeJson(response, 200, {
      ok: true,
      file: { path: card.path, name: card.path.split("/").at(-1), size: Buffer.byteLength(card.body, "utf8"), mtime: card.updated_at, content: card.body },
      capability: LOCAL_RETRIEVAL_CAPABILITY,
    });
    return true;
  }

  _knowledgeCard(request, response, cardId) {
    const card = this.knowledge.getKnowledge(decodeURIComponent(cardId));
    if (!card) throw new RuntimeHttpError(404, "knowledge card not found", "knowledge_card_not_found");
    writeJson(response, 200, {
      ok: true,
      card: { ...card, content: card.body, body: card.body, summary: card.body.slice(0, 500) },
      capability: LOCAL_RETRIEVAL_CAPABILITY,
    });
    return true;
  }

  async _knowledgeUpdate(request, response, principal, draftOnly = false) {
    const body = await readJson(request);
    if (!body || typeof body !== "object" || Array.isArray(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    const id = String(body.id || body.card_id || "").trim();
    const title = String(body.title || id || "").slice(0, 500);
    const content = String(body.body || "");
    if (!title || !content || content.length > 50_000) throw new RuntimeHttpError(422, "knowledge title and body are required and body must be at most 50000 characters", "invalid_knowledge_content");
    const existing = id ? this.knowledge.getKnowledge(id) : null;
    const action = existing ? "update" : "create";
    const draft = {
      ok: true,
      action,
      card_id: id || "",
      title,
      source_type: String(body.source_type || "user").slice(0, 80),
      source_url: String(body.source_url || "").slice(0, 2000),
      old_hash: "",
      new_hash: "",
      review_required: !Boolean(body.confirm),
      migration_marker: "node-local-knowledge-v1",
      capability: LOCAL_RETRIEVAL_CAPABILITY,
    };
    if (draftOnly || body.confirm !== true) {
      writeJson(response, 200, draft);
      return true;
    }
    this._requireAdmin(principal);
    const card = this.knowledge.upsertKnowledge({
      id, title, body: content, source_url: body.source_url, source_type: body.source_type,
      confidence: body.confidence, license: body.license, tags: body.tags,
    });
    const indexed = this.nativeKnowledge.indexCard(card, {
      owner: principalOwner(principal), tenantId: principalTenant(principal), sessionId: this._memorySession(request, principal, body), actor: principalOwner(principal),
    });
    writeJson(response, 200, { ok: true, result: { applied: true, action, card, document: indexed }, capability: NATIVE_RETRIEVAL_CAPABILITY, legacy_capability: LOCAL_RETRIEVAL_CAPABILITY });
    return true;
  }

  async _knowledgeUpload(request, response, principal) {
    const contentType = String(request.headers?.["content-type"] || "");
    let fields = {};
    let file;
    if (/^multipart\/form-data/i.test(contentType)) {
      const parsed = parseKnowledgeMultipart(await readRawBody(request, 26 * 1024 * 1024), contentType);
      fields = parsed.fields;
      file = parsed.file;
    } else {
      const body = await readJson(request, 26 * 1024 * 1024);
      if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
      fields = body;
      const encoded = body.content_base64 || body.data_base64;
      const data = encoded ? Buffer.from(String(encoded), "base64") : Buffer.from(String(body.content ?? body.body ?? ""), body.encoding === "base64" ? "base64" : "utf8");
      file = { filename: body.filename || body.name || "document.txt", data };
    }
    const bool = (value, fallback = false) => value === undefined ? fallback : [true, "true", "1", 1].includes(value);
    const result = this.nativeKnowledge.upload({
      data: file.data,
      filename: file.filename,
      owner: principalOwner(principal),
      tenantId: principalTenant(principal),
      sessionId: this._memorySession(request, principal, fields),
      title: fields.title,
      cardId: fields.id || fields.card_id,
      sourceUrl: fields.source_url || fields.sourceUrl,
      sourceType: fields.source_type || fields.sourceType,
      license: fields.license,
      tags: fields.tags,
      confirm: bool(fields.confirm),
      actor: principalOwner(principal),
    });
    writeJson(response, result.ok === false ? 415 : 200, result);
    return true;
  }

  async _knowledgeUploadApply(request, response, principal) {
    this._requireAdmin(principal);
    const body = await readJson(request);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    const result = this.nativeKnowledge.applyUpload(body.upload_id, { confirm: body.confirm === true, actor: principalOwner(principal) });
    writeJson(response, 200, result);
    return true;
  }

  async _knowledgeImportDirectory(request, response, principal) {
    this._requireAdmin(principal);
    const body = await readJson(request);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    const result = this.nativeKnowledge.importDirectory({
      root: body.root,
      namespace: body.namespace,
      owner: principalOwner(principal),
      tenantId: principalTenant(principal),
      sessionId: this._memorySession(request, principal, body),
      confirm: body.confirm === true,
      maxFiles: body.max_files,
      maxFileBytes: body.max_file_bytes,
      actor: principalOwner(principal),
    });
    writeJson(response, 200, { ok: true, import: result });
    return true;
  }

  _knowledgeGovernance(request, response, principal) {
    writeJson(response, 200, this.nativeKnowledge.governance({ owner: principalOwner(principal), tenantId: principalTenant(principal) }));
    return true;
  }

  _knowledgeChanges(request, response) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    writeJson(response, 200, this.nativeKnowledge.changes({ status: url.searchParams.get("status") || "", limit: url.searchParams.get("limit") || 100 }));
    return true;
  }

  _knowledgeReviews(request, response) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    writeJson(response, 200, this.nativeKnowledge.reviews({ eventId: url.searchParams.get("event_id") || "", limit: url.searchParams.get("limit") || 100 }));
    return true;
  }

  async _knowledgeReview(request, response, principal) {
    this._requireAdmin(principal);
    const body = await readJson(request);
    writeJson(response, 200, this.nativeKnowledge.review({
      ...body,
      eventId: body.eventId || body.event_id,
      actor: principalOwner(principal),
      reviewer: body.reviewer || principalOwner(principal),
    }));
    return true;
  }

  async _knowledgeRollback(request, response, principal) {
    this._requireAdmin(principal);
    const body = await readJson(request);
    writeJson(response, 200, this.nativeKnowledge.rollback({
      ...body,
      cardId: body.cardId || body.card_id,
      versionId: body.versionId || body.version_id,
      owner: principalOwner(principal),
      tenantId: principalTenant(principal),
      sessionId: this._memorySession(request, principal, body),
      actor: principalOwner(principal),
    }));
    return true;
  }

  async _knowledgeDeleteFile(request, response, principal) {
    this._requireAdmin(principal);
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    writeJson(response, 200, this.nativeKnowledge.deleteFile(url.searchParams.get("path") || "", { owner: principalOwner(principal), tenantId: principalTenant(principal), actor: principalOwner(principal) }));
    return true;
  }

  _knowledgeVersions(request, response, cardId = "") {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const id = cardId || url.searchParams.get("card_id") || "";
    writeJson(response, 200, { ok: true, card_id: id, versions: this.knowledge.knowledgeVersions(id, url.searchParams.get("limit") || 100), capability: NATIVE_RETRIEVAL_CAPABILITY, legacy_capability: LOCAL_RETRIEVAL_CAPABILITY });
    return true;
  }

  _memorySession(request, principal, body = null) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    return this._optionalSessionAccess(body?.session_id || url.searchParams.get("session_id"), principal);
  }

  _memoryList(request, response, principal) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const sessionId = this._memorySession(request, principal);
    const entries = this.knowledge.listMemory(memoryStorageOwner(principalOwner(principal), principalTenant(principal)), {
      sessionId,
      scope: String(url.searchParams.get("scope") || ""),
      includeExpired: url.searchParams.get("include_expired") === "1",
    });
    writeJson(response, 200, { ok: true, entries, total: entries.length, capability: LOCAL_RETRIEVAL_CAPABILITY });
    return true;
  }

  _memoryGet(request, response, principal) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const sessionId = this._memorySession(request, principal);
    const entry = this.knowledge.getMemory(memoryStorageOwner(principalOwner(principal), principalTenant(principal)), url.searchParams.get("name") || "", url.searchParams.get("category") || "", sessionId);
    if (!entry) throw new RuntimeHttpError(404, "memory not found", "memory_not_found");
    writeJson(response, 200, { ok: true, entry, capability: LOCAL_RETRIEVAL_CAPABILITY });
    return true;
  }

  _memoryHistory(request, response, principal) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const sessionId = this._memorySession(request, principal);
    const versions = this.knowledge.memoryHistory(memoryStorageOwner(principalOwner(principal), principalTenant(principal)), url.searchParams.get("name") || "", url.searchParams.get("category") || "", sessionId);
    writeJson(response, 200, { ok: true, versions, total: versions.length, capability: LOCAL_RETRIEVAL_CAPABILITY });
    return true;
  }

  _memoryPending(request, response, principal) {
    const sessionId = this._memorySession(request, principal);
    const pending = this.knowledge.pendingMemory(memoryStorageOwner(principalOwner(principal), principalTenant(principal)), sessionId);
    writeJson(response, 200, { ok: true, pending, total: pending.length, capability: LOCAL_RETRIEVAL_CAPABILITY });
    return true;
  }

  _memoryStats(request, response, principal) {
    const sessionId = this._memorySession(request, principal);
    const base = this.knowledge.memoryStats(memoryStorageOwner(principalOwner(principal), principalTenant(principal)), sessionId);
    const advanced = this.nativeKnowledge.memoryStats({ owner: principalOwner(principal), tenantId: principalTenant(principal), sessionId });
    writeJson(response, 200, { ...base, advanced: advanced.advanced, capability: NATIVE_RETRIEVAL_CAPABILITY });
    return true;
  }

  _memoryEpisodes(request, response, principal) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const sessionId = this._memorySession(request, principal);
    const limit = Math.max(1, Math.min(Number.parseInt(url.searchParams.get("limit") || "30", 10) || 30, 100));
    const episodes = this.nativeKnowledge.memoryEpisodes({ owner: principalOwner(principal), tenantId: principalTenant(principal), sessionId, query: String(url.searchParams.get("query") || "").slice(0, 1000), limit });
    writeJson(response, 200, { ok: true, episodes, total: episodes.length, query: String(url.searchParams.get("query") || "").slice(0, 1000), capability: NATIVE_RETRIEVAL_CAPABILITY, sidecar_required: false, limit });
    return true;
  }

  _memoryCore(request, response, principal) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const rows = this.knowledge.listCore(principalOwner(principal), url.searchParams.get("block") || "");
    if (url.searchParams.get("block")) writeJson(response, 200, { ok: true, block: rows[0]?.text || "", text: rows[0]?.text || "", limit: 8_000, capability: LOCAL_RETRIEVAL_CAPABILITY });
    else writeJson(response, 200, { ok: true, blocks: rows, limit: 8_000, capability: LOCAL_RETRIEVAL_CAPABILITY });
    return true;
  }

  async _memoryWrite(request, response, principal) {
    this._requireAdmin(principal);
    const body = await readJson(request);
    const sessionId = this._memorySession(request, principal, body);
    writeJson(response, 200, this.nativeKnowledge.memoryWrite({ owner: principalOwner(principal), tenantId: principalTenant(principal), sessionId, input: body, actor: principalOwner(principal) }));
    return true;
  }

  async _memoryDecision(request, response, principal, action) {
    this._requireAdmin(principal);
    const body = await readJson(request);
    const sessionId = this._memorySession(request, principal, body);
    const owner = memoryStorageOwner(principalOwner(principal), principalTenant(principal));
    const result = action === "irrelevant"
      ? this.knowledge.irrelevantMemory(owner, body?.key, sessionId)
      : this.knowledge.decideMemory(owner, body?.name, body?.category || "", action, sessionId);
    writeJson(response, 200, { ...result, capability: LOCAL_RETRIEVAL_CAPABILITY });
    return true;
  }

  async _memoryCoreWrite(request, response, principal) {
    this._requireAdmin(principal);
    const body = await readJson(request);
    writeJson(response, 200, { ...this.knowledge.writeCore(principalOwner(principal), body), capability: NATIVE_RETRIEVAL_CAPABILITY });
    return true;
  }

  async _memoryReflect(request, response, principal) {
    this._requireAdmin(principal);
    const body = await readJson(request);
    const sessionId = this._memorySession(request, principal, body);
    writeJson(response, 200, this.nativeKnowledge.memoryReflect({ owner: principalOwner(principal), tenantId: principalTenant(principal), sessionId, actor: principalOwner(principal) }));
    return true;
  }

  async _memoryPrune(request, response, principal) {
    this._requireAdmin(principal);
    const body = await readJson(request);
    const sessionId = this._memorySession(request, principal, body);
    writeJson(response, 200, this.nativeKnowledge.memoryPrune({ owner: principalOwner(principal), tenantId: principalTenant(principal), sessionId, days: body.days, dryRun: body.dry_run !== false, actor: principalOwner(principal) }));
    return true;
  }

  _chatContext(sessionId, principal, body, content) {
    if (body.inject_retrieval !== true) return "";
    const query = retrievalQuery(content);
    if (query.length < 4) return "";
    const results = this._mergedKnowledgeResults(query, principal, { sessionId, limit: 4 });
    if (!results.length) return "";
    const lines = ["## Local reference context (deterministic lexical baseline; verify against current data)"];
    for (const result of results) {
      const label = result.source === "memory" ? `memory/${redactText(result.title)}` : redactText(result.title);
      lines.push(`- ${label}: ${redactText(result.snippet)}${result.source_url ? ` (${redactText(result.source_url)})` : ""}`);
    }
    return lines.join("\n").slice(0, 4_000);
  }

  _mcpDefinitions(principal, body) {
    if (body.use_tools !== true) return [];
    const tools = this.mcp.list({ principal, scope: "read" });
    if (body.approval !== "none") tools.push(...this.mcp.list({ principal, scope: "write" }));
    const seen = new Set();
    return tools.filter((tool) => !seen.has(tool.name) && seen.add(tool.name)).map((tool) => ({
      type: "function",
      function: { name: tool.name, description: redactText(tool.description), parameters: tool.inputSchema },
      "x-ivyea-source": tool.source,
      "x-ivyea-status": tool.status,
    }));
  }

  _toolId(call, index) {
    return String(call?.id || `tool-${index + 1}`).slice(0, 160);
  }

  _toolIdempotency(body, sessionId, call, index, argumentsValue) {
    const seed = `${body.idempotency_key || "turn"}|${sessionId}|${this._toolId(call, index)}|${String(call?.name || "")}|${JSON.stringify(argumentsValue)}`;
    return createHash("sha256").update(seed).digest("hex");
  }

  _toolApprovalRequired(metadata, body) {
    const mode = body.approval || "remote";
    if (mode === "none") return metadata?.access === "write" || Number(String(metadata?.risk || "R0").slice(1)) > 0;
    if (mode === "remote") return true;
    return metadata?.access === "write" || Number(String(metadata?.risk || "R0").slice(1)) > 0;
  }

  async _executeMcpCall({ taskId, session, principal, body, call, index, signal, publish, toolState = [] }) {
    const toolId = this._toolId(call, index);
    const name = String(call?.name || "").trim();
    let argumentsValue = call?.arguments;
    const emitFailure = (error, status = "error") => {
      const failure = safeError(error);
      publish("tool_result", { tool_id: toolId, name, ok: false, error: failure.code });
      this.mcp.audit({ principal, sessionId: session.id, taskId, toolName: name, action: "tool_call", status, detail: { code: failure.code, status: failure.status } });
      publish("audit", { tool_id: toolId, name, status, code: failure.code });
      publish("error", {
        error: failure.code,
        detail: failure.detail,
        status: failure.status,
        tool_id: toolId,
        ...(failure.code === "tool_not_found" || failure.code === "sidecar_required" ? { compatibility: "tool_execution_not_migrated" } : {}),
      });
      return failure;
    };
    if (typeof argumentsValue === "string") {
      try { argumentsValue = argumentsValue ? JSON.parse(argumentsValue) : {}; } catch {
        const failure = new RuntimeMcpError(422, "provider returned invalid MCP tool arguments", "invalid_arguments");
        publish("tool_use", { tool_id: toolId, name, state: "rejected", argument_keys: [], input_redacted: true });
        emitFailure(failure, "rejected");
        throw failure;
      }
    }
    if (!isPlainObject(argumentsValue)) {
      const failure = new RuntimeMcpError(400, "provider MCP tool arguments must be an object", "invalid_arguments");
      publish("tool_use", { tool_id: toolId, name, state: "rejected", argument_keys: [], input_redacted: true });
      emitFailure(failure, "rejected");
      throw failure;
    }
    const metadata = name ? this.mcp.describe(name) : null;
    const access = metadata?.access || "read";
    const risk = metadata?.risk || "R4";
    publish("tool_use", {
      tool_id: toolId,
      name: name || "unknown",
      state: "requested",
      source: metadata?.source || "unknown",
      ownership: metadata?.ownership || "unknown",
      risk,
      access,
      argument_keys: Object.keys(argumentsValue).slice(0, 50),
      input_redacted: true,
    });
    const idempotencyKey = this._toolIdempotency(body, session.id, call, index, argumentsValue);
    try {
      if (this._toolApprovalRequired(metadata, body)) {
        await this._providerInterrupt({
          sessionId: session.id,
          principal,
          taskId,
          turnId: this._taskState(taskId)?.turnId || "",
          kind: "permission",
          payload: {
            op_type: "mcp_tool",
            title: "MCP tool call requires approval",
            tool_name: name || "unknown",
            source: metadata?.source || "unknown",
            ownership: metadata?.ownership || "unknown",
            risk,
            access,
            argument_keys: Object.keys(argumentsValue).slice(0, 50),
            destructive: access === "write" || Number(String(risk).slice(1)) >= 2,
            options: [{ key: "approve", label: "Approve" }, { key: "deny", label: "Deny" }],
          },
          signal,
        });
      }
      if (metadata?.question) {
        await this._providerInterrupt({
          sessionId: session.id,
          principal,
          taskId,
          turnId: this._taskState(taskId)?.turnId || "",
          kind: "question",
          payload: safeJson(redactValue(metadata.question), {}),
          signal,
        });
      }
      const result = await this.mcp.call(name, argumentsValue, {
        principal,
        scope: access,
        context: { source: "node-tool-loop", tool_id: toolId, owner: principalOwner(principal), session_id: session.id, admin: isAdmin(principal) },
        signal,
        origin: body.origin || "",
        idempotencyKey,
        retry: body.tool_retry === true,
        sessionId: session.id,
        taskId,
      });
      const safeResult = redactValue(result.result);
      publish("tool_result", { tool_id: toolId, name, ok: true, result: safeResult, replayed: Boolean(result.replayed) });
      this.mcp.audit({ principal, sessionId: session.id, taskId, toolName: name, action: "tool_call", status: "ok", detail: { replayed: Boolean(result.replayed), risk, access } });
      publish("audit", { tool_id: toolId, name, status: "ok", replayed: Boolean(result.replayed) });
      const completedToolState = [...toolState, { tool_id: toolId, name, status: "completed", replayed: Boolean(result.replayed) }];
      const checkpoint = persistedCheckpoint(this.store, session.id, taskId, this._taskState(taskId)?.turnId || "", completedToolState);
      if (checkpoint) this.store.updateTask(taskId, { checkpoint_id: checkpoint.id });
      return { tool_id: toolId, name, result: safeResult, raw_result: result.result, checkpoint };
    } catch (error) {
      emitFailure(error);
      throw error;
    }
  }

  async _executeTurn({ taskId, session, principal, body, stream, persisted = true, temporary = false }) {
    const task = this._taskState(taskId);
    const signal = task.controller.signal;
    const providerHealth = publicProviderHealth(this.provider);
    const sessionId = session.id;
    const turnId = task.turnId;
    let text = "";
    let completion = {};
    let visionTier = null;
    let terminal = "error";
    const setSessionStatus = (status) => {
      if (persisted || temporary) this.store.setSessionStatus(sessionId, status);
    };
    const publish = (event, data = {}) => this._publish(sessionId, event, data, turnId);
    const safeAttachmentMetadata = Array.isArray(body.attachments)
      ? body.attachments.map((item) => ({
        kind: item.kind || "image",
        name: item.name || "",
        ref: item.ref || "",
        by: item.by || "",
      }))
      : [];
    const interruptPayload = (chunk, fallbackKind) => {
      const source = safeJson(chunk?.payload || chunk?.data || chunk, {});
      const payload = { ...source };
      delete payload.type;
      delete payload.data;
      delete payload.payload;
      if (!payload.questions && chunk?.questions) payload.questions = chunk.questions;
      if (!payload.options && chunk?.options) payload.options = chunk.options;
      if (fallbackKind === "question" && !payload.questions) payload.questions = [];
      return payload;
    };
    const handleProviderChunk = async (chunk) => {
      if (signal.aborted) throw Object.assign(new Error("cancelled"), { name: "AbortError" });
      const kind = chunk?.type === "question" || chunk?.type === "question_request"
        ? "question"
        : chunk?.type === "permission" || chunk?.type === "permission_request"
          ? "permission"
          : "";
      if (kind) {
        await this._providerInterrupt({
          sessionId,
          principal,
          taskId,
          turnId,
          kind,
          payload: interruptPayload(chunk, kind),
          signal,
        });
        return;
      }
      if ((chunk?.type === "token" || chunk?.type === "text") && chunk.text) {
        const value = String(chunk.text);
        text += value;
        // IvyeaAgent calls this event `token`; fixture adapters may use the more
        // descriptive `text`. Preserve both wire shapes without duplicating text.
        publish(chunk.type === "text" ? "text" : "token", { text: value });
      } else if (chunk?.type === "completion") {
        completion = chunk.completion || {};
        if (!text) text = completionText(completion);
      } else if (chunk?.type === "meta") {
        completion = { ...completion, ...chunk };
        publish("meta", {
          usage: safeJson(chunk.usage, {}),
          finish_reason: String(chunk.finish_reason || ""),
          model: String(chunk.model || providerHealth.model || ""),
        });
        if (Array.isArray(chunk.tool_calls) && chunk.tool_calls.length) {
          publish("tool_call", { tool_calls: chunk.tool_calls.map((call, index) => ({ id: this._toolId(call, index), name: String(call?.name || ""), type: String(call?.type || "function"), argument_keys: typeof call?.arguments === "string" ? [] : Object.keys(safeJson(call?.arguments, {})).slice(0, 50), input_redacted: true })), state: "requested" });
        }
      } else if (chunk?.type === "vision_tier") {
        const tier = safeJson(chunk.data || chunk.vision_tier || chunk, {});
        visionTier = tier;
        completion = { ...completion, vision_tier: tier };
        publish("vision_tier", redactValue(tier));
      } else if (chunk?.type === "tool_use") {
        const call = chunk.call || chunk.tool_call || chunk;
        const toolCall = {
          id: this._toolId(call, 0),
          name: String(call?.name || call?.tool || ""),
          type: String(call?.type || "function"),
          arguments: typeof call?.arguments === "string" ? call.arguments : JSON.stringify(call?.arguments || call?.input || {}),
        };
        completion = { ...completion, tool_calls: [toolCall], finish_reason: "tool_calls" };
        publish("tool_call", { tool_calls: [{ id: toolCall.id, name: toolCall.name, state: "requested" }], state: "requested" });
      } else if (chunk?.type === "tool_result") {
        publish("tool_result", {
          tool_id: String(chunk.tool_id || chunk.tool_use_id || chunk.id || "").slice(0, 160),
          name: String(chunk.name || chunk.tool || "").slice(0, 160),
          ok: !Boolean(chunk.is_error || chunk.error),
          result: redactValue(chunk.result ?? chunk.content ?? {}),
        });
      } else if (chunk?.type === "error") {
        const source = safeJson(chunk.error || chunk.data || chunk, {});
        const code = String(source.code || chunk.code || "provider_protocol_error").replace(/[^a-z0-9_.-]/gi, "_").slice(0, 80) || "provider_protocol_error";
        const status = Number.isInteger(Number(source.status || chunk.status)) ? Number(source.status || chunk.status) : 502;
        throw new ProviderError("provider stream returned an error", { code, status: status >= 400 && status < 600 ? status : 502 });
      }
    };
    try {
      if (this.closed) throw Object.assign(new Error("runtime closed"), { name: "AbortError" });
      this.store.updateTask(taskId, { status: "running" });
      setSessionStatus("live");
      if (stream) publish("live_begin", { running: true, started_ms: Date.now() });
      publish("start", {
        provider: providerHealth.provider,
        model: providerHealth.model,
        read_only: body.approval === "none" || body.plan_mode !== false,
        started_ms: Date.now(),
      });
      const content = chatMessageContent(body);
      const durableTask = this.store.getTask(taskId);
      const sourceMessageTaskId = durableTask?.parent_task_id || taskId;
      if (persisted && !this.store.findMessageByTask(sessionId, sourceMessageTaskId, "user")) {
        this.store.addMessage(sessionId, {
          role: "user",
          content,
          metadata: { task_id: sourceMessageTaskId, turn_id: turnId, attachments: safeAttachmentMetadata },
        });
      }
      const context = this._chatContext(sessionId, principal, body, content);
      let providerMessages = messagesForProvider(this.store, sessionId, body.system, content, context);
      const toolDefinitions = this._mcpDefinitions(principal, body);
      const toolState = [];
      const maxToolRounds = Math.max(1, Math.min(Number(body.max_steps || 8) || 8, 8));
      let toolRound = 0;
      while (true) {
        completion = {};
        if (stream) {
          for await (const chunk of this._providerStream(providerMessages, body, signal, toolDefinitions)) await handleProviderChunk(chunk);
        } else {
          completion = await this._providerComplete(providerMessages, body, signal, toolDefinitions);
          if (!text) text = completionText(completion);
          const deferredKind = completion?.question_request || completion?.question ? "question"
            : completion?.permission_request || completion?.permission ? "permission" : "";
          if (deferredKind) {
            const source = completion[`${deferredKind}_request`] || completion[deferredKind];
            await this._providerInterrupt({ sessionId, principal, taskId, turnId, kind: deferredKind, payload: safeJson(source, {}), signal });
            throw new ProviderError(`${deferredKind} completion cannot resume in non-stream mode`, { status: 501, code: `${deferredKind}_resume_not_supported` });
          }
        }
        if (this.closed || signal.aborted) throw Object.assign(new Error("runtime closed"), { name: "AbortError" });
        const calls = Array.isArray(completion?.tool_calls) ? completion.tool_calls : [];
        if (!calls.length) break;
        publish("tool_call", { tool_calls: calls.map((call, index) => ({ id: this._toolId(call, index), name: String(call?.name || ""), state: "requested" })), state: "requested" });
        if (body.use_tools !== true) throw new ProviderError("tool use is disabled for this chat turn", { status: 409, code: "tools_disabled" });
        if (toolRound >= maxToolRounds) throw new ProviderError("MCP tool loop exceeded its step limit", { status: 409, code: "tool_loop_limit" });
        const assistantCallMessage = {
          role: "assistant",
          content: completionText(completion),
          tool_calls: calls.map((call, index) => ({ id: this._toolId(call, index), type: String(call?.type || "function"), function: { name: String(call?.name || ""), arguments: typeof call?.arguments === "string" ? call.arguments : JSON.stringify(call?.arguments || {}) } })),
        };
        const resultMessages = [];
        for (let index = 0; index < calls.length; index += 1) {
          const executed = await this._executeMcpCall({ taskId, session, principal, body, call: calls[index], index, signal, publish, toolState });
          toolState.push({ tool_id: executed.tool_id, name: executed.name, status: "completed" });
          resultMessages.push({ role: "tool", tool_call_id: executed.tool_id, name: executed.name, content: JSON.stringify(redactValue(executed.raw_result)) });
        }
        providerMessages = [...providerMessages, assistantCallMessage, ...resultMessages];
        toolRound += 1;
      }
      if (this.closed || signal.aborted) throw Object.assign(new Error("runtime closed"), { name: "AbortError" });

      let checkpoint = null;
      if (visionTier) completion = { ...completion, vision_tier: visionTier };
      const metadata = completionMeta(completion, providerHealth.model);
      if (persisted) {
        const assistant = this.store.addMessage(sessionId, {
          role: "assistant",
          content: text,
          metadata: { ...metadata, task_id: taskId, turn_id: turnId },
        });
        checkpoint = this.store.createCheckpoint(sessionId, {
          seq: assistant.seq,
          state: { task_id: taskId, status: "completed", text, model: metadata.model, turn_id: turnId },
        });
      }
      this.store.updateTask(taskId, {
        status: "completed",
        result: { text, session_id: sessionId, model: metadata, checkpoint_id: checkpoint?.id || null, persisted },
        checkpoint_id: checkpoint?.id || null,
        process_id: "",
        lease_expires_at: null,
      });
      setSessionStatus("idle");
      terminal = "final";
      const result = {
        ok: true,
        session_id: sessionId,
        text,
        persisted,
        turn_id: turnId,
        model: { provider: providerHealth.provider, model: metadata.model || providerHealth.model },
        usage: metadata.usage,
        task_id: taskId,
        checkpoint_id: checkpoint?.id || null,
      };
      publish("final", result);
      return result;
    } catch (error) {
      if (this.closed) {
        terminal = "error";
        return { ok: false, error: "runtime_closed", session_id: sessionId, task_id: taskId, persisted };
      }
      const cancelled = signal.aborted || error?.name === "AbortError" || task.cancelRequested;
      if (cancelled) {
        this.store.updateTask(taskId, {
          status: "cancelled",
          error: { code: "cancelled" },
          process_id: "",
          lease_expires_at: null,
        });
        setSessionStatus("idle");
        terminal = "cancelled";
        const result = { ok: false, cancelled: true, session_id: sessionId, task_id: taskId, turn_id: turnId, persisted };
        publish("cancelled", result);
        return result;
      }
      const failure = safeError(error);
      this.store.updateTask(taskId, {
        status: "failed",
        error: { code: failure.code },
        process_id: "",
        lease_expires_at: null,
      });
      setSessionStatus("idle");
      const result = { ok: false, session_id: sessionId, task_id: taskId, turn_id: turnId, persisted, error: failure.code, detail: failure.detail, status: failure.status };
      publish("error", { error: failure.code, detail: failure.detail, status: failure.status, turn_id: turnId });
      return result;
    } finally {
      if (task.heartbeat) clearInterval(task.heartbeat);
      if (stream && !this.closed) {
        publish("live_end", { running: false, ended_ms: Date.now(), status: terminal });
        this.live.end(sessionId);
      }
      if (temporary && !this.closed) this.store.deleteSession(sessionId);
      setTimeout(() => this.tasks.delete(taskId), KEEP_TASK_MS).unref?.();
    }
  }

  _startTurn({ session, principal, body, stream }) {
    const taskId = randomUUID();
    const persisted = body.persist !== false;
    const temporary = !persisted && !body.session_id;
    const turnId = String(body.turn_id || taskId).slice(0, TURN_ID_MAX);
    const task = this.store.createTask({
      id: taskId,
      sessionId: session.id,
      owner: session.owner,
      request: { ...body, session_id: session.id, persist: persisted },
      turnId,
    });
    const claimed = this.store.claimTask(taskId, { processId: this.processId, owner: session.owner, leaseMs: this.leaseMs });
    if (claimed.state !== "claimed") {
      this.store.updateTask(taskId, { status: "failed", error: { code: claimed.state === "session_busy" ? "session_busy" : "task_claim_failed" } });
      throw new RuntimeHttpError(409, claimed.state === "session_busy" ? "session already has an active task" : "task could not be claimed", claimed.state === "session_busy" ? "session_busy" : "task_claim_failed");
    }
    const state = {
      taskId,
      sessionId: session.id,
      owner: session.owner,
      principal,
      turnId,
      persisted,
      temporary,
      controller: new AbortController(),
      cancelRequested: false,
      heartbeat: null,
    };
    this.tasks.set(taskId, state);
    state.heartbeat = setInterval(() => {
      try {
        const refreshed = this.store.heartbeatTask(taskId, { processId: this.processId, leaseMs: this.leaseMs });
        if (refreshed?.cancel_requested && !state.controller.signal.aborted) {
          state.cancelRequested = true;
          state.controller.abort();
        }
      } catch {}
    }, Math.max(5_000, Math.floor(this.leaseMs / 3)));
    state.heartbeat.unref?.();
    if (stream) this.live.create(session.id, taskId);
    const promise = this._executeTurn({ taskId, session, principal, body, stream, persisted, temporary });
    state.promise = promise;
    promise.catch(() => {});
    return { task: claimed.task, state, promise };
  }

  async cancel(sessionId, principal) {
    const session = this._assertAccess(sessionId, principal);
    const durable = this.store.listTasks(session.id, { limit: 100 }).find((task) => ["queued", "running", "live", "waiting", "recovering"].includes(task.status));
    if (!durable) return { ok: true, cancelled: false, session_id: session.id };
    const state = this.tasks.get(durable.id);
    this.store.updateTask(durable.id, { cancel_requested: true });
    if (state) {
      state.cancelRequested = true;
      state.controller.abort();
    }
    this._publish(session.id, "cancel_requested", { task_id: durable.id, reason: "user_cancel" }, durable.turn_id, durable.id);
    return { ok: true, cancelled: true, session_id: session.id, task_id: durable.id, local: Boolean(state) };
  }

  async resolveInterrupt({ requestId, sessionId, principal, kind, response }) {
    const current = this.store.getInterrupt(requestId);
    if (!current) throw new RuntimeHttpError(404, "interrupt not found", "interrupt_not_found");
    this._assertAccess(current.session_id, principal);
    if (sessionId && current.session_id !== sessionId) throw new RuntimeHttpError(403, "interrupt session mismatch", "interrupt_forbidden");
    if (current.kind !== kind) throw new RuntimeHttpError(409, "interrupt type mismatch", "interrupt_type_mismatch");
    if (current.status !== "pending") throw new RuntimeHttpError(409, "interrupt already handled or expired", "interrupt_not_pending");
    const out = this.store.resolveInterrupt(requestId, { expectedKind: kind, sessionId: current.session_id, response });
    if (out.state !== "resolved") throw new RuntimeHttpError(409, "interrupt already handled or expired", "interrupt_not_pending");
    const waiter = this.waiters.get(requestId);
    waiter?.resolve(response);
    this._publish(current.session_id, `${kind}_resolved`, { request_id: requestId, ...safeJson(response) });
    return { ok: true, resolved: true, resumed: Boolean(waiter), request_id: requestId };
  }

  _businessSession(request) {
    return requestSessionId(request);
  }

  _apiBusinessSession(request, principal) {
    const explicit = requestSessionId(request);
    if (explicit) return explicit;
    const owner = principalOwner(principal);
    const tenant = principalTenant(principal);
    return `api-${createHash("sha256").update(["business-api", tenant, owner].join("\\u0000")).digest("hex").slice(0, 48)}`;
  }

  _ensureBusinessOrigin(request, options = {}) {
    if (this.authService) this.authService.ensureOrigin(request, options);
  }

  async _businessReadonlyBody(request, route) {
    if (route.method !== "POST") return null;
    const raw = await readRawBody(request, BUSINESS_READONLY_MAX_BODY_BYTES);
    if (!raw.length) throw new RuntimeHttpError(422, "request body must be a JSON object", "invalid_body");
    try {
      return JSON.parse(raw.toString("utf8"));
    } catch {
      throw new RuntimeHttpError(422, "request body must be valid JSON", "invalid_body");
    }
  }

  _businessCapabilities(request, response, principal) {
    if (request.method !== "GET") {
      response.setHeader("allow", "GET");
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed" });
      return true;
    }
    this._ensureBusinessOrigin(request, { allMethods: true });
    writeJson(response, 200, {
      ok: true,
      runtime: "node-native",
      surface: "read",
      fixture_only: true,
      capabilities: businessReadonlyCapabilities(),
      boundary: "fastapi_sidecar",
      principal: isAdmin(principal) ? "admin" : "user",
    });
    return true;
  }

  async _businessReadonlyRoute(request, response, principal, route, { sessionId = this._businessSession(request) } = {}) {
    this._ensureBusinessOrigin(request, { allMethods: true });
    if (route.admin_only) this._requireAdmin(principal);
    const body = await this._businessReadonlyBody(request, route);
    const normalized = normalizeBusinessReadonlyRequest(route, {
      url: new URL(request.url || "/", "http://ivyea-ops.local"),
      body,
    });
    const context = {
      owner: principalOwner(principal),
      sessionId,
      admin: isAdmin(principal),
      audit: ({ status, code, queryId = "" }) => {
        this.businessStore.audit({
          owner: principalOwner(principal),
          sessionId,
          action: "business_readonly",
          target: route.capability,
          detail: { status, code, query_id: queryId },
        });
      },
    };
    const result = await this.businessReadonly.read({ route, context, request: normalized });
    writeJson(response, result.status, result.body, result.headers || {});
    return true;
  }

  _insightFixtureHeaders(request, principal, pathname, action) {
    const queryId = createHash("sha256").update(JSON.stringify({
      path: pathname, action, method: request.method, owner: principalOwner(principal), tenant: principalTenant(principal),
    })).digest("hex");
    return {
      "x-ivyea-query-id": queryId,
      "x-ivyea-runtime": "node-native",
      "x-ivyea-provenance": JSON.stringify({ runtime: "node-native", source: "node_insight_fixture", fixture: true, external_transport: false, query_id: queryId, scope: { owner: principalOwner(principal), tenant_id: principalTenant(principal) } }),
    };
  }

  _insightFixtureRun(id, principal) {
    const run = this.insightFixtures?.run(id);
    if (!run) throw new RuntimeHttpError(404, "没有这条报告记录", "job_not_found");
    return this._assertJobAccess(run, principal);
  }

  async handleInsightFixtureRoute(request, response, pathname) {
    if (!this.insightFixtureEnabled || !this.insightFixtures) return false;
    const route = this.insightFixtures.route(pathname);
    if (!route) return false;
    const method = String(request.method || "GET").toUpperCase();
    try {
      const principal = this._principal(request);
      this._ensureBusinessOrigin(request, { allMethods: true });
      const headers = this._insightFixtureHeaders(request, principal, pathname, route.action);
      const methodNotAllowed = (allow) => {
        writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { ...headers, allow });
        return true;
      };
      if (route.action === "root") throw new RuntimeHttpError(404, "Insight route not found", "insight_route_not_found");
      if (route.action === "kinds") {
        if (method !== "GET") return methodNotAllowed("GET");
        writeJson(response, 200, this.insightFixtures.listKinds(principal), headers);
        return true;
      }
      if (route.action === "options") {
        if (method !== "GET") return methodNotAllowed("GET");
        writeJson(response, 200, this.insightFixtures.options(principal), headers);
        return true;
      }
      if (route.action === "estimate") {
        if (method !== "POST") return methodNotAllowed("POST");
        const body = await readJson(request, 128 * 1024);
        if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
        writeJson(response, 200, this.insightFixtures.estimate(body.kind, body.params ?? {}, principal), headers);
        return true;
      }
      if (route.action === "jobs") {
        if (method === "GET") {
          const url = new URL(request.url || pathname, "http://ivyea-ops.local");
          const rows = this.insightFixtures.list({
            owner: principalOwner(principal), tenantId: principalTenant(principal), admin: isAdmin(principal),
            kind: String(url.searchParams.get("kind") || ""), group: String(url.searchParams.get("group") || ""),
          });
          writeJson(response, 200, rows, headers);
          return true;
        }
        if (method !== "POST") return methodNotAllowed("GET, POST");
        const body = await readJson(request, 128 * 1024);
        if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
        const created = this.insightFixtures.create({
          kind: body.kind,
          params: body.params ?? {},
          owner: principalOwner(principal), tenantId: principalTenant(principal), sessionId: this._jobSession(body, principal),
          idempotencyKey: String(body.idempotency_key || request.headers["idempotency-key"] || "").trim(),
          principal,
        });
        writeJson(response, 200, created.meta, headers);
        return true;
      }
      const run = this._insightFixtureRun(route.id, principal);
      if (route.action === "job") {
        if (method === "DELETE") {
          const deleted = this.jobs.deleteRun(run.id, this._jobScope(principal));
          writeJson(response, 200, { ok: Boolean(deleted) }, headers);
          return true;
        }
        if (method !== "GET") return methodNotAllowed("GET, DELETE");
        writeJson(response, 200, this.insightFixtures.detail(run), headers);
        return true;
      }
      if (route.action === "events") {
        if (method !== "GET") return methodNotAllowed("GET");
        const url = new URL(request.url || pathname, "http://ivyea-ops.local");
        const from = Number(url.searchParams.get("from") || 0);
        if (!Number.isInteger(from) || from < 0 || from > 2_000_000) throw new RuntimeHttpError(422, "from must be a non-negative integer", "invalid_event_cursor");
        if (!this.jobs.subscribe(run.id, response, { from, headers })) throw new RuntimeHttpError(404, "报告事件流不存在", "job_events_not_found");
        return true;
      }
      if (route.action === "cancel") {
        if (method !== "POST") return methodNotAllowed("POST");
        const accepted = !TERMINAL_JOB_STATUSES.has(run.status);
        if (accepted) this.jobs.cancelRun(run.id, "api_cancel");
        writeJson(response, 200, { ok: accepted }, headers);
        return true;
      }
      if (route.action === "resume") {
        if (method !== "POST") return methodNotAllowed("POST");
        const resumed = this.jobs.resumeRun(run.id);
        writeJson(response, 200, { ok: Boolean(resumed) }, headers);
        return true;
      }
      if (route.action === "download") {
        if (method !== "GET") return methodNotAllowed("GET");
        const url = new URL(request.url || pathname, "http://ivyea-ops.local");
        const rendered = this.insightFixtures.download(run, String(url.searchParams.get("fmt") || "html"));
        const filename = String(rendered.filename || `${run.id}.download`).replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 160);
        response.writeHead(200, {
          ...headers, "cache-control": "no-store", "content-type": rendered.mime, "content-length": rendered.bytes.length,
          "content-disposition": `attachment; filename="${filename}"; filename*=UTF-8''${encodeURIComponent(rendered.suggested || filename)}`,
          "x-content-type-options": "nosniff",
        });
        response.end(rendered.bytes);
        return true;
      }
      throw new RuntimeHttpError(404, "Insight route not found", "insight_route_not_found");
    } catch (error) {
      const known = error instanceof AuthError || error instanceof RuntimeHttpError || error instanceof InsightFixtureError || error instanceof BackgroundJobStoreError;
      const status = error instanceof AuthError ? error.status
        : error instanceof RuntimeHttpError ? error.status
          : error instanceof InsightFixtureError ? error.status
            : error instanceof BackgroundJobStoreError ? (error.status || 503) : 500;
      const code = error.code || (known ? "insight_fixture_error" : "runtime_error");
      const detail = known ? error.detail || error.message : "Node runtime request failed";
      const body = { detail, error: code, runtime: "node-native" };
      if (code === "sidecar_required") body.data_gap = { code: "sidecar_required", detail };
      writeJson(response, status, body, this._insightFixtureHeaders(request, { id: "unknown", email: "unknown" }, pathname, route.action));
      return true;
    }
  }

  async handlePhase23FixtureRoute(request, response, pathname) {
    const route = phase23Route(pathname);
    if (!route) return false;
    const directV1 = route.prefix === "/v1" && (
      ["research", "pulse", "generate", "jobs", "job", "events", "cancel", "resume", "download"].includes(route.action)
      || route.surface === "home"
    );
    if (!this.phase23Fixtures || !this.phase23FixtureEnabled) {
      if (directV1) {
        writeJson(response, 503, {
          ok: false, runtime: "node-native", error: "sidecar_required",
          detail: "Phase 23 market, playbook and Home capability requires an explicit local fixture or the FastAPI sidecar",
          boundary: "fastapi_sidecar", data_gap: { code: "sidecar_required", detail: "No explicit Phase 23 fixture is configured" },
        });
        return true;
      }
      return false;
    }
    if (!this.phase23Fixtures.mayHandle(route)) {
      if (directV1) {
        writeJson(response, 503, {
          ok: false, runtime: "node-native", error: "sidecar_required",
          detail: "No matching Phase 23 fixture is configured; the FastAPI sidecar remains the source",
          boundary: "fastapi_sidecar", data_gap: { code: "sidecar_required", detail: "No matching local fixture" },
        });
        return true;
      }
      return false;
    }
    const method = String(request.method || "GET").toUpperCase();
    if (route.action === "history" && method !== "GET") return false;
    try {
      const principal = this._principal(request);
      this._ensureBusinessOrigin(request, { allMethods: true });
      const sessionId = this._apiBusinessSession(request, principal);
      const headers = this.phase23Fixtures.headers(pathname, route.action, request, principal, sessionId);
      const methodNotAllowed = (allow) => {
        writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { ...headers, allow });
        return true;
      };
      const surfaceConfig = route.surface === "market" || route.surface === "playbook" ? route.surface : "";
      if (route.action === "history") {
        const historyRequest = { method, url: String(request.url || pathname), headers: {} };
        const rows = await this.phase23Fixtures.history(surfaceConfig, this.phase23Fixtures._context(principal, sessionId), historyRequest);
        writeJson(response, 200, rows, headers);
        return true;
      }
      if (route.surface === "market" && route.action === "pulse") {
        if (method !== "POST") return methodNotAllowed("POST");
        const body = await readJson(request, 128 * 1024);
        const value = await this.phase23Fixtures.marketPulse(this.phase23Fixtures._context(principal, sessionId), body);
        this.businessStore.audit({ owner: principalOwner(principal), sessionId, action: "phase23_market_fixture_read", target: "pulse", detail: { fixture: true, query_id: headers["x-ivyea-query-id"] } });
        writeJson(response, 200, value, headers);
        return true;
      }
      if (route.action === "research" || route.action === "generate") {
        if (method !== "POST") return methodNotAllowed("POST");
        const body = await readJson(request, 128 * 1024);
        const created = this.phase23Fixtures.create(surfaceConfig, body, this.phase23Fixtures._context(principal, sessionId), String(request.headers["idempotency-key"] || body.idempotency_key || ""));
        const streamHeaders = { ...headers, "x-ivyea-job-id": created.run.id };
        if (!this.jobs.subscribe(created.run.id, response, { headers: streamHeaders, encodeEvent: (event) => this.phase23Fixtures.encodeStreamEvent(event, created.run.id) })) {
          throw new RuntimeHttpError(404, "fixture stream not found", "job_not_found");
        }
        return true;
      }
      if (route.surface === "home") {
        const expected = route.action === "category-result" || route.action === "market-series" ? "GET" : "POST";
        if (method !== expected) return methodNotAllowed(expected);
        const body = expected === "POST" ? await readJson(request, 128 * 1024) : null;
        const value = await this.phase23Fixtures.homeValue(route.action, this.phase23Fixtures._context(principal, sessionId), request, body);
        this.businessStore.audit({ owner: principalOwner(principal), sessionId, action: "phase23_home_fixture_read", target: route.action, detail: { fixture: true, query_id: headers["x-ivyea-query-id"] } });
        writeJson(response, 200, value, headers);
        return true;
      }
      if (route.action === "jobs") {
        if (method === "GET") {
          writeJson(response, 200, this.phase23Fixtures.list(surfaceConfig, principal, sessionId), headers);
          return true;
        }
        if (method !== "POST") return methodNotAllowed("GET, POST");
        const body = await readJson(request, 128 * 1024);
        const created = this.phase23Fixtures.create(surfaceConfig, body, this.phase23Fixtures._context(principal, sessionId), String(request.headers["idempotency-key"] || body.idempotency_key || ""));
        writeJson(response, 200, created.meta, { ...headers, "x-ivyea-job-id": created.run.id });
        return true;
      }
      const run = this.phase23Fixtures.run(route.id, surfaceConfig, principal, sessionId);
      if (!run) throw new RuntimeHttpError(404, "job not found", "job_not_found");
      if (route.action === "job") {
        if (method !== "GET") return methodNotAllowed("GET");
        writeJson(response, 200, this.phase23Fixtures.detail(surfaceConfig, run), headers);
        return true;
      }
      if (route.action === "events") {
        if (method !== "GET") return methodNotAllowed("GET");
        const url = new URL(request.url || pathname, "http://ivyea-ops.local");
        const from = Number(url.searchParams.get("from") || 0);
        if (!Number.isInteger(from) || from < 0 || from > 2_000_000) throw new RuntimeHttpError(422, "from must be a non-negative integer", "invalid_event_cursor");
        if (!this.jobs.subscribe(run.id, response, { from, headers })) throw new RuntimeHttpError(404, "job events not found", "job_events_not_found");
        return true;
      }
      if (route.action === "cancel") {
        if (method !== "POST") return methodNotAllowed("POST");
        writeJson(response, 200, this.phase23Fixtures.cancel(run.id), headers);
        return true;
      }
      if (route.action === "resume") {
        if (method !== "POST") return methodNotAllowed("POST");
        writeJson(response, 200, this.phase23Fixtures.resume(run.id), headers);
        return true;
      }
      if (route.action === "download") {
        if (method !== "GET") return methodNotAllowed("GET");
        const url = new URL(request.url || pathname, "http://ivyea-ops.local");
        const rendered = this.phase23Fixtures.download(run, surfaceConfig, url.searchParams.get("fmt") || "json");
        response.writeHead(200, {
          ...headers, "cache-control": "no-store", "content-type": rendered.mime, "content-length": rendered.bytes.length,
          "content-disposition": `attachment; filename="${rendered.filename}"`, "x-content-type-options": "nosniff",
        });
        response.end(rendered.bytes);
        return true;
      }
      throw new RuntimeHttpError(404, "Phase 23 route not found", "phase23_route_not_found");
    } catch (error) {
      const known = error instanceof AuthError || error instanceof RuntimeHttpError || error instanceof Phase23FixtureError || error instanceof BackgroundJobStoreError;
      const status = error instanceof AuthError ? error.status
        : error instanceof RuntimeHttpError ? error.status
          : error instanceof Phase23FixtureError ? error.status
            : error instanceof BackgroundJobStoreError ? (error.status || 503) : 500;
      const code = error.code || (known ? "phase23_fixture_error" : "runtime_error");
      const detail = known ? error.detail || error.message : "Node runtime request failed";
      const body = { detail, error: code, runtime: "node-native" };
      if (code === "sidecar_required") body.data_gap = { code: "sidecar_required", detail };
      const principal = { id: "unknown", email: "unknown" };
      writeJson(response, status, body, this.phase23Fixtures.headers(pathname, route.action, request, principal, ""));
      return true;
    }
  }

  _resultSession(request, body = {}) {
    const header = requestSessionId(request);
    const candidate = String(body?.session_id || body?.context?.session_id || header || "").trim();
    if (header && candidate && header !== candidate) throw new RuntimeHttpError(403, "result session mismatch", "result_session_forbidden");
    if (candidate && !/^[A-Za-z0-9_-]{1,160}$/.test(candidate)) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    return candidate;
  }

  _resultErrorResponse(error, response, request, pathname, principal = { id: "unknown", email: "unknown" }, action = "result") {
    const known = error instanceof AuthError || error instanceof RuntimeHttpError || error instanceof ResultArchiveError || error instanceof MediaExportError || error instanceof BackgroundJobStoreError;
    const status = error instanceof AuthError ? error.status
      : error instanceof RuntimeHttpError ? error.status
        : error instanceof ResultArchiveError ? error.status
          : error instanceof MediaExportError ? error.status
            : error instanceof BackgroundJobStoreError ? (error.status || 503) : 500;
    const code = error.code || (known ? "result_archive_error" : "runtime_error");
    const detail = known ? error.detail || error.message : "Node runtime request failed";
    const body = { ok: false, detail, error: code, runtime: "node-native" };
    if (code === "sidecar_required") {
      body.delegation = "fastapi_sidecar";
      body.boundary = "fastapi_sidecar";
      body.data_gap = { code: "sidecar_required", detail };
    }
    let sessionId = "";
    try { sessionId = this._resultSession(request); } catch {}
    writeJson(response, status, body, resultFixtureHeaders({ owner: principalOwner(principal), tenantId: principalTenant(principal), sessionId, action }));
    return true;
  }

  async handleResultArchiveRoute(request, response, pathname) {
    const bridge = pathname === "/api/ivyea-agent-bridge/result";
    const direct = pathname === "/v1/results" || pathname === "/v1/result-index" || /^\/v1\/results\/[^/]+(?:\/(?:read|events|cancel|resume|download|status|detail))?$/.test(pathname);
    if (!bridge && !direct) return false;
    if (!this.resultArchive || !this.resultFixtureEnabled) {
      if (!direct) return false;
      writeJson(response, 503, {
        ok: false, runtime: "node-native", error: "sidecar_required",
        detail: "Result archive requires an explicit local result fixture or the FastAPI sidecar",
        delegation: "fastapi_sidecar", boundary: "fastapi_sidecar",
        data_gap: { code: "sidecar_required", detail: "No explicit resultFixtures configuration was supplied" },
      });
      return true;
    }
    const method = String(request.method || "GET").toUpperCase();
    let principal = { id: "anonymous", email: "anonymous", role: "anonymous", permissions: [] };
    let action = bridge ? "bridge_result" : "result";
    try {
      principal = this._principal(request);
      this._ensureBusinessOrigin(request, { allMethods: true });
      if (bridge) {
        if (method !== "POST") {
          writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "POST" });
          return true;
        }
        const body = await readJson(request, RESULT_ARCHIVE_MAX_REQUEST_BYTES);
        if (!isPlainObject(body) || !String(body.result_id || "").trim()) throw new ResultArchiveError(422, "result_id is required", "invalid_result_id");
        const context = isPlainObject(body.context) ? body.context : {};
        const sessionId = this._resultSession(request, { ...body, session_id: body.session_id || context.session_id });
        const scope = resultScope({ principal, sessionId });
        const url = new URL(request.url || pathname, "http://ivyea-ops.local");
        const output = this.resultArchive.read(body.result_id, scope, {
          path: String(body.path || ""), offset: body.offset === undefined ? 0 : body.offset,
          limit: body.limit === undefined ? 0 : body.limit, query: String(body.query || ""),
        });
        writeJson(response, 200, { ok: true, ...output }, resultFixtureHeaders({ ...scope, action }));
        return true;
      }

      const root = pathname === "/v1/results" || pathname === "/v1/result-index";
      if (root) {
        action = pathname.endsWith("result-index") ? "result_index" : "results";
        if (method === "GET") {
          const url = new URL(request.url || pathname, "http://ivyea-ops.local");
          const sessionId = this._resultSession(request);
          const scope = resultScope({ principal, sessionId });
          const offset = Number(url.searchParams.get("offset") || 0);
          const limit = Number(url.searchParams.get("limit") || 100);
          if (!Number.isInteger(offset) || offset < 0 || offset > 500_000 || !Number.isInteger(limit) || limit < 1 || limit > 500) throw new ResultArchiveError(422, "offset and limit are invalid", "invalid_paging");
          const output = this.resultArchive.list({ scope, offset, limit, query: String(url.searchParams.get("query") || ""), status: String(url.searchParams.get("status") || "") });
          writeJson(response, 200, { ok: true, runtime: "node-native", ...output }, resultFixtureHeaders({ ...scope, action }));
          return true;
        }
        if (pathname === "/v1/result-index" || method !== "POST") {
          writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: pathname === "/v1/result-index" ? "GET" : "GET, POST" });
          return true;
        }
        const body = await readJson(request, RESULT_ARCHIVE_MAX_REQUEST_BYTES);
        const sessionId = this._resultSession(request, body);
        const scope = resultScope({ principal, sessionId });
        const created = this.resultArchive.create({ body, scope, idempotencyKey: String(body.idempotency_key || request.headers["idempotency-key"] || "") });
        writeJson(response, 202, { ok: true, runtime: "node-native", result: created.result, run: created.run, replayed: created.replayed }, resultFixtureHeaders({ ...scope, action: "result_create" }));
        return true;
      }

      const match = pathname.match(/^\/v1\/results\/([^/]+)(?:\/(read|events|cancel|resume|download|status|detail))?$/);
      if (!match) throw new RuntimeHttpError(404, "result route not found", "result_route_not_found");
      let resultId;
      try { resultId = decodeURIComponent(match[1]); } catch { throw new ResultArchiveError(400, "invalid result_id", "invalid_result_id"); }
      action = match[2] || "result_detail";
      const sessionId = this._resultSession(request);
      const scope = resultScope({ principal, sessionId });
      const current = this.resultArchive.get(resultId, scope);
      if (action === "result_detail" || action === "status" || action === "detail") {
        if (method !== "GET" && !(action === "result_detail" && method === "DELETE")) {
          writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: action === "result_detail" ? "GET, DELETE" : "GET" });
          return true;
        }
        if (method === "DELETE") {
          writeJson(response, 200, { ...this.resultArchive.delete(resultId, scope), runtime: "node-native" }, resultFixtureHeaders({ ...scope, action: "result_delete" }));
          return true;
        }
        writeJson(response, 200, { ok: true, runtime: "node-native", result: current }, resultFixtureHeaders({ ...scope, action }));
        return true;
      }
      if (action === "read") {
        if (method !== "GET") {
          writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET" });
          return true;
        }
        const url = new URL(request.url || pathname, "http://ivyea-ops.local");
        const offset = Number(url.searchParams.get("offset") || 0);
        const limit = Number(url.searchParams.get("limit") || 0);
        if (!Number.isInteger(offset) || offset < 0 || offset > 500_000 || !Number.isInteger(limit) || limit < 0 || limit > 5_000) throw new ResultArchiveError(422, "offset and limit are invalid", "invalid_paging");
        const output = this.resultArchive.read(resultId, scope, { path: String(url.searchParams.get("path") || ""), offset, limit, query: String(url.searchParams.get("query") || "") });
        writeJson(response, 200, { ok: true, ...output }, resultFixtureHeaders({ ...scope, action }));
        return true;
      }
      if (action === "events") {
        if (method !== "GET") {
          writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET" });
          return true;
        }
        const url = new URL(request.url || pathname, "http://ivyea-ops.local");
        const from = Number(url.searchParams.get("from") || 0);
        if (!Number.isInteger(from) || from < 0 || from > 2_000_000) throw new ResultArchiveError(422, "from must be a non-negative integer", "invalid_event_cursor");
        if (!this.jobs.subscribe(current.job_id, response, { from, headers: resultFixtureHeaders({ ...scope, action }) })) throw new ResultArchiveError(404, "result events not found", "result_events_not_found");
        return true;
      }
      if (action === "cancel" || action === "resume") {
        if (method !== "POST") {
          writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "POST" });
          return true;
        }
        const result = action === "cancel" ? this.resultArchive.cancel(resultId, scope) : this.resultArchive.resume(resultId, scope);
        writeJson(response, 200, { ok: true, runtime: "node-native", result }, resultFixtureHeaders({ ...scope, action }));
        return true;
      }
      if (action === "download") {
        if (method !== "GET") {
          writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET" });
          return true;
        }
        const url = new URL(request.url || pathname, "http://ivyea-ops.local");
        const format = String(url.searchParams.get("fmt") || url.searchParams.get("format") || "json");
        const artifactId = String(url.searchParams.get("artifact_id") || "");
        const exported = this.resultArchive.export(resultId, scope, { format, page: Number(url.searchParams.get("page") || 1), pageSize: Number(url.searchParams.get("page_size") || 100), name: url.searchParams.get("name") || "", artifactId });
        if (exported.delegated) {
          const headers = resultFixtureHeaders({ ...scope, action: "result_download" });
          for (const [key, value] of Object.entries(headers)) response.setHeader(key, value);
          return this.media.stream(exported.artifact_id, scope, request, response);
        }
        const headers = resultFixtureHeaders({ ...scope, action: "result_download" });
        for (const [key, value] of Object.entries(headers)) response.setHeader(key, value);
        return this.media.stream(exported.artifact.id, scope, request, response);
      }
      throw new RuntimeHttpError(404, "result route not found", "result_route_not_found");
    } catch (error) {
      if (bridge && !(error instanceof AuthError) && !(error instanceof RuntimeHttpError)) {
        let sessionId = "";
        try { sessionId = this._resultSession(request); } catch {}
        writeJson(response, 200, { ok: false, error: "bad_request", detail: error.detail || error.message || "invalid result request" }, resultFixtureHeaders({ owner: principalOwner(principal), tenantId: principalTenant(principal), sessionId, action }));
        return true;
      }
      return this._resultErrorResponse(error, response, request, pathname, principal, action);
    }
  }

  async handleApiBusinessReadonlyRoute(request, response, pathname) {
    if (!this.businessApiFixtureEnabled) return false;
    const route = businessReadonlyRoute(pathname);
    if (!route) return false;
    try {
      const principal = this._principal(request);
      if (request.method !== route.method) {
        writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed" }, { allow: route.method });
        return true;
      }
      const sessionId = this._apiBusinessSession(request, principal);
      return await this._businessReadonlyRoute(request, response, principal, route, { sessionId });
    } catch (error) {
      const status = error instanceof AuthError ? error.status
        : error instanceof RuntimeHttpError ? error.status
          : error instanceof BusinessReadonlyError ? error.status
            : error instanceof BusinessStoreError ? (error.status || 503) : 500;
      const known = error instanceof AuthError || error instanceof RuntimeHttpError || error instanceof BusinessReadonlyError || error instanceof BusinessStoreError;
      writeJson(response, status, {
        detail: known ? error.detail || error.message : "Node runtime request failed",
        error: error.code || undefined,
        runtime: "node-native",
      });
      return true;
    }
  }

  _assertSellerSpriteEnabled() {
    if (!this.safety.sellersprite_browser_enabled) {
      throw new RuntimeHttpError(403, "SellerSprite 页面导入默认关闭，请管理员显式开启", "BRIDGE_DISABLED");
    }
  }

  _sellerSpriteError(error, response, headers = {}) {
    const normalized = error instanceof SellerSpriteError
      ? error
      : error instanceof BusinessStoreError
        ? new SellerSpriteError(error.code, error.message, error.status)
        : error instanceof RuntimeHttpError || error instanceof AuthError
          ? new SellerSpriteError(error.code || (error instanceof AuthError && error.status === 413 ? "IMPORT_TOO_LARGE" : "IMPORT_FAILED"), error.detail || error.message, error.status)
          : normalizeSellerSpriteError(error);
    writeJson(response, normalized.status || 503, {
      detail: { code: normalized.code || "IMPORT_FAILED", message: normalized.detail || normalized.message },
      error: normalized.code || "IMPORT_FAILED",
      runtime: "node-native",
    }, headers);
    return true;
  }

  async _sellerSpriteIngest(request, response) {
    const origin = String(request.headers.origin || "").trim();
    const cors = sellerSpriteCorsHeaders(origin);
    if (request.method === "OPTIONS") {
      if (!isAllowedBookmarkletOrigin(origin)) {
        writeJson(response, 403, { detail: "origin not allowed", error: "ORIGIN_NOT_ALLOWED" }, { "cache-control": "no-store" });
        return true;
      }
      response.writeHead(204, {
        ...cors,
        "access-control-allow-methods": "POST, OPTIONS",
        "access-control-allow-headers": "content-type",
        "access-control-max-age": "300",
        "content-length": 0,
      });
      response.end();
      return true;
    }
    if (request.method !== "POST") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed" }, { allow: "POST, OPTIONS", ...cors });
      return true;
    }
    if (!isAllowedBookmarkletOrigin(origin)) {
      writeJson(response, 403, { detail: "only HTTPS SellerSprite origins are allowed", error: "ORIGIN_NOT_ALLOWED" }, cors);
      return true;
    }
    if (!this.safety.sellersprite_browser_enabled) {
      writeJson(response, 403, { detail: { code: "BRIDGE_DISABLED", message: "SellerSprite 页面导入默认关闭" }, error: "BRIDGE_DISABLED" }, cors);
      return true;
    }
    let body;
    try {
      body = await readJson(request, MAX_INGEST_BYTES);
      if (!isPlainObject(body) || Object.keys(body).some((key) => !["pairing_token", "snapshot"].includes(key)) || Object.keys(body).length !== 2) {
        throw new SellerSpriteError("IMPORT_INVALID", "书签脚本只接受 pairing_token 和 snapshot", 422);
      }
      if (typeof body.pairing_token !== "string" || body.pairing_token.length < 20 || body.pairing_token.length > 200) {
        throw new SellerSpriteError("IMPORT_INVALID", "pairing_token 格式不正确", 422);
      }
      if (!isPlainObject(body.snapshot)) throw new SellerSpriteError("IMPORT_INVALID", "snapshot 必须是对象", 422);
    } catch (error) {
      return this._sellerSpriteError(error, response, cors);
    }
    try {
      const result = ingestBookmarklet(this.businessStore, {
        pairingToken: body.pairing_token,
        snapshot: body.snapshot,
        origin,
      });
      writeJson(response, 200, result, cors);
      return true;
    } catch (error) {
      return this._sellerSpriteError(error, response, cors);
    }
  }

  async _sellerSpriteStatus(request, response, principal) {
    if (request.method !== "GET") {
      response.setHeader("allow", "GET");
      writeJson(response, 405, { detail: "Method Not Allowed" });
      return true;
    }
    this._businessSession(request);
    writeJson(response, 200, sellerSpriteStatus(this.safety.sellersprite_browser_enabled));
    return true;
  }

  async _sellerSpritePair(request, response, principal) {
    this._ensureBusinessOrigin(request);
    this._assertSellerSpriteEnabled();
    const body = await readJson(request);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "pair request must be an object", "invalid_pair_request");
    const allowed = new Set(["mode", "query", "marketplace", "device_label"]);
    const unknown = Object.keys(body).filter((key) => !allowed.has(key));
    if (unknown.length) throw new RuntimeHttpError(422, `unknown pair fields: ${unknown.join(",")}`, "invalid_pair_request");
    for (const [key, max] of [["mode", 20], ["query", 120], ["marketplace", 12], ["device_label", 80]]) {
      if (body[key] !== undefined && (typeof body[key] !== "string" || body[key].length > max)) {
        throw new RuntimeHttpError(422, `${key} is invalid`, "invalid_pair_request");
      }
    }
    const pairing = createPairing(this.businessStore, {
      owner: principalOwner(principal),
      email: principal.email,
      sessionId: this._businessSession(request),
      mode: body.mode,
      query: body.query,
      marketplace: body.marketplace,
      deviceLabel: body.device_label,
    });
    this.businessStore.audit({ owner: principalOwner(principal), sessionId: this._businessSession(request), action: "sellersprite_pair", target: pairing.pairing_id, detail: { mode: pairing.mode, marketplace: pairing.marketplace } });
    writeJson(response, 200, pairing);
    return true;
  }

  async _sellerSpriteUpload(request, response, principal) {
    this._ensureBusinessOrigin(request);
    this._assertSellerSpriteEnabled();
    const raw = await readRawBody(request, uploadBodyLimit());
    const parsed = parseMultipartBody(raw, request.headers["content-type"]);
    const result = parseExportBytes(
      parsed.file.filename,
      parsed.file.data,
      parsed.fields.mode,
      parsed.fields.query,
      parsed.fields.marketplace,
    );
    const sessionId = this._businessSession(request);
    const stored = persistUpload(this.businessStore, {
      owner: principalOwner(principal),
      email: principal.email,
      sessionId,
      result,
    });
    writeJson(response, 200, stored);
    return true;
  }

  async _sellerSpriteImports(request, response, principal, importId = "") {
    const sessionId = this._businessSession(request);
    if (importId) {
      const id = invalidBusinessPath(importId, "import id");
      writeJson(response, 200, { ...this.businessStore.getImport({ owner: principalOwner(principal), sessionId, importId: id }) });
      return true;
    }
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const limit = url.searchParams.get("limit") || "20";
    if (!/^\d{1,3}$/.test(limit)) throw new RuntimeHttpError(422, "invalid import limit", "invalid_import_limit");
    writeJson(response, 200, { imports: this.businessStore.listImports({ owner: principalOwner(principal), sessionId, limit }) });
    return true;
  }

  async _sellerSpriteRevoke(request, response, principal, pairingId) {
    this._ensureBusinessOrigin(request);
    const id = invalidBusinessPath(pairingId, "pairing id");
    const sessionId = this._businessSession(request);
    const result = this.businessStore.revokePairing({ owner: principalOwner(principal), sessionId, pairingId: id });
    this.businessStore.audit({ owner: principalOwner(principal), sessionId, action: "sellersprite_pair_revoke", target: id, detail: {} });
    writeJson(response, 200, result);
    return true;
  }

  _listingQueryIds(body) {
    const payload = safeJson(body?.draft?.payload, safeJson(body?.payload, body));
    return ["existing_product_query_id", "product_type_schema_query_id", "erp_evidence_query_id"]
      .map((key) => String(payload?.[key] || "").trim())
      .filter(Boolean);
  }

  _assertListingQueryOwnership(body, principal, sessionId) {
    for (const queryId of this._listingQueryIds(body)) {
      if (!/^[A-Za-z0-9-]{1,160}$/.test(queryId)) throw new RuntimeHttpError(400, "invalid listing query id", "invalid_query_id");
      if (!this.businessStore.getListingQuery({ owner: principalOwner(principal), sessionId, queryId })) {
        throw new RuntimeHttpError(404, "listing query not found", "listing_query_not_found");
      }
    }
  }

  async _listingRoute(request, response, principal, operation) {
    const sessionId = this._businessSession(request);
    let result;
    if (operation === "capability") result = { status: 200, body: this.listing.capability?.() || {} };
    else if (operation === "stores") result = this.listing.stores({ owner: principalOwner(principal), sessionId });
    else {
      const body = await readJson(request);
      if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
      if (operation === "product_search") result = this.listing.searchProduct({ owner: principalOwner(principal), sessionId, body });
      else if (operation === "product_type") result = this.listing.productType({ owner: principalOwner(principal), sessionId, body });
      else if (operation === "erp_evidence") result = this.listing.erpEvidence({ owner: principalOwner(principal), sessionId, body });
      else {
        this._assertListingQueryOwnership(body, principal, sessionId);
        result = this.listing.preview({ owner: principalOwner(principal), sessionId, body });
      }
    }
    writeJson(response, result.status || 200, result.body || result);
    return true;
  }

  _jobScope(principal) {
    return { owner: principalOwner(principal), tenantId: principalTenant(principal), admin: isAdmin(principal) };
  }

  _jobSession(body, principal) {
    const requested = String(body?.session_id || "").trim();
    if (!requested) return "";
    if (!SESSION_RE.test(requested)) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    const existing = this.store.getSession(requested);
    if (existing) this._assertAccess(requested, principal);
    return requested;
  }

  _assertJobAccess(run, principal) {
    if (!run || !jobScopeMatches(run, this._jobScope(principal))) {
      throw new RuntimeHttpError(404, "job not found", "job_not_found");
    }
    return run;
  }

  _assertAutomationAccess(definition, principal) {
    if (!definition || !automationScopeMatches(definition, this._jobScope(principal))) {
      throw new RuntimeHttpError(404, "automation not found", "automation_not_found");
    }
    return definition;
  }

  _jobIdFromPath(value, label = "job id") {
    let decoded;
    try { decoded = decodeURIComponent(String(value || "")); } catch { throw new RuntimeHttpError(400, `invalid ${label}`, "invalid_path"); }
    if (!/^[A-Za-z0-9_-]{1,160}$/.test(decoded)) throw new RuntimeHttpError(400, `invalid ${label}`, "invalid_path");
    return decoded;
  }

  _jobCreateOptions(body, principal, request) {
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    const sessionId = this._jobSession(body, principal);
    const kind = String(body.kind || "").trim();
    if (!kind) throw new RuntimeHttpError(422, "kind is required", "invalid_job_kind");
    const payload = safeJson(body.payload, {});
    const idempotencyKey = String(body.idempotency_key || request.headers["idempotency-key"] || "").trim();
    return {
      owner: principalOwner(principal),
      tenantId: principalTenant(principal),
      sessionId,
      kind,
      payload,
      trigger: typeof body.trigger === "string" ? body.trigger : String(body.trigger?.type || "manual"),
      idempotencyKey,
      maxAttempts: body.max_attempts,
      retriable: body.retriable === true,
      retryBackoffMs: body.retry_backoff_ms,
      timeoutMs: body.timeout_ms,
      parentRunId: body.parent_run_id,
    };
  }

  _terminalScope(principal) {
    return { owner: principalOwner(principal), tenantId: principalTenant(principal), admin: isAdmin(principal) };
  }

  _assertTerminalSession(session, principal) {
    if (!session || !terminalScopeMatches(session, this._terminalScope(principal))) {
      throw new RuntimeHttpError(404, "terminal session not found", "terminal_not_found");
    }
    return session;
  }

  _assertTerminalProcess(process, principal) {
    if (!process || !terminalScopeMatches(process, this._terminalScope(principal))) {
      throw new RuntimeHttpError(404, "process not found", "process_not_found");
    }
    return process;
  }

  async _terminalCollection(request, response, principal) {
    const scope = this._terminalScope(principal);
    if (request.method === "GET") {
      const url = new URL(request.url || "/v1/terminal/sessions", "http://ivyea-ops.local");
      const sessions = this.terminal.listSessions({ owner: scope.admin ? String(url.searchParams.get("owner") || "") : scope.owner, tenantId: scope.tenantId, limit: Number(url.searchParams.get("limit") || 100) });
      writeJson(response, 200, { ok: true, runtime: "node-native", fixture_only: true, sessions, owner_scoped: !scope.admin });
      return true;
    }
    if (request.method !== "POST") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET, POST" });
      return true;
    }
    const body = await readJson(request);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    const approvalRequired = body.approval_required === true;
    const created = this.terminal.createSession({
      owner: scope.owner,
      tenantId: scope.tenantId,
      sessionId: String(body.runtime_session_id || "").trim(),
      title: body.title,
      command: body.command || body.adapter || "fixture.echo",
      payload: safeJson(body.payload, {}),
      cwd: body.cwd || body.workdir || "fixture://workspace",
      env: body.env,
      approvalRequired,
      approved: approvalRequired ? body.approved === true : true,
      cols: body.cols,
      rows: body.rows,
      maxRuntimeMs: body.max_runtime_ms,
      maxOutputBytes: body.max_output_bytes,
      autoStart: body.auto_start !== false,
    });
    writeJson(response, 201, { ok: true, runtime: "node-native", fixture_only: true, session: created.session, process: created.process });
    return true;
  }

  async _terminalRoute(request, response, principal, id, suffix = "") {
    const sessionId = this._jobIdFromPath(id, "terminal session id");
    const session = this._assertTerminalSession(this.terminal.getSession(sessionId), principal);
    if (!suffix && request.method === "GET") {
      writeJson(response, 200, { ok: true, runtime: "node-native", fixture_only: true, session, process: session.process_id ? this.terminal.getProcess(session.process_id) : null, events: this.terminal.listEvents(session.id, { limit: 2_000 }) });
      return true;
    }
    if (suffix === "events" && request.method === "GET") {
      const url = new URL(request.url || "/v1/terminal/sessions", "http://ivyea-ops.local");
      if (!this.terminal.subscribe(session.id, response, { from: Number(url.searchParams.get("from") || 0), maxQueue: Number(url.searchParams.get("max_queue") || 256) })) throw new RuntimeHttpError(404, "terminal session not found", "terminal_not_found");
      return true;
    }
    if (suffix === "history" && request.method === "GET") {
      const url = new URL(request.url || "/v1/terminal/sessions", "http://ivyea-ops.local");
      const events = this.terminal.listEvents(session.id, { from: Number(url.searchParams.get("from") || 0), limit: Number(url.searchParams.get("limit") || 2_000) });
      writeJson(response, 200, { ok: true, runtime: "node-native", history: events, total: events.length });
      return true;
    }
    if (suffix === "process" && request.method === "GET") {
      writeJson(response, 200, { ok: true, runtime: "node-native", process: session.process_id ? this.terminal.getProcess(session.process_id) : null });
      return true;
    }
    if (suffix === "audit" && request.method === "GET") {
      writeJson(response, 200, { ok: true, runtime: "node-native", audit: this.terminal.auditLog({ sessionId: session.id, owner: session.owner, tenantId: session.tenant_id }) });
      return true;
    }
    if (request.method === "PATCH" && !suffix) {
      const body = await readJson(request);
      const updated = this.terminal.store.updateSession(session.id, { title: body.title });
      writeJson(response, 200, { ok: true, runtime: "node-native", session: updated });
      return true;
    }
    if (request.method === "DELETE" && !suffix) {
      const closed = this.terminal.closeSession(session.id, { reason: "api_delete", archived: true });
      writeJson(response, 200, { ok: true, runtime: "node-native", session: closed });
      return true;
    }
    if (request.method !== "POST") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET, PATCH, POST, DELETE" });
      return true;
    }
    const body = await readJson(request);
    if (suffix === "input") {
      const event = this.terminal.input(session.id, body.data ?? body.input ?? "");
      writeJson(response, 200, { ok: true, runtime: "node-native", event, session: this.terminal.getSession(session.id) });
      return true;
    }
    if (suffix === "resize") {
      const updated = this.terminal.resize(session.id, body.cols, body.rows);
      writeJson(response, 200, { ok: true, runtime: "node-native", session: updated });
      return true;
    }
    if (suffix === "approve") {
      const approved = body.approved !== false;
      const result = this.terminal.approve(session.id, approved);
      writeJson(response, approved ? 200 : 409, { ok: approved, runtime: "node-native", ...result });
      return true;
    }
    if (suffix === "close") {
      const closed = this.terminal.closeSession(session.id, { reason: String(body.reason || "api_close"), archived: body.archived === true });
      writeJson(response, 200, { ok: true, runtime: "node-native", session: closed });
      return true;
    }
    throw new RuntimeHttpError(404, "terminal route not found", "terminal_route_not_found");
  }

  async _processCollection(request, response, principal) {
    const scope = this._terminalScope(principal);
    if (request.method === "GET") {
      const processes = this.terminal.listProcesses({ owner: scope.admin ? "" : scope.owner, tenantId: scope.tenantId, limit: 500 });
      writeJson(response, 200, { ok: true, runtime: "node-native", fixture_only: true, processes, owner_scoped: !scope.admin });
      return true;
    }
    if (request.method !== "POST") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET, POST" });
      return true;
    }
    const body = await readJson(request);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    if (body.session_id) {
      const session = this._assertTerminalSession(this.terminal.getSession(this._jobIdFromPath(body.session_id, "terminal session id")), principal);
      const process = this.terminal.startProcess(session.process_id);
      writeJson(response, 202, { ok: true, runtime: "node-native", fixture_only: true, process, session: this.terminal.getSession(session.id) });
      return true;
    }
    const created = this.terminal.createSession({ owner: scope.owner, tenantId: scope.tenantId, title: body.title || "Fixture process", command: body.command || "fixture.echo", payload: safeJson(body.payload, {}), cwd: body.cwd || "fixture://workspace", approvalRequired: body.approval_required === true, approved: body.approved === true || body.approval_required !== true, maxRuntimeMs: body.max_runtime_ms, maxOutputBytes: body.max_output_bytes });
    writeJson(response, 202, { ok: true, runtime: "node-native", fixture_only: true, process: created.process, session: created.session });
    return true;
  }

  async _processRoute(request, response, principal, id, suffix = "") {
    const process = this._assertTerminalProcess(this.terminal.getProcess(this._jobIdFromPath(id, "process id")), principal);
    if (request.method === "GET" && !suffix) {
      writeJson(response, 200, { ok: true, runtime: "node-native", fixture_only: true, process, session: this.terminal.getSession(process.session_id) });
      return true;
    }
    if (request.method !== "POST") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET, POST" });
      return true;
    }
    if (suffix === "start") {
      writeJson(response, 202, { ok: true, runtime: "node-native", process: this.terminal.startProcess(process.id) });
      return true;
    }
    if (suffix === "stop" || suffix === "cancel") {
      writeJson(response, 200, { ok: true, runtime: "node-native", process: this.terminal.stop(process.id, { reason: "api_stop" }) });
      return true;
    }
    if (suffix === "kill") {
      writeJson(response, 200, { ok: true, runtime: "node-native", process: this.terminal.stop(process.id, { kill: true, reason: "api_kill" }) });
      return true;
    }
    if (suffix === "restart") {
      writeJson(response, 202, { ok: true, runtime: "node-native", restarted: this.terminal.restart(process.id) });
      return true;
    }
    throw new RuntimeHttpError(404, "process route not found", "process_route_not_found");
  }

  async _cliRoute(request, response) {
    const pathname = new URL(request.url || "/v1/cli/parse", "http://ivyea-ops.local").pathname;
    if (pathname !== "/v1/cli/parse") {
      writeJson(response, 503, unsupportedCapability("ivyea_cli", "Real IvyeaAgent/Hermes CLI PTY remains FastAPI sidecar-owned; Node only exposes the fixture parser"));
      return true;
    }
    if (request.method !== "POST") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "POST" });
      return true;
    }
    const body = await readJson(request);
    const source = body.events ?? body.stream ?? body.text ?? body.input ?? [];
    const events = parseCliEvents(source);
    writeJson(response, 200, { ok: true, runtime: "node-native", fixture_only: true, events, delegation: { real_cli: "fastapi_sidecar", status: "sidecar_required" } });
    return true;
  }

  async _jobsCollection(request, response, principal) {
    if (request.method === "GET") {
      const url = new URL(request.url || "/v1/jobs", "http://ivyea-ops.local");
      const scope = this._jobScope(principal);
      const runs = this.jobs.listRuns({
        owner: scope.admin ? String(url.searchParams.get("owner") || "") : scope.owner,
        tenantId: scope.tenantId,
        sessionId: String(url.searchParams.get("session_id") || ""),
        status: String(url.searchParams.get("status") || ""),
        limit: Number(url.searchParams.get("limit") || 100),
      });
      writeJson(response, 200, { ok: true, runtime: "node-native", runs, jobs: runs, owner_scoped: !scope.admin });
      return true;
    }
    if (request.method !== "POST") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET, POST" });
      return true;
    }
    const body = await readJson(request);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    if (body.automation_id) {
      const definition = this._assertAutomationAccess(this.jobs.getDefinition(this._jobIdFromPath(body.automation_id, "automation id")), principal);
      const created = this.jobs.triggerAutomation(definition.id, {
        trigger: typeof body.trigger === "string" ? body.trigger : String(body.trigger?.type || "manual"),
        payload: safeJson(body.payload, {}),
        idempotencyKey: String(body.idempotency_key || request.headers["idempotency-key"] || "").trim(),
      });
      writeJson(response, 202, { ok: true, runtime: "node-native", run: created.run, replayed: Boolean(created.replayed) });
      return true;
    }
    const created = this.jobs.createRun(this._jobCreateOptions(body, principal, request));
    writeJson(response, 202, { ok: true, runtime: "node-native", run: created.run, replayed: Boolean(created.replayed) });
    return true;
  }

  async _jobRoute(request, response, principal, id, suffix = "") {
    const runId = this._jobIdFromPath(id);
    const run = this._assertJobAccess(this.jobs.getRun(runId), principal);
    if (suffix === "events") {
      if (request.method !== "GET") throw new RuntimeHttpError(405, "Method Not Allowed", "method_not_allowed");
      const url = new URL(request.url || "/v1/jobs", "http://ivyea-ops.local");
      this.jobs.subscribe(runId, response, { from: Number(url.searchParams.get("from") || 0) });
      return true;
    }
    if (request.method === "GET" && !suffix) {
      writeJson(response, 200, { ok: true, runtime: "node-native", run, events: this.jobs.listEvents(runId, { limit: 2000 }) });
      return true;
    }
    if (request.method !== "POST") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET, POST" });
      return true;
    }
    if (suffix === "cancel") {
      const result = this.jobs.cancelRun(runId, "api_cancel");
      writeJson(response, 200, { ok: true, runtime: "node-native", run: result });
      return true;
    }
    if (suffix === "resume") {
      const result = this.jobs.resumeRun(runId);
      writeJson(response, 200, { ok: true, runtime: "node-native", run: result });
      return true;
    }
    throw new RuntimeHttpError(404, "job route not found", "job_route_not_found");
  }

  async _automationsCollection(request, response, principal) {
    const scope = this._jobScope(principal);
    if (request.method === "GET") {
      const definitions = this.jobs.listDefinitions({ owner: scope.admin ? "" : scope.owner, tenantId: scope.tenantId, limit: 500 });
      writeJson(response, 200, { ok: true, runtime: "node-native", automations: definitions, definitions });
      return true;
    }
    if (request.method !== "POST") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET, POST" });
      return true;
    }
    const body = await readJson(request);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    const kind = String(body.kind || "").trim();
    if (!kind) throw new RuntimeHttpError(422, "kind is required", "invalid_job_kind");
    const trigger = body.trigger || (body.cron ? { type: "cron", cron: body.cron } : { type: "manual" });
    const definition = this.jobs.createDefinition({
      owner: principalOwner(principal), tenantId: principalTenant(principal), sessionId: this._jobSession(body, principal),
      name: String(body.name || kind), kind, payload: safeJson(body.payload, {}), trigger, enabled: body.enabled !== false,
      concurrencyPolicy: body.concurrency_policy || body.concurrencyPolicy, maxConcurrent: body.max_concurrent || body.maxConcurrent,
      maxAttempts: body.max_attempts || body.maxAttempts, retriable: body.retriable === true,
      retryBackoffMs: body.retry_backoff_ms || body.retryBackoffMs, timeoutMs: body.timeout_ms || body.timeoutMs,
      retentionMs: body.retention_ms || body.retentionMs, idempotencyKey: body.idempotency_key,
      approvalRequired: body.approval_required === true, policy: safeJson(body.policy, {}),
    });
    writeJson(response, 201, { ok: true, runtime: "node-native", automation: definition, definition });
    return true;
  }

  async _automationRoute(request, response, principal, id, suffix = "") {
    const definitionId = this._jobIdFromPath(id, "automation id");
    const definition = this._assertAutomationAccess(this.jobs.getDefinition(definitionId), principal);
    if (request.method === "GET" && !suffix) {
      writeJson(response, 200, { ok: true, runtime: "node-native", automation: definition, definition, runs: this.jobs.listRuns({ definitionId, limit: 100 }) });
      return true;
    }
    if (request.method === "GET" && suffix === "runs") {
      writeJson(response, 200, { ok: true, runtime: "node-native", runs: this.jobs.listRuns({ definitionId, limit: 100 }) });
      return true;
    }
    if (request.method === "PATCH" && !suffix) {
      const body = await readJson(request);
      const updated = this.jobs.updateDefinition(definitionId, {
        name: body.name, payload: body.payload, trigger: body.trigger, enabled: body.enabled,
        status: body.status, concurrencyPolicy: body.concurrency_policy || body.concurrencyPolicy,
        maxConcurrent: body.max_concurrent || body.maxConcurrent, maxAttempts: body.max_attempts || body.maxAttempts,
        retriable: body.retriable, retryBackoffMs: body.retry_backoff_ms || body.retryBackoffMs,
        timeoutMs: body.timeout_ms || body.timeoutMs, retentionMs: body.retention_ms || body.retentionMs,
      });
      writeJson(response, 200, { ok: true, runtime: "node-native", automation: updated, definition: updated });
      return true;
    }
    if (request.method === "DELETE" && !suffix) {
      writeJson(response, 200, { ok: this.jobs.deleteDefinition(definitionId), runtime: "node-native" });
      return true;
    }
    if (request.method !== "POST") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET, PATCH, POST, DELETE" });
      return true;
    }
    if (["enable", "disable", "pause", "resume"].includes(suffix)) {
      const updated = suffix === "disable" || suffix === "pause" ? this.jobs.pauseAutomation(definitionId) : this.jobs.resumeAutomation(definitionId);
      writeJson(response, 200, { ok: true, runtime: "node-native", automation: updated, definition: updated });
      return true;
    }
    if (suffix === "run" || suffix === "trigger") {
      const body = await readJson(request);
      const created = this.jobs.triggerAutomation(definitionId, {
        trigger: typeof body?.trigger === "string" ? body.trigger : String(body?.trigger?.type || "manual"),
        payload: safeJson(body?.payload, {}),
        idempotencyKey: String(body?.idempotency_key || request.headers["idempotency-key"] || "").trim(),
      });
      writeJson(response, 202, { ok: true, runtime: "node-native", run: created.run, replayed: Boolean(created.replayed) });
      return true;
    }
    throw new RuntimeHttpError(404, "automation route not found", "automation_route_not_found");
  }

  _mediaSession(request, body = {}) {
    const url = new URL(request.url || "/v1/media", "http://ivyea-ops.local");
    const candidate = String(body?.session_id || body?.sessionId || url.searchParams.get("session_id") || requestSessionId(request) || "").trim();
    if (candidate && !SESSION_RE.test(candidate)) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    return candidate;
  }

  _mediaScope(request, principal, body = {}) {
    return mediaScope({ principal, sessionId: this._mediaSession(request, body) });
  }

  _sendMediaAttachment(response, rendered) {
    const bytes = Buffer.from(rendered.bytes || []);
    response.writeHead(200, {
      "cache-control": "no-store",
      "content-type": rendered.mime || "application/octet-stream",
      "content-length": bytes.length,
      "content-disposition": `attachment; filename="${String(rendered.filename || "download").replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 140) || "download"}"`,
      "x-content-type-options": "nosniff",
      "accept-ranges": "bytes",
    });
    response.end(bytes);
    return true;
  }

  _mediaProcessScope(request, principal, body = {}) {
    const headerSession = requestSessionId(request);
    const bodySession = String(body?.session_id || body?.sessionId || "").trim();
    if (headerSession && bodySession && headerSession !== bodySession) throw new RuntimeHttpError(403, "media process session mismatch", "media_process_session_forbidden");
    return this._mediaScope(request, principal, body);
  }

  _mediaProcessPayload(body, fileId) {
    const disallowed = ["path", "file_path", "local_path", "source_path", "url", "source_url", "command", "shell", "content", "content_base64", "data", "data_base64"];
    if (disallowed.some((key) => Object.hasOwn(body, key))) throw new RuntimeHttpError(422, "media processing accepts only a scoped opaque file_id", "opaque_file_id_required");
    const operation = String(body.operation || "inspect").trim().toLowerCase();
    if (operation !== "inspect") throw new RuntimeHttpError(422, "operation must be inspect", "invalid_media_operation");
    const delay = Number(body.delay_ms ?? body.processing_delay_ms ?? 0);
    if (!Number.isFinite(delay) || delay < 0 || delay > 10_000) throw new RuntimeHttpError(422, "delay_ms must be between 0 and 10000", "invalid_media_delay");
    return { file_id: fileId, operation, ...(delay > 0 ? { delay_ms: Math.round(delay) } : {}) };
  }

  async _createMediaProcessJob(request, response, principal, fileId = "") {
    const body = await readJson(request, MAX_MEDIA_REQUEST_BYTES);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    let id = String(fileId || body.file_id || body.fileId || "").trim();
    try { id = decodeURIComponent(id); } catch { throw new RuntimeHttpError(400, "invalid file id", "invalid_file_id"); }
    const scope = this._mediaProcessScope(request, principal, body);
    this.media.get(id, scope);
    const payload = this._mediaProcessPayload(body, id);
    const created = this.jobs.createRun({
      owner: scope.owner,
      tenantId: scope.tenantId,
      sessionId: scope.sessionId,
      kind: MEDIA_PROCESS_RUN_KIND,
      payload,
      trigger: "manual",
      idempotencyKey: String(body.idempotency_key || request.headers["idempotency-key"] || "").trim(),
      maxAttempts: body.max_attempts,
      retriable: body.retriable === true,
      retryBackoffMs: body.retry_backoff_ms,
      timeoutMs: body.timeout_ms,
    });
    writeJson(response, 202, {
      ok: true,
      runtime: "node-native",
      fixture_only: true,
      file_id: id,
      operation: payload.operation,
      result_archive_enabled: Boolean(this.resultFixtureEnabled),
      run: created.run,
      replayed: Boolean(created.replayed),
    });
    return true;
  }

  _assertMediaProcessJob(run, request, principal) {
    if (!run || String(run.kind) !== MEDIA_PROCESS_RUN_KIND) throw new RuntimeHttpError(404, "media process job not found", "media_process_job_not_found");
    const scope = this._mediaProcessScope(request, principal);
    if (!scope.admin && (String(run.owner) !== scope.owner || String(run.tenant_id || "") !== scope.tenantId || String(run.session_id || "") !== scope.sessionId)) {
      throw new RuntimeHttpError(404, "media process job not found", "media_process_job_not_found");
    }
    return run;
  }

  async _mediaProcessRoute(request, response, principal, path) {
    if (path === "/v1/media/process/jobs" && request.method === "GET") {
      const url = new URL(request.url || path, "http://ivyea-ops.local");
      const scope = this._mediaProcessScope(request, principal);
      const runs = this.jobs.listRuns({
        owner: scope.admin ? String(url.searchParams.get("owner") || "") : scope.owner,
        tenantId: scope.tenantId,
        sessionId: scope.sessionId,
        limit: Number(url.searchParams.get("limit") || 100),
      }).filter((run) => String(run.kind) === MEDIA_PROCESS_RUN_KIND);
      writeJson(response, 200, { ok: true, runtime: "node-native", fixture_only: true, runs, jobs: runs, owner_scoped: !scope.admin });
      return true;
    }
    if (path === "/v1/media/process/jobs" && request.method === "POST") return this._createMediaProcessJob(request, response, principal);
    const jobMatch = path.match(/^\/v1\/media\/process\/jobs\/([^/]+)(?:\/(events|cancel|resume))?$/);
    if (!jobMatch) return false;
    const run = this._assertMediaProcessJob(this.jobs.getRun(this._jobIdFromPath(jobMatch[1], "media process job id")), request, principal);
    return this._jobRoute(request, response, principal, run.id, jobMatch[2] || "");
  }

  async _mediaRoute(request, response, principal, path) {
    const processHandled = await this._mediaProcessRoute(request, response, principal, path);
    if (processHandled) return true;
    if (path === "/v1/media/capabilities" && request.method === "GET") {
      writeJson(response, 200, { ok: true, ...this.media.capabilities(), exports: this.media.exportFormats() });
      return true;
    }
    if (path === "/v1/media/files" && request.method === "GET") {
      const url = new URL(request.url || path, "http://ivyea-ops.local");
      const scope = this._mediaScope(request, principal);
      writeJson(response, 200, { ok: true, runtime: "node-native", files: this.media.list(scope, Number(url.searchParams.get("limit") || 100)), owner_scoped: !scope.admin });
      return true;
    }
    if ((path === "/v1/media/files" || path === "/v1/media/upload") && request.method === "POST") {
      const raw = await readRawBody(request, MAX_MEDIA_REQUEST_BYTES);
      const parsed = parseMediaUpload(raw, request.headers["content-type"] || "", request.headers);
      const scope = this._mediaScope(request, principal, parsed.fields);
      const uploaded = this.media.upload({ owner: scope.owner, tenantId: scope.tenantId, sessionId: scope.sessionId, filename: parsed.filename, mimeType: parsed.mimeType, bytes: parsed.bytes, fields: parsed.fields });
      writeJson(response, uploaded.replayed ? 200 : 201, { ok: true, runtime: "node-native", ...uploaded, fixture_only: true });
      return true;
    }
    if (path === "/v1/media/cleanup" && request.method === "POST") {
      const body = await readJson(request, MAX_MEDIA_REQUEST_BYTES);
      const scope = this._mediaScope(request, principal, body);
      writeJson(response, 200, this.media.cleanup({ ...scope, before: body.before || undefined, all: body.all === true }));
      return true;
    }
    if (path === "/v1/media/video" || path.startsWith("/v1/media/video/")) {
      if (request.method === "POST") await readRawBody(request, MAX_MEDIA_REQUEST_BYTES);
      writeJson(response, 501, unsupportedCapability("media_video", "Video upload, ffmpeg digest, frame extraction and transcript generation remain FastAPI sidecar-owned"));
      return true;
    }
    const processFileMatch = path.match(/^\/v1\/media\/files\/([^/]+)\/process$/);
    if (processFileMatch) {
      if (request.method !== "POST") {
        writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "POST" });
        return true;
      }
      return this._createMediaProcessJob(request, response, principal, processFileMatch[1]);
    }
    const fileMatch = path.match(/^\/v1\/media\/files\/([^/]+)(?:\/(download|read|status))?$/);
    if (fileMatch) {
      let id;
      try { id = decodeURIComponent(fileMatch[1]); } catch { throw new RuntimeHttpError(400, "invalid file id", "invalid_file_id"); }
      const scope = this._mediaScope(request, principal);
      if (request.method === "GET" && !fileMatch[2]) { writeJson(response, 200, { ok: true, runtime: "node-native", file: this.media.get(id, scope) }); return true; }
      if (request.method === "GET" && fileMatch[2] === "status") { writeJson(response, 200, this.media.status(id, scope)); return true; }
      if (request.method === "GET" && fileMatch[2] === "read") {
        const result = this.media.read(id, scope);
        const { bytes: _bytes, ...body } = result;
        writeJson(response, 200, { ok: true, runtime: "node-native", ...body, raw_available: Boolean(_bytes) });
        return true;
      }
      if (request.method === "GET" && fileMatch[2] === "download") return this.media.stream(id, scope, request, response);
      if (request.method === "DELETE" && !fileMatch[2]) { writeJson(response, 200, this.media.delete(id, scope)); return true; }
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET, DELETE" });
      return true;
    }
    return false;
  }

  async _exportsRoute(request, response, principal, path) {
    if ((path === "/v1/exports/capabilities" || path === "/v1/exports/formats") && request.method === "GET") {
      writeJson(response, 200, { ok: true, runtime: "node-native", ...this.media.exportFormats(), media: this.media.capabilities() });
      return true;
    }
    if (path === "/v1/exports" && request.method === "POST") {
      const body = await readJson(request, MAX_MEDIA_REQUEST_BYTES);
      if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
      const rendered = this.media.renderExport(body);
      this.mcp.audit?.({ principal, action: "export.render", status: "ok", detail: { format: rendered.extension, rows: rendered.total_rows, page: rendered.page } });
      return this._sendMediaAttachment(response, rendered);
    }
    if (path === "/v1/exports/jobs" && request.method === "POST") {
      const body = await readJson(request, MAX_MEDIA_REQUEST_BYTES);
      if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
      const payload = isPlainObject(body.payload) ? body.payload : body;
      const scope = this._mediaScope(request, principal, body);
      const created = this.jobs.createRun({
        owner: scope.owner, tenantId: scope.tenantId, sessionId: scope.sessionId, kind: "export.native",
        payload: safeJson(payload, {}), trigger: "manual", idempotencyKey: String(body.idempotency_key || request.headers["idempotency-key"] || "").trim(),
        timeoutMs: body.timeout_ms,
      });
      writeJson(response, 202, { ok: true, runtime: "node-native", run: created.run, replayed: Boolean(created.replayed), fixture_only: true });
      return true;
    }
    const jobMatch = path.match(/^\/v1\/exports\/jobs\/([^/]+)(?:\/(events|cancel|resume))?$/);
    if (jobMatch) return this._jobRoute(request, response, principal, jobMatch[1], jobMatch[2] || "");
    const artifactMatch = path.match(/^\/v1\/exports\/artifacts\/([^/]+)(?:\/(download))?$/);
    if (artifactMatch) {
      const scope = this._mediaScope(request, principal);
      let id;
      try { id = decodeURIComponent(artifactMatch[1]); } catch { throw new RuntimeHttpError(400, "invalid artifact id", "invalid_file_id"); }
      if (request.method === "GET" && artifactMatch[2] === "download") return this.media.stream(id, scope, request, response);
      if (request.method === "GET" && !artifactMatch[2]) { writeJson(response, 200, { ok: true, runtime: "node-native", artifact: this.media.get(id, scope) }); return true; }
      if (request.method === "DELETE" && !artifactMatch[2]) { writeJson(response, 200, this.media.delete(id, scope)); return true; }
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET, DELETE" });
      return true;
    }
    return false;
  }

  async _desktopRoute(request, response, path) {
    const route = desktopRoute(path);
    if (!route) return false;
    if (route.suffix === "capabilities" && request.method === "GET") { writeJson(response, 200, this.desktop.capabilities()); return true; }
    if (route.suffix === "status" && request.method === "GET") { writeJson(response, 200, this.desktop.status()); return true; }
    if (route.suffix === "plan" && (request.method === "GET" || request.method === "POST")) {
      const body = request.method === "POST" ? await readJson(request, MAX_MEDIA_REQUEST_BYTES) : {};
      const url = new URL(request.url || path, "http://ivyea-ops.local");
      writeJson(response, 501, this.desktop.plan(body.action || url.searchParams.get("action") || "status", body.details || {}));
      return true;
    }
    writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: route.suffix === "plan" ? "GET, POST" : "GET" });
    return true;
  }

  async _delegatedReportRoute(request, response, principal, pathname) {
    if (request.method !== "POST") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "POST" });
      return true;
    }
    const body = await readJson(request);
    if (!isPlainObject(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    const prefix = pathname.startsWith("/v1/insight") ? "insight" : "report";
    const rawKind = String(body.kind || "job").trim();
    const kind = rawKind.startsWith(`${prefix}.`) ? rawKind : `${prefix}.${rawKind}`;
    const created = this.jobs.createRun({ owner: principalOwner(principal), tenantId: principalTenant(principal), sessionId: this._jobSession(body, principal), kind, payload: safeJson(body.params || body.payload, {}), trigger: "manual", idempotencyKey: String(body.idempotency_key || request.headers["idempotency-key"] || "") });
    writeJson(response, 202, { ok: true, runtime: "node-native", run: created.run, replayed: Boolean(created.replayed), delegation: { status: "sidecar_required", boundary: "fastapi_sidecar", data_gap: true } });
    return true;
  }

  async handle(request, response, pathname) {
    if (!pathname.startsWith("/v1/")) return false;
    try {
      if (pathname === "/v1/health") return this._health(request, response);
      if (pathname === "/v1/sellersprite-browser/ingest") return await this._sellerSpriteIngest(request, response);
      if (pathname === "/v1/business/capabilities") {
        const principal = this._principal(request);
        return this._businessCapabilities(request, response, principal);
      }
      if (await this.handleInsightFixtureRoute(request, response, pathname)) return true;
      if (await this.handlePhase23FixtureRoute(request, response, pathname)) return true;
      if (await this.handleResultArchiveRoute(request, response, pathname)) return true;
      const businessRoute = businessReadonlyRoute(pathname);
      if (businessRoute) {
        const principal = this._principal(request);
        if (request.method !== businessRoute.method) {
          writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed" }, { allow: businessRoute.method });
          return true;
        }
        return await this._businessReadonlyRoute(request, response, principal, businessRoute);
      }
      const blocked = blockedBusinessRoute(pathname, request.method);
      if (blocked) {
        writeJson(response, blocked.status, {
          ok: false,
          error: blocked.code,
          detail: blocked.detail,
          boundary: blocked.boundary,
          runtime: "node-native",
        });
        return true;
      }
      const principal = this._principal(request);
      // Apply the same CSRF/origin policy to every authenticated unsafe /v1
      // mutation, including native knowledge and memory writes.
      if (["POST", "PUT", "PATCH", "DELETE"].includes(String(request.method || "").toUpperCase())) this.authService?.ensureOrigin(request);
      if (this.compat && await this.compat.handle({ request, response, pathname, principal })) return true;
      if (pathname === "/v1/console/agent" && request.method === "GET") return this._consoleAgent(request, response, principal);
      if (pathname === "/v1/console/sessions" && request.method === "GET") return this._consoleSessionList(request, response, principal);
      if (pathname === "/v1/console/sessions" && request.method === "POST") return await this._consoleCreateSession(request, response, principal);
      if (pathname === "/v1/console/sessions/import" && request.method === "POST") return await this._consoleImport(request, response, principal);
      if (pathname === "/v1/console/approvals/pending" && request.method === "GET") {
        writeJson(response, 200, {
          ok: true, approvals: this._consoleApprovals(principal, "", { pendingOnly: true }), runtime: "node-native", source: "node_fixture",
          provenance: { runtime: "node-native", source: "runtime_store", fixture_only: true, external_transport: false },
          data_gap: "FastAPI IvyeaAgent approval index is not read by Node",
        });
        return true;
      }
      const consoleSessionMatch = pathname.match(/^\/v1\/console\/sessions\/([^/]+)(?:\/(approvals))?$/);
      if (consoleSessionMatch) {
        let sessionId;
        try { sessionId = decodeURIComponent(consoleSessionMatch[1]); } catch { throw new RuntimeHttpError(400, "invalid session_id", "invalid_session_id"); }
        if (consoleSessionMatch[2] === "approvals" && request.method === "GET") {
          writeJson(response, 200, {
            ok: true, approvals: this._consoleApprovals(principal, sessionId), runtime: "node-native", source: "node_fixture",
            provenance: { runtime: "node-native", source: "runtime_store", fixture_only: true, external_transport: false },
          });
          return true;
        }
        if (!consoleSessionMatch[2] && request.method === "PATCH") return await this._consolePatch(request, response, principal, sessionId);
        if (!consoleSessionMatch[2] && request.method === "DELETE") return this._consoleDelete(request, response, principal, sessionId);
      }
      if (pathname === "/v1/console/presets" && request.method === "GET") return this._consolePresetList(response, principal);
      if (pathname === "/v1/console/presets" && request.method === "POST") return await this._consolePresetSave(request, response, principal);
      const consolePresetMatch = pathname.match(/^\/v1\/console\/presets\/([^/]+)$/);
      if (consolePresetMatch && request.method === "DELETE") {
        let name;
        try { name = decodeURIComponent(consolePresetMatch[1]); } catch { throw new RuntimeHttpError(400, "invalid preset name", "invalid_name"); }
        if (/[\\/]/.test(name)) throw new RuntimeHttpError(422, "invalid preset name", "invalid_name");
        return this._consolePresetDelete(request, response, principal, name);
      }
      if (await this._desktopRoute(request, response, pathname)) return true;
      if (pathname.startsWith("/v1/media/")) {
        const handled = await this._mediaRoute(request, response, principal, pathname);
        if (handled) return true;
      }
      if (pathname.startsWith("/v1/exports")) {
        const handled = await this._exportsRoute(request, response, principal, pathname);
        if (handled) return true;
      }
      if (pathname === "/v1/terminal/sessions" || pathname === "/v1/terminal/live/sessions") return await this._terminalCollection(request, response, principal);
      const terminalMatch = pathname.match(/^\/v1\/terminal\/(?:live\/)?sessions\/([^/]+)(?:\/(events|history|process|audit|input|resize|approve|close))?$/);
      if (terminalMatch) return await this._terminalRoute(request, response, principal, terminalMatch[1], terminalMatch[2] || "");
      if (pathname === "/v1/processes") return await this._processCollection(request, response, principal);
      const processMatch = pathname.match(/^\/v1\/processes\/([^/]+)(?:\/(start|stop|cancel|kill|restart))?$/);
      if (processMatch) return await this._processRoute(request, response, principal, processMatch[1], processMatch[2] || "");
      if (pathname === "/v1/cli/parse" || pathname === "/v1/cli/sessions" || pathname.startsWith("/v1/agent-cli")) return await this._cliRoute(request, response);
      if (pathname === "/v1/jobs") return await this._jobsCollection(request, response, principal);
      const jobMatch = pathname.match(/^\/v1\/jobs\/([^/]+)(?:\/(events|cancel|resume))?$/);
      if (jobMatch) return await this._jobRoute(request, response, principal, jobMatch[1], jobMatch[2] || "");
      if (pathname === "/v1/automations") return await this._automationsCollection(request, response, principal);
      const automationMatch = pathname.match(/^\/v1\/automations\/([^/]+)(?:\/(runs|run|trigger|enable|disable|pause|resume))?$/);
      if (automationMatch) return await this._automationRoute(request, response, principal, automationMatch[1], automationMatch[2] || "");
      if (pathname === "/v1/reports" || pathname === "/v1/insight/jobs") return await this._delegatedReportRoute(request, response, principal, pathname);
      if (pathname === "/v1/model/providers") return this._modelProviders(request, response);
      if (pathname === "/v1/model/status" || pathname === "/v1/model/health") return this._modelStatus(request, response);
      if (pathname === "/v1/model/configure") return await this._modelConfigure(request, response, principal);
      const modelMatch = pathname.match(/^\/v1\/model\/providers\/([^/]+)\/models$/);
      if (modelMatch) return this._modelModels(request, response, modelMatch[1]);
      const businessMethod = pathname === "/v1/sellersprite-browser/status" ? "GET"
        : pathname === "/v1/sellersprite-browser/pair" ? "POST"
          : pathname === "/v1/sellersprite-browser/upload" ? "POST"
            : pathname === "/v1/sellersprite-browser/imports" ? "GET"
              : /^\/v1\/sellersprite-browser\/imports\/[^/]+$/.test(pathname) ? "GET"
                : /^\/v1\/sellersprite-browser\/pair\/[^/]+\/revoke$/.test(pathname) ? "POST"
                  : pathname === "/v1/listing/publish/capability" || pathname === "/v1/listing/publish/stores" ? "GET"
                    : ["/v1/listing/publish/products/search", "/v1/listing/publish/product-type", "/v1/listing/publish/erp-evidence", "/v1/listing/publish/preview"].includes(pathname) ? "POST" : "";
      if (businessMethod && request.method !== businessMethod) {
        writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed" }, { allow: businessMethod });
        return true;
      }
      if (pathname === "/v1/sellersprite-browser/status") return this._sellerSpriteStatus(request, response, principal);
      if (pathname === "/v1/sellersprite-browser/pair" && request.method === "POST") return await this._sellerSpritePair(request, response, principal);
      if (pathname === "/v1/sellersprite-browser/upload" && request.method === "POST") return await this._sellerSpriteUpload(request, response, principal);
      if (pathname === "/v1/sellersprite-browser/imports" && request.method === "GET") return await this._sellerSpriteImports(request, response, principal);
      const importMatch = pathname.match(/^\/v1\/sellersprite-browser\/imports\/([^/]+)$/);
      if (importMatch && request.method === "GET") return await this._sellerSpriteImports(request, response, principal, importMatch[1]);
      const revokeMatch = pathname.match(/^\/v1\/sellersprite-browser\/pair\/([^/]+)\/revoke$/);
      if (revokeMatch && request.method === "POST") return await this._sellerSpriteRevoke(request, response, principal, revokeMatch[1]);
      if (pathname === "/v1/listing/publish/capability" && request.method === "GET") return await this._listingRoute(request, response, principal, "capability");
      if (pathname === "/v1/listing/publish/products/search" && request.method === "POST") return await this._listingRoute(request, response, principal, "product_search");
      if (pathname === "/v1/listing/publish/product-type" && request.method === "POST") return await this._listingRoute(request, response, principal, "product_type");
      if (pathname === "/v1/listing/publish/erp-evidence" && request.method === "POST") return await this._listingRoute(request, response, principal, "erp_evidence");
      if (pathname === "/v1/listing/publish/stores" && request.method === "GET") return await this._listingRoute(request, response, principal, "stores");
      if (pathname === "/v1/listing/publish/preview" && request.method === "POST") return await this._listingRoute(request, response, principal, "preview");
      if (pathname === "/v1/retrieval/status" && request.method === "GET") return this._retrievalStatus(request, response, principal);
      if (pathname === "/v1/retrieval/embeddings" && request.method === "GET") return this._retrievalEmbeddings(request, response, principal);
      if (pathname === "/v1/retrieval/search" && request.method === "GET") return this._retrievalSearch(request, response, principal);
      if (pathname === "/v1/retrieval/sync" && request.method === "POST") {
        this._requireAdmin(principal);
        const body = await readJson(request);
        writeJson(response, 200, this.nativeKnowledge.reindex({ ...body, owner: principalOwner(principal), tenantId: principalTenant(principal), actor: principalOwner(principal) }));
        return true;
      }
      if (pathname === "/v1/knowledge/search" && request.method === "GET") return this._knowledgeSearch(request, response, principal);
      if (pathname === "/v1/knowledge/files" && request.method === "GET") return this._knowledgeFiles(request, response, principal);
      if (pathname === "/v1/knowledge/file" && request.method === "GET") return this._knowledgeFile(request, response, principal);
      if (pathname === "/v1/knowledge/file" && request.method === "DELETE") return await this._knowledgeDeleteFile(request, response, principal);
      if (pathname === "/v1/knowledge/cards" && request.method === "GET") return this._knowledgeCards(request, response, principal);
      if (pathname === "/v1/knowledge/update/draft" && request.method === "POST") return await this._knowledgeUpdate(request, response, principal, true);
      if (pathname === "/v1/knowledge/update/apply" && request.method === "POST") return await this._knowledgeUpdate(request, response, principal, false);
      if (pathname === "/v1/knowledge/upload" && request.method === "POST") return await this._knowledgeUpload(request, response, principal);
      if (pathname === "/v1/knowledge/uploads" && request.method === "GET") {
        const url = new URL(request.url || "/", "http://ivyea-ops.local");
        writeJson(response, 200, { ok: true, uploads: this.nativeKnowledge.listUploads({ owner: principalOwner(principal), tenantId: principalTenant(principal), limit: url.searchParams.get("limit") || 50 }), capability: NATIVE_RETRIEVAL_CAPABILITY });
        return true;
      }
      if (pathname === "/v1/knowledge/uploads/apply" && request.method === "POST") return await this._knowledgeUploadApply(request, response, principal);
      if (pathname === "/v1/knowledge/import-directory" && request.method === "POST") return await this._knowledgeImportDirectory(request, response, principal);
      if (pathname === "/v1/knowledge/governance" && request.method === "GET") return this._knowledgeGovernance(request, response, principal);
      if (pathname === "/v1/knowledge/changes" && request.method === "GET") return this._knowledgeChanges(request, response);
      if (pathname === "/v1/knowledge/reviews" && request.method === "GET") return this._knowledgeReviews(request, response);
      if (pathname === "/v1/knowledge/changes/review" && request.method === "POST") return await this._knowledgeReview(request, response, principal);
      if (pathname === "/v1/knowledge/versions/rollback" && request.method === "POST") return await this._knowledgeRollback(request, response, principal);
      if (pathname === "/v1/knowledge/versions" && request.method === "GET") return this._knowledgeVersions(request, response);
      const knowledgeCardMatch = pathname.match(/^\/v1\/knowledge\/cards\/(.+)$/);
      if (knowledgeCardMatch && request.method === "GET") return this._knowledgeCard(request, response, knowledgeCardMatch[1]);
      if (pathname.startsWith("/v1/knowledge/")) {
        writeJson(response, 501, unsupportedCapability("knowledge_sidecar", "This knowledge capability remains on the FastAPI sidecar; Node parser, deterministic index and local governance are explicit above"));
        return true;
      }
      if (pathname === "/v1/memory/list" && request.method === "GET") return this._memoryList(request, response, principal);
      if (pathname === "/v1/memory/get" && request.method === "GET") return this._memoryGet(request, response, principal);
      if (pathname === "/v1/memory/history" && request.method === "GET") return this._memoryHistory(request, response, principal);
      if (pathname === "/v1/memory/pending" && request.method === "GET") return this._memoryPending(request, response, principal);
      if (pathname === "/v1/memory/stats" && request.method === "GET") return this._memoryStats(request, response, principal);
      if (pathname === "/v1/memory/episodes" && request.method === "GET") return this._memoryEpisodes(request, response, principal);
      if (pathname === "/v1/memory/core" && request.method === "GET") return this._memoryCore(request, response, principal);
      if (pathname === "/v1/memory/write" && request.method === "POST") return await this._memoryWrite(request, response, principal);
      if (pathname === "/v1/memory/confirm" && request.method === "POST") return await this._memoryDecision(request, response, principal, "confirm");
      if (pathname === "/v1/memory/reject" && request.method === "POST") return await this._memoryDecision(request, response, principal, "reject");
      if (pathname === "/v1/memory/irrelevant" && request.method === "POST") return await this._memoryDecision(request, response, principal, "irrelevant");
      if (pathname === "/v1/memory/core" && request.method === "POST") return await this._memoryCoreWrite(request, response, principal);
      if (pathname === "/v1/memory/reflect" && request.method === "POST") return await this._memoryReflect(request, response, principal);
      if (pathname === "/v1/memory/prune" && request.method === "POST") return await this._memoryPrune(request, response, principal);
      if (pathname.startsWith("/v1/memory/")) {
        writeJson(response, 501, unsupportedCapability("memory_sidecar", "This memory capability remains on the FastAPI sidecar"));
        return true;
      }
      if (pathname === "/v1/chat" && request.method === "POST") return await this._chat(request, response, principal);
      if (pathname === "/v1/chat/stream" && request.method === "POST") return await this._chatStream(request, response, principal);
      if (pathname === "/v1/chat/sessions" && request.method === "GET") return this._sessions(request, response, principal);
      if (pathname === "/v1/chat/sessions" && request.method === "POST") return await this._createSession(request, response, principal);
      if (pathname === "/v1/chat/sessions/import" && request.method === "POST") return await this._importSession(request, response, principal);
      if (pathname === "/v1/chat/rewind" && request.method === "POST") return await this._rewind(request, response, principal);
      if (pathname === "/v1/chat/branch" && request.method === "POST") return await this._branch(request, response, principal);
      if (pathname === "/v1/chat/live-sessions" && request.method === "GET") return this._liveSessions(request, response, principal);
      if (pathname === "/v1/chat/permissions/pending" && request.method === "GET") return this._pending(request, response, principal, "permission");
      if (pathname === "/v1/chat/questions/pending" && request.method === "GET") return this._pending(request, response, principal, "question");
      if (pathname === "/v1/chat/permission" && request.method === "POST") return await this._permission(request, response, principal);
      if (pathname === "/v1/chat/question" && request.method === "POST") return await this._question(request, response, principal);
      if (pathname === "/v1/chat/cancel" && request.method === "POST") return await this._cancel(request, response, principal);
      if (pathname === "/v1/chat/inject" && request.method === "POST") return await this._inject(request, response, principal);
      if (pathname === "/v1/chat/resume" && request.method === "POST") return await this._resume(request, response, principal);
      if (pathname === "/v1/mcp/rpc" && request.method === "POST") return await this._mcpRpc(request, response, principal);
      if (pathname === "/v1/mcp/tools" && request.method === "GET") return this._mcpList(request, response, principal);
      if (pathname === "/v1/mcp/tools/call" && request.method === "POST") return await this._mcpCall(request, response, principal);
      if (pathname === "/v1/tools" && request.method === "GET") return this._mcpList(request, response, principal);
      if (pathname === "/v1/tools/call" && request.method === "POST") return await this._mcpCall(request, response, principal);

      const sessionMatch = pathname.match(/^\/v1\/chat\/sessions\/([^/]+)(?:\/(live|checkpoint|branch))?$/);
      if (sessionMatch) {
        const sessionId = decodeURIComponent(sessionMatch[1]);
        const suffix = sessionMatch[2] || "";
        if (!suffix && request.method === "GET") return this._session(request, response, principal, sessionId);
        if (!suffix && request.method === "DELETE") return this._deleteSession(request, response, principal, sessionId);
        if (suffix === "live" && request.method === "GET") return this._live(request, response, principal, sessionId);
        if (suffix === "checkpoint" && request.method === "GET") return this._checkpoint(request, response, principal, sessionId);
        if (suffix === "checkpoint" && request.method === "POST") return await this._checkpointWrite(request, response, principal, sessionId);
        if (suffix === "branch" && request.method === "POST") return await this._branch(request, response, principal, sessionId);
      }
      writeJson(response, 404, { detail: "Node runtime route not found", runtime: "node-native" });
      return true;
    } catch (error) {
      const status = error instanceof AuthError ? error.status
        : error instanceof RuntimeHttpError ? error.status
          : error instanceof CompatibilityError ? error.status
            : error instanceof SearchConfigError ? error.status
              : error instanceof ModelConfigError ? error.status
              : error instanceof BackgroundJobStoreError ? (error.status >= 400 && error.status < 600 ? error.status : 503)
                : error instanceof ProviderError ? (error.status >= 400 && error.status < 600 ? error.status : 502)
                  : error instanceof BusinessReadonlyError ? error.status
                    : error instanceof MediaExportError ? (error.status >= 400 && error.status < 600 ? error.status : 503)
                    : error instanceof RuntimeMcpError ? error.status
                      : error instanceof NativeKnowledgeError ? error.status || 422
                        : error instanceof KnowledgeStoreError ? error.status || 503
                          : error instanceof BusinessStoreError || error instanceof SellerSpriteError ? error.status || 503
                            : error instanceof RuntimeStoreError ? 503
              : error instanceof TerminalError ? (error.status >= 400 && error.status < 600 ? error.status : 503) : 500;
      const detail = error instanceof AuthError || error instanceof RuntimeHttpError || error instanceof CompatibilityError || error instanceof SearchConfigError || error instanceof ModelConfigError || error instanceof BackgroundJobStoreError || error instanceof TerminalError || error instanceof BusinessReadonlyError || error instanceof MediaExportError || error instanceof RuntimeMcpError || error instanceof NativeKnowledgeError || error instanceof KnowledgeStoreError || error instanceof BusinessStoreError || error instanceof SellerSpriteError
        ? error.detail || error.message
        : error instanceof ProviderError
          ? "Node runtime provider request failed"
          : error instanceof BusinessStoreError || error instanceof BusinessStoreCorruptionError || error instanceof BusinessStoreSchemaError
            ? "Node business store is unavailable"
            : error instanceof RuntimeStoreError
              ? "Node runtime durable store is unavailable"
              : "Node runtime request failed";
      if (!response.headersSent) writeJson(response, status, { detail, error: error.code || undefined, runtime: "node-native" });
      else response.destroy(error);
      return true;
    }
  }

  handleUpgrade(request, socket, head) {
    const pathname = new URL(request.url || "/", "http://ivyea-ops.local").pathname;
    const match = pathname.match(/^\/v1\/terminal\/(?:live\/)?sessions\/([^/]+)\/ws$/);
    if (!match) return false;
    let principal;
    try {
      principal = this._principal(request);
      this.authService?.ensureOrigin?.(request, { allMethods: true });
      const session = this._assertTerminalSession(this.terminal.getSession(this._jobIdFromPath(match[1], "terminal session id")), principal);
      const url = new URL(request.url || pathname, "http://ivyea-ops.local");
      return this.terminal.handleWebSocket(request, socket, head, session.id, { from: Number(url.searchParams.get("from") || 0) });
    } catch (error) {
      if (error instanceof AuthError) rejectWebSocketUpgrade(socket, error.status || 401, error.detail || "not authenticated");
      else if (error instanceof RuntimeHttpError || error instanceof TerminalError) rejectWebSocketUpgrade(socket, error.status || 404, error.detail || "terminal websocket unavailable");
      else rejectWebSocketUpgrade(socket, 503, "terminal websocket unavailable");
      return true;
    }
  }

  _health(request, response) {
    if (request.method !== "GET" && request.method !== "HEAD") {
      response.setHeader("allow", "GET, HEAD");
      writeJson(response, 405, { detail: "Method Not Allowed" });
      return true;
    }
    const body = JSON.stringify(this.health());
    response.writeHead(200, { "cache-control": "no-store", "content-type": "application/json; charset=utf-8", "content-length": Buffer.byteLength(body) });
    if (request.method === "HEAD") response.end(); else response.end(body);
    return true;
  }

  _modelProviders(request, response) {
    if (request.method !== "GET") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET" });
      return true;
    }
    writeJson(response, 200, modelProviderCatalog({ provider: this.provider }));
    return true;
  }

  _modelModels(request, response, providerId) {
    if (request.method !== "GET") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET" });
      return true;
    }
    const result = modelProviderModels(decodeURIComponent(providerId), { provider: this.provider });
    writeJson(response, result.status, result.body);
    return true;
  }

  _modelStatus(request, response) {
    if (request.method !== "GET") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "GET" });
      return true;
    }
    writeJson(response, 200, {
      ok: true,
      runtime: "node-native",
      active: publicConfiguredModel(this.provider),
      boundary: "node-native_transport",
      sidecar_required: true,
    });
    return true;
  }

  async _modelConfigure(request, response, principal) {
    if (request.method !== "POST") {
      writeJson(response, 405, { detail: "Method Not Allowed", error: "method_not_allowed", runtime: "node-native" }, { allow: "POST" });
      return true;
    }
    this.authService?.ensureOrigin(request);
    this._requireAdmin(principal);
    const body = await readJson(request);
    const normalized = normalizeModelConfiguration(body);
    const owner = principalOwner(principal);
    const idempotencyKey = String(body?.idempotency_key || request.headers["idempotency-key"] || "").trim();
    const result = await this.effectService.saveSettingsAndApply({
      settings: normalized.settings,
      actions: ["ivyea_agent.sync_model"],
      owner,
      idempotencyKey,
      expectedVersion: body?.expected_version,
      source: "model_configure",
    });
    this.settings = {
      ...(this.settings && typeof this.settings === "object" && !Array.isArray(this.settings) ? this.settings : {}),
      ...normalized.settings,
    };
    if (this.ownsProvider) {
      this.provider = createProvider({ dataDir: this.dataDir, fetchImpl: this.fetchImpl, env: this.providerEnv, settings: this.settings });
    }
    writeJson(response, 200, {
      ok: true,
      runtime: "node-native",
      settings_saved: true,
      version: result.version,
      replayed: Boolean(result.replayed),
      model: publicConfiguredModel(this.provider),
      requested: normalized.public,
      side_effects: result.sideEffects,
      delegation: {
        action: "ivyea_agent.sync_model",
        status: result.sideEffects?.status || "sidecar_required",
        boundary: result.sideEffects?.status === "completed" ? "node_fixture" : "fastapi_sidecar",
      },
    });
    return true;
  }

  async _chat(request, response, principal) {
    const body = await readJson(request);
    this._validateChat(body);
    body.origin = requestMcpOrigin(request);
    const session = this._createOrGetSession(body, principal);
    const health = publicProviderHealth(this.provider);
    if (!health.available) { writeJson(response, 503, { ok: false, error: health.reason || "provider_unavailable", detail: "Node runtime provider is unavailable", runtime: "node-native" }); return true; }
    const { promise } = this._startTurn({ session, principal, body, stream: false });
    const result = await promise;
    if (!result.ok) writeJson(response, result.cancelled ? 200 : result.status || 502, { ...result, runtime: "node-native" });
    else writeJson(response, 200, result);
    return true;
  }

  async _chatStream(request, response, principal) {
    const body = await readJson(request);
    this._validateChat(body);
    body.origin = requestMcpOrigin(request);
    const session = this._createOrGetSession(body, principal);
    const health = publicProviderHealth(this.provider);
    if (!health.available) { writeJson(response, 503, { ok: false, error: health.reason || "provider_unavailable", detail: "Node runtime provider is unavailable", runtime: "node-native" }); return true; }
    this._startTurn({ session, principal, body, stream: true });
    this.live.subscribe(session.id, response, { from: 0 });
    return true;
  }

  _validateChat(body) {
    if (!body || typeof body !== "object" || Array.isArray(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    if (typeof body.message !== "string" || !body.message.trim() || body.message.length > MESSAGE_MAX) throw new RuntimeHttpError(422, "message must be 1..20000 characters", "invalid_message");
    for (const [key, max] of [["session_id", 120], ["workspace", WORKSPACE_MAX], ["asin", ASIN_MAX], ["skill", SKILL_MAX], ["model", MODEL_MAX], ["turn_id", TURN_ID_MAX], ["task_id", TASK_ID_MAX], ["system", MESSAGE_MAX], ["idempotency_key", 200], ["origin", 300]]) {
      validateString(body, key, max);
    }
    if (hasOwn(body, "session_id") && !SESSION_RE.test(body.session_id)) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    validateObject(body, "ops_context");
    validateInteger(body, "max_steps", { min: 0, max: 400 });
    for (const key of ["persist", "plan_mode", "inject_retrieval", "auto_skill", "use_tools", "tool_retry", "defer_citation_text", "stream_reasoning", "stream_cards", "interactive", "goal_mode"]) validateBoolean(body, key);
    validateChatAttachments(body);
    if (hasOwn(body, "approval") && (typeof body.approval !== "string" || !["none", "remote", "auto"].includes(body.approval))) {
      throw new RuntimeHttpError(422, "approval must be none, remote, or auto", "invalid_approval");
    }
    if (hasOwn(body, "source") && (typeof body.source !== "string" || !["console", "assistant", "brain"].includes(body.source))) {
      throw new RuntimeHttpError(422, "invalid source", "invalid_source");
    }
  }

  async _importSession(request, response, principal) {
    const body = await readJson(request);
    if (!body || typeof body !== "object" || Array.isArray(body)) {
      throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    }
    const requested = body.session_id === undefined ? "" : String(body.session_id);
    if (requested && !SESSION_RE.test(requested)) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    if (body.messages !== undefined && (!Array.isArray(body.messages) || body.messages.length > 2000)) {
      throw new RuntimeHttpError(422, "messages must contain at most 2000 items", "invalid_messages");
    }
    const session = requested
      ? this._assertAccess(requested, principal)
      : this.store.createSession({
        id: randomUUID(),
        owner: principalOwner(principal),
        meta: { title: String(body.title || "").slice(0, 200), imported: true, runtime: "node-native" },
      });
    for (const item of Array.isArray(body.messages) ? body.messages : []) {
      if (!item || typeof item !== "object" || Array.isArray(item)) throw new RuntimeHttpError(422, "invalid imported message", "invalid_messages");
      const role = String(item.role || "");
      if (!["system", "user", "assistant", "tool"].includes(role)) throw new RuntimeHttpError(422, "invalid imported message role", "invalid_messages");
      if (typeof item.content !== "string" || item.content.length > MESSAGE_MAX) throw new RuntimeHttpError(422, "invalid imported message content", "invalid_messages");
      this.store.addMessage(session.id, { role, content: item.content, metadata: safeJson(item.metadata) });
    }
    writeJson(response, 200, { ok: true, session_id: session.id, session: this._sessionSummary(this.store.getSession(session.id)) });
    return true;
  }

  _rewindTarget(sessionId, turn, expect = "") {
    const messages = this.store.listMessages(sessionId, { limit: 2000 });
    const users = messages.filter((message) => message.role === "user");
    const targetTurn = Math.max(0, Number(turn) || 0);
    const target = users[targetTurn] || null;
    if (expect && target && target.content !== expect) {
      throw new RuntimeHttpError(409, "rewind prompt does not match the requested turn", "rewind_prompt_mismatch");
    }
    if (expect && !target && users.length) {
      throw new RuntimeHttpError(409, "rewind turn is outside the session", "rewind_turn_not_found");
    }
    const anchor = target ? Math.max(0, target.seq - 1) : (users.length ? messages.at(-1)?.seq || 0 : 0);
    return { messages, users, target, anchor, turn: Math.min(targetTurn, users.length) };
  }

  _assertNoActiveTask(sessionId, force = false) {
    const active = this.store.listTasks(sessionId, { limit: 100 }).find((task) => ["queued", "running", "live", "waiting", "recovering"].includes(task.status));
    if (active && !force) throw new RuntimeHttpError(409, "session has an active task", "session_task_running");
    return active;
  }

  _branchFromTurn(session, principal, { turn = 0, expect = "", title = "", dryRun = false, files = true, force = false } = {}) {
    this._assertNoActiveTask(session.id, force);
    const target = this._rewindTarget(session.id, turn, expect);
    const restore = {
      mode: "messages_only",
      files: false,
      requested_files: Boolean(files),
      reason: "Node runtime has no file snapshot or external side-effect rollback",
    };
    const skipped = files ? ["file_restore_not_migrated", "listing_erp_external_writes_disabled"] : [];
    const base = {
      ok: true,
      session_id: session.id,
      dry_run: Boolean(dryRun),
      turn: target.turn,
      prompt: target.target?.content || "",
      restore,
      conflicts: [],
      skipped,
      restored: [],
      failed: [],
    };
    if (dryRun) return base;
    const branchId = randomUUID();
    const branch = this.store.branchSession(session.id, {
      id: branchId,
      owner: principalOwner(principal),
      uptoSeq: target.anchor,
      meta: {
        title: String(title || `Rewind of ${session.id}`).slice(0, 200),
        rewind_turn: target.turn,
      },
    });
    if (!branch) throw new RuntimeHttpError(404, "session not found", "session_not_found");
    this.store.appendEvent({
      sessionId: session.id,
      taskId: "",
      event: "branch_created",
      data: { branch_session_id: branch.id, turn: target.turn, anchor_seq: target.anchor, source: "rewind" },
    });
    this.store.appendEvent({
      sessionId: branch.id,
      taskId: "",
      event: "branch_created",
      data: { parent_session_id: session.id, turn: target.turn, anchor_seq: target.anchor, source: "rewind" },
    });
    return { ...base, branch_session_id: branch.id, branch_session: this._sessionSummary(branch), lineage: {
      parent_session_id: session.id,
      anchor_seq: target.anchor,
    } };
  }

  async _rewind(request, response, principal) {
    const body = await readJson(request);
    if (!body || typeof body !== "object" || Array.isArray(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    const sessionId = String(body.session_id || "");
    if (!SESSION_RE.test(sessionId) || !sessionId) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    const session = this._assertAccess(sessionId, principal);
    if (!Number.isInteger(body.turn) || body.turn < 0 || body.turn > 100000) throw new RuntimeHttpError(422, "turn must be a non-negative integer", "invalid_turn");
    if (body.expect !== undefined && (typeof body.expect !== "string" || body.expect.length > MESSAGE_MAX)) throw new RuntimeHttpError(422, "invalid expect", "invalid_expect");
    const result = this._branchFromTurn(session, principal, {
      turn: body.turn,
      expect: body.expect || "",
      dryRun: body.dry_run === true,
      files: body.files !== false,
      force: body.force === true,
    });
    writeJson(response, 200, result);
    return true;
  }

  async _branch(request, response, principal, routeSessionId = "") {
    const body = await readJson(request);
    if (!body || typeof body !== "object" || Array.isArray(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    const sessionId = String(body.session_id || routeSessionId || "");
    if (!SESSION_RE.test(sessionId) || !sessionId) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    const session = this._assertAccess(sessionId, principal);
    const turn = body.turn === undefined ? 100000 : body.turn;
    if (!Number.isInteger(turn) || turn < 0 || turn > 100000) throw new RuntimeHttpError(422, "turn must be a non-negative integer", "invalid_turn");
    const result = this._branchFromTurn(session, principal, {
      turn,
      expect: typeof body.expect === "string" ? body.expect : "",
      title: body.title,
      dryRun: body.dry_run === true,
      files: body.files !== false,
      force: body.force === true,
    });
    writeJson(response, 200, result);
    return true;
  }

  _sessions(request, response, principal) {
    const url = new URL(request.url || "/v1/chat/sessions", "http://ivyea-ops.local");
    const limit = Number.parseInt(url.searchParams.get("limit") || "20", 10);
    const rows = this.store.listSessions({ owner: isAdmin(principal) ? "" : principalOwner(principal), limit });
    writeJson(response, 200, { ok: true, sessions: rows.map((row) => this._sessionSummary(row)) });
    return true;
  }

  async _createSession(request, response, principal) {
    const body = await readJson(request);
    if (!body || typeof body !== "object" || Array.isArray(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    const title = typeof body.title === "string" ? body.title.slice(0, CONSOLE_METADATA_MAX) : "";
    const metadata = this._consoleMetadata({ title, source: body.source || "console", persist: true });
    const session = this.store.createSession({ owner: principalOwner(principal), meta: metadata });
    if (body.message) {
      if (typeof body.message !== "string" || body.message.length > 2000) throw new RuntimeHttpError(422, "invalid message", "invalid_message");
      this.store.addMessage(session.id, { role: "user", content: body.message });
    }
    writeJson(response, 200, { ok: true, session_id: session.id, session: this._sessionSummary(this.store.getSession(session.id)) });
    return true;
  }

  _session(request, response, principal, sessionId) {
    const session = this._assertAccess(sessionId, principal);
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const requestedTurns = Number.parseInt(url.searchParams.get("turns") || "8", 10);
    const turns = Math.max(1, Math.min(Number.isInteger(requestedTurns) ? requestedTurns : 8, 100));
    const rawBefore = url.searchParams.get("before");
    const before = rawBefore === null ? null : Math.max(0, Number.parseInt(rawBefore || "0", 10) || 0);
    const allMessages = this.store.listMessages(session.id, { limit: 2000 });
    const userIndexes = allMessages.map((message, index) => message.role === "user" ? index : -1).filter((index) => index >= 0);
    const totalTurns = userIndexes.length;
    const endTurn = before === null ? totalTurns : Math.min(totalTurns, before);
    const startTurn = Math.max(0, endTurn - turns);
    const startIndex = userIndexes[startTurn] ?? allMessages.length;
    const endIndex = endTurn < totalTurns ? userIndexes[endTurn] : allMessages.length;
    const messages = allMessages.slice(startIndex, endIndex);
    const live = this.live.get(session.id);
    writeJson(response, 200, {
      ok: true,
      session: {
        ...this._sessionSummary(session),
        messages,
        checkpoint: this.store.getCheckpoint(session.id),
        turns: { total: totalTurns, from: startTurn, to: endTurn, has_more: startTurn > 0 },
      },
      live: live ? { running: live.running, seq: live.seq, started_ms: live.started_ms } : { running: false },
      tasks: this.store.listTasks(session.id),
      events: this.store.listEvents(session.id, { limit: 2000 }),
    });
    return true;
  }

  _deleteSession(request, response, principal, sessionId) {
    this._assertAccess(sessionId, principal);
    const active = [...this.tasks.values()].filter((task) => task.sessionId === sessionId);
    for (const task of active) task.controller.abort();
    const deleted = this.store.deleteSession(sessionId);
    this.live.end(sessionId);
    writeJson(response, deleted ? 200 : 404, { ok: deleted });
    return true;
  }

  _live(request, response, principal, sessionId) {
    this._assertAccess(sessionId, principal);
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const from = Math.max(0, Number(url.searchParams.get("from") || "0") || 0);
    if (this.live.subscribe(sessionId, response, { from })) return true;
    const task = this.store.listTasks(sessionId, { limit: 100 }).find((row) => row.status && !["completed", "failed", "cancelled"].includes(row.status));
    if (!task) {
      const events = this.store.listEvents(sessionId, { from, limit: 2000 });
      if (!events.length) {
        writeJson(response, 404, { detail: "live task is not available", available: false, runtime: "node-native" });
        return true;
      }
    }
    this._durableLive(sessionId, response, { taskId: task?.id || "", from });
    return true;
  }

  _durableLive(sessionId, response, { taskId = "", from = 0 } = {}) {
    response.writeHead(200, {
      "cache-control": "no-cache, no-store",
      "connection": "keep-alive",
      "content-type": "text/event-stream; charset=utf-8",
      "x-accel-buffering": "no",
    });
    let cursor = Math.max(0, Number(from) || 0);
    let closed = false;
    const finish = () => { closed = true; if (!response.writableEnded) response.end(); };
    response.once("close", () => { closed = true; });
    const poll = () => {
      if (closed || response.writableEnded || response.destroyed) return;
      const events = this.store.listEvents(sessionId, { taskId, from: cursor, limit: 2000 });
      for (const event of events) {
        const sequence = taskId ? event.seq : event.id;
        cursor = Math.max(cursor, sequence);
        response.write(`event: ${event.event}\\ndata: ${JSON.stringify({ ...event.data, session_id: sessionId, task_id: event.task_id, seq: sequence })}\\n\\n`);
      }
      const task = taskId ? this.store.getTask(taskId) : this.store.latestTask(sessionId);
      if (task && ["completed", "failed", "cancelled", "restart_failed"].includes(task.status)) { finish(); return; }
      response.write(": heartbeat\\n\\n");
      setTimeout(poll, 1000).unref?.();
    };
    poll();
  }

  _liveSessions(request, response, principal) {
    const ids = new Set(this.live.runningIds());
    for (const session of this.store.listSessions({ owner: isAdmin(principal) ? "" : principalOwner(principal), limit: 500 })) {
      if (this.store.listTasks(session.id, { limit: 20 }).some((task) => ["queued", "running", "live", "waiting", "recovering"].includes(task.status))) ids.add(session.id);
    }
    const rows = [...ids].filter((id) => {
      try { this._assertAccess(id, principal); return true; } catch { return false; }
    }).map((id) => ({ id }));
    writeJson(response, 200, { ok: true, available: true, sessions: rows });
    return true;
  }

  _pending(request, response, principal, kind) {
    const rows = this.store.listInterrupts({ owner: isAdmin(principal) ? "" : principalOwner(principal), kind });
    writeJson(response, 200, { ok: true, pending: rows.map((row) => ({ request_id: row.request_id, session_id: row.session_id, ...row.payload, expires_at: row.expires_at })) });
    return true;
  }

  async _permission(request, response, principal) {
    const body = await readJson(request);
    const requestId = String(body?.request_id || "");
    const choice = String(body?.choice || "");
    if (!requestId || !["approve", "session", "deny", "abort"].includes(choice)) throw new RuntimeHttpError(422, "invalid permission decision", "invalid_permission");
    const result = await this.resolveInterrupt({ requestId, sessionId: String(body.session_id || ""), principal, kind: "permission", response: { choice } });
    writeJson(response, 200, result);
    return true;
  }

  async _question(request, response, principal) {
    const body = await readJson(request);
    const requestId = String(body?.request_id || "");
    const sessionId = String(body?.session_id || "");
    const answers = safeJson(body?.answers, {});
    if (!requestId || !sessionId || !Object.keys(answers).length) throw new RuntimeHttpError(400, "answers 不能为空", "invalid_question");
    const result = await this.resolveInterrupt({ requestId, sessionId, principal, kind: "question", response: { answers } });
    writeJson(response, 200, result);
    return true;
  }

  async _cancel(request, response, principal) {
    const body = await readJson(request);
    const sessionId = String(body?.session_id || "");
    if (!sessionId || !SESSION_RE.test(sessionId)) throw new RuntimeHttpError(422, "invalid session_id", "invalid_session_id");
    writeJson(response, 200, await this.cancel(sessionId, principal));
    return true;
  }

  async _inject(request, response, principal) {
    const body = await readJson(request);
    const sessionId = String(body?.session_id || "");
    const text = String(body?.text || "");
    this._assertAccess(sessionId, principal);
    if (!text || text.length > INJECT_MAX) throw new RuntimeHttpError(422, "invalid text", "invalid_inject");
    const active = [...this.tasks.values()].find((task) => task.sessionId === sessionId && !["completed", "failed", "cancelled"].includes(this.store.getTask(task.taskId)?.status));
    // A single provider HTTP request cannot safely accept an in-flight message;
    // report that boundary instead of claiming the model saw the injection.
    if (!active) { writeJson(response, 200, { ok: true, accepted: false, session_id: sessionId }); return true; }
    this.live.publish(sessionId, "injected", { text, accepted: false, reason: "provider_request_not_interruptible" });
    writeJson(response, 200, { ok: true, accepted: false, session_id: sessionId, reason: "provider_request_not_interruptible" });
    return true;
  }

  _startRecoveredTurn({ task, session, principal, stream = true }) {
    const body = { ...safeJson(task.request, {}), session_id: session.id, persist: true };
    if (!body.message || typeof body.message !== "string") throw new RuntimeHttpError(409, "recovery request is invalid", "recovery_input_invalid");
    const state = {
      taskId: task.id,
      sessionId: session.id,
      owner: session.owner,
      principal,
      turnId: task.turn_id || `recovery-${task.parent_task_id || task.id}`,
      persisted: true,
      temporary: false,
      controller: new AbortController(),
      cancelRequested: false,
      heartbeat: null,
    };
    this.tasks.set(task.id, state);
    state.heartbeat = setInterval(() => {
      try {
        const refreshed = this.store.heartbeatTask(task.id, { processId: this.processId, leaseMs: this.leaseMs });
        if (refreshed?.cancel_requested && !state.controller.signal.aborted) {
          state.cancelRequested = true;
          state.controller.abort();
        }
      } catch {}
    }, Math.max(5_000, Math.floor(this.leaseMs / 3)));
    state.heartbeat.unref?.();
    if (stream) this.live.create(session.id, task.id);
    const promise = this._executeTurn({ taskId: task.id, session, principal, body, stream, persisted: true, temporary: false });
    state.promise = promise;
    promise.catch(() => {});
    return { state, promise };
  }

  async _resume(request, response, principal) {
    const body = await readJson(request);
    const sessionId = String(body?.session_id || "");
    const session = this._assertAccess(sessionId, principal);
    const requested = body?.task_id ? this.store.getTask(String(body.task_id)) : this.store.listTasks(session.id, { limit: 100 })
      .find((candidate) => candidate.recoverable || ["queued", "running", "live", "waiting", "recovering"].includes(candidate.status));
    if (!requested || requested.session_id !== session.id) {
      writeJson(response, 409, { ok: false, resumed: false, error: "no_task", detail: "no resumable task" });
      return true;
    }
    const state = this.tasks.get(requested.id);
    const current = this.store.getTask(requested.id);
    if (state && current && ["queued", "running", "live", "waiting", "recovering"].includes(current.status)) {
      writeJson(response, 200, { ok: true, resumed: false, running: true, task_id: requested.id });
      return true;
    }
    if (current?.cancel_requested) {
      writeJson(response, 409, { ok: false, resumed: false, task_id: requested.id, error: "cancelled", detail: "task was cancelled" });
      return true;
    }
    const recovered = this.store.recoverTask(requested.id, {
      processId: this.processId,
      owner: session.owner,
      leaseMs: this.leaseMs,
    });
    if (["busy", "session_busy"].includes(recovered.state)) {
      writeJson(response, 409, {
        ok: false,
        resumed: false,
        task_id: requested.id,
        error: recovered.state === "session_busy" ? "session_busy" : "task_already_running",
        detail: recovered.state === "session_busy" ? "session already has another active task" : "task is owned by another runtime process",
      });
      return true;
    }
    if (recovered.state === "checkpoint_expired") {
      writeJson(response, 409, { ok: false, resumed: false, task_id: requested.id, error: "checkpoint_expired", detail: "checkpoint is expired and cannot be used for recovery" });
      return true;
    }
    if (["duplicate", "terminal"].includes(recovered.state)) {
      writeJson(response, 409, { ok: false, resumed: false, task_id: requested.id, error: "task_not_resumable", detail: "task already has a terminal state" });
      return true;
    }
    if (!["recovered"].includes(recovered.state) || !recovered.task) {
      const error = recovered.task?.error?.code || "process_restart_not_recoverable";
      writeJson(response, 409, { ok: false, resumed: false, task_id: requested.id, error, detail: "durable task input is not recoverable" });
      return true;
    }
    const started = this._startRecoveredTurn({ task: recovered.task, session, principal, stream: true });
    writeJson(response, 200, {
      ok: true,
      resumed: true,
      task_id: recovered.task.id,
      previous_task_id: requested.id,
      session_id: session.id,
      recovery: "new_task_from_durable_request",
    });
    started.promise.catch(() => {});
    return true;
  }

  async _mcpRpc(request, response, principal) {
    const body = await readJson(request);
    const sessionId = requestSessionId(request) || "mcp-http";
    const result = await handleJsonRpc(body, {
      registry: this.mcp,
      principal,
      scope: body?.params?.scope || "read",
      context: { owner: principalOwner(principal), session_id: sessionId, admin: isAdmin(principal), source: "native-mcp-http" },
      origin: requestMcpOrigin(request),
      taskId: body?.params?.task_id || "",
    });
    if (result === null) {
      response.writeHead(202, { "cache-control": "no-store" });
      response.end();
      return true;
    }
    writeJson(response, result.error ? 400 : 200, result, { "cache-control": "no-store" });
    return true;
  }

  _mcpList(request, response, principal) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const scope = url.searchParams.get("scope") || "read";
    if (!["read", "write"].includes(scope)) throw new RuntimeHttpError(400, "invalid MCP scope", "invalid_scope");
    writeJson(response, 200, {
      ok: true,
      tools: this.mcp.list({ principal, scope }),
      external: false,
      node_native: true,
      catalog: this.mcp.status(),
      sidecar: { required: true, owner: "fastapi", routes: ["/api/mcp", "/ivyea-agent/mcp/servers", "/ivyea-agent/ops-tools"] },
    });
    return true;
  }

  async _mcpCall(request, response, principal) {
    const body = await readJson(request);
    const name = String(body?.name || body?.tool || "");
    if (!name) throw new RuntimeHttpError(422, "tool name is required", "invalid_tool");
    const argumentsValue = body && Object.hasOwn(body, "arguments") ? body.arguments : {};
    const sessionId = body?.session_id ? this._optionalSessionAccess(body.session_id, principal) : "";
    const origin = requestMcpOrigin(request);
    const idempotencyKey = String(body?.idempotency_key || "").trim();
    const tool = this.mcp.describe(name);
    const toolId = idempotencyKey || name;
    if (sessionId) {
      this._publish(sessionId, "tool_use", {
        tool_id: toolId,
        name,
        state: "requested",
        source: tool?.source || "unknown",
        ownership: tool?.ownership || "unknown",
        risk: tool?.risk || "R4",
        access: tool?.access || body.scope || "read",
        argument_keys: isPlainObject(argumentsValue) ? Object.keys(argumentsValue).slice(0, 50) : [],
        input_redacted: true,
      }, "", body.task_id || "");
    }
    try {
      const result = await this.mcp.call(name, argumentsValue, {
        principal,
        scope: body.scope || "read",
        context: {
          ...safeJson(body.context, {}),
          owner: principalOwner(principal),
          session_id: sessionId || String(body.context?.session_id || body.context?.sessionId || "mcp-default"),
          admin: isAdmin(principal),
          source: "native-mcp-call",
        },
        origin,
        idempotencyKey,
        retry: body.retry === true,
        sessionId,
        taskId: body.task_id,
      });
      if (sessionId) {
        this.mcp.audit({ principal, sessionId, taskId: body.task_id, toolName: name, action: "tool_call", status: "ok", detail: { replayed: Boolean(result.replayed), risk: tool?.risk || "R4", access: tool?.access || body.scope || "read" } });
        this._publish(sessionId, "tool_result", { tool_id: toolId, name, ok: true, result: redactValue(result.result), replayed: Boolean(result.replayed) }, "", body.task_id || "");
        this._publish(sessionId, "audit", { tool_id: toolId, name, status: "ok", replayed: Boolean(result.replayed) }, "", body.task_id || "");
      }
      writeJson(response, 200, result);
      return true;
    } catch (error) {
      if (sessionId) {
        const failure = safeError(error);
        this.mcp.audit({ principal, sessionId, taskId: body.task_id, toolName: name, action: "tool_call", status: "error", detail: { code: failure.code, status: failure.status, risk: tool?.risk || "R4", access: tool?.access || body.scope || "read" } });
        this._publish(sessionId, "tool_result", { tool_id: toolId, name, ok: false, error: failure.code }, "", body.task_id || "");
        this._publish(sessionId, "audit", { tool_id: toolId, name, status: "error", code: failure.code }, "", body.task_id || "");
        this._publish(sessionId, "error", {
          error: failure.code,
          detail: failure.detail,
          status: failure.status,
          tool_id: toolId,
          ...(failure.code === "tool_not_found" || failure.code === "sidecar_required" ? { compatibility: "tool_execution_not_migrated" } : {}),
        }, "", body.task_id || "");
      }
      throw error;
    }
  }

  _checkpoint(request, response, principal, sessionId) {
    this._assertAccess(sessionId, principal);
    writeJson(response, 200, { ok: true, checkpoint: this.store.getCheckpoint(sessionId) });
    return true;
  }

  async _checkpointWrite(request, response, principal, sessionId) {
    const session = this._assertAccess(sessionId, principal);
    const body = await readJson(request);
    if (!body || typeof body !== "object" || Array.isArray(body)) throw new RuntimeHttpError(422, "request body must be an object", "invalid_body");
    if (body.seq !== undefined && (!Number.isInteger(body.seq) || body.seq < 0)) throw new RuntimeHttpError(422, "seq must be a non-negative integer", "invalid_seq");
    if (body.version !== undefined && (!Number.isInteger(body.version) || body.version < 1)) throw new RuntimeHttpError(422, "version must be a positive integer", "invalid_version");
    if (body.expires_at !== undefined && body.expires_at !== null && (!Number.isInteger(body.expires_at) || body.expires_at < 0)) throw new RuntimeHttpError(422, "expires_at must be an epoch integer", "invalid_expires_at");
    const checkpoint = this.store.createCheckpoint(session.id, {
      seq: body.seq,
      version: body.version,
      expiresAt: body.expires_at,
      state: safeJson(body.state, {}),
    });
    writeJson(response, 200, { ok: true, checkpoint });
    return true;
  }
}

export class RuntimeHttpError extends Error {
  constructor(status, detail, code = "runtime_error") {
    super(detail);
    this.name = "RuntimeHttpError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

export function createRuntime(options = {}) {
  return options instanceof RuntimeService ? options : new RuntimeService(options);
}

export async function handleRuntimeRoute(request, response, pathname, runtime) {
  if (!runtime) return false;
  return runtime.handle(request, response, pathname);
}
