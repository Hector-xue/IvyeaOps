import { createHash } from "node:crypto";

import { redactValue } from "./business-store.mjs";

export const BUSINESS_READONLY_MAX_BODY_BYTES = 256 * 1024;
export const BUSINESS_READONLY_MAX_ROWS = 5_000;
export const BUSINESS_READONLY_MAX_RESPONSE_BYTES = 512 * 1024;
export const BUSINESS_READONLY_DEFAULT_TIMEOUT_MS = 30_000;
export const BUSINESS_READONLY_DEFAULT_RATE_LIMIT = Object.freeze({ max: 60, windowMs: 60_000 });

// These are the read contracts selected for this migration slice. The rest of
// the Python registry remains sidecar-owned until its response and permission
// boundaries have been reviewed in the same way.
export const LINGXING_READ_DATASETS = Object.freeze([
  "sellers",
  "fba_stock",
  "asin_profit",
  "product_performance",
  "sp_campaign_report",
  "sp_campaign_hour",
  "promo_coupon",
  "promo_seckill",
  "promo_manage",
  "promo_vip_discount",
  "promo_listing",
]);

const ROUTES = Object.freeze([
  {
    capability: "lingxing.status",
    method: "GET",
    path: "/v1/lingxing/status",
    sidecar_path: "/api/lingxing/status",
    admin_only: true,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "lingxing.accounts",
    method: "GET",
    path: "/v1/lingxing/accounts",
    sidecar_path: "/api/lingxing/accounts",
    admin_only: true,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "lingxing.datasets",
    method: "GET",
    path: "/v1/lingxing/datasets",
    sidecar_path: "/api/lingxing/datasets",
    admin_only: true,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "lingxing.read",
    method: "POST",
    path: "/v1/lingxing/read/{dataset}",
    sidecar_path: "/api/lingxing/read/{dataset}",
    admin_only: true,
    parameters: { query: {}, body: { params: "object", force: "boolean?" }, path: { dataset: "string" } },
  },
  {
    capability: "store.inventory",
    method: "GET",
    path: "/v1/store/inventory",
    sidecar_path: "/api/store/inventory",
    admin_only: true,
    parameters: { query: { sids: "csv<int>?", target_days: "int?", warn_days: "int?", force: "boolean?" }, body: null, path: {} },
  },
  {
    capability: "store.profit",
    method: "GET",
    path: "/v1/store/profit",
    sidecar_path: "/api/store/profit",
    admin_only: true,
    parameters: { query: { sids: "csv<int>?", days: "int?", force: "boolean?" }, body: null, path: {} },
  },
  {
    capability: "cockpit.promotions",
    method: "GET",
    path: "/v1/cockpit/promotions",
    sidecar_path: "/api/cockpit/promotions",
    admin_only: true,
    parameters: { query: { sids: "csv<int>?", horizon_days: "int?", include_ended: "boolean?", force: "boolean?" }, body: null, path: {} },
  },
  {
    capability: "cockpit.ads",
    method: "GET",
    path: "/v1/cockpit/ads",
    sidecar_path: "/api/cockpit/ads",
    admin_only: true,
    parameters: { query: { sids: "csv<int>?", days: "int?", top: "int?", force: "boolean?" }, body: null, path: {} },
  },
  {
    capability: "cockpit.ads_hourly",
    method: "GET",
    path: "/v1/cockpit/ads/hourly",
    sidecar_path: "/api/cockpit/ads/hourly",
    admin_only: true,
    parameters: { query: { sid: "int", campaign_ids: "csv<string>", date: "date?", force: "boolean?" }, body: null, path: {} },
  },
  {
    capability: "cockpit.status",
    method: "GET",
    path: "/v1/cockpit/status",
    sidecar_path: "/api/cockpit/status",
    admin_only: true,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "lingxing.audit",
    method: "GET",
    path: "/v1/lingxing/audit",
    sidecar_path: "/api/lingxing/audit",
    admin_only: true,
    parameters: { query: { limit: "int?" }, body: null, path: {} },
  },
  {
    capability: "lingxing.dashboard",
    method: "GET",
    path: "/v1/lingxing/dashboard",
    sidecar_path: "/api/lingxing/dashboard",
    admin_only: true,
    parameters: { query: { sids: "csv<int>?", days: "int?" }, body: null, path: {} },
  },
  {
    capability: "lingxing.optimizer.runs",
    method: "GET",
    path: "/v1/lingxing/optimizer/runs",
    sidecar_path: "/api/lingxing/optimizer/runs",
    admin_only: true,
    parameters: { query: { sid: "int?", limit: "int?" }, body: null, path: {} },
  },
  {
    capability: "lingxing.optimizer.run",
    method: "GET",
    path: "/v1/lingxing/optimizer/runs/{run_id}",
    sidecar_path: "/api/lingxing/optimizer/runs/{run_id}",
    admin_only: true,
    parameters: { query: {}, body: null, path: { run_id: "string" } },
  },
  {
    capability: "lingxing.optimizer.findings",
    method: "GET",
    path: "/v1/lingxing/optimizer/runs/{run_id}/findings",
    sidecar_path: "/api/lingxing/optimizer/runs/{run_id}/findings",
    admin_only: true,
    parameters: { query: {}, body: null, path: { run_id: "string" } },
  },
  {
    capability: "lingxing.auto.config",
    method: "GET",
    path: "/v1/lingxing/auto/config",
    sidecar_path: "/api/lingxing/auto/config",
    admin_only: true,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "lingxing.auto.runs",
    method: "GET",
    path: "/v1/lingxing/auto/runs",
    sidecar_path: "/api/lingxing/auto/runs",
    admin_only: true,
    parameters: { query: { limit: "int?" }, body: null, path: {} },
  },
  {
    capability: "lingxing.auto.run",
    method: "GET",
    path: "/v1/lingxing/auto/runs/{run_id}",
    sidecar_path: "/api/lingxing/auto/runs/{run_id}",
    admin_only: true,
    parameters: { query: {}, body: null, path: { run_id: "string" } },
  },
  {
    capability: "lingxing.help",
    method: "GET",
    path: "/v1/lingxing/help",
    sidecar_path: "/api/lingxing/help",
    admin_only: true,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "lingxing.review.providers",
    method: "GET",
    path: "/v1/lingxing/review/providers",
    sidecar_path: "/api/lingxing/review/providers",
    admin_only: true,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "lingxing.operate.op-types",
    method: "GET",
    path: "/v1/lingxing/operate/op-types",
    sidecar_path: "/api/lingxing/operate/op-types",
    admin_only: true,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "insight.kinds",
    method: "GET",
    path: "/v1/insight/kinds",
    sidecar_path: "/api/insight/kinds",
    admin_only: false,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "insight.options",
    method: "GET",
    path: "/v1/insight/options",
    sidecar_path: "/api/insight/options",
    admin_only: false,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "market.history",
    method: "GET",
    path: "/v1/market/history",
    sidecar_path: "/api/market/history",
    admin_only: false,
    response_kind: "array",
    item_fields: [["id", "string"], ["mode", "string"], ["query", "string"], ["marketplace", "string"], ["ts", "number"], ["report", "string"]],
    parameters: { query: { data_source: "string?" }, body: null, path: {} },
  },
  {
    capability: "playbook.history",
    method: "GET",
    path: "/v1/playbook/history",
    sidecar_path: "/api/playbook/history",
    admin_only: false,
    response_kind: "array",
    item_fields: [["id", "string"], ["mode", "string"], ["query", "string"], ["marketplace", "string"], ["price", "string"], ["cost", "string"], ["ts", "number"], ["report", "string"]],
    parameters: { query: { query: "string?", data_source: "string?" }, body: null, path: {} },
  },
  {
    capability: "home.watch",
    method: "GET",
    path: "/v1/home/watch",
    sidecar_path: "/api/home/watch",
    admin_only: false,
    response_kind: "array",
    item_fields: [["id", "string"], ["asin", "string"], ["marketplace", "string"], ["data_source", "string"], ["kind", "string"], ["label", "string"], ["ts", "number"]],
    parameters: { query: { data_source: "string?" }, body: null, path: {} },
  },
  {
    capability: "home.watch_snapshots",
    method: "GET",
    path: "/v1/home/watch-snapshots",
    sidecar_path: "/api/home/watch-snapshots",
    admin_only: false,
    response_kind: "array",
    item_fields: [["id", "string"], ["asin", "string"], ["marketplace", "string"], ["data_source", "string"], ["metrics", "object"]],
    parameters: { query: { data_source: "string?" }, body: null, path: {} },
  },
  {
    capability: "home.alerts",
    method: "GET",
    path: "/v1/home/alerts",
    sidecar_path: "/api/home/alerts",
    admin_only: false,
    response_kind: "array",
    item_fields: [["asin", "string"], ["marketplace", "string"], ["kind", "string"], ["metric", "string"], ["ts", "number"]],
    parameters: { query: { data_source: "string?" }, body: null, path: {} },
  },
  {
    capability: "amazon.audit.runners",
    method: "GET",
    path: "/v1/amazon/audit/runners",
    sidecar_path: "/api/amazon/audit/runners",
    admin_only: false,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "amazon.audit.sources",
    method: "GET",
    path: "/v1/amazon/audit/sources",
    sidecar_path: "/api/amazon/audit/sources",
    admin_only: false,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "amazon.audit.list",
    method: "GET",
    path: "/v1/amazon/audit/list",
    sidecar_path: "/api/amazon/audit/list",
    admin_only: false,
    parameters: { query: { limit: "int?" }, body: null, path: {} },
  },
  {
    capability: "amazon.audit.detail",
    method: "GET",
    path: "/v1/amazon/audit/{job_id}",
    sidecar_path: "/api/amazon/audit/{job_id}",
    admin_only: false,
    parameters: { query: {}, body: null, path: { job_id: "string" } },
  },
  {
    capability: "amazon.listing.demo",
    method: "GET",
    path: "/v1/amazon/listing/demo",
    sidecar_path: "/api/amazon/listing/demo",
    admin_only: false,
    parameters: { query: {}, body: null, path: {} },
  },
  {
    capability: "asin.detail",
    method: "GET",
    path: "/v1/asin/{asin}",
    sidecar_path: "/api/asin/{asin}",
    admin_only: false,
    parameters: { query: { marketplace: "string?" }, body: null, path: { asin: "string" } },
  },
  {
    capability: "asin.inspect",
    method: "POST",
    path: "/v1/amazon/asin/inspect",
    sidecar_path: "/api/amazon/asin/inspect",
    admin_only: false,
    risk: "R1",
    parameters: { query: {}, body: { asin: "string" }, path: {} },
  },
]);

const ROUTE_BY_CAPABILITY = new Map(ROUTES.map((route) => [route.capability, route]));
const ROUTE_BY_PATH = new Map(ROUTES.flatMap((route) => [
  [route.path, route],
  [route.sidecar_path, route],
]));
const DATASET_SET = new Set(LINGXING_READ_DATASETS);

// These are the real LingXing registry parameters that have no source-side
// default. Other registry parameters remain opaque and are passed through so
// pagination, dates and future columns are not silently rewritten here.
const REQUIRED_LINGXING_PARAMS = Object.freeze({
  fba_stock: ["sid"],
  product_performance: ["sid"],
  sp_campaign_report: ["sid"],
  sp_campaign_hour: ["campaign_id"],
});
const INTEGER_LINGXING_PARAMS = new Set(["campaign_id", "length", "offset"]);

const REQUIRED_FIELDS = Object.freeze({
  "lingxing.status": [],
  "lingxing.accounts": [["accounts", "array"]],
  "lingxing.datasets": [["datasets", "array"]],
  "lingxing.read": [["dataset", "string"], ["rows", "array"], ["count", "number"], ["synced_at", "string"], ["cached", "boolean"], ["params", "object"]],
  "store.inventory": [["rows", "array"], ["stores", "array"], ["summary", "object"], ["params", "object"], ["synced_at", "string"], ["stale", "string"]],
  "store.profit": [["rows", "array"], ["stores", "array"], ["summary", "object"], ["window", "string"], ["days", "number"], ["stale", "string"]],
  "cockpit.promotions": [["generated_at", "string"], ["source", "string"], ["scope", "object"], ["stores", "array"], ["items", "array"], ["summary", "object"], ["freshness", "object"], ["errors", "array"]],
  "cockpit.ads": [["generated_at", "string"], ["source", "string"], ["scope", "object"], ["totals", "object"], ["prev_totals", "object|null"], ["delta", "object"], ["by_store", "array"], ["by_campaign", "array"], ["campaign_count", "number"], ["configured_campaigns", "number"], ["trend", "array"], ["anomalies", "array"], ["errors", "array"]],
  "cockpit.ads_hourly": [["sid", "number"], ["date", "string"], ["series", "array"], ["truncated", "boolean"], ["max_campaigns", "number"], ["errors", "array"]],
  "cockpit.status": [["lingxing_enabled", "boolean"], ["operate_active", "boolean"], ["fast_lane", "object"], ["sync", "object"], ["op_types", "array"]],
  "lingxing.audit": [["rows", "array"]],
  "lingxing.dashboard": [["scope", "object"], ["totals", "object"], ["prev_totals", "object|null"], ["by_store", "array"], ["by_campaign", "array"], ["trend", "array"]],
  "lingxing.optimizer.runs": [["runs", "array"]],
  "lingxing.optimizer.run": [["id", "string"], ["sid", "number"], ["status", "string"]],
  "lingxing.optimizer.findings": [["findings", "array"], ["data_notes", "array"], ["unsupported", "array"]],
  "lingxing.auto.config": [["config", "object"]],
  "lingxing.auto.runs": [["runs", "array"]],
  "lingxing.auto.run": [["id", "string"], ["status", "string"]],
  "lingxing.help": [["markdown", "string"]],
  "lingxing.review.providers": [["available", "array"], ["review_providers", "array"], ["analysis_provider", "string"], ["personas", "array"], ["rules_doc", "string"], ["rules_doc_default", "string"]],
  "lingxing.operate.op-types": [["op_types", "array"]],
  "insight.kinds": [["configured", "boolean"], ["kinds", "array"]],
  "insight.options": [["sources", "array"], ["default_source", "string"], ["cross_sources", "array"], ["extra_sources", "array"], ["agents", "array"], ["current_agent", "string"]],
  "amazon.audit.runners": [["runners", "array"]],
  "amazon.audit.sources": [["sources", "array"]],
  "amazon.audit.list": [["items", "array"], ["busy", "boolean"]],
  "amazon.audit.detail": [["job_id", "string"], ["asin", "string"], ["marketplace", "string"], ["mode", "string"], ["status", "string"], ["created_at", "string"]],
  "amazon.listing.demo": [["title_score", "number"], ["bullet_count", "number"], ["suggestions", "array"]],
  "asin.detail": [["asin", "string"], ["marketplace", "string"], ["monitor", "object"], ["listing", "array"], ["analyses", "array"], ["audits", "array"], ["errors", "object"]],
  "asin.inspect": [["asin", "string"], ["valid", "boolean"], ["marketplace_hint", "string"], ["note", "string"]],
});

export class BusinessReadonlyError extends Error {
  constructor(status, code, detail, options = {}) {
    super(detail);
    this.name = "BusinessReadonlyError";
    this.status = status;
    this.code = code;
    this.detail = detail;
    this.reason = options.reason || "";
    this.fixture = options.fixture === true;
  }
}

function isPlainObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function clone(value) {
  return structuredClone(value);
}

function text(value, max = 200) {
  return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max);
}

function publicRoute(route) {
  return {
    capability: route.capability,
    risk: route.risk || "R0",
    method: route.method,
    path: route.path,
    api_path: route.sidecar_path,
    sidecar_path: route.sidecar_path,
    response_kind: route.response_kind || "object",
    admin_only: Boolean(route.admin_only),
    surface: "read",
    parameters: clone(route.parameters),
    ownership: "node_fixture_only",
    boundary: "fastapi_sidecar_when_fixture_missing",
  };
}

export function businessReadonlyCapabilities() {
  return ROUTES.map(publicRoute);
}

const RESERVED_AUDIT_IDS = new Set(["download", "start", "cancel", "clear-failed"]);

function dynamicRoute(capability, pathParams) {
  const route = ROUTE_BY_CAPABILITY.get(capability);
  return route ? { ...route, pathParams } : null;
}

export function businessReadonlyRoute(pathname) {
  const path = String(pathname || "");
  const direct = ROUTE_BY_PATH.get(path);
  if (direct) return { ...direct, pathParams: {} };
  const readMatch = path.match(/^(?:\/v1|\/api)\/lingxing\/read\/([^/]+)$/);
  if (readMatch) {
    return dynamicRoute("lingxing.read", { dataset: decodePathComponent(readMatch[1], "dataset") });
  }
  const optimizerFindingsMatch = path.match(/^(?:\/v1|\/api)\/lingxing\/optimizer\/runs\/([^/]+)\/findings$/);
  if (optimizerFindingsMatch) {
    return dynamicRoute("lingxing.optimizer.findings", { run_id: decodePathComponent(optimizerFindingsMatch[1], "run_id") });
  }
  const optimizerRunMatch = path.match(/^(?:\/v1|\/api)\/lingxing\/optimizer\/runs\/([^/]+)$/);
  if (optimizerRunMatch) {
    return dynamicRoute("lingxing.optimizer.run", { run_id: decodePathComponent(optimizerRunMatch[1], "run_id") });
  }
  const autoRunMatch = path.match(/^(?:\/v1|\/api)\/lingxing\/auto\/runs\/([^/]+)$/);
  if (autoRunMatch) {
    return dynamicRoute("lingxing.auto.run", { run_id: decodePathComponent(autoRunMatch[1], "run_id") });
  }
  const auditMatch = path.match(/^(?:\/v1|\/api)\/amazon\/audit\/([^/]+)$/);
  if (auditMatch) {
    const jobId = decodePathComponent(auditMatch[1], "job_id");
    if (RESERVED_AUDIT_IDS.has(jobId.toLowerCase())) return null;
    return dynamicRoute("amazon.audit.detail", { job_id: jobId });
  }
  const asinMatch = path.match(/^(?:\/v1|\/api)\/asin\/([^/]+)$/);
  if (asinMatch) {
    return dynamicRoute("asin.detail", { asin: decodePathComponent(asinMatch[1], "asin") });
  }
  return null;
}

function invalidRequest(code, detail) {
  throw new BusinessReadonlyError(422, code, detail);
}

function decodePathComponent(value, label) {
  try {
    return decodeURIComponent(value);
  } catch {
    throw new BusinessReadonlyError(400, "invalid_path", `invalid ${label}`);
  }
}

function safeIdentifier(value, label) {
  const identifier = text(value, 160).trim();
  if (!identifier || identifier.includes("/") || identifier.includes("\\") || /[\u0000-\u001f\u007f]/.test(identifier)) {
    invalidRequest(`invalid_${label}`, `${label} must be a bounded path identifier`);
  }
  return identifier;
}

function queryValue(url, key, fallback = "") {
  const value = url.searchParams.get(key);
  return value === null ? fallback : value;
}

function parseBool(value, key, fallback = false) {
  if (value === "" || value === undefined || value === null) return fallback;
  const normalized = String(value).trim().toLowerCase();
  if (["1", "true", "yes", "on"].includes(normalized)) return true;
  if (["0", "false", "no", "off"].includes(normalized)) return false;
  invalidRequest(`invalid_${key}`, `${key} must be a boolean`);
}

function parseIntQuery(url, key, fallback, { min = -Infinity, max = Infinity } = {}) {
  const raw = queryValue(url, key, "");
  if (!raw) return fallback;
  if (!/^-?\d+$/.test(raw)) invalidRequest(`invalid_${key}`, `${key} must be an integer`);
  const value = Number(raw);
  if (!Number.isSafeInteger(value)) invalidRequest(`invalid_${key}`, `${key} must be a safe integer`);
  return Math.max(min, Math.min(max, value));
}

function parseSids(url) {
  const raw = queryValue(url, "sids", "").replaceAll("，", ",").trim();
  if (!raw) return [];
  const values = raw.split(",").map((item) => item.trim()).filter(Boolean);
  if (values.length > 200 || values.some((item) => !/^-?\d+$/.test(item))) {
    invalidRequest("invalid_sids", "sids must be a comma-separated integer list");
  }
  return values.map((item) => Number(item));
}

function parseDate(url, key) {
  const value = queryValue(url, key, "").trim();
  if (!value) return "";
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) invalidRequest(`invalid_${key}`, `${key} must be YYYY-MM-DD`);
  return value;
}

function rawQuery(url) {
  const output = {};
  for (const [key, value] of url.searchParams.entries()) {
    if (Object.hasOwn(output, key)) output[key] = Array.isArray(output[key]) ? [...output[key], value] : [output[key], value];
    else output[key] = value;
  }
  return output;
}

export function normalizeBusinessReadonlyRequest(route, { url, body = null } = {}) {
  const inputUrl = url instanceof URL ? url : new URL(String(url || "/"), "http://ivyea-ops.local");
  const pathParams = route.pathParams || {};
  const base = { query: rawQuery(inputUrl), path: clone(pathParams), body: null };

  if (route.capability === "lingxing.read") {
    if (!isPlainObject(body)) invalidRequest("invalid_body", "request body must be an object");
    const keys = Object.keys(body);
    if (keys.some((key) => !["params", "force"].includes(key))) invalidRequest("invalid_body", "unknown LingXing read field");
    if (!isPlainObject(body.params || {})) invalidRequest("invalid_params", "params must be an object");
    if (body.force !== undefined && typeof body.force !== "boolean") invalidRequest("invalid_force", "force must be a boolean");
    const dataset = text(pathParams.dataset, 120);
    if (!DATASET_SET.has(dataset)) invalidRequest("unsupported_dataset", `dataset is outside the migrated read slice: ${dataset}`);
    const params = clone(body.params || {});
    for (const key of REQUIRED_LINGXING_PARAMS[dataset] || []) {
      if (params[key] === undefined || params[key] === null || params[key] === "") {
        invalidRequest(`missing_${key}`, `${key} is required for ${dataset}`);
      }
    }
    for (const key of INTEGER_LINGXING_PARAMS) {
      if (params[key] !== undefined && params[key] !== null && params[key] !== "") {
        const value = typeof params[key] === "string" ? Number(params[key]) : params[key];
        if (!Number.isSafeInteger(value) || value < 0) invalidRequest(`invalid_${key}`, `${key} must be a non-negative integer`);
        params[key] = value;
      }
    }
    return { ...base, path: { dataset }, body: { params, force: body.force === true }, dataset };
  }

  if (route.capability === "asin.inspect") {
    if (!isPlainObject(body)) invalidRequest("invalid_body", "request body must be an object");
    if (typeof body.asin !== "string") invalidRequest("invalid_asin", "asin is required");
    const asin = body.asin.trim().toUpperCase();
    if (!/^[A-Z0-9]{10}$/.test(asin)) invalidRequest("invalid_asin", "ASIN must be exactly 10 alphanumeric characters");
    return { ...base, body: { asin } };
  }

  if (route.capability === "asin.detail") {
    const asin = text(pathParams.asin, 20).trim().toUpperCase();
    if (!/^[A-Z0-9]{10}$/.test(asin)) invalidRequest("invalid_asin", "ASIN must be exactly 10 alphanumeric characters");
    const marketplace = queryValue(inputUrl, "marketplace", "").trim().toUpperCase().slice(0, 12);
    return { ...base, path: { asin }, query: { ...base.query, marketplace }, params: { asin, marketplace } };
  }

  if (route.capability === "store.inventory") {
    return { ...base, params: {
      sids: parseSids(inputUrl),
      target_days: parseIntQuery(inputUrl, "target_days", 60, { min: 7, max: 365 }),
      warn_days: parseIntQuery(inputUrl, "warn_days", 21, { min: 1, max: 180 }),
      force: parseBool(queryValue(inputUrl, "force", ""), "force", false),
    } };
  }

  if (route.capability === "store.profit") {
    return { ...base, params: {
      sids: parseSids(inputUrl),
      days: parseIntQuery(inputUrl, "days", 7, { min: 1, max: 7 }),
      force: parseBool(queryValue(inputUrl, "force", ""), "force", false),
    } };
  }

  if (route.capability === "cockpit.promotions") {
    return { ...base, params: {
      sids: parseSids(inputUrl),
      horizon_days: parseIntQuery(inputUrl, "horizon_days", 30, { min: 1, max: 365 }),
      include_ended: parseBool(queryValue(inputUrl, "include_ended", ""), "include_ended", false),
      force: parseBool(queryValue(inputUrl, "force", ""), "force", false),
    } };
  }

  if (route.capability === "cockpit.ads") {
    return { ...base, params: {
      sids: parseSids(inputUrl),
      days: parseIntQuery(inputUrl, "days", 7, { min: 1, max: 60 }),
      top: parseIntQuery(inputUrl, "top", 25, { min: 1, max: BUSINESS_READONLY_MAX_ROWS }),
      force: parseBool(queryValue(inputUrl, "force", ""), "force", false),
    } };
  }

  if (route.capability === "cockpit.ads_hourly") {
    const sid = parseIntQuery(inputUrl, "sid", null, { min: 1, max: Number.MAX_SAFE_INTEGER });
    if (sid === null) invalidRequest("invalid_sid", "sid is required");
    const rawIds = queryValue(inputUrl, "campaign_ids", "").replaceAll("，", ",");
    const campaignIds = rawIds.split(",").map((item) => item.trim()).filter(Boolean);
    if (!campaignIds.length) invalidRequest("invalid_campaign_ids", "at least one campaign_id is required");
    if (campaignIds.length > 200 || campaignIds.some((item) => item.length > 160)) invalidRequest("invalid_campaign_ids", "campaign_ids is too large");
    return { ...base, params: {
      sid, campaign_ids: campaignIds, date: parseDate(inputUrl, "date"),
      force: parseBool(queryValue(inputUrl, "force", ""), "force", false),
    } };
  }

  if (["lingxing.audit", "lingxing.dashboard"].includes(route.capability)) {
    return { ...base, params: {
      ...(route.capability === "lingxing.audit" ? { limit: parseIntQuery(inputUrl, "limit", 100, { min: 1, max: 500 }) } : {}),
      ...(route.capability === "lingxing.dashboard" ? {
        sids: parseSids(inputUrl),
        days: parseIntQuery(inputUrl, "days", 7, { min: 1, max: 60 }),
      } : {}),
    } };
  }

  if (["lingxing.optimizer.run", "lingxing.optimizer.findings", "lingxing.auto.run", "amazon.audit.detail"].includes(route.capability)) {
    const key = route.capability === "amazon.audit.detail" ? "job_id" : "run_id";
    const identifier = safeIdentifier(pathParams[key], key);
    return { ...base, path: { [key]: identifier }, params: { [key]: identifier } };
  }

  if (["lingxing.optimizer.runs", "lingxing.auto.runs", "amazon.audit.list"].includes(route.capability)) {
    const limit = route.capability === "lingxing.optimizer.runs"
      ? parseIntQuery(inputUrl, "limit", 20, { min: 1, max: 50 })
      : route.capability === "lingxing.auto.runs"
        ? parseIntQuery(inputUrl, "limit", 30, { min: 1, max: 100 })
        : parseIntQuery(inputUrl, "limit", 20, { min: 1, max: 500 });
    return { ...base, params: {
      limit,
      ...(route.capability === "lingxing.optimizer.runs" ? { sid: parseIntQuery(inputUrl, "sid", null, { min: 1, max: Number.MAX_SAFE_INTEGER }) } : {}),
    } };
  }

  if (["market.history", "playbook.history", "home.watch", "home.watch_snapshots", "home.alerts"].includes(route.capability)) {
    const dataSource = text(queryValue(inputUrl, "data_source", "sorftime"), 80).trim() || "sorftime";
    return { ...base, params: {
      data_source: dataSource,
      ...(route.capability === "playbook.history" ? { query: text(queryValue(inputUrl, "query", ""), 240) } : {}),
    } };
  }

  return { ...base, params: {} };
}

function fixtureKey(route, request) {
  if (route.capability === "lingxing.read") return `${route.capability}:${request.dataset}`;
  if (["lingxing.optimizer.run", "lingxing.optimizer.findings", "lingxing.auto.run", "amazon.audit.detail"].includes(route.capability)) {
    const identifier = request.path?.run_id || request.path?.job_id || "";
    return `${route.capability}:${identifier}`;
  }
  return route.capability;
}

function fixtureCandidates(value) {
  if (Array.isArray(value)) return value;
  if (isPlainObject(value) && Array.isArray(value.scopes)) return value.scopes;
  return value === undefined || value === null ? [] : [value];
}

function fixtureScopeMatches(scope, context) {
  if (!isPlainObject(scope)) return false;
  const owner = String(scope.owner ?? "");
  const sessionId = Object.hasOwn(scope, "session_id") ? String(scope.session_id ?? "") : null;
  if (!owner || (owner === "*" && scope.admin_only !== true) || (owner !== "*" && owner !== context.owner)) return false;
  if (scope.admin_only === true && !context.admin) return false;
  return sessionId === null || sessionId === "*" || sessionId === context.sessionId;
}

export class FixtureReadonlyTransport {
  constructor({ fixtures = {} } = {}) {
    if (!isPlainObject(fixtures)) throw new TypeError("businessFixtures must be an object");
    this.fixture = true;
    this.fixtures = fixtures;
  }

  async read({ route, request, context, signal }) {
    const key = fixtureKey(route, request);
    const candidates = fixtureCandidates(this.fixtures[key]);
    const selected = candidates.find((item) => fixtureScopeMatches(item?.scope, context));
    if (!selected) return { missing: true, key };
    if (selected.error || selected.failure) return { error: selected.error || selected.failure, key, fixture: true };
    if (signal?.aborted) throw Object.assign(new Error("fixture transport aborted"), { name: "AbortError" });
    const source = Object.hasOwn(selected, "response") ? selected.response : selected.payload;
    const response = typeof source === "function"
      ? await source({ route: publicRoute(route), request: clone(request), context: { ...context }, signal })
      : source;
    if (response === undefined) return { error: { code: "incomplete_payload", detail: "fixture response is missing" }, key, fixture: true };
    return { response: clone(response), key, fixture: true };
  }
}

function failureStatus(code, supplied) {
  if (Number.isInteger(supplied) && supplied >= 400 && supplied < 600) return supplied;
  if (["timeout", "upstream_timeout", "timed_out"].includes(code)) return 504;
  if (["rate_limit", "rate_limited", "upstream_rate_limited"].includes(code)) return 429;
  if (["permission", "forbidden", "upstream_forbidden"].includes(code)) return 403;
  if (["not_configured", "sidecar_required", "missing_fixture"].includes(code)) return 503;
  return 502;
}

function failureCode(code) {
  if (["timeout", "timed_out"].includes(code)) return "upstream_timeout";
  if (["rate_limit", "rate_limited"].includes(code)) return "upstream_rate_limited";
  if (["permission", "forbidden"].includes(code)) return "upstream_forbidden";
  return code || "upstream_failed";
}

function fieldMatches(value, type) {
  return type === "object" ? isPlainObject(value)
    : type === "object|null" ? value === null || isPlainObject(value)
      : type === "array" ? Array.isArray(value)
        : type === "number" ? typeof value === "number" && Number.isFinite(value)
          : type === "boolean" ? typeof value === "boolean"
            : type === "string" ? typeof value === "string"
              : false;
}

function requiredShape(response, capability, route) {
  if (route.response_kind === "array") {
    if (!Array.isArray(response)) return "response must be an array";
    for (const [index, item] of response.entries()) {
      if (!isPlainObject(item)) return `response item ${index} must be an object`;
      for (const [key, type] of route.item_fields || []) {
        if (!fieldMatches(item[key], type)) return `response item ${index} field ${key} is incomplete`;
      }
    }
    return "";
  }
  if (!isPlainObject(response)) return "response must be an object";
  for (const [key, type] of REQUIRED_FIELDS[capability] || []) {
    if (!fieldMatches(response[key], type)) return `response field ${key} is incomplete`;
  }
  return "";
}

function arrayItemCount(value, limit, state = { count: 0, seen: new Set() }, depth = 0) {
  if (value === null || value === undefined || depth > 8 || state.count > limit) return state.count;
  if (typeof value !== "object") return state.count;
  if (state.seen.has(value)) return state.count;
  state.seen.add(value);
  if (Array.isArray(value)) {
    state.count += value.length;
    for (const item of value) arrayItemCount(item, limit, state, depth + 1);
  } else {
    for (const item of Object.values(value)) arrayItemCount(item, limit, state, depth + 1);
  }
  return state.count;
}

function hasPartialGap(response) {
  if (response.data_gap) return response.data_gap;
  if (typeof response.stale === "string" && response.stale.trim()) return { code: "stale", reason: response.stale };
  if (Array.isArray(response.errors) && response.errors.length) return { code: "partial_upstream", errors: response.errors };
  if (isPlainObject(response.errors) && Object.keys(response.errors).length) return { code: "partial_upstream", errors: response.errors };
  return null;
}

function queryId(route, context, request) {
  const seed = JSON.stringify({ capability: route.capability, path: route.path, owner: context.owner, session_id: context.sessionId, request });
  return createHash("sha256").update(seed).digest("hex");
}

function safeReason(value, fallback) {
  const reason = redactValue(value);
  return typeof reason === "string" ? reason.slice(0, 500) : fallback;
}

export class BusinessReadonlyAdapter {
  constructor({ fixtures = {}, transport = null, timeoutMs = BUSINESS_READONLY_DEFAULT_TIMEOUT_MS, maxRows = BUSINESS_READONLY_MAX_ROWS, maxResponseBytes = BUSINESS_READONLY_MAX_RESPONSE_BYTES, rateLimit = BUSINESS_READONLY_DEFAULT_RATE_LIMIT, clock = Date.now } = {}) {
    this.transport = transport || new FixtureReadonlyTransport({ fixtures });
    if (this.transport.fixture !== true || typeof this.transport.read !== "function") {
      throw new TypeError("businessReadonly transport must be an explicit fixture transport");
    }
    this.timeoutMs = Math.max(1, Number(timeoutMs) || BUSINESS_READONLY_DEFAULT_TIMEOUT_MS);
    this.maxRows = Math.max(1, Number(maxRows) || BUSINESS_READONLY_MAX_ROWS);
    this.maxResponseBytes = Math.max(1024, Number(maxResponseBytes) || BUSINESS_READONLY_MAX_RESPONSE_BYTES);
    this.rateLimit = rateLimit === false
      ? null
      : { max: Math.max(1, Number(rateLimit?.max) || BUSINESS_READONLY_DEFAULT_RATE_LIMIT.max), windowMs: Math.max(1, Number(rateLimit?.windowMs) || BUSINESS_READONLY_DEFAULT_RATE_LIMIT.windowMs) };
    this.clock = clock;
    this.hits = new Map();
  }

  _rateKey(route, context) {
    return `${context.owner}\u0000${context.sessionId}\u0000${route.capability}`;
  }

  _consume(route, context) {
    if (!this.rateLimit) return { ok: true };
    const now = Number(this.clock());
    const key = this._rateKey(route, context);
    const current = (this.hits.get(key) || []).filter((stamp) => now - stamp < this.rateLimit.windowMs);
    if (current.length >= this.rateLimit.max) {
      this.hits.set(key, current);
      return { ok: false, retryAfter: Math.max(1, Math.ceil((this.rateLimit.windowMs - (now - current[0])) / 1000)) };
    }
    current.push(now);
    this.hits.set(key, current);
    return { ok: true };
  }

  _metadata(route, context, request, fixture, source = "fixture") {
    return {
      capability: route.capability,
      surface: "read",
      query_id: queryId(route, context, request),
      provenance: {
        runtime: "node-native",
        source,
        fixture: fixture === true,
        sidecar_path: route.sidecar_path,
        query_id: queryId(route, context, request),
        scope: { owner: context.owner, session_id: context.sessionId },
      },
    };
  }

  _failure(route, context, request, { status, code, detail, fixture = false, reason = "", headers = {} }) {
    const normalizedCode = failureCode(code);
    const body = {
      ok: false,
      error: normalizedCode,
      detail: detail || "Read-only business data is unavailable",
      capability: route.capability,
      surface: "read",
      boundary: "fastapi_sidecar",
      data_gap: { code: normalizedCode, reason: safeReason(reason || detail, "upstream data is unavailable") },
      provenance: this._metadata(route, context, request, fixture, fixture ? "fixture" : "fastapi_sidecar").provenance,
      query_id: "",
    };
    return { status: failureStatus(normalizedCode, status), body: redactValue(body), headers };
  }

  async read({ route, context, request }) {
    const limited = this._consume(route, context);
    if (!limited.ok) {
      const result = this._failure(route, context, request, {
        status: 429,
        code: "rate_limited",
        detail: "read-only business route rate limit exceeded",
        reason: "rate limit exceeded",
        headers: { "retry-after": String(limited.retryAfter) },
      });
      context.audit?.({ status: result.status, code: result.body.error });
      return result;
    }

    const controller = new AbortController();
    let timer;
    let transportResult;
    try {
      const transportPromise = Promise.resolve().then(() => this.transport.read({ route, request, context, signal: controller.signal }));
      const timeoutPromise = new Promise((_, reject) => {
        timer = setTimeout(() => {
          controller.abort();
          reject(Object.assign(new Error("fixture transport timed out"), { name: "AbortError" }));
        }, this.timeoutMs);
        timer.unref?.();
      });
      transportResult = await Promise.race([transportPromise, timeoutPromise]);
    } catch (error) {
      if (timer) clearTimeout(timer);
      const timedOut = error?.name === "AbortError";
      const result = this._failure(route, context, request, {
        status: timedOut ? 504 : 502,
        code: timedOut ? "upstream_timeout" : "upstream_failed",
        detail: timedOut ? "read-only business fixture timed out" : "read-only business fixture failed",
        reason: error?.message || "fixture transport failed",
        fixture: true,
      });
      context.audit?.({ status: result.status, code: result.body.error });
      return result;
    }
    if (timer) clearTimeout(timer);

    if (transportResult?.missing) {
      const result = this._failure(route, context, request, {
        status: 503,
        code: "sidecar_required",
        detail: "read-only business fixture is not configured; FastAPI sidecar remains the source",
        reason: `missing fixture ${transportResult.key || route.capability}`,
      });
      context.audit?.({ status: result.status, code: result.body.error });
      return result;
    }
    if (transportResult?.error) {
      const error = isPlainObject(transportResult.error) ? transportResult.error : { detail: transportResult.error };
      const code = failureCode(text(error.code || "upstream_failed", 80));
      const result = this._failure(route, context, request, {
        status: failureStatus(code, Number(error.status)),
        code,
        detail: "read-only business fixture reported an upstream gap",
        reason: error.detail || error.message || code,
        fixture: transportResult.fixture === true,
      });
      context.audit?.({ status: result.status, code: result.body.error });
      return result;
    }

    const response = transportResult?.response;
    const shapeError = requiredShape(response, route.capability, route);
    if (shapeError) {
      const result = this._failure(route, context, request, {
        status: 502,
        code: "incomplete_payload",
        detail: "read-only business fixture returned an incomplete response",
        reason: shapeError,
        fixture: transportResult?.fixture === true,
      });
      context.audit?.({ status: result.status, code: result.body.error });
      return result;
    }
    if (arrayItemCount(response, this.maxRows) > this.maxRows) {
      const result = this._failure(route, context, request, {
        status: 413,
        code: "response_rows_too_large",
        detail: "read-only business response exceeds the row limit",
        reason: `max rows ${this.maxRows}`,
        fixture: transportResult?.fixture === true,
      });
      context.audit?.({ status: result.status, code: result.body.error });
      return result;
    }

    const safeResponse = redactValue(response);
    const metadata = this._metadata(route, context, request, transportResult?.fixture === true);
    const partial = hasPartialGap(response);
    const body = route.response_kind === "array"
      ? safeResponse
      : { ...safeResponse, ...metadata, ...(partial ? { data_gap: redactValue(partial) } : {}) };
    const serialized = JSON.stringify(body);
    if (Buffer.byteLength(serialized, "utf8") > this.maxResponseBytes) {
      const result = this._failure(route, context, request, {
        status: 413,
        code: "response_too_large",
        detail: "read-only business response exceeds the payload limit",
        reason: `max response bytes ${this.maxResponseBytes}`,
        fixture: transportResult?.fixture === true,
      });
      context.audit?.({ status: result.status, code: result.body.error });
      return result;
    }
    const result = {
      status: 200,
      body: redactValue(body),
      headers: route.response_kind === "array" ? {
        "x-ivyea-query-id": metadata.query_id,
        "x-ivyea-runtime": "node-native",
        "x-ivyea-provenance": JSON.stringify(metadata.provenance),
      } : {},
    };
    context.audit?.({ status: result.status, code: "ok", queryId: metadata.query_id });
    return result;
  }
}
