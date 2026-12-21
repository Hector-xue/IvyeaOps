import { createHash, randomUUID } from "node:crypto";
import {
  chmodSync,
  closeSync,
  existsSync,
  lstatSync,
  mkdirSync,
  openSync,
  readFileSync,
  realpathSync,
  renameSync,
  statSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import { extname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { openDatabase, transaction } from "./sqlite.mjs";
import { loadSettings } from "./config.mjs";
import { redactValue } from "./runtime-mcp.mjs";
import { SETTINGS_EFFECTS_SCHEMA_VERSION, settingsEffectCapabilities } from "./settings-side-effects.mjs";
import { configureSearch, searchStatus } from "./search-config.mjs";

export const IVYEA_COMPATIBILITY_VERSION = "15.0.0";
export const IVYEA_COMPAT_SCHEMA_VERSION = 1;
export const IVYEA_COMPAT_API_VERSION = "v1";
export const IVYEA_COMPAT_MAX_FILE_BYTES = 10 * 1024 * 1024;
export const IVYEA_COMPAT_MAX_REQUEST_BYTES = 16 * 1024 * 1024;
export const IVYEA_COMPAT_MAX_FILES_PER_MINUTE = 30;
export const IVYEA_COMPAT_FILE_TTL_MS = 7 * 24 * 60 * 60 * 1000;
export const IVYEA_COMPAT_MAX_CONSOLE_PREVIEW_BYTES = 512 * 1024;
export const IVYEA_COMPAT_MAX_OWNER_BYTES = 64 * 1024 * 1024;
export const IVYEA_COMPAT_MAX_TOTAL_BYTES = 512 * 1024 * 1024;
export const IVYEA_COMPAT_MAX_OWNER_FILES = 100;

const IVYEA_RUNTIME_EVENT_TYPES = Object.freeze([
  "start", "live_begin", "token", "text", "meta", "vision_tier", "tool_call", "tool_use", "tool_result",
  "permission_request", "question_request", "permission_resolved", "question_resolved", "audit", "final",
  "error", "cancel_requested", "cancelled", "live_end", "branch_created", "injected",
]);
const IVYEA_RUNTIME_NATIVE_ROUTES = Object.freeze([
  "/v1/health", "/v1/system/bootstrap", "/v1/manifest",
  "/v1/chat", "/v1/chat/stream", "/v1/chat/sessions", "/v1/chat/sessions/:session_id", "/v1/chat/sessions/:session_id/live",
  "/v1/chat/sessions/:session_id/checkpoint", "/v1/chat/permissions/pending", "/v1/chat/questions/pending", "/v1/chat/permission",
  "/v1/chat/question", "/v1/chat/cancel", "/v1/chat/resume", "/v1/chat/inject", "/v1/chat/rewind", "/v1/chat/branch",
  "/v1/console/agent", "/v1/console/sessions", "/v1/console/sessions/:session_id", "/v1/console/sessions/import",
  "/v1/console/approvals/pending", "/v1/console/sessions/:session_id/approvals", "/v1/console/presets", "/v1/console/presets/:name",
  "/v1/model/providers", "/v1/model/providers/:provider_id/models", "/v1/model/status", "/v1/model/health", "/v1/model/configure (settings local; effects delegated by default)",
  "/v1/config/search (offline status and local reset; external configure delegated)",
  "/v1/retrieval/status|embeddings|search|sync", "/v1/knowledge/* (local parsed/governance subset)", "/v1/memory/* (local owner/session subset)",
  "/v1/skills*", "/v1/files*", "/v1/system/service/status|health|config|logs",
  "/api/ivyea-agent/status|version (local metadata; FastAPI authoritative when configured)",
  "/api/ivyea-agent/skills|skills/search (builtin fixture alias; FastAPI authoritative when configured)",
  "/api/ivyea-agent/model/providers|model/providers/:provider_id/models (sanitized local metadata; refresh/probe and live catalog remain sidecar-owned)",
  "/api/ivyea-agent/ops-tools (static metadata-only fixture; permission-aware catalog and execution remain sidecar-owned)",
  "/api/ivyea-agent/console/agent (owner/session-scoped fixture brief; live registry and external bridge sidecar-owned)",
  "/api/ivyea-agent/console/workspaces (owner/tenant-scoped fixture names; paths redacted; writes sidecar-owned)",
  "/api/ivyea-agent/console/sessions (owner-scoped fixture list; strict FastAPI-compatible query bounds; live index sidecar-owned)",
  "/api/ivyea-agent/console/sessions/:session_id/files|console/files/:file_id/text|console/files/:file_id/raw (opaque owner/tenant/session-scoped fixture aliases; parser and live index sidecar-owned)",
  "/v1/jobs", "/v1/jobs/:job_id|events|cancel|resume", "/v1/automations|:automation_id|runs|run|trigger|enable|disable|pause|resume",
  "/v1/media/capabilities", "/v1/media/files|upload|cleanup", "/v1/media/files/:file_id|download|read|status", "/v1/media/files/:file_id/process",
  "/v1/media/process/jobs|:job_id|events|cancel|resume",
  "/v1/exports/capabilities|formats", "/v1/exports (csv/json/md/markdown/html)", "/v1/exports/jobs|:job_id|events|cancel|resume", "/v1/exports/artifacts/:artifact_id|download",
  "/v1/desktop/capabilities|status|plan", "/v1/windows/capabilities|status|plan",
]);
const IVYEA_RUNTIME_FIXTURE_ROUTES = Object.freeze([
  "/v1/chat* (when the provider is the built-in fixture)", "/v1/console/* (Node-local RuntimeStore metadata and fixture provider brief)", "/v1/mcp/tools|tools/call|rpc (registered fixture tools only)",
  "/v1/retrieval/*", "/v1/knowledge/*", "/v1/memory/*", "/v1/skills*", "/v1/files*",
  "/v1/jobs and /v1/automations (registered fixture adapters only)",
  "/v1/media/files|media/process/jobs (bounded local fixture inspection only)",
  "/v1/exports/jobs|exports/artifacts (native formats and local fixture storage only)",
]);
const IVYEA_RUNTIME_SIDECAR_ROUTES = Object.freeze([
  "/v1/auth/*", "/v1/config/feishu*|amazon*|sif*", "/v1/config/search (external provider configure)", "/v1/system/service/start|stop|restart|autostart",
  "/v1/media/video* and audio/video ffmpeg processing", "/v1/exports (xlsx/pdf/pptx/psd/deliverable/brief)",
  "/v1/reports", "/v1/insight/jobs (real providers or without explicit fixtures)", "/v1/amazon|lingxing|erp real transports and writes",
  "/api/ivyea-agent/* outside the explicit Node facade", "/api/ivyea-agent/console/workspaces POST|DELETE (live index and filesystem-bound paths)", "/v1/terminal/* PTY and child-process execution",
  "/v1/desktop|windows execution, installation, updater, shell and browser actions",
]);
const NATIVE_EXPORT_FORMATS_FOR_COMPAT = Object.freeze(["csv", "json", "md", "markdown", "html"]);
const DELEGATED_EXPORT_FORMATS_FOR_COMPAT = Object.freeze(["xlsx", "pdf", "pptx", "psd", "deliverable", "brief"]);

export function ivyeaRuntimeCompatibility({ externalProviderEnabled = false } = {}) {
  const external = Boolean(externalProviderEnabled);
  return {
    api_version: IVYEA_COMPAT_API_VERSION,
    runtime: "node-native",
    complete: false,
    not_complete: true,
    provider_boundary: {
      default: "fixture-only",
      default_external_enabled: false,
      external_enabled: external,
      network: external,
      explicit_opt_in_required: true,
      real_ivyea_agent: false,
    },
    routes: {
      native: [...IVYEA_RUNTIME_NATIVE_ROUTES],
      fixture_only: [...IVYEA_RUNTIME_FIXTURE_ROUTES],
      sidecar_required: [...IVYEA_RUNTIME_SIDECAR_ROUTES],
    },
    lifecycle: {
      durable_store: "RuntimeStore",
      live_stream: "LiveStreamRegistry plus durable event polling",
      event_replay: "session/task sequence replay with cursor",
      resume: "durable request recovery creates a new task lineage",
      cancellation: "AbortSignal plus durable cancel_requested state",
      interrupts: ["permission", "question"],
      approval_resume: true,
      rewind_branch: "messages_only; file and external side effects are not restored",
      idempotency: "session plus tool plus arguments plus idempotency_key",
      retry: "bounded fixture MCP retries for transient handler failures",
      audit: true,
      redaction: true,
      owner_session_isolation: true,
      event_types: [...IVYEA_RUNTIME_EVENT_TYPES],
    },
    capabilities: {
      chat: true,
      chat_stream: true,
      sessions: true,
      checkpoints: true,
      cancel: true,
      resume: true,
      rewind: true,
      branch: true,
      permission_interrupts: true,
      question_interrupts: true,
      provider_event_normalization: true,
      vision_tier_events: true,
      mcp_tool_loop: true,
      mcp_idempotency: true,
      mcp_retry: true,
      mcp_audit: true,
      service_diagnostics: true,
      service_logs: true,
      service_logs_source: "node_compat_audit",
      service_logs_principal_scope: true,
      service_logs_session_filter: true,
      service_logs_sidecar: false,
      ivyea_agent_status_local: true,
      ivyea_agent_version_local: true,
      ivyea_agent_skills_list_local: true,
      ivyea_agent_skills_search_local: true,
      ivyea_agent_model_providers_local: true,
      ivyea_agent_provider_models_local: true,
      ivyea_agent_ops_tools_local: true,
      ivyea_agent_ops_tools_execution: false,
      ivyea_agent_ops_tools_dynamic_catalog: false,
      ivyea_agent_console_workspaces_local: true,
      ivyea_agent_console_workspaces_owner_scope: true,
      ivyea_agent_console_workspaces_tenant_scope: true,
      ivyea_agent_console_workspaces_session_scope: false,
      ivyea_agent_console_workspaces_paths: false,
      ivyea_agent_console_workspaces_writes: false,
      ivyea_agent_console_agent_alias_local: true,
      ivyea_agent_console_agent_owner_scope: true,
      ivyea_agent_console_agent_tenant_scope: false,
      ivyea_agent_console_agent_session_scope: true,
      ivyea_agent_console_agent_redaction: true,
      ivyea_agent_console_sessions_alias_local: true,
      ivyea_agent_console_sessions_owner_scope: true,
      ivyea_agent_console_sessions_tenant_scope: false,
      ivyea_agent_console_sessions_session_scope: false,
      ivyea_agent_console_sessions_pagination: true,
      ivyea_agent_console_sessions_redaction: true,
      ivyea_agent_console_files_aliases_local: true,
      ivyea_agent_console_files_aliases_owner_scope: true,
      ivyea_agent_console_files_aliases_tenant_scope: true,
      ivyea_agent_console_files_aliases_session_scope: true,
      ivyea_agent_console_files_aliases_paths: false,
      ivyea_agent_console_files_aliases_text: true,
      ivyea_agent_console_files_aliases_raw: true,
      ivyea_agent_console_files_aliases_upload: false,
      ivyea_agent_console_files_aliases_parser: false,
      ivyea_agent_provider_model_refresh: false,
      ivyea_agent_provider_probe: false,
      ivyea_agent_skill_mutations: false,
      ivyea_agent_skill_installation: false,
      ivyea_agent_upgrade: false,
      ivyea_agent_sidecar_fallthrough: true,
      local_model_catalog: true,
      local_retrieval: true,
      local_knowledge: true,
      local_memory: true,
      fixture_files: true,
      fixture_skills: true,
      background_jobs: true,
      background_job_lifecycle: true,
      background_job_sse_replay: true,
      background_job_cancel_resume: true,
      background_job_recovery: true,
      background_job_owner_scope: true,
      background_job_external_transport: false,
      media_files: true,
      media_file_processing: true,
      media_file_processing_fixture_only: true,
      media_file_processing_sse_replay: true,
      media_file_processing_owner_scope: true,
      native_exports: true,
      native_export_formats: [...NATIVE_EXPORT_FORMATS_FOR_COMPAT],
      native_export_jobs: true,
      native_export_artifacts: true,
      native_export_sse_replay: true,
      delegated_export_formats: [...DELEGATED_EXPORT_FORMATS_FOR_COMPAT],
      desktop_compatibility: true,
      desktop_plan_only: true,
      desktop_execution: false,
      windows_compatibility: true,
      service_control: false,
      auth_flows: false,
      real_provider_transport: false,
      external_mcp: false,
      business_writes: false,
      console_agent_brief: true,
      console_session_metadata: true,
      console_session_import: true,
      console_session_delete: true,
      console_approvals: true,
      console_approvals_runtime_interrupts: true,
      console_presets: true,
      console_preset_owner_scope: true,
      console_external_index: false,
      console_sidecar_index: false,
      search_config_status: true,
      search_config_clear: true,
      search_external_configure: false,
      search_provider_probe: false,
      search_external_transport: false,
      settings_health_local: true,
      settings_health_network_probe: false,
      settings_health_process_probe: false,
      settings_ai_log_compatibility: true,
      settings_ai_log_source: "node_empty_compatibility_log",
      settings_diagnostics_external_transport: false,
    },
    boundaries: {
      background_jobs: {
        runtime: "node-native",
        fixture_only: true,
        store: "background_jobs.sqlite3",
        sse_replay: true,
        recovery: "expired lease recovery plus explicit resume",
        cancel_resume: true,
        external_transport: false,
      },
      media_exports: {
        runtime: "node-native",
        fixture_only: true,
        media_processing: "scoped opaque file_id inspection only",
        native_formats: [...NATIVE_EXPORT_FORMATS_FOR_COMPAT],
        delegated_formats: [...DELEGATED_EXPORT_FORMATS_FOR_COMPAT],
        artifact_storage: "media_exports.sqlite3 plus private opaque files",
        external_transport: false,
      },
      desktop: {
        runtime: "node-native",
        plan_only: true,
        executed: false,
        fail_closed: true,
        sidecar_required: true,
        external_network: false,
      },
      ivyea_agent_aliases: {
        runtime: "node-native",
        status: "local_metadata_only",
        version: "local_metadata_only",
        skills_list: "builtin_fixture_only",
        skills_search: "builtin_fixture_only",
        model_providers: "node_local_sanitized_metadata",
        provider_models: "node_local_sanitized_metadata",
        ops_tools: "node_fixture_metadata_only",
        ops_tools_execution: "sidecar_required",
        ops_tools_permission_filtering: "sidecar_required",
        ops_tools_dynamic_catalog: "sidecar_required",
        console_agent_alias: "node_fixture_owner_session_scoped_redacted",
        console_agent_owner_scope: true,
        console_agent_tenant_scope: "not_applicable",
        console_agent_session_scope: true,
        console_agent_live_registry: "sidecar_required",
        console_workspaces: "node_fixture_owner_tenant_scoped_redacted",
        console_workspaces_writes: "sidecar_required",
        console_workspaces_paths: "sidecar_required",
        console_workspaces_session_scope: "not_applicable",
        console_sessions_alias: "node_fixture_owner_scoped_redacted_paginated",
        console_sessions_owner_scope: true,
        console_sessions_tenant_scope: "not_applicable",
        console_sessions_session_scope: false,
        console_sessions_pagination: "fastapi_compatible_bounds",
        console_sessions_live_index: "sidecar_required",
        console_files_aliases: "node_fixture_opaque_owner_tenant_session_scoped",
        console_files_alias_text: "node_fixture_bounded_redacted_preview",
        console_files_alias_raw: "node_fixture_range_download_safe_headers",
        console_files_alias_paths: "opaque_id_only",
        console_files_alias_parser: "sidecar_required",
        console_files_alias_upload: "sidecar_required",
        provider_model_refresh: "sidecar_required",
        provider_probe: "sidecar_required",
        skill_mutations: "sidecar_required",
        skill_installation: "sidecar_required",
        upgrade: "sidecar_required",
        source: "node_ivyea_agent_compat",
        fixture_only: true,
        redaction: true,
        sidecar_probe: false,
        external_transport: false,
        sidecar_fallthrough: true,
        data_gap: "Node aliases expose builtin skills, a static sanitized model metadata catalog, a static ops-tools label catalog, an owner-scoped redacted/paginated console session fixture list, owner/tenant-scoped console workspace names and opaque console file previews/downloads; the live IvyeaAgent catalog, permission-aware ops-tools discovery, skills/providers, refresh, auth, probe, native chat_sessions scan, external bridge rows, live console index, filesystem-bound paths, Office/PDF parsing, workspace writes and all tool execution remain sidecar-owned",
      },
      service_diagnostics: {
        runtime: "node-native",
        source: "mcp_audit",
        fixture_only: true,
        principal_scope: "exact_principal",
        session_filter: "same_principal_only",
        redaction: true,
        sidecar_logs: false,
        sidecar_probe: false,
        sidecar_required: true,
        external_network: false,
      },
      console: {
        runtime: "node-native",
        source: "node_fixture",
        provenance: "runtime_store",
        fixture_only: true,
        agent_brief: "fixture_provider_health",
        agent_brief_alias: "node_fixture_owner_session_scoped_redacted",
        agent_brief_owner_scope: true,
        agent_brief_tenant_scope: false,
        agent_brief_session_scope: true,
        agent_brief_live_registry: "sidecar_required",
        session_metadata: "RuntimeStore.runtime_sessions.meta_json",
        approvals: "RuntimeStore.runtime_interrupts.permission",
        presets: "RuntimeStore.runtime_console_presets",
        owner_scope: "principal_owner",
        admin_visibility: "runtime_session_owner_scoped",
        session_list_alias: "node_fixture_owner_scoped_redacted_paginated",
        session_list_owner_scope: true,
        session_list_tenant_scope: false,
        session_list_session_scope: false,
        session_list_query_bounds: { workspace: 120, source: 20, q: 120, offset: 5000, limit: 200 },
        external_index: false,
        fastapi_index: "sidecar_required_data_gap",
        external_transport: false,
        redaction: true,
      },
      search_configuration: {
        runtime: "node-native",
        source: "node_fixture",
        fixture_only: true,
        default_provider: "builtin",
        status: "native",
        reset: "local_only",
        external_configuration: "sidecar_required",
        provider_probe: false,
        external_transport: false,
        credentials_persisted: false,
        redaction: true,
      },
      settings_diagnostics: {
        runtime: "node-native",
        source: "node_settings_diagnostics",
        fixture_only: true,
        health: "local_metadata_only",
        ai_log: "empty_compatibility_log",
        network_probe: false,
        process_probe: false,
        sidecar_probe: false,
        external_transport: false,
        redaction: true,
        data_gap: "Python health probes and ai_synthesis_service in-memory logs remain sidecar-owned",
      },
    },
  };
}

const FIXTURE_PATH = fileURLToPath(new URL("./fixtures/ivyea-agent-skills.json", import.meta.url));
const SESSION_RE = /^(?:|[A-Za-z0-9_-]{1,160})$/;
const ID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SAFE_IDEMPOTENCY_RE = /^[A-Za-z0-9._:-]{1,200}$/;
const SENSITIVE_NAME_RE = /(?:^|[._-])(env|secret|token|password|passwd|credential|cookie|session|master|private|apikey|api[-_]?key)(?:$|[._-])/i;
const SENSITIVE_EXACT_NAMES = new Set([
  ".env",
  ".master.key",
  "users.sqlite3",
  "hub_settings.json",
  "mcp.json",
  "credentials.json",
  "ivyea_compat.sqlite3",
]);
const TEXT_EXTENSIONS = new Set([
  ".txt", ".md", ".markdown", ".json", ".jsonl", ".csv", ".tsv", ".html", ".htm",
  ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".py", ".java", ".go", ".rs",
  ".css", ".scss", ".yaml", ".yml", ".xml", ".sql", ".log",
]);
const DELEGATED_EXTENSIONS = new Set([
  ".pdf", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".rtf", ".psd",
  ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".flac",
  ".mp4", ".webm", ".mov", ".m4v", ".ogv", ".avi", ".mkv",
]);
const IMAGE_EXTENSIONS = new Set([".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"]);
const AUDIO_EXTENSIONS = new Set([".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".flac"]);
const VIDEO_EXTENSIONS = new Set([".mp4", ".webm", ".mov", ".m4v", ".ogv", ".avi", ".mkv"]);
const ALLOWED_EXTENSIONS = new Set([...TEXT_EXTENSIONS, ...DELEGATED_EXTENSIONS, ...IMAGE_EXTENSIONS]);
const CONSOLE_INLINE_EXTENSIONS = new Set([
  ...IMAGE_EXTENSIONS, ".pdf", ...AUDIO_EXTENSIONS, ...VIDEO_EXTENSIONS,
]);
const CONSOLE_BINARY_EXTENSIONS = new Set([...DELEGATED_EXTENSIONS]);
const CONSOLE_FORBIDDEN_FIELDS = new Set([
  "path", "file_path", "local_path", "source_path", "storage_path", "source_url", "url",
  "command", "shell", "cwd", "root", "directory", "absolute_path",
]);
const SENSITIVE_PREVIEW_RE = /(Bearer\s+[A-Za-z0-9._~+\/-]+=*|(?:password|passwd|token|secret|cookie|authorization|api[-_]?key|private[-_]?key)\s*[:=]\s*(?:Bearer\s+)?[^\s,;]+)/gi;
const FIXTURE_IMPORTS = Object.freeze({
  "readme.txt": Buffer.from("IvyeaOps Node file lifecycle fixture\n", "utf8"),
  "sample.md": Buffer.from("# IvyeaOps fixture\n\nThis is local fixture content.\n", "utf8"),
  "sample.csv": Buffer.from("name,value\nfixture,1\n", "utf8"),
});
const MIME_BY_EXT = Object.freeze({
  ".txt": "text/plain",
  ".md": "text/markdown",
  ".markdown": "text/markdown",
  ".json": "application/json",
  ".jsonl": "application/jsonl",
  ".csv": "text/csv",
  ".tsv": "text/tab-separated-values",
  ".html": "text/html",
  ".htm": "text/html",
  ".js": "text/javascript",
  ".mjs": "text/javascript",
  ".cjs": "text/javascript",
  ".ts": "text/typescript",
  ".tsx": "text/typescript",
  ".jsx": "text/javascript",
  ".py": "text/x-python",
  ".java": "text/x-java",
  ".go": "text/x-go",
  ".rs": "text/x-rust",
  ".css": "text/css",
  ".scss": "text/x-scss",
  ".yaml": "application/yaml",
  ".yml": "application/yaml",
  ".xml": "application/xml",
  ".sql": "application/sql",
  ".log": "text/plain",
  ".pdf": "application/pdf",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  ".odt": "application/vnd.oasis.opendocument.text",
  ".ods": "application/vnd.oasis.opendocument.spreadsheet",
  ".odp": "application/vnd.oasis.opendocument.presentation",
  ".rtf": "application/rtf",
  ".psd": "image/vnd.adobe.photoshop",
  ".mp3": "audio/mpeg",
  ".wav": "audio/wav",
  ".m4a": "audio/mp4",
  ".aac": "audio/aac",
  ".ogg": "audio/ogg",
  ".oga": "audio/ogg",
  ".flac": "audio/flac",
  ".mp4": "video/mp4",
  ".webm": "video/webm",
  ".mov": "video/quicktime",
  ".m4v": "video/mp4",
  ".ogv": "video/ogg",
  ".avi": "video/x-msvideo",
  ".mkv": "video/x-matroska",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
  ".webp": "image/webp",
  ".bmp": "image/bmp",
});
const AUTH_PROVIDERS = Object.freeze([
  "qwen-oauth",
  "openai-codex",
  "kimi-code",
  "anthropic-oauth",
  "google-gemini-cli",
  "copilot",
]);

export class CompatibilityError extends Error {
  constructor(status, detail, code = "compatibility_error") {
    super(detail);
    this.name = "CompatibilityError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

function isObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function text(value, max = 240) {
  const result = String(value ?? "").trim();
  return result.length <= max ? result : result.slice(0, max);
}

function ownerOf(principal) {
  return text(principal?.email || principal?.id || "anonymous", 240) || "anonymous";
}

function isAdmin(principal) {
  return String(principal?.role || "").toLowerCase() === "admin";
}

function sessionFrom(request, body = {}, { required = false } = {}) {
  const value = text(body?.session_id || request?.headers?.["x-ivyea-session"] || "", 160);
  if (!SESSION_RE.test(value)) throw new CompatibilityError(422, "invalid session_id", "invalid_session_id");
  if (required && !value) throw new CompatibilityError(422, "session_id is required", "missing_session_id");
  return value;
}

function parseJson(value, fallback = {}) {
  try {
    const parsed = JSON.parse(String(value ?? ""));
    return parsed && typeof parsed === "object" ? parsed : fallback;
  } catch {
    return fallback;
  }
}

function encodeJson(value) {
  try { return JSON.stringify(value); } catch { return "{}"; }
}

function decodeBase64(value) {
  const encoded = String(value || "").trim();
  if (!encoded || encoded.length > Math.ceil(IVYEA_COMPAT_MAX_FILE_BYTES * 1.5)) {
    throw new CompatibilityError(413, "file payload is too large", "file_too_large");
  }
  if (!/^[A-Za-z0-9+/_=-]+$/.test(encoded)) throw new CompatibilityError(422, "content_base64 is invalid", "invalid_base64");
  const normalized = encoded.replaceAll("-", "+").replaceAll("_", "/");
  if (!/^[A-Za-z0-9+/]*={0,2}$/.test(normalized) || normalized.replace(/=+$/, "").length % 4 === 1) {
    throw new CompatibilityError(422, "content_base64 is invalid", "invalid_base64");
  }
  const unpadded = normalized.replace(/=+$/, "");
  const padded = `${unpadded}${"=".repeat((4 - (unpadded.length % 4)) % 4)}`;
  try {
    const result = Buffer.from(padded, "base64");
    if (!result.length) throw new Error("empty");
    return result;
  } catch {
    throw new CompatibilityError(422, "content_base64 is invalid", "invalid_base64");
  }
}

function safeJsonBody(raw) {
  try {
    const body = JSON.parse(raw.toString("utf8"));
    if (!isObject(body)) throw new Error("object required");
    return body;
  } catch {
    throw new CompatibilityError(422, "request body must be a JSON object", "invalid_body");
  }
}

function readRequest(request, maxBytes = IVYEA_COMPAT_MAX_REQUEST_BYTES) {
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
        fail(new CompatibilityError(413, "request body is too large", "request_too_large"));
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

function parseFilename(value) {
  const filename = text(value, 180);
  if (!filename || filename === "." || filename === ".." || filename.includes("\0") || filename.includes("/") || filename.includes("\\")) {
    throw new CompatibilityError(422, "filename is invalid", "invalid_filename");
  }
  const lower = filename.toLowerCase();
  if (SENSITIVE_EXACT_NAMES.has(lower) || SENSITIVE_NAME_RE.test(lower)) {
    throw new CompatibilityError(422, "sensitive filenames cannot be uploaded", "sensitive_filename");
  }
  const extension = extname(filename).toLowerCase();
  if (!ALLOWED_EXTENSIONS.has(extension)) throw new CompatibilityError(415, "file type is not allowed", "unsupported_file_type");
  return { filename, extension };
}

function fileMime(filename, requested = "") {
  const extension = extname(filename).toLowerCase();
  const allowed = MIME_BY_EXT[extension] || "application/octet-stream";
  const supplied = text(requested, 160).toLowerCase().split(";", 1)[0];
  if (!supplied || supplied === "application/octet-stream" || supplied === "binary/octet-stream") return allowed;
  if (extension === ".json" && supplied === "text/plain") return allowed;
  if (TEXT_EXTENSIONS.has(extension) && supplied.startsWith("text/")) return allowed;
  if (supplied !== allowed) throw new CompatibilityError(415, "content type does not match filename", "content_type_mismatch");
  return allowed;
}

function parseMultipart(raw, contentType) {
  const match = String(contentType || "").match(/^multipart\/form-data\s*;\s*boundary=(?:"([^"]+)"|([^;]+))/i);
  if (!match) throw new CompatibilityError(422, "multipart boundary is invalid", "invalid_multipart");
  const boundary = Buffer.from(`--${(match[1] || match[2] || "").trim()}`);
  const crlf = Buffer.from([13, 10]);
  const separator = Buffer.from([13, 10, 13, 10]);
  const parts = [];
  let cursor = 0;
  while (cursor < raw.length) {
    const start = raw.indexOf(boundary, cursor);
    if (start < 0) break;
    const after = start + boundary.length;
    if (raw.subarray(after, after + 2).toString() === "--") break;
    const headerStart = after + (raw.subarray(after, after + 2).equals(crlf) ? 2 : 0);
    const headerEnd = raw.indexOf(separator, headerStart);
    if (headerEnd < 0) throw new CompatibilityError(422, "multipart headers are invalid", "invalid_multipart");
    const dataStart = headerEnd + separator.length;
    const dataEnd = raw.indexOf(boundary, dataStart);
    if (dataEnd < 0) throw new CompatibilityError(422, "multipart boundary is invalid", "invalid_multipart");
    const headers = raw.subarray(headerStart, headerEnd).toString("latin1").split("\r\n");
    const disposition = headers.find((line) => /^content-disposition:/i.test(line)) || "";
    const name = disposition.match(/(?:^|;)[ \t]*name="([^"]*)"/i)?.[1] || "";
    const filename = disposition.match(/(?:^|;)[ \t]*filename="([^"]*)"/i)?.[1] || "";
    const partType = headers.find((line) => /^content-type:/i.test(line))?.split(":", 2)[1]?.trim() || "";
    if (!name) throw new CompatibilityError(422, "multipart field has no name", "invalid_multipart");
    parts.push({ name, filename, contentType: partType, data: raw.subarray(dataStart, Math.max(dataStart, dataEnd - 2)) });
    cursor = dataEnd;
  }
  const file = parts.find((part) => part.name === "file" || part.name === "upload") || parts.find((part) => part.filename);
  if (!file || !file.filename) throw new CompatibilityError(422, "multipart upload is missing file", "missing_file");
  const fields = Object.fromEntries(parts.filter((part) => part !== file).map((part) => [part.name, part.data.toString("utf8")]));
  return { filename: file.filename, mimeType: file.contentType, bytes: file.data, fields };
}

async function parseUploadRequest(request, { allowEmpty = false } = {}) {
  const contentLength = Number.parseInt(String(request.headers["content-length"] || ""), 10);
  if (Number.isInteger(contentLength) && contentLength > IVYEA_COMPAT_MAX_REQUEST_BYTES) {
    throw new CompatibilityError(413, "request body is too large", "request_too_large");
  }
  const raw = await readRequest(request);
  const rawContentType = String(request.headers["content-type"] || "");
  const contentType = rawContentType.toLowerCase();
  if (contentType.startsWith("multipart/form-data")) return parseMultipart(raw, rawContentType);
  if (contentType.includes("application/json") || !contentType) {
    const body = safeJsonBody(raw);
    const filename = body.filename || body.name || request.headers["x-file-name"];
    const encoded = body.content_base64 ?? body.data_base64 ?? body.base64;
    const bytes = encoded !== undefined
      ? decodeBase64(encoded)
      : body.content !== undefined
        ? Buffer.from(String(body.content), "utf8")
        : body.data !== undefined
          ? body.encoding === "base64" ? decodeBase64(body.data) : Buffer.from(String(body.data), "utf8")
          : Buffer.alloc(0);
    if (!allowEmpty && !bytes.length) throw new CompatibilityError(400, "file is empty", "empty_file");
    return { filename, mimeType: body.mime_type || body.content_type || "", bytes, fields: body };
  }
  const filename = request.headers["x-file-name"] || request.headers["x-filename"];
  if (!filename) throw new CompatibilityError(422, "x-file-name is required for binary uploads", "missing_filename");
  const bytes = raw;
  if (!allowEmpty && !bytes.length) throw new CompatibilityError(400, "file is empty", "empty_file");
  return { filename, mimeType: contentType, bytes, fields: {} };
}

function safePath(root, candidate) {
  const rootPath = resolve(root);
  const resolved = resolve(candidate);
  const relativePath = relative(rootPath, resolved);
  if (relativePath && (relativePath === ".." || relativePath.startsWith(`..${process.platform === "win32" ? "\\\\" : "/"}`) || relativePath.startsWith("/"))) {
    throw new CompatibilityError(500, "compatibility storage path escaped its root", "storage_path_escape");
  }
  return resolved;
}

function assertNoSymlink(root, candidate) {
  const rootPath = resolve(root);
  const target = safePath(rootPath, candidate);
  let current = target;
  while (current === rootPath || current.startsWith(`${rootPath}/`)) {
    if (existsSync(current) && lstatSync(current).isSymbolicLink()) throw new CompatibilityError(409, "symbolic links are not allowed", "symlink_not_allowed");
    if (current === rootPath) break;
    const parent = resolve(current, "..");
    if (parent === current) break;
    current = parent;
  }
  if (!existsSync(rootPath)) mkdirSync(rootPath, { recursive: true, mode: 0o700 });
  const realRoot = realpathSync(rootPath);
  const realParent = realpathSync(resolve(target, ".."));
  if (realParent !== realRoot && !realParent.startsWith(`${realRoot}/`)) throw new CompatibilityError(409, "storage path escaped its root", "storage_path_escape");
  return target;
}

function tenantOf(principal) {
  return text(principal?.tenant_id || principal?.tenant || principal?.organization_id || "", 160);
}

function rejectUnsafeFields(fields, depth = 0) {
  if (!isObject(fields) && !Array.isArray(fields)) return;
  if (depth > 6) throw new CompatibilityError(422, "request body nesting is too deep", "invalid_body");
  for (const [key, value] of Object.entries(fields)) {
    const normalized = String(key).toLowerCase().replace(/[\s-]+/g, "_");
    if (CONSOLE_FORBIDDEN_FIELDS.has(normalized)) {
      throw new CompatibilityError(422, `${key} is not accepted; use an opaque file_id`, "opaque_file_id_required");
    }
    rejectUnsafeFields(value, depth + 1);
  }
}

function consoleKind(filename) {
  const extension = extname(String(filename || "")).toLowerCase();
  if (extension === ".md" || extension === ".markdown") return "markdown";
  if (extension === ".csv" || extension === ".tsv") return "csv";
  if (extension === ".html" || extension === ".htm") return "html";
  if (extension === ".mmd" || extension === ".mermaid") return "mermaid";
  if (extension === ".pdf") return "pdf";
  if (IMAGE_EXTENSIONS.has(extension)) return "image";
  if (AUDIO_EXTENSIONS.has(extension)) return "audio";
  if (VIDEO_EXTENSIONS.has(extension)) return "video";
  if ([".xlsx", ".xlsm", ".ods"].includes(extension)) return "sheet";
  if ([".pptx", ".odp"].includes(extension)) return "slides";
  if ([".docx", ".odt", ".rtf"].includes(extension)) return "doc";
  if (TEXT_EXTENSIONS.has(extension)) return "text";
  return "binary";
}

function displayPath(row) {
  const session = String(row?.session_id || "").replace(/[^A-Za-z0-9_-]/g, "_").slice(0, 160) || "unscoped";
  const name = String(row?.filename || "file").replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 180) || "file";
  return `session://${session}/${name}`;
}

function redactedPreview(value) {
  return String(value || "").replace(SENSITIVE_PREVIEW_RE, (match) => {
    const index = match.search(/[:=]/);
    return index >= 0 ? `${match.slice(0, index + 1)}[REDACTED]` : "[REDACTED]";
  });
}

function cleanRow(row) {
  if (!row) return null;
  return {
    id: String(row.id),
    filename: String(row.filename),
    mime_type: String(row.mime_type),
    size: Number(row.size || 0),
    sha256: String(row.sha256),
    parse_status: String(row.parse_status),
    parser: String(row.parser || ""),
    delegation: row.delegation ? String(row.delegation) : null,
    session_id: String(row.session_id || ""),
    tenant_id: String(row.tenant_id || ""),
    kind: String(row.kind || consoleKind(row.filename)),
    action: String(row.action || "upload"),
    changes: Number(row.changes || 1),
    source: String(row.source || "node_fixture"),
    created_at: Number(row.created_at || 0),
    updated_at: Number(row.updated_at || 0),
    expires_at: Number(row.expires_at || 0),
    download_url: `/v1/files/${encodeURIComponent(String(row.id))}/download`,
    read_url: `/v1/files/${encodeURIComponent(String(row.id))}/read`,
    status_url: `/v1/files/${encodeURIComponent(String(row.id))}/status`,
  };
}

export class IvyeaCompatibilityService {
  constructor({ dataDir, safety = {}, insightFixtureEnabled = false, resultFixtureEnabled = false, phase23FixtureCapabilities = {}, audit, auditLog } = {}) {
    this.dataDir = resolve(String(dataDir || join(process.cwd(), "data")));
    this.filesRoot = join(this.dataDir, "ivyea-compat-files");
    mkdirSync(this.dataDir, { recursive: true, mode: 0o700 });
    if (lstatSync(this.dataDir).isSymbolicLink()) {
      throw new CompatibilityError(409, "data root symbolic links are not allowed", "symlink_not_allowed");
    }
    if (existsSync(this.filesRoot) && lstatSync(this.filesRoot).isSymbolicLink()) {
      throw new CompatibilityError(409, "compatibility file root symbolic links are not allowed", "symlink_not_allowed");
    }
    mkdirSync(this.filesRoot, { recursive: true, mode: 0o700 });
    chmodSync(this.filesRoot, 0o700);
    this.db = openDatabase({ dataDir: this.dataDir, filename: "ivyea_compat.sqlite3" });
    this.safety = safety || {};
    this.insightFixtureEnabled = Boolean(insightFixtureEnabled);
    this.resultFixtureEnabled = Boolean(resultFixtureEnabled);
    this.phase23FixtureCapabilities = {
      market: Boolean(phase23FixtureCapabilities.market),
      playbook: Boolean(phase23FixtureCapabilities.playbook),
      home: Boolean(phase23FixtureCapabilities.home),
    };
    this.audit = typeof audit === "function" ? audit : null;
    this.auditLog = typeof auditLog === "function" ? auditLog : null;
    this.rates = new Map();
    this.startedAt = Date.now();
    this.closed = false;
    this._initialize();
  }

  _initialize() {
    this.db.exec(`
      CREATE TABLE IF NOT EXISTS compat_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS compat_skills (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, domain TEXT NOT NULL, version TEXT NOT NULL,
        description TEXT NOT NULL, triggers_json TEXT NOT NULL, capabilities_json TEXT NOT NULL,
        source TEXT NOT NULL, trust TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
        created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
      );
      CREATE TABLE IF NOT EXISTS compat_skill_selection (
        owner TEXT NOT NULL, session_id TEXT NOT NULL, skill_id TEXT NOT NULL,
        selected INTEGER NOT NULL DEFAULT 1, updated_at INTEGER NOT NULL,
        PRIMARY KEY (owner, session_id, skill_id)
      );
      CREATE TABLE IF NOT EXISTS compat_files (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, session_id TEXT NOT NULL,
        tenant_id TEXT NOT NULL DEFAULT '', filename TEXT NOT NULL, mime_type TEXT NOT NULL, extension TEXT NOT NULL,
        size INTEGER NOT NULL, sha256 TEXT NOT NULL, storage_name TEXT NOT NULL,
        parse_status TEXT NOT NULL, parser TEXT NOT NULL, delegation TEXT NOT NULL DEFAULT '',
        idempotency_key TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
        kind TEXT NOT NULL DEFAULT '', action TEXT NOT NULL DEFAULT 'upload',
        changes INTEGER NOT NULL DEFAULT 1, first_seen INTEGER NOT NULL DEFAULT 0,
        last_seen INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT 'node_fixture'
      );
      CREATE TABLE IF NOT EXISTS compat_workspaces (
        name TEXT NOT NULL, owner TEXT NOT NULL, tenant_id TEXT NOT NULL DEFAULT '',
        path_display TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL,
        PRIMARY KEY (name, owner, tenant_id)
      );
      CREATE INDEX IF NOT EXISTS compat_workspaces_scope_idx ON compat_workspaces(owner, tenant_id, created_at);
      CREATE UNIQUE INDEX IF NOT EXISTS compat_files_idempotency_idx
        ON compat_files(owner, session_id, idempotency_key) WHERE idempotency_key <> '';
      CREATE INDEX IF NOT EXISTS compat_files_scope_idx ON compat_files(owner, session_id, created_at DESC);
    `);
    const fileColumns = new Set(this.db.prepare("PRAGMA table_info(compat_files)").all().map((row) => String(row.name)));
    const additions = [
      ["tenant_id", "TEXT NOT NULL DEFAULT ''"], ["kind", "TEXT NOT NULL DEFAULT ''"],
      ["action", "TEXT NOT NULL DEFAULT 'upload'"], ["changes", "INTEGER NOT NULL DEFAULT 1"],
      ["first_seen", "INTEGER NOT NULL DEFAULT 0"], ["last_seen", "INTEGER NOT NULL DEFAULT 0"],
      ["source", "TEXT NOT NULL DEFAULT 'node_fixture'"],
    ];
    for (const [name, definition] of additions) {
      if (!fileColumns.has(name)) this.db.exec(`ALTER TABLE compat_files ADD COLUMN ${name} ${definition}`);
    }
    this.db.exec("UPDATE compat_files SET first_seen=created_at WHERE first_seen=0");
    this.db.exec("UPDATE compat_files SET last_seen=updated_at WHERE last_seen=0");
    this.db.exec("DROP INDEX IF EXISTS compat_files_idempotency_idx");
    this.db.exec(`CREATE UNIQUE INDEX IF NOT EXISTS compat_files_idempotency_idx
      ON compat_files(owner, tenant_id, session_id, idempotency_key) WHERE idempotency_key <> ''`);
    this.db.exec("CREATE INDEX IF NOT EXISTS compat_files_console_scope_idx ON compat_files(owner, tenant_id, session_id, last_seen DESC)");
    const existing = this.db.prepare("SELECT value FROM compat_meta WHERE key=?").get("schema_version");
    if (existing && Number(existing.value) > IVYEA_COMPAT_SCHEMA_VERSION) {
      throw new CompatibilityError(503, "compatibility store schema is newer than this runtime", "future_schema");
    }
    if (!existing) this.db.prepare("INSERT INTO compat_meta (key,value) VALUES (?,?)").run("schema_version", String(IVYEA_COMPAT_SCHEMA_VERSION));
    const fixtures = this._loadSkillFixtures();
    const now = Date.now();
    transaction(this.db, (db) => {
      for (const skill of fixtures) {
        db.prepare(`INSERT OR IGNORE INTO compat_skills
          (id,title,domain,version,description,triggers_json,capabilities_json,source,trust,enabled,created_at,updated_at)
          VALUES (?,?,?,?,?,?,?,?,?,?,?,?)`).run(
          skill.id, skill.title, skill.domain, skill.version, skill.description,
          encodeJson(skill.triggers), encodeJson(skill.capabilities), "node_fixture", "builtin_fixture", 1, now, now,
        );
      }
    });
  }

  _loadSkillFixtures() {
    let values = [];
    try { values = JSON.parse(readFileSync(FIXTURE_PATH, "utf8")); } catch { values = []; }
    if (!Array.isArray(values)) values = [];
    return values.filter((item) => isObject(item) && /^[a-z0-9][a-z0-9._-]{1,100}$/i.test(String(item.id || ""))).map((item) => ({
      id: text(item.id, 120), title: text(item.title || item.id, 200), domain: text(item.domain || "general", 80),
      version: text(item.version || "1.0.0", 40), description: text(item.description, 800),
      triggers: Array.isArray(item.triggers) ? item.triggers.map((entry) => text(entry, 80)).filter(Boolean).slice(0, 20) : [],
      capabilities: Array.isArray(item.capabilities) ? item.capabilities.map((entry) => text(entry, 80)).filter(Boolean).slice(0, 20) : [],
    }));
  }

  _audit(principal, action, target = "", detail = {}, status = "ok", sessionId = "") {
    try {
      this.audit?.({ principal, sessionId, action: `compat.${action}`, toolName: target, status, detail });
    } catch {
      // Audit failures do not change the compatibility response.
    }
  }

  _skillSelection(owner, sessionId) {
    if (!sessionId) return new Set();
    return new Set(this.db.prepare("SELECT skill_id FROM compat_skill_selection WHERE owner=? AND session_id=? AND selected=1").all(owner, sessionId).map((row) => String(row.skill_id)));
  }

  _skillView(row, selection) {
    return {
      id: String(row.id), title: String(row.title), domain: String(row.domain), version: String(row.version),
      description: String(row.description), triggers: parseJson(row.triggers_json, []),
      capabilities: parseJson(row.capabilities_json, []), source: String(row.source), trust: String(row.trust),
      enabled: Boolean(row.enabled), selected: selection.has(String(row.id)), executable: false, installable: false,
      trust_boundary: "builtin_fixture_only",
    };
  }

  _skills(principal, query = "", limit = 50, sessionId = "") {
    const owner = ownerOf(principal);
    const selection = this._skillSelection(owner, sessionId);
    const needle = text(query, 1000).toLowerCase();
    const rows = this.db.prepare("SELECT * FROM compat_skills ORDER BY id ASC").all().filter((row) => {
      if (!needle) return true;
      return [row.id, row.title, row.domain, row.description, row.triggers_json].some((value) => String(value).toLowerCase().includes(needle));
    }).slice(0, Math.max(1, Math.min(Number(limit) || 50, 50)));
    return rows.map((row) => this._skillView(row, selection));
  }

  _skillRow(id) {
    const row = this.db.prepare("SELECT * FROM compat_skills WHERE id=?").get(text(id, 120));
    if (!row) throw new CompatibilityError(404, "skill not found", "skill_not_found");
    return row;
  }

  _selectSkill(principal, body, forcedId = "", request = { headers: {} }) {
    if (!isObject(body)) throw new CompatibilityError(422, "request body must be an object", "invalid_body");
    const id = text(forcedId || body.skill_id || body.id, 120);
    const row = this._skillRow(id);
    if (!row.enabled) throw new CompatibilityError(409, "skill is disabled", "skill_disabled");
    const sessionId = sessionFrom(request, body);
    const selected = body.selected !== false;
    const owner = ownerOf(principal);
    if (!sessionId) throw new CompatibilityError(422, "session_id is required for skill selection", "missing_session_id");
    if (selected) {
      this.db.prepare(`INSERT INTO compat_skill_selection (owner,session_id,skill_id,selected,updated_at)
        VALUES (?,?,?,?,?) ON CONFLICT(owner,session_id,skill_id) DO UPDATE SET selected=excluded.selected,updated_at=excluded.updated_at`)
        .run(owner, sessionId, row.id, 1, Date.now());
    } else {
      this.db.prepare("DELETE FROM compat_skill_selection WHERE owner=? AND session_id=? AND skill_id=?").run(owner, sessionId, row.id);
    }
    this._audit(principal, selected ? "skill_select" : "skill_unselect", row.id, { session_id: sessionId });
    const fresh = { ...row, enabled: row.enabled };
    return { ok: true, skill: this._skillView(fresh, selected ? new Set([row.id]) : new Set()), session_id: sessionId, selected };
  }

  _toggleSkill(principal, id, enabled) {
    if (!isAdmin(principal)) throw new CompatibilityError(403, "administrator permission is required", "admin_required");
    const row = this._skillRow(id);
    this.db.prepare("UPDATE compat_skills SET enabled=?,updated_at=? WHERE id=?").run(enabled ? 1 : 0, Date.now(), row.id);
    if (!enabled) this.db.prepare("DELETE FROM compat_skill_selection WHERE skill_id=?").run(row.id);
    this._audit(principal, enabled ? "skill_enable" : "skill_disable", row.id, {});
    return { ok: true, skill: this._skillView({ ...row, enabled: enabled ? 1 : 0 }, new Set()), enabled };
  }

  _capabilities() {
    return {
      ...ivyeaRuntimeCompatibility().capabilities,
      runtime_compatibility: true,
      system_bootstrap: true, manifest: true, skills_list: true, skills_search: true, skills_selection: true,
      skills_enable_disable: true, files_metadata: true, files_upload: true, files_import: true, files_download: true,
      files_read_text: true, files_parse_status: true, files_delete: true, files_cleanup: true,
      console_files: true, console_files_metadata: true, console_files_list: true, console_files_text: true,
      console_files_raw: true, console_files_upload: true, console_files_import: true, console_files_delete: true,
      console_files_pagination: true, console_files_range_download: true, console_files_owner_session_scope: true,
      console_workspaces_fixture: true,
      ivyea_agent_console_workspaces_local: true,
      ivyea_agent_console_workspaces_owner_scope: true,
      ivyea_agent_console_workspaces_tenant_scope: true,
      ivyea_agent_console_workspaces_session_scope: false,
      ivyea_agent_console_workspaces_paths: false,
      ivyea_agent_console_workspaces_writes: false,
      ivyea_agent_console_agent_alias_local: true,
      ivyea_agent_console_agent_owner_scope: true,
      ivyea_agent_console_agent_tenant_scope: false,
      ivyea_agent_console_agent_session_scope: true,
      ivyea_agent_console_agent_redaction: true,
      ivyea_agent_console_files_aliases_local: true,
      ivyea_agent_console_files_aliases_owner_scope: true,
      ivyea_agent_console_files_aliases_tenant_scope: true,
      ivyea_agent_console_files_aliases_session_scope: true,
      ivyea_agent_console_files_aliases_paths: false,
      ivyea_agent_console_files_aliases_text: true,
      ivyea_agent_console_files_aliases_raw: true,
      ivyea_agent_console_files_aliases_upload: false,
      ivyea_agent_console_files_aliases_parser: false,
      agent_files_opaque_alias: true,
      media_files_metadata: true, media_files_upload: true, media_files_download: true, media_files_cleanup: true,
      media_file_processing: true, media_file_processing_jobs: true, media_file_processing_sse_replay: true,
      media_file_processing_input: "scoped_opaque_file_id_only", media_file_processing_result_archive: this.resultFixtureEnabled,
      native_exports_csv_json_markdown_html: true, delegated_exports_xlsx_pdf_pptx_psd: true,
      desktop_capabilities: true, desktop_status: true, desktop_plan_only: true,
      service_status: true, service_health: true, service_config_check: true, service_logs: true,
      service_logs_source: "node_compat_audit", service_logs_principal_scope: true, service_logs_session_filter: true,
      ivyea_agent_status_local: true, ivyea_agent_version_local: true,
      ivyea_agent_skills_list_local: true, ivyea_agent_skills_search_local: true,
      ivyea_agent_model_providers_local: true, ivyea_agent_provider_models_local: true,
      ivyea_agent_provider_model_refresh: false, ivyea_agent_provider_probe: false,
      ivyea_agent_skill_mutations: false, ivyea_agent_skill_installation: false,
      ivyea_agent_upgrade: false, ivyea_agent_sidecar_fallthrough: true,
      console_agent_brief: true, console_session_metadata: true, console_session_import: true,
      console_approvals: true, console_presets: true, console_owner_scope: true,
      console_external_index: false, console_sidecar_index: false,
      search_config_status: true, search_config_clear: true, search_external_configure: false,
      search_provider_probe: false, search_external_transport: false,
      service_control: false,
      auth_status: false, auth_flows: false, feishu_config_status: true, feishu_configure: false,
      feishu_config_status_only: true, feishu_external_transport: false, feishu_oauth: false,
      sif_config_status: true, sif_configure: false, sif_status_only: true, sif_external_transport: false, sif_oauth: false,
      amazon_config_status: true, amazon_configure: false, settings_effects: true,
      settings_effects_schema_version: SETTINGS_EFFECTS_SCHEMA_VERSION,
      business_readonly_fixture_aliases: true, business_external_transport: false, business_writes: false,
      insight_fixture_jobs: this.insightFixtureEnabled, insight_fixture_sse_replay: this.insightFixtureEnabled,
      insight_external_transport: false,
      result_fixture_archive: this.resultFixtureEnabled, result_fixture_index: this.resultFixtureEnabled,
      result_read_pagination: this.resultFixtureEnabled, result_sse_replay: this.resultFixtureEnabled,
      result_native_exports: this.resultFixtureEnabled, result_external_transport: false,
      market_fixture_jobs: this.phase23FixtureCapabilities.market,
      market_fixture_sse_replay: this.phase23FixtureCapabilities.market,
      market_fixture_structured_reads: this.phase23FixtureCapabilities.market,
      playbook_fixture_jobs: this.phase23FixtureCapabilities.playbook,
      playbook_fixture_sse_replay: this.phase23FixtureCapabilities.playbook,
      home_fixture_structured_reads: this.phase23FixtureCapabilities.home,
      market_playbook_external_transport: false,
      external_network: false, child_process: false,
    };
  }

  _bootstrap() {
    const runtimeCompatibility = ivyeaRuntimeCompatibility();
    const sidecar = [
      "ivyea_agent_oauth_and_subscription_auth", "real_ivyea_agent_provider_transport", "feishu_configure_and_actions",
      "amazon_configure_and_actions", "search_provider_configuration_and_probe", "service_process_control", "skill_installation_and_untrusted_skill_execution",
      "full_ivyea_agent_manifest_and_governance", "remote_files_extract_for_pdf_and_legacy_office",
      "ffmpeg_video_audio_processing_and_thumbnail_conversion", "pdf_office_psd_parsing_and_xlsx_pdf_report_builders",
      "desktop_windows_shell_powershell_browser_and_updater_execution", "real_amazon_lingxing_erp_feishu_sif_transports",
    ];
    return {
      ok: true, runtime: "node-native", api_version: IVYEA_COMPAT_API_VERSION,
      compatibility_version: IVYEA_COMPATIBILITY_VERSION, schema_version: IVYEA_COMPAT_SCHEMA_VERSION,
      supported_api_versions: [IVYEA_COMPAT_API_VERSION], complete: false, not_complete: true,
      provider: { mode: "fixture-only", source: "node_fixture", external_enabled: false, network: false },
      runtime_compatibility: runtimeCompatibility,
      capabilities: this._capabilities(),
      settings_effects: settingsEffectCapabilities({ publicView: true }),
      delegation: { fastapi_sidecar: sidecar, status: "explicit" },
      safety: {
        ...this.safety,
        no_child_process: true, no_systemctl: true, no_external_network: true,
        skill_trust_boundary: "builtin_fixture_only", file_path_boundary: "opaque_id_only",
      },
      boundary: "partial_ivyea_agent_compatibility_core",
      message: "This is a safe Node compatibility facade, not a complete IvyeaAgent runtime.",
    };
  }

  _manifest() {
    const bootstrap = this._bootstrap();
    const runtimeCompatibility = ivyeaRuntimeCompatibility();
    return {
      ok: true, name: "ivyea-agent-compat", id: "ivyea-ops-node-compat", version: IVYEA_COMPATIBILITY_VERSION,
      api_version: IVYEA_COMPAT_API_VERSION, schema_version: IVYEA_COMPAT_SCHEMA_VERSION,
      version_compatibility: { supported: [IVYEA_COMPAT_API_VERSION], compatible: true, complete: false },
      runtime: "node-native", provider: bootstrap.provider, capabilities: bootstrap.capabilities,
      runtime_compatibility: runtimeCompatibility,
      settings_effects: bootstrap.settings_effects,
      routes: {
        runtime_native: runtimeCompatibility.routes.native,
        runtime_fixture_only: runtimeCompatibility.routes.fixture_only,
        native: [
          ...runtimeCompatibility.routes.native,
          "/v1/files", "/v1/skills", "/v1/console/agent|sessions|approvals|presets (RuntimeStore fixture metadata)", "/v1/console/sessions/:session_id/files", "/v1/console/files|import|metadata|text|raw", "/v1/console/workspaces (fixture-only)",
          "/v1/agent/files opaque aliases", "/v1/chat/sessions/:session_id/files", "/v1/media/*", "/v1/windows/* (status-only aliases)",
        ],
        fixture_readonly: ["/v1/business/capabilities", "/v1/lingxing/status|accounts|datasets|read/*|audit|dashboard|optimizer/runs|auto/config|auto/runs|help|review/providers|operate/op-types", "/v1/store/inventory|profit", "/v1/cockpit/promotions|ads|ads/hourly|status", "/v1/insight/kinds|options", ...(this.insightFixtureEnabled ? ["/v1/insight/jobs|events|cancel|resume|download (explicit fixture only)"] : []), ...(this.resultFixtureEnabled ? ["/v1/results|result-index|read|events|cancel|resume|download (explicit fixture only)"] : []), ...(this.phase23FixtureCapabilities.market ? ["/v1/market/research|pulse|jobs|events|cancel|resume|download (explicit fixture only)"] : []), ...(this.phase23FixtureCapabilities.playbook ? ["/v1/playbook/generate|jobs|events|cancel|resume|download (explicit fixture only)"] : []), ...(this.phase23FixtureCapabilities.home ? ["/v1/home/pulse|category|category-result|market-series|keyword-pulse (explicit fixture only)"] : []), "/v1/market/history", "/v1/playbook/history", "/v1/home/watch|watch-snapshots|alerts", "/v1/amazon/audit/runners|sources|list|:job_id", "/v1/amazon/listing/demo", "/v1/asin/:asin", "/v1/amazon/asin/inspect"],
        sidecar_required: [...runtimeCompatibility.routes.sidecar_required, "/v1/auth/*", "/v1/config/feishu*", "/v1/config/amazon*", "/v1/config/sif*", "/v1/media/video*", "/v1/exports (xlsx/pdf/pptx/psd/deliverable/brief)", "/v1/system/service/start", "/v1/system/service/stop", "/v1/system/service/autostart", "/api/settings/effects (real side effects)", "/v1/reports", "/v1/results|result-index|read|events|cancel|resume|download (without explicit resultFixtures; Office/PDF formats remain delegated)", "/v1/insight/jobs (real providers or without explicit insightFixtures)", "/v1/market/research", "/v1/playbook/generate", "/v1/home/pulse|category|category-result|market-series|keyword-pulse (without explicit fixtures)", "/v1/amazon/audit/start|clear-failed|:job_id/cancel|:job_id/download (write/download paths)"],
      },
      delegation: bootstrap.delegation, safety: bootstrap.safety, complete: false, not_complete: true,
    };
  }

  _serviceStatus() {
    const settings = loadSettings({ dataDir: this.dataDir });
    return {
      ok: true, runtime: "node-native", service: "ivyea-agent", status: "sidecar_required", available: false,
      configured: Boolean(String(settings.ivyea_agent_url || "").trim()), managed: false, running: false,
      plan_only: true, fail_closed: true, executed: false, sidecar_required: true,
      health_scope: "node_runtime",
      sidecar_health: "not_probed",
      sidecar_probe: false,
      local_runtime: { pid: process.pid, uptime_ms: Math.max(0, Date.now() - this.startedAt), node: process.version },
      controls: { start: false, stop: false, restart: false, autostart: false, reason: "Node compatibility facade cannot control processes" },
      safety: { child_process: false, systemctl: false, shell: false, external_network: false },
    };
  }

  _serviceLogs(principal, request) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const rawLines = url.searchParams.get("lines");
    let lines = 80;
    if (rawLines !== null) {
      const normalized = rawLines.trim();
      if (!/^\d+$/.test(normalized)) throw new CompatibilityError(422, "lines must be a positive integer", "invalid_lines");
      lines = Math.max(1, Math.min(Number.parseInt(normalized, 10), 500));
    }
    const rawSession = url.searchParams.get("session_id");
    const sessionId = rawSession === null ? sessionFrom(request) : text(rawSession, 160);
    if (!SESSION_RE.test(sessionId)) throw new CompatibilityError(422, "invalid session_id", "invalid_session_id");
    const rows = this.auditLog ? this.auditLog({ principal, sessionId, limit: lines }) : [];
    const entries = (Array.isArray(rows) ? rows : []).map((row) => {
      const safeEntry = {
        id: Number(row?.id || 0),
        created: Number(row?.created || 0),
        session_id: text(row?.session_id, 160),
        task_id: text(row?.task_id, 160),
        tool: text(row?.tool, 160),
        action: text(row?.action, 160),
        status: text(row?.status, 80),
        detail: redactValue(row?.detail || {}),
      };
      try {
        if (Buffer.byteLength(JSON.stringify(safeEntry.detail), "utf8") > 4096) safeEntry.detail = { redacted: true, truncated: true };
      } catch {
        safeEntry.detail = { redacted: true, unavailable: true };
      }
      return safeEntry;
    });
    const linesOutput = entries.map((entry) => {
      const stamp = Number.isFinite(entry.created) && entry.created > 0 ? new Date(entry.created).toISOString() : "unknown-time";
      return `${stamp} ${entry.action || "audit"} ${entry.status || "ok"}${entry.tool ? ` ${entry.tool}` : ""}`
        .replace(/[\r\n\t]+/g, " ").slice(0, 512);
    });
    return {
      ok: true,
      runtime: "node-native",
      service: "ivyea-agent",
      status: "sidecar_required",
      available: false,
      logs: { lines: linesOutput, limit: lines, returned: entries.length, entries, source: "node_compat_audit", redacted: true },
      source: "node_compat_audit",
      provenance: {
        runtime: "node-native", source: "mcp_audit", fixture_only: true, external_transport: false,
        sidecar_logs_available: false, sidecar_probe: false,
        scope: { principal: "current_principal", session_id: sessionId || "all_current_principal_sessions" },
      },
      sidecar_required: true,
      sidecar_logs_available: false,
      sidecar_probe: false,
      plan_only: true,
      fail_closed: true,
      executed: false,
    };
  }

  _servicePlan(action, principal, body = {}, request = { headers: {} }) {
    const sessionId = sessionFrom(request, body);
    this._audit(principal, `service_${action}`, "ivyea-agent", { requested: Object.keys(body || {}).filter((key) => !/(token|secret|password|key)/i.test(key)) }, "sidecar_required", sessionId);
    return {
      ok: false, runtime: "node-native", action, executed: false, plan_only: true, fail_closed: true,
      sidecar_required: true, error: "sidecar_required", boundary: "fastapi_sidecar",
      reason: "Node compatibility facade never starts, stops, restarts, or configures production processes.",
    };
  }

  _configStatus(kind) {
    const settings = loadSettings({ dataDir: this.dataDir });
    let fields;
    if (kind === "feishu") fields = ["alert_app_id", "alert_app_secret", "alert_chat_id", "alert_webhook", "alert_feishu_domain"];
    else if (kind === "sif") fields = ["sif_key"];
    else fields = ["client_id", "client_secret", "refresh_token", "seller_id", "ads_client_id", "ads_client_secret", "ads_refresh_token"];
    const configured = Object.fromEntries(fields.map((field) => [field, { configured: Boolean(String(settings[field] || "").trim()), value: "" }]));
    return {
      ok: true,
      runtime: "node-native",
      provider: kind,
      local_settings: { configured: Object.values(configured).some((item) => item.configured), fields: configured },
      sidecar_required: true,
      boundary: "fastapi_sidecar",
      action: "status_only",
      status_only: true,
      redacted: true,
      external_network: false,
      oauth: false,
      writes: false,
      probe: false,
      policy: { credentials: "redacted", transport: "disabled", writes: "disabled", oauth: "delegated", probe: "disabled" },
    };
  }

  _delegatedConfig(kind, action, principal) {
    this._audit(principal, `config_${kind}_${action}`, kind, {}, "sidecar_required");
    return { ok: false, runtime: "node-native", provider: kind, action, executed: false, sidecar_required: true, error: "sidecar_required", boundary: "fastapi_sidecar", detail: `IvyeaAgent ${kind} configuration remains on the FastAPI sidecar` };
  }

  _authStatus() {
    return {
      ok: true, runtime: "node-native", auth_mode: "ivyea_ops_session", sidecar_required: true, redacted: true,
      providers: AUTH_PROVIDERS.map((id) => ({ id, status: "sidecar_required", ready: false, configured: false, source: "fastapi_sidecar", token: "" })),
    };
  }

  _authDelegation(provider, action, principal) {
    const id = text(provider, 100);
    if (!AUTH_PROVIDERS.includes(id)) throw new CompatibilityError(404, "auth provider not found", "auth_provider_not_found");
    this._audit(principal, `auth_${action}`, id, {}, "sidecar_required");
    return { ok: false, runtime: "node-native", provider: id, action, sidecar_required: true, error: "sidecar_required", boundary: "fastapi_sidecar", detail: "OAuth and subscription credentials remain on the FastAPI/IvyeaAgent sidecar" };
  }

  _rateLimit(owner) {
    const now = Date.now();
    const rows = (this.rates.get(owner) || []).filter((stamp) => now - stamp < 60_000);
    if (rows.length >= IVYEA_COMPAT_MAX_FILES_PER_MINUTE) throw new CompatibilityError(429, "file upload rate limit exceeded", "upload_rate_limited");
    rows.push(now);
    this.rates.set(owner, rows);
  }

  _checkQuota(owner, bytes, additionalFiles = 1) {
    const row = this.db.prepare("SELECT COUNT(*) AS count, COALESCE(SUM(size),0) AS bytes FROM compat_files WHERE owner=?").get(owner);
    if (Number(row?.count || 0) + additionalFiles > IVYEA_COMPAT_MAX_OWNER_FILES) {
      throw new CompatibilityError(413, "owner file quota exceeded", "file_count_quota_exceeded");
    }
    if (Number(row?.bytes || 0) + bytes > IVYEA_COMPAT_MAX_OWNER_BYTES) {
      throw new CompatibilityError(413, "owner byte quota exceeded", "owner_bytes_quota_exceeded");
    }
    const total = this.db.prepare("SELECT COALESCE(SUM(size),0) AS bytes FROM compat_files").get();
    if (Number(total?.bytes || 0) + bytes > IVYEA_COMPAT_MAX_TOTAL_BYTES) {
      throw new CompatibilityError(413, "compatibility storage quota exceeded", "total_bytes_quota_exceeded");
    }
  }

  _ownerDirectory(owner) {
    const directory = join(this.filesRoot, createHash("sha256").update(owner).digest("hex").slice(0, 32));
    assertNoSymlink(this.filesRoot, directory);
    if (!existsSync(directory)) mkdirSync(directory, { recursive: true, mode: 0o700 });
    chmodSync(directory, 0o700);
    return directory;
  }

  _filePath(row) {
    const directory = this._ownerDirectory(String(row.owner));
    const target = safePath(directory, join(directory, String(row.storage_name)));
    assertNoSymlink(directory, target);
    return target;
  }

  _findFile(id, principal, sessionId = "") {
    const value = text(id, 100);
    if (!ID_RE.test(value)) throw new CompatibilityError(400, "invalid file id", "invalid_file_id");
    const row = this.db.prepare("SELECT * FROM compat_files WHERE id=?").get(value);
    if (!row) throw new CompatibilityError(404, "file not found", "file_not_found");
    const owner = ownerOf(principal);
    const tenant = tenantOf(principal);
    if (!isAdmin(principal) && (String(row.owner) !== owner || String(row.tenant_id || "") !== tenant)) throw new CompatibilityError(404, "file not found", "file_not_found");
    if (!isAdmin(principal) && String(row.session_id) && (!sessionId || String(row.session_id) !== sessionId)) throw new CompatibilityError(404, "file not found", "file_not_found");
    if (isAdmin(principal) && sessionId && String(row.session_id) !== sessionId) throw new CompatibilityError(404, "file not found", "file_not_found");
    return row;
  }

  _parseState(extension, bytes) {
    if (TEXT_EXTENSIONS.has(extension) && !bytes.subarray(0, Math.min(bytes.length, 4096)).includes(0)) return { status: "ready", parser: "node-text-v1", delegation: "" };
    if (DELEGATED_EXTENSIONS.has(extension)) return { status: "sidecar_required", parser: "", delegation: "fastapi_sidecar" };
    return { status: "sidecar_required", parser: "", delegation: "fastapi_sidecar" };
  }

  _persistBytes(owner, id, bytes) {
    const directory = this._ownerDirectory(owner);
    const storageName = `${id}.bin`;
    const target = safePath(directory, join(directory, storageName));
    assertNoSymlink(directory, target);
    const temporary = safePath(directory, join(directory, `.${id}.${randomUUID()}.tmp`));
    assertNoSymlink(directory, temporary);
    let fd;
    try {
      fd = openSync(temporary, "wx", 0o600);
      writeFileSync(fd, bytes);
      closeSync(fd);
      fd = undefined;
      chmodSync(temporary, 0o600);
      renameSync(temporary, target);
      chmodSync(target, 0o600);
      return { storageName, target };
    } catch (error) {
      if (fd !== undefined) { try { closeSync(fd); } catch {} }
      try { unlinkSync(temporary); } catch {}
      throw error;
    }
  }

  async _uploadRequest(request, principal) {
    const parsed = await parseUploadRequest(request);
    const fields = isObject(parsed.fields) ? parsed.fields : {};
    rejectUnsafeFields(fields);
    const { filename, extension } = parseFilename(parsed.filename);
    const bytes = Buffer.from(parsed.bytes || []);
    if (!bytes.length) throw new CompatibilityError(400, "file is empty", "empty_file");
    if (bytes.length > IVYEA_COMPAT_MAX_FILE_BYTES) throw new CompatibilityError(413, "file is too large", "file_too_large");
    const mime = fileMime(filename, parsed.mimeType || fields.mime_type || fields.content_type);
    const owner = ownerOf(principal);
    const tenantId = tenantOf(principal);
    const sessionId = sessionFrom(request, fields);
    const key = text(fields.idempotency_key || request.headers["idempotency-key"] || "", 200);
    if (key && !SAFE_IDEMPOTENCY_RE.test(key)) throw new CompatibilityError(422, "idempotency_key is invalid", "invalid_idempotency_key");
    const sha256 = createHash("sha256").update(bytes).digest("hex");
    if (key) {
      const existing = this.db.prepare("SELECT * FROM compat_files WHERE owner=? AND tenant_id=? AND session_id=? AND idempotency_key=?").get(owner, tenantId, sessionId, key);
      if (existing) {
        if (String(existing.sha256) !== sha256) throw new CompatibilityError(409, "idempotency key was already used for another file", "idempotency_conflict");
        return { ok: true, file: cleanRow(existing), replayed: true, runtime: "node-native" };
      }
    }
    this._checkQuota(owner, bytes.length);
    this._rateLimit(owner);
    const id = randomUUID();
    const now = Date.now();
    const state = this._parseState(extension, bytes);
    const persisted = this._persistBytes(owner, id, bytes);
    const row = {
      id, owner, tenant_id: tenantId, session_id: sessionId, filename, mime_type: mime, extension, size: bytes.length,
      sha256, storage_name: persisted.storageName, parse_status: state.status, parser: state.parser,
      delegation: state.delegation, idempotency_key: key, created_at: now, updated_at: now,
      expires_at: now + IVYEA_COMPAT_FILE_TTL_MS, kind: consoleKind(filename), action: "upload",
      changes: 1, first_seen: now, last_seen: now, source: "node_upload",
    };
    try {
      this.db.prepare(`INSERT INTO compat_files
        (id,owner,tenant_id,session_id,filename,mime_type,extension,size,sha256,storage_name,parse_status,parser,delegation,idempotency_key,created_at,updated_at,expires_at,kind,action,changes,first_seen,last_seen,source)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`).run(
        row.id, row.owner, row.tenant_id, row.session_id, row.filename, row.mime_type, row.extension, row.size, row.sha256,
        row.storage_name, row.parse_status, row.parser, row.delegation, row.idempotency_key, row.created_at, row.updated_at, row.expires_at,
        row.kind, row.action, row.changes, row.first_seen, row.last_seen, row.source,
      );
    } catch (error) {
      try { unlinkSync(persisted.target); } catch {}
      if (String(error?.message || error).toLowerCase().includes("unique")) {
        const existing = key && this.db.prepare("SELECT * FROM compat_files WHERE owner=? AND tenant_id=? AND session_id=? AND idempotency_key=?").get(owner, tenantId, sessionId, key);
        if (existing && String(existing.sha256) === row.sha256) return { ok: true, file: cleanRow(existing), replayed: true, runtime: "node-native" };
      }
      throw error;
    }
    this._audit(principal, "file_upload", id, { filename, size: row.size, session_id: sessionId, parse_status: row.parse_status });
    return { ok: true, file: cleanRow(row), replayed: false, runtime: "node-native" };
  }

  async _importRequest(request, principal) {
    const body = safeJsonBody(await readRequest(request));
    rejectUnsafeFields(body);
    const sessionId = sessionFrom(request, body);
    const sourceId = text(body.file_id || body.source_file_id || "", 100);
    let filename = text(body.filename || body.name || "", 180);
    let bytes;
    let mime = "";
    let source = "fixture_import";
    if (sourceId) {
      const sourceRow = this._findConsoleFile(sourceId, principal);
      const sourcePath = this._filePath(sourceRow);
      if (!existsSync(sourcePath)) throw new CompatibilityError(404, "source file content not found", "file_content_not_found");
      const sourceStat = statSync(sourcePath);
      if (!sourceStat.isFile()) throw new CompatibilityError(404, "source file content not found", "file_content_not_found");
      if (sourceStat.size > IVYEA_COMPAT_MAX_FILE_BYTES) throw new CompatibilityError(413, "file is too large", "file_too_large");
      bytes = readFileSync(sourcePath);
      filename ||= String(sourceRow.filename);
      mime = String(sourceRow.mime_type || "");
      source = "opaque_file_import";
    } else {
      const fixture = text(body.fixture || body.fixture_name || "", 100);
      if (fixture) {
        if (!Object.hasOwn(FIXTURE_IMPORTS, fixture)) throw new CompatibilityError(404, "fixture file not found", "fixture_not_found");
        filename ||= fixture;
        bytes = Buffer.from(FIXTURE_IMPORTS[fixture]);
      } else {
        const encoded = body.content_base64 ?? body.data_base64 ?? body.base64;
        bytes = encoded !== undefined ? decodeBase64(encoded)
          : body.content !== undefined ? Buffer.from(String(body.content), "utf8")
            : body.data !== undefined ? (body.encoding === "base64" ? decodeBase64(body.data) : Buffer.from(String(body.data), "utf8")) : Buffer.alloc(0);
        source = "local_upload_import";
      }
    }
    if (!filename) throw new CompatibilityError(422, "filename is required", "missing_filename");
    const parsed = parseFilename(filename);
    bytes = Buffer.from(bytes || []);
    if (!bytes.length) throw new CompatibilityError(400, "file is empty", "empty_file");
    if (bytes.length > IVYEA_COMPAT_MAX_FILE_BYTES) throw new CompatibilityError(413, "file is too large", "file_too_large");
    mime = fileMime(parsed.filename, body.mime_type || body.content_type || mime);
    const owner = ownerOf(principal);
    const tenantId = tenantOf(principal);
    const key = text(body.idempotency_key || request.headers["idempotency-key"] || "", 200);
    if (key && !SAFE_IDEMPOTENCY_RE.test(key)) throw new CompatibilityError(422, "idempotency_key is invalid", "invalid_idempotency_key");
    const sha256 = createHash("sha256").update(bytes).digest("hex");
    if (key) {
      const existing = this.db.prepare("SELECT * FROM compat_files WHERE owner=? AND tenant_id=? AND session_id=? AND idempotency_key=?").get(owner, tenantId, sessionId, key);
      if (existing) {
        if (String(existing.sha256) !== sha256) throw new CompatibilityError(409, "idempotency key was already used for another file", "idempotency_conflict");
        return { ok: true, runtime: "node-native", file: cleanRow(existing), replayed: true, imported: true };
      }
    }
    this._checkQuota(owner, bytes.length);
    this._rateLimit(owner);
    const id = randomUUID();
    const now = Date.now();
    const state = this._parseState(parsed.extension, bytes);
    const persisted = this._persistBytes(owner, id, bytes);
    const row = {
      id, owner, tenant_id: tenantId, session_id: sessionId, filename: parsed.filename, mime_type: mime,
      extension: parsed.extension, size: bytes.length, sha256, storage_name: persisted.storageName,
      parse_status: state.status, parser: state.parser, delegation: state.delegation, idempotency_key: key,
      created_at: now, updated_at: now, expires_at: now + IVYEA_COMPAT_FILE_TTL_MS,
      kind: consoleKind(parsed.filename), action: "import", changes: 1, first_seen: now, last_seen: now, source,
    };
    try {
      this.db.prepare(`INSERT INTO compat_files
        (id,owner,tenant_id,session_id,filename,mime_type,extension,size,sha256,storage_name,parse_status,parser,delegation,idempotency_key,created_at,updated_at,expires_at,kind,action,changes,first_seen,last_seen,source)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`).run(
        row.id, row.owner, row.tenant_id, row.session_id, row.filename, row.mime_type, row.extension, row.size, row.sha256,
        row.storage_name, row.parse_status, row.parser, row.delegation, row.idempotency_key, row.created_at, row.updated_at,
        row.expires_at, row.kind, row.action, row.changes, row.first_seen, row.last_seen, row.source,
      );
    } catch (error) {
      try { unlinkSync(persisted.target); } catch {}
      throw error;
    }
    this._audit(principal, "file_import", id, { filename: row.filename, size: row.size, session_id: sessionId, source });
    return { ok: true, runtime: "node-native", file: cleanRow(row), replayed: false, imported: true };
  }

  _listFiles(principal, request) {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const sessionId = sessionFrom(request, { session_id: url.searchParams.get("session_id") || "" });
    const limit = Math.max(1, Math.min(Number.parseInt(url.searchParams.get("limit") || "50", 10) || 50, 200));
    const offset = Math.max(0, Math.min(Number.parseInt(url.searchParams.get("offset") || "0", 10) || 0, 5000));
    const query = text(url.searchParams.get("q") || url.searchParams.get("query") || "", 200).toLowerCase();
    const args = [];
    const where = [];
    if (isAdmin(principal) && !url.searchParams.get("owner")) {
      if (sessionId) { where.push("session_id=?"); args.push(sessionId); }
    } else {
      where.push("owner=?", "tenant_id=?"); args.push(ownerOf(principal), tenantOf(principal));
      if (sessionId) { where.push("session_id=?"); args.push(sessionId); }
      else where.push("session_id=''" );
    }
    if (query) { where.push("(LOWER(filename) LIKE ? OR LOWER(kind) LIKE ?)"); args.push(`%${query}%`, `%${query}%`); }
    const clause = where.length ? ` WHERE ${where.join(" AND ")}` : "";
    const total = Number(this.db.prepare(`SELECT COUNT(*) AS count FROM compat_files${clause}`).get(...args)?.count || 0);
    const rows = this.db.prepare(`SELECT * FROM compat_files${clause} ORDER BY created_at DESC LIMIT ? OFFSET ?`).all(...args, limit, offset);
    return { ok: true, runtime: "node-native", files: rows.map(cleanRow), total, offset, limit,
      has_more: offset + rows.length < total, owner_scoped: !isAdmin(principal) };
  }

  _consoleFile(row) {
    const path = this._filePath(row);
    const out = {
      id: String(row.id), name: String(row.filename), path: displayPath(row),
      action: String(row.action || "upload"), changes: Number(row.changes || 1),
      last_seen: Number(row.last_seen || row.updated_at || 0), kind: String(row.kind || consoleKind(row.filename)),
      exists: false, size: 0, mtime: 0, previewable: false,
    };
    if (existsSync(path)) {
      const stat = statSync(path);
      if (!stat.isFile()) throw new CompatibilityError(404, "file content not found", "file_content_not_found");
      out.exists = true;
      out.size = Number(stat.size || 0);
      out.mtime = Number(stat.mtimeMs || 0);
      out.previewable = CONSOLE_INLINE_EXTENSIONS.has(String(row.extension || extname(row.filename).toLowerCase()))
        || TEXT_EXTENSIONS.has(String(row.extension || extname(row.filename).toLowerCase()));
    }
    return out;
  }

  _findConsoleFile(id, principal) {
    const value = text(id, 100);
    if (!ID_RE.test(value)) throw new CompatibilityError(400, "invalid file id", "invalid_file_id");
    const row = this.db.prepare("SELECT * FROM compat_files WHERE id=?").get(value);
    if (!row) throw new CompatibilityError(404, "file not found", "file_not_found");
    if (!isAdmin(principal) && (String(row.owner) !== ownerOf(principal) || String(row.tenant_id || "") !== tenantOf(principal))) {
      throw new CompatibilityError(404, "file not found", "file_not_found");
    }
    return row;
  }

  _consoleList(principal, request, requestedSession = "") {
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const sessionId = text(requestedSession || url.searchParams.get("session_id") || "", 160);
    if (!SESSION_RE.test(sessionId)) throw new CompatibilityError(422, "invalid session_id", "invalid_session_id");
    const limit = Math.max(1, Math.min(Number.parseInt(url.searchParams.get("limit") || "60", 10) || 60, 200));
    const offset = Math.max(0, Math.min(Number.parseInt(url.searchParams.get("offset") || "0", 10) || 0, 5000));
    const query = text(url.searchParams.get("q") || url.searchParams.get("query") || "", 200).toLowerCase();
    const args = [];
    const where = [];
    if (!isAdmin(principal)) { where.push("owner=?", "tenant_id=?"); args.push(ownerOf(principal), tenantOf(principal)); }
    if (sessionId) { where.push("session_id=?"); args.push(sessionId); }
    if (query) { where.push("(LOWER(filename) LIKE ? OR LOWER(action) LIKE ? OR LOWER(kind) LIKE ?)"); args.push(`%${query}%`, `%${query}%`, `%${query}%`); }
    const clause = where.length ? ` WHERE ${where.join(" AND ")}` : "";
    const total = Number(this.db.prepare(`SELECT COUNT(*) AS count FROM compat_files${clause}`).get(...args)?.count || 0);
    const rows = this.db.prepare(`SELECT * FROM compat_files${clause} ORDER BY last_seen DESC, created_at DESC LIMIT ? OFFSET ?`).all(...args, limit, offset);
    return { ok: true, runtime: "node-native", files: rows.map((row) => this._consoleFile(row)), total, offset, limit,
      has_more: offset + rows.length < total, owner_scoped: !isAdmin(principal), session_id: sessionId };
  }

  _consoleText(row, principal) {
    const extension = String(row.extension || extname(row.filename).toLowerCase());
    if (CONSOLE_BINARY_EXTENSIONS.has(extension)) {
      throw new CompatibilityError(501, "this file format requires the FastAPI sidecar parser", "sidecar_required");
    }
    const path = this._filePath(row);
    if (!existsSync(path)) throw new CompatibilityError(404, "file content not found", "file_content_not_found");
    const stat = statSync(path);
    if (!stat.isFile()) throw new CompatibilityError(404, "file content not found", "file_content_not_found");
    if (stat.size > IVYEA_COMPAT_MAX_FILE_BYTES) throw new CompatibilityError(413, "file is too large", "file_too_large");
    const bytes = readFileSync(path);
    if (IMAGE_EXTENSIONS.has(extension)) {
      this._audit(principal, "console_file_read", row.id, { kind: "image", size: bytes.length });
      return { ok: true, runtime: "node-native", name: row.filename, path: displayPath(row), kind: "image", text: "", truncated: false, size: bytes.length, raw_available: true };
    }
    if (bytes.subarray(0, Math.min(bytes.length, 4096)).includes(0)) {
      throw new CompatibilityError(501, "binary file preview requires the FastAPI sidecar parser", "sidecar_required");
    }
    const limited = bytes.subarray(0, IVYEA_COMPAT_MAX_CONSOLE_PREVIEW_BYTES);
    const textValue = redactedPreview(limited.toString("utf8"));
    this._audit(principal, "console_file_read", row.id, { kind: consoleKind(row.filename), size: bytes.length, preview_bytes: limited.length });
    return { ok: true, runtime: "node-native", name: row.filename, path: displayPath(row), kind: consoleKind(row.filename), text: textValue,
      truncated: bytes.length > limited.length, size: bytes.length, raw_available: true };
  }

  _consoleRaw(row, principal, request, response) {
    const path = this._filePath(row);
    if (!existsSync(path)) throw new CompatibilityError(404, "file content not found", "file_content_not_found");
    const stat = statSync(path);
    if (!stat.isFile()) throw new CompatibilityError(404, "file content not found", "file_content_not_found");
    if (stat.size > IVYEA_COMPAT_MAX_FILE_BYTES) throw new CompatibilityError(413, "file is too large", "file_too_large");
    const bytes = readFileSync(path);
    const extension = String(row.extension || extname(row.filename).toLowerCase());
    const url = new URL(request.url || "/", "http://ivyea-ops.local");
    const inline = url.searchParams.get("download") === "0" && CONSOLE_INLINE_EXTENSIONS.has(extension);
    const safeName = String(row.filename).replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 120) || "download.bin";
    const range = String(request.headers.range || "");
    let start = 0;
    let end = bytes.length - 1;
    let status = 200;
    if (range) {
      const match = range.match(/^bytes=(\d*)-(\d*)$/);
      if (!match || (!match[1] && !match[2])) throw new CompatibilityError(416, "requested range is invalid", "invalid_range");
      if (!match[1]) {
        const suffix = Number(match[2]);
        if (!Number.isSafeInteger(suffix) || suffix <= 0) throw new CompatibilityError(416, "requested range is invalid", "invalid_range");
        start = Math.max(0, bytes.length - suffix);
        end = bytes.length - 1;
      } else {
        start = Number(match[1]);
        end = match[2] ? Number(match[2]) : Math.min(bytes.length - 1, start + 1024 * 1024 - 1);
      }
      if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 0 || end < start || start >= bytes.length) {
        response.writeHead(416, { "content-range": `bytes */${bytes.length}`, "cache-control": "no-store" });
        response.end();
        return true;
      }
      end = Math.min(end, bytes.length - 1);
      status = 206;
    }
    const body = bytes.subarray(start, end + 1);
    this._audit(principal, "console_file_download", row.id, { size: body.length, range: range || "" });
    response.writeHead(status, {
      "cache-control": "no-store", "content-type": inline ? String(row.mime_type || "application/octet-stream") : "application/octet-stream",
      "content-length": body.length, "content-disposition": `${inline ? "inline" : "attachment"}; filename="${safeName}"`,
      "x-content-type-options": "nosniff", "accept-ranges": "bytes", ...(status === 206 ? { "content-range": `bytes ${start}-${end}/${bytes.length}` } : {}),
      ...(inline ? { "content-security-policy": "sandbox" } : {}),
    });
    response.end(body);
    return true;
  }

  _workspaceList(principal) {
    const rows = this.db.prepare("SELECT * FROM compat_workspaces WHERE owner=? AND tenant_id=? ORDER BY created_at ASC").all(ownerOf(principal), tenantOf(principal));
    return [{ name: "默认工作区", path: "", builtin: true }, ...rows.map((row) => ({ name: String(row.name), path: "", builtin: false }))];
  }

  consoleWorkspaces(principal) {
    return this._workspaceList(principal);
  }

  _workspaceCreate(principal, body) {
    if (!isObject(body)) throw new CompatibilityError(422, "request body must be an object", "invalid_body");
    const { path: requestedPath, ...safeFields } = body;
    rejectUnsafeFields(safeFields);
    const name = text(body.name, 120);
    if (!name || name === "默认工作区") throw new CompatibilityError(400, "workspace name is invalid", "invalid_workspace");
    if (requestedPath) throw new CompatibilityError(501, "filesystem-bound workspaces remain on the FastAPI sidecar", "sidecar_required");
    const now = Date.now();
    this.db.prepare(`INSERT INTO compat_workspaces (name,owner,tenant_id,path_display,created_at) VALUES (?,?,?,?,?)
      ON CONFLICT(name,owner,tenant_id) DO UPDATE SET created_at=excluded.created_at`).run(name, ownerOf(principal), tenantOf(principal), "", now);
    this._audit(principal, "console_workspace_create", name, { fixture_only: true });
    return { ok: true, runtime: "node-native", workspace: { name, path: "", builtin: false }, fixture_only: true };
  }

  _workspaceDelete(principal, name) {
    const value = text(name, 120);
    if (!value || value === "默认工作区") throw new CompatibilityError(400, "builtin workspace cannot be deleted", "invalid_workspace");
    const result = this.db.prepare("DELETE FROM compat_workspaces WHERE name=? AND owner=? AND tenant_id=?").run(value, ownerOf(principal), tenantOf(principal));
    if (!Number(result?.changes || 0)) throw new CompatibilityError(404, "workspace not found", "workspace_not_found");
    this._audit(principal, "console_workspace_delete", value, {});
    return { ok: true, runtime: "node-native", deleted: value, sessions_moved: 0 };
  }

  _fileStatus(row) {
    return { ok: true, runtime: "node-native", file: cleanRow(row), parse_status: row.parse_status, parser: row.parser || null, delegation: row.delegation || null, sidecar_required: row.parse_status === "sidecar_required" };
  }

  _readFile(row, principal) {
    if (row.parse_status !== "ready") throw new CompatibilityError(501, "this file format requires the FastAPI sidecar parser", "sidecar_required");
    const path = this._filePath(row);
    if (!existsSync(path) || !statSync(path).isFile()) throw new CompatibilityError(404, "file content not found", "file_content_not_found");
    const bytes = readFileSync(path);
    if (bytes.length > IVYEA_COMPAT_MAX_FILE_BYTES) throw new CompatibilityError(413, "file is too large", "file_too_large");
    this._audit(principal, "file_read", row.id, { size: bytes.length });
    return { ok: true, runtime: "node-native", file: cleanRow(row), text: bytes.toString("utf8"), truncated: false };
  }

  _downloadFile(row, principal, response) {
    const path = this._filePath(row);
    if (!existsSync(path) || !statSync(path).isFile()) throw new CompatibilityError(404, "file content not found", "file_content_not_found");
    const bytes = readFileSync(path);
    this._audit(principal, "file_download", row.id, { size: bytes.length });
    const safeName = String(row.filename).replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 120) || "download.bin";
    response.writeHead(200, {
      "cache-control": "no-store", "content-type": "application/octet-stream", "content-length": bytes.length,
      "content-disposition": `attachment; filename="${safeName}"`, "x-content-type-options": "nosniff",
    });
    response.end(bytes);
    return true;
  }

  _deleteFile(row, principal) {
    const path = this._filePath(row);
    try { if (existsSync(path)) unlinkSync(path); } catch { throw new CompatibilityError(503, "file cleanup failed", "file_cleanup_failed"); }
    this.db.prepare("DELETE FROM compat_files WHERE id=?").run(row.id);
    this._audit(principal, "file_delete", row.id, {});
    return { ok: true, runtime: "node-native", deleted: row.id };
  }

  _cleanup(principal, body = {}) {
    if (!isObject(body)) throw new CompatibilityError(422, "request body must be an object", "invalid_body");
    const requestedSession = sessionFrom({ headers: {} }, body);
    const before = Number.isInteger(body.before) && body.before > 0 ? body.before : Date.now();
    const rows = isAdmin(principal) && body.all === true && !requestedSession
      ? this.db.prepare("SELECT * FROM compat_files WHERE expires_at<=? OR created_at<=?").all(before, before)
      : this.db.prepare("SELECT * FROM compat_files WHERE owner=? AND tenant_id=? AND (?='' OR session_id=?) AND (expires_at<=? OR created_at<=?)").all(ownerOf(principal), tenantOf(principal), requestedSession, requestedSession, before, before);
    let removed = 0;
    for (const row of rows) {
      try { const path = this._filePath(row); if (existsSync(path)) unlinkSync(path); } catch {}
      this.db.prepare("DELETE FROM compat_files WHERE id=?").run(row.id);
      removed += 1;
    }
    this._audit(principal, "file_cleanup", "", { removed, session_id: requestedSession });
    return { ok: true, runtime: "node-native", removed, ids: rows.map((row) => String(row.id)) };
  }

  async _extract(request, principal) {
    const parsed = await parseUploadRequest(request);
    const { filename, extension } = parseFilename(parsed.filename);
    const bytes = Buffer.from(parsed.bytes || []);
    if (!bytes.length) throw new CompatibilityError(400, "file is empty", "empty_file");
    if (bytes.length > IVYEA_COMPAT_MAX_FILE_BYTES) throw new CompatibilityError(413, "file is too large", "file_too_large");
    const state = this._parseState(extension, bytes);
    if (state.status !== "ready") throw new CompatibilityError(501, "this file format requires the FastAPI sidecar parser", "sidecar_required");
    this._audit(principal, "file_extract", "", { filename, size: bytes.length });
    return { ok: true, runtime: "node-native", filename, text: bytes.toString("utf8"), warnings: [], parser: state.parser, sidecar_required: false };
  }

  _json(response, status, payload) {
    response.writeHead(status, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
    response.end(JSON.stringify(payload));
  }

  _methodGuard(pathname, method, response) {
    const exact = new Map([
      ["/v1/system/bootstrap", ["GET"]], ["/v1/manifest", ["GET"]],
      ["/v1/skills", ["GET"]], ["/v1/skills/search", ["GET"]], ["/v1/skills/select", ["POST"]],
      ["/v1/files", ["GET", "POST"]], ["/v1/files/upload", ["POST"]], ["/v1/files/import", ["POST"]],
      ["/v1/files/extract", ["POST"]], ["/v1/files/cleanup", ["POST"]],
      ["/v1/console/files", ["GET", "POST"]], ["/v1/console/files/import", ["POST"]],
      ["/v1/console/agent", ["GET"]], ["/v1/console/sessions", ["GET", "POST"]], ["/v1/console/sessions/import", ["POST"]],
      ["/v1/console/approvals/pending", ["GET"]], ["/v1/console/presets", ["GET", "POST"]],
      ["/v1/console/workspaces", ["GET", "POST"]], ["/v1/agent/files", ["GET", "POST"]],
      ["/v1/agent/files/import", ["POST"]], ["/v1/agent/workspaces", ["GET", "POST"]],
      ["/v1/system/service/status", ["GET"]], ["/v1/system/service/health", ["GET"]],
      ["/v1/system/service/config", ["GET"]], ["/v1/system/service/logs", ["GET"]],
      ["/v1/auth", ["GET"]],
    ]);
    let allowed = exact.get(pathname);
    const skillMatch = pathname.match(/^\/v1\/skills\/[^/]+\/(?:enable|disable|select)$/);
    if (skillMatch) allowed = ["POST"];
    const fileMatch = pathname.match(/^\/v1\/files\/[^/]+(?:\/(?:download|read|status|metadata))?$/);
    if (fileMatch && !exact.has(pathname)) allowed = fileMatch[0].endsWith("/download") || fileMatch[0].endsWith("/read") || fileMatch[0].endsWith("/status") || fileMatch[0].endsWith("/metadata") ? ["GET"] : ["GET", "DELETE"];
    const consoleSessionFiles = pathname.match(/^\/v1\/(?:console|agent)\/sessions\/[^/]+\/files$/);
    if (consoleSessionFiles) allowed = ["GET"];
    const consoleFileMatch = pathname.match(/^\/v1\/(?:console|agent)\/files\/[^/]+(?:\/(?:text|raw|download|metadata))?$/);
    if (consoleFileMatch && !exact.has(pathname)) allowed = consoleFileMatch[0].endsWith("/text") || consoleFileMatch[0].endsWith("/raw") || consoleFileMatch[0].endsWith("/download") || consoleFileMatch[0].endsWith("/metadata") ? ["GET"] : ["GET", "DELETE"];
    const workspaceMatch = pathname.match(/^\/v1\/(?:console|agent)\/workspaces\/[^/]+$/);
    if (workspaceMatch) allowed = ["DELETE"];
    const consoleSessionMetadataMatch = pathname.match(/^\/v1\/console\/sessions\/[^/]+(?:\/approvals)?$/);
    if (consoleSessionMetadataMatch && !exact.has(pathname)) allowed = pathname.endsWith("/approvals") ? ["GET"] : ["PATCH", "DELETE"];
    const consolePresetMatch = pathname.match(/^\/v1\/console\/presets\/[^/]+$/);
    if (consolePresetMatch) allowed = ["DELETE"];
    const serviceMatch = pathname.match(/^\/v1\/system\/service\/(?:start|stop|restart|autostart)$/);
    if (serviceMatch) allowed = ["POST"];
    const logsMatch = pathname === "/v1/system/service/logs";
    if (logsMatch) allowed = ["GET"];
    const authMatch = pathname.match(/^\/v1\/auth\/[^/]+\/(?:start|poll|complete|logout)$/);
    if (authMatch) allowed = ["POST"];
    const configMatch = pathname.match(/^\/v1\/config\/(?:feishu|amazon|sif)(?:\/(?:action))?$/);
    if (configMatch) allowed = pathname.endsWith("/action") ? ["POST"] : ["GET", "POST"];
    const searchConfigMatch = pathname === "/v1/config/search";
    if (searchConfigMatch) allowed = ["GET", "POST"];
    if (allowed && !allowed.includes(String(method || "").toUpperCase())) {
      try { response.setHeader("allow", allowed.join(", ")); } catch {}
      throw new CompatibilityError(405, "Method Not Allowed", "method_not_allowed");
    }
  }

  async handle({ request, response, pathname, principal }) {
    this._methodGuard(pathname, request.method, response);
    if (pathname === "/v1/system/bootstrap" && request.method === "GET") { this._json(response, 200, this._bootstrap()); return true; }
    if (pathname === "/v1/manifest" && request.method === "GET") { this._json(response, 200, this._manifest()); return true; }
    if (pathname === "/v1/skills" && request.method === "GET") {
      const url = new URL(request.url || "/", "http://ivyea-ops.local");
      this._json(response, 200, { ok: true, runtime: "node-native", skills: this._skills(principal, "", Number(url.searchParams.get("limit") || 50), sessionFrom(request)), source: "node_fixture", trust_boundary: "builtin_fixture_only", sidecar_required: false });
      return true;
    }
    if (pathname === "/v1/skills/search" && request.method === "GET") {
      const url = new URL(request.url || "/", "http://ivyea-ops.local");
      this._json(response, 200, { ok: true, runtime: "node-native", skills: this._skills(principal, url.searchParams.get("q") || "", Number(url.searchParams.get("limit") || 8), sessionFrom(request)), query: text(url.searchParams.get("q") || "", 1000), source: "node_fixture", trust_boundary: "builtin_fixture_only", sidecar_required: false });
      return true;
    }
    if (pathname === "/v1/skills/select" && request.method === "POST") {
      const body = safeJsonBody(await readRequest(request)); this._json(response, 200, this._selectSkill(principal, body, "", request)); return true;
    }
    const skillMatch = pathname.match(/^\/v1\/skills\/([^/]+)\/(enable|disable|select)$/);
    if (skillMatch && request.method === "POST") {
      const id = decodeURIComponent(skillMatch[1]);
      if (skillMatch[2] === "select") {
        const body = safeJsonBody(await readRequest(request)); this._json(response, 200, this._selectSkill(principal, body, id, request)); return true;
      }
      this._json(response, 200, this._toggleSkill(principal, id, skillMatch[2] === "enable")); return true;
    }
    const consoleSessionMatch = pathname.match(/^\/v1\/(?:console|agent|chat)\/sessions\/([^/]+)\/files$/);
    if (consoleSessionMatch && request.method === "GET") {
      let sessionId;
      try { sessionId = decodeURIComponent(consoleSessionMatch[1]); } catch { throw new CompatibilityError(400, "invalid session_id", "invalid_session_id"); }
      this._json(response, 200, this._consoleList(principal, request, sessionId));
      return true;
    }
    const workspaceRoot = pathname === "/v1/console/workspaces" || pathname === "/v1/agent/workspaces";
    if (workspaceRoot && request.method === "GET") { this._json(response, 200, { ok: true, runtime: "node-native", workspaces: this._workspaceList(principal), fixture_only: true }); return true; }
    if (workspaceRoot && request.method === "POST") { this._json(response, 200, this._workspaceCreate(principal, safeJsonBody(await readRequest(request)))); return true; }
    const workspaceMatch = pathname.match(/^\/v1\/(?:console|agent)\/workspaces\/([^/]+)$/);
    if (workspaceMatch && request.method === "DELETE") {
      let name;
      try { name = decodeURIComponent(workspaceMatch[1]); } catch { throw new CompatibilityError(400, "invalid workspace", "invalid_workspace"); }
      this._json(response, 200, this._workspaceDelete(principal, name));
      return true;
    }
    const consoleFilesRoot = pathname === "/v1/console/files" || pathname === "/v1/agent/files";
    if (consoleFilesRoot && request.method === "GET") { this._json(response, 200, this._consoleList(principal, request)); return true; }
    if (consoleFilesRoot && request.method === "POST") { this._json(response, 201, await this._uploadRequest(request, principal)); return true; }
    const consoleImport = pathname === "/v1/console/files/import" || pathname === "/v1/agent/files/import" || pathname === "/v1/files/import";
    if (consoleImport && request.method === "POST") { this._json(response, 201, await this._importRequest(request, principal)); return true; }
    const consoleFileMatch = pathname.match(/^\/v1\/(?:console|agent)\/files\/([^/]+)(?:\/(text|raw|download|metadata))?$/);
    if (consoleFileMatch) {
      let id;
      try { id = decodeURIComponent(consoleFileMatch[1]); } catch { throw new CompatibilityError(400, "invalid file id", "invalid_file_id"); }
      const row = this._findConsoleFile(id, principal);
      if (request.method === "GET" && !consoleFileMatch[2]) { this._json(response, 200, { ok: true, runtime: "node-native", file: this._consoleFile(row) }); return true; }
      if (request.method === "GET" && consoleFileMatch[2] === "metadata") { this._json(response, 200, { ok: true, runtime: "node-native", file: this._consoleFile(row) }); return true; }
      if (request.method === "GET" && consoleFileMatch[2] === "text") { this._json(response, 200, this._consoleText(row, principal)); return true; }
      if (request.method === "GET" && (consoleFileMatch[2] === "raw" || consoleFileMatch[2] === "download")) return this._consoleRaw(row, principal, request, response);
      if (request.method === "DELETE" && !consoleFileMatch[2]) { this._json(response, 200, this._deleteFile(row, principal)); return true; }
      throw new CompatibilityError(405, "Method Not Allowed", "method_not_allowed");
    }
    if (pathname === "/v1/files" && request.method === "GET") { this._json(response, 200, this._listFiles(principal, request)); return true; }
    if ((pathname === "/v1/files" || pathname === "/v1/files/upload") && request.method === "POST") { this._json(response, 200, await this._uploadRequest(request, principal)); return true; }
    if (pathname === "/v1/files/extract" && request.method === "POST") { this._json(response, 200, await this._extract(request, principal)); return true; }
    if (pathname === "/v1/files/cleanup" && request.method === "POST") { this._json(response, 200, this._cleanup(principal, safeJsonBody(await readRequest(request)))); return true; }
    const fileMatch = pathname.match(/^\/v1\/files\/([^/]+)(?:\/(download|read|status|metadata))?$/);
    if (fileMatch) {
      let fileId;
      try { fileId = decodeURIComponent(fileMatch[1]); } catch { throw new CompatibilityError(400, "invalid file id", "invalid_file_id"); }
      const row = this._findFile(fileId, principal, sessionFrom(request));
      if (request.method === "GET" && !fileMatch[2]) { this._json(response, 200, { ok: true, runtime: "node-native", file: cleanRow(row) }); return true; }
      if (request.method === "GET" && fileMatch[2] === "metadata") { this._json(response, 200, { ok: true, runtime: "node-native", file: this._consoleFile(row) }); return true; }
      if (request.method === "GET" && fileMatch[2] === "status") { this._json(response, 200, this._fileStatus(row)); return true; }
      if (request.method === "GET" && fileMatch[2] === "read") { this._json(response, 200, this._readFile(row, principal)); return true; }
      if (request.method === "GET" && fileMatch[2] === "download") return this._downloadFile(row, principal, response);
      if (request.method === "DELETE" && !fileMatch[2]) { this._json(response, 200, this._deleteFile(row, principal)); return true; }
      throw new CompatibilityError(405, "Method Not Allowed", "method_not_allowed");
    }
    if (pathname === "/v1/system/service/status" && request.method === "GET") { this._json(response, 200, this._serviceStatus()); return true; }
    if (pathname === "/v1/system/service/health" && request.method === "GET") { this._json(response, 200, { ...this._serviceStatus(), health: "ok" }); return true; }
    if (pathname === "/v1/system/service/config" && request.method === "GET") { this._json(response, 200, { ok: true, runtime: "node-native", checks: [{ name: "node_runtime", ok: true }, { name: "fastapi_sidecar", ok: false, status: "not_probed" }], sidecar_required: true, fail_closed: true }); return true; }
    const serviceMatch = pathname.match(/^\/v1\/system\/service\/(start|stop|restart|autostart|logs)$/);
    if (serviceMatch) {
      if (serviceMatch[1] === "logs" && request.method === "GET") { this._json(response, 200, this._serviceLogs(principal, request)); return true; }
      if (request.method !== "POST") throw new CompatibilityError(405, "Method Not Allowed", "method_not_allowed");
      const body = safeJsonBody(await readRequest(request)); this._json(response, 501, this._servicePlan(serviceMatch[1], principal, body, request)); return true;
    }
    if (pathname === "/v1/auth" && request.method === "GET") {
      if (!isAdmin(principal)) throw new CompatibilityError(403, "administrator permission is required", "admin_required");
      this._json(response, 200, this._authStatus()); return true;
    }
    const authMatch = pathname.match(/^\/v1\/auth\/([^/]+)\/(start|poll|complete|logout)$/);
    if (authMatch) {
      if (!isAdmin(principal)) throw new CompatibilityError(403, "administrator permission is required", "admin_required");
      if (request.method !== "POST") throw new CompatibilityError(405, "Method Not Allowed", "method_not_allowed");
      if (authMatch[2] === "poll" || authMatch[2] === "complete") await readRequest(request);
      this._json(response, 501, this._authDelegation(authMatch[1], authMatch[2], principal)); return true;
    }
    if (pathname === "/v1/config/search") {
      if (request.method === "GET") {
        this._json(response, 200, searchStatus());
        return true;
      }
      const result = configureSearch(safeJsonBody(await readRequest(request)));
      this._json(response, result.status, result.body);
      return true;
    }
    const configMatch = pathname.match(/^\/v1\/config\/(feishu|amazon|sif)(?:\/(action))?$/);
    if (configMatch) {
      const kind = configMatch[1];
      if (!isAdmin(principal)) throw new CompatibilityError(403, "administrator permission is required", "admin_required");
      if (request.method === "GET" && !configMatch[2]) { this._json(response, 200, this._configStatus(kind)); return true; }
      if (request.method !== "POST") throw new CompatibilityError(405, "Method Not Allowed", "method_not_allowed");
      await readRequest(request, IVYEA_COMPAT_MAX_REQUEST_BYTES);
      this._json(response, 501, this._delegatedConfig(kind, configMatch[2] || "configure", principal)); return true;
    }
    return false;
  }

  status() {
    return {
      version: IVYEA_COMPATIBILITY_VERSION, schema_version: IVYEA_COMPAT_SCHEMA_VERSION, runtime: "node-native",
      skills: Number(this.db.prepare("SELECT COUNT(*) AS count FROM compat_skills").get()?.count || 0),
      files: Number(this.db.prepare("SELECT COUNT(*) AS count FROM compat_files").get()?.count || 0),
      file_bytes: Number(this.db.prepare("SELECT COALESCE(SUM(size),0) AS bytes FROM compat_files").get()?.bytes || 0),
      insight_fixture_jobs: this.insightFixtureEnabled, insight_fixture_sse_replay: this.insightFixtureEnabled,
      fixture_only: true, sidecar_required_controls: true,
    };
  }

  close() {
    if (this.closed) return;
    this.closed = true;
    this.db.close();
  }
}
