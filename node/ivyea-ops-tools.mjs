import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const FIXTURE_PATH = fileURLToPath(new URL("./fixtures/ivyea-agent-ops-tools.json", import.meta.url));
const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._:-]{1,120}$/;
const MODULE_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$/;
const PAGE_RE = /^\/[A-Za-z0-9._/?=&%+:#-]*$/;
const SENSITIVE_FIELD_RE = /(?:api[_-]?key|authorization|cookie|local[_-]?storage|session[_-]?storage|password|secret|token)\s*[:=]|Bearer\s+\S+/i;
const CATALOG_SOURCE = "node_ivyea_ops_tools_fixture";
const MAX_QUERY = 200;
const MAX_MODULE = 80;
const MAX_ROWS = 100;

function text(value, max) {
  const result = String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").trim();
  return result.slice(0, max);
}

function validText(value, max) {
  const result = text(value, max);
  return Boolean(result) && !SENSITIVE_FIELD_RE.test(result);
}

function normalizeFixtureRow(row) {
  if (!row || typeof row !== "object" || Array.isArray(row)) return null;
  const name = text(row.name, 120);
  const module = text(row.module, 80).toLowerCase();
  const board = text(row.board, 160);
  const title = text(row.title, 240);
  const description = text(row.description, 800);
  const page = text(row.page, 240);
  if (!NAME_RE.test(name) || !MODULE_RE.test(module) || !validText(board, 160)
    || !validText(title, 240) || !validText(description, 800) || !PAGE_RE.test(page)) return null;
  // A local catalog must never turn a destructive or secret-bearing fixture into
  // a seemingly executable capability. Unsafe rows are omitted at load time.
  if (row.destructive !== false || row.parameters !== undefined || SENSITIVE_FIELD_RE.test(name)) return null;
  return Object.freeze({
    name,
    module,
    board,
    title,
    description,
    risk: text(row.risk || "R0", 20),
    destructive: false,
    long_running: row.long_running === true,
    page,
  });
}

function loadFixtureRows() {
  let raw;
  try {
    raw = JSON.parse(readFileSync(FIXTURE_PATH, "utf8"));
  } catch {
    return [];
  }
  if (!Array.isArray(raw)) return [];
  const rows = raw.map(normalizeFixtureRow).filter(Boolean).slice(0, MAX_ROWS);
  const names = new Set();
  return rows.filter((row) => {
    if (names.has(row.name)) return false;
    names.add(row.name);
    return true;
  });
}

const FIXTURE_ROWS = Object.freeze(loadFixtureRows());
const SEARCHABLE_FIELDS = ["name", "module", "board", "title", "description", "page"];

function normalizedFilter(value, max) {
  return text(value, max).toLowerCase();
}

function matches(row, module, query) {
  if (module && row.module !== module && row.board.toLowerCase() !== module) return false;
  if (!query) return true;
  return SEARCHABLE_FIELDS.some((field) => String(row[field] || "").toLowerCase().includes(query));
}

function publicRow(row) {
  return {
    ...row,
    source: "node_fixture",
    fixture_only: true,
    executable: false,
    metadata_only: true,
    sidecar_required: true,
    execution: "fastapi_sidecar",
  };
}

export const IVYEA_OPS_TOOLS_CATALOG_SOURCE = CATALOG_SOURCE;
export const IVYEA_OPS_TOOLS_FIXTURE_COUNT = FIXTURE_ROWS.length;

export function ivyeaOpsToolsCatalog({ module = "", query = "" } = {}) {
  const normalizedModule = normalizedFilter(module, MAX_MODULE);
  const normalizedQuery = normalizedFilter(query, MAX_QUERY);
  const tools = FIXTURE_ROWS.filter((row) => matches(row, normalizedModule, normalizedQuery)).map(publicRow);
  return {
    ok: true,
    tools,
    total: tools.length,
    modules: [...new Set(tools.map((row) => row.module))].sort(),
    // Python includes the request principal here. A static catalog is deliberately
    // global and cannot claim permission-aware filtering or leak user identity.
    principal: { role: "metadata_only", email: "" },
    runtime: "node-native",
    source: CATALOG_SOURCE,
    fixture_only: true,
    external_transport: false,
    sidecar_required: false,
    catalog_mode: "static_metadata_only",
    execution_available: false,
    execution_delegation: "fastapi_sidecar",
    permission_filtering: "fastapi_sidecar",
    dynamic_catalog: "fastapi_sidecar",
    redacted: true,
    provenance: {
      runtime: "node-native",
      source: CATALOG_SOURCE,
      fixture_only: true,
      external_transport: false,
      redacted: true,
    },
    data_gap: "Node provides deterministic labels only; the live permission-aware catalog and every ops tool execution remain FastAPI sidecar-owned",
    omitted_capabilities: [
      "destructive_tools",
      "listing_publish",
      "lingxing_operate",
      "sellersprite_browser_or_api",
      "external_report_generation",
    ],
  };
}

export function ivyeaOpsToolsUnavailable() {
  return {
    ok: false,
    tools: [],
    total: 0,
    modules: [],
    principal: { role: "metadata_only", email: "" },
    error: "sidecar_required",
    detail: "Node ops-tools metadata requires the local compatibility runtime; FastAPI remains authoritative for the live permission-aware catalog and tool execution",
    runtime: "node-native",
    source: CATALOG_SOURCE,
    fixture_only: true,
    external_transport: false,
    sidecar_required: true,
    catalog_mode: "static_metadata_only",
    execution_available: false,
    execution_delegation: "fastapi_sidecar",
    permission_filtering: "fastapi_sidecar",
    dynamic_catalog: "fastapi_sidecar",
    delegation: "fastapi_sidecar",
    boundary: "fastapi_sidecar",
    redacted: true,
    provenance: {
      runtime: "node-native",
      source: CATALOG_SOURCE,
      fixture_only: true,
      external_transport: false,
      redacted: true,
    },
  };
}
