import { RuntimeMcpError } from "./runtime-mcp.mjs";
import {
  businessReadonlyRoute,
  BusinessReadonlyError,
  normalizeBusinessReadonlyRequest,
} from "./business-readonly.mjs";
import { parseVisibleSnapshot, SellerSpriteError } from "./sellersprite-browser.mjs";

const BUSINESS_PATHS = Object.freeze({
  "lingxing.status": "/v1/lingxing/status",
  "lingxing.accounts": "/v1/lingxing/accounts",
  "lingxing.datasets": "/v1/lingxing/datasets",
  "lingxing.read": "/v1/lingxing/read/{dataset}",
  "store.inventory": "/v1/store/inventory",
  "store.profit": "/v1/store/profit",
  "cockpit.promotions": "/v1/cockpit/promotions",
  "cockpit.ads": "/v1/cockpit/ads",
  "cockpit.ads_hourly": "/v1/cockpit/ads/hourly",
  "cockpit.status": "/v1/cockpit/status",
  "lingxing.audit": "/v1/lingxing/audit",
  "lingxing.dashboard": "/v1/lingxing/dashboard",
  "lingxing.optimizer.runs": "/v1/lingxing/optimizer/runs",
  "lingxing.optimizer.run": "/v1/lingxing/optimizer/runs/{run_id}",
  "lingxing.optimizer.findings": "/v1/lingxing/optimizer/runs/{run_id}/findings",
  "lingxing.auto.config": "/v1/lingxing/auto/config",
  "lingxing.auto.runs": "/v1/lingxing/auto/runs",
  "lingxing.auto.run": "/v1/lingxing/auto/runs/{run_id}",
  "lingxing.help": "/v1/lingxing/help",
  "lingxing.review.providers": "/v1/lingxing/review/providers",
  "lingxing.operate.op-types": "/v1/lingxing/operate/op-types",
  "insight.kinds": "/v1/insight/kinds",
  "insight.options": "/v1/insight/options",
  "market.history": "/v1/market/history",
  "playbook.history": "/v1/playbook/history",
  "home.watch": "/v1/home/watch",
  "home.watch_snapshots": "/v1/home/watch-snapshots",
  "home.alerts": "/v1/home/alerts",
  "amazon.audit.runners": "/v1/amazon/audit/runners",
  "amazon.audit.sources": "/v1/amazon/audit/sources",
  "amazon.audit.list": "/v1/amazon/audit/list",
  "amazon.audit.detail": "/v1/amazon/audit/{job_id}",
  "amazon.listing.demo": "/v1/amazon/listing/demo",
  "asin.detail": "/v1/asin/{asin}",
  "asin.inspect": "/v1/amazon/asin/inspect",
});

const SCHEMAS = Object.freeze({
  "lingxing.status": { type: "object", properties: {} },
  "lingxing.accounts": { type: "object", properties: {} },
  "lingxing.datasets": { type: "object", properties: {} },
  "lingxing.read": {
    type: "object", additionalProperties: false, required: ["dataset"],
    properties: { dataset: { type: "string", minLength: 1, maxLength: 120 }, params: { type: "object" }, force: { type: "boolean" } },
  },
  "store.inventory": {
    type: "object", additionalProperties: false,
    properties: { sids: { type: "array", items: { type: "integer", minimum: 0 }, maxItems: 200 }, target_days: { type: "integer", minimum: 7, maximum: 365 }, warn_days: { type: "integer", minimum: 1, maximum: 180 }, force: { type: "boolean" } },
  },
  "store.profit": {
    type: "object", additionalProperties: false,
    properties: { sids: { type: "array", items: { type: "integer", minimum: 0 }, maxItems: 200 }, days: { type: "integer", minimum: 1, maximum: 7 }, force: { type: "boolean" } },
  },
  "cockpit.promotions": {
    type: "object", additionalProperties: false,
    properties: { sids: { type: "array", items: { type: "integer", minimum: 0 }, maxItems: 200 }, horizon_days: { type: "integer", minimum: 1, maximum: 365 }, include_ended: { type: "boolean" }, force: { type: "boolean" } },
  },
  "cockpit.ads": {
    type: "object", additionalProperties: false,
    properties: { sids: { type: "array", items: { type: "integer", minimum: 0 }, maxItems: 200 }, days: { type: "integer", minimum: 1, maximum: 60 }, top: { type: "integer", minimum: 1, maximum: 5000 }, force: { type: "boolean" } },
  },
  "cockpit.ads_hourly": {
    type: "object", additionalProperties: false, required: ["sid", "campaign_ids"],
    properties: { sid: { type: "integer", minimum: 1 }, campaign_ids: { type: "array", items: { type: "string", minLength: 1, maxLength: 160 }, minItems: 1, maxItems: 200 }, date: { type: "string", maxLength: 10 }, force: { type: "boolean" } },
  },
  "cockpit.status": { type: "object", properties: {} },
  "lingxing.audit": {
    type: "object", additionalProperties: false,
    properties: { limit: { type: "integer", minimum: 1, maximum: 500 } },
  },
  "lingxing.dashboard": {
    type: "object", additionalProperties: false,
    properties: { sids: { type: "array", items: { type: "integer", minimum: 0 }, maxItems: 200 }, days: { type: "integer", minimum: 1, maximum: 60 } },
  },
  "lingxing.optimizer.runs": {
    type: "object", additionalProperties: false,
    properties: { sid: { type: "integer", minimum: 1 }, limit: { type: "integer", minimum: 1, maximum: 50 } },
  },
  "lingxing.optimizer.run": {
    type: "object", additionalProperties: false, required: ["run_id"],
    properties: { run_id: { type: "string", minLength: 1, maxLength: 160 } },
  },
  "lingxing.optimizer.findings": {
    type: "object", additionalProperties: false, required: ["run_id"],
    properties: { run_id: { type: "string", minLength: 1, maxLength: 160 } },
  },
  "lingxing.auto.config": { type: "object", properties: {} },
  "lingxing.auto.runs": {
    type: "object", additionalProperties: false,
    properties: { limit: { type: "integer", minimum: 1, maximum: 100 } },
  },
  "lingxing.auto.run": {
    type: "object", additionalProperties: false, required: ["run_id"],
    properties: { run_id: { type: "string", minLength: 1, maxLength: 160 } },
  },
  "lingxing.help": { type: "object", properties: {} },
  "lingxing.review.providers": { type: "object", properties: {} },
  "lingxing.operate.op-types": { type: "object", properties: {} },
  "insight.kinds": { type: "object", properties: {} },
  "insight.options": { type: "object", properties: {} },
  "market.history": {
    type: "object", additionalProperties: false,
    properties: { data_source: { type: "string", minLength: 1, maxLength: 80 } },
  },
  "playbook.history": {
    type: "object", additionalProperties: false,
    properties: { query: { type: "string", maxLength: 240 }, data_source: { type: "string", minLength: 1, maxLength: 80 } },
  },
  "home.watch": {
    type: "object", additionalProperties: false,
    properties: { data_source: { type: "string", minLength: 1, maxLength: 80 } },
  },
  "home.watch_snapshots": {
    type: "object", additionalProperties: false,
    properties: { data_source: { type: "string", minLength: 1, maxLength: 80 } },
  },
  "home.alerts": {
    type: "object", additionalProperties: false,
    properties: { data_source: { type: "string", minLength: 1, maxLength: 80 } },
  },
  "amazon.audit.runners": { type: "object", properties: {} },
  "amazon.audit.sources": { type: "object", properties: {} },
  "amazon.audit.list": {
    type: "object", additionalProperties: false,
    properties: { limit: { type: "integer", minimum: 1, maximum: 500 } },
  },
  "amazon.audit.detail": {
    type: "object", additionalProperties: false, required: ["job_id"],
    properties: { job_id: { type: "string", minLength: 1, maxLength: 160 } },
  },
  "amazon.listing.demo": { type: "object", properties: {} },
  "asin.detail": {
    type: "object", additionalProperties: false, required: ["asin"],
    properties: { asin: { type: "string", pattern: "^[A-Za-z0-9]{10}$" }, marketplace: { type: "string", maxLength: 12 } },
  },
  "asin.inspect": {
    type: "object", additionalProperties: false, required: ["asin"],
    properties: { asin: { type: "string", pattern: "^[A-Za-z0-9]{10}$" } },
  },
  "listing.stores": { type: "object", properties: {} },
  "listing.product.search": {
    type: "object", additionalProperties: false, required: ["sid", "sku"],
    properties: { sid: { type: "string", minLength: 1, maxLength: 80 }, store_id: { type: "integer", minimum: 0 }, sku: { type: "string", minLength: 1, maxLength: 240 }, asin: { type: "string", maxLength: 240 }, marketplace_id: { type: "string", maxLength: 240 }, product_type: { type: "string", maxLength: 240 } },
  },
  "listing.product.type": {
    type: "object", additionalProperties: false, required: ["sid", "marketplace_id", "product_type"],
    properties: { sid: { type: "string", minLength: 1, maxLength: 80 }, store_id: { type: "integer", minimum: 0 }, marketplace_id: { type: "string", minLength: 1, maxLength: 240 }, product_type: { type: "string", minLength: 1, maxLength: 240 } },
  },
  "listing.erp.evidence": {
    type: "object", additionalProperties: false, required: ["sid", "sku", "asin", "marketplace_id", "product_type"],
    properties: { sid: { type: "string", minLength: 1, maxLength: 80 }, store_id: { type: "integer", minimum: 0 }, sku: { type: "string", minLength: 1, maxLength: 240 }, asin: { type: "string", minLength: 1, maxLength: 240 }, marketplace_id: { type: "string", minLength: 1, maxLength: 240 }, product_type: { type: "string", minLength: 1, maxLength: 240 } },
  },
  "listing.preview": { type: "object", additionalProperties: false, properties: { draft: { type: "object" }, payload: { type: "object" }, current: { type: "object" } } },
  "sellersprite.evidence.query": {
    type: "object", additionalProperties: false, required: ["mode", "query", "snapshot"],
    properties: { mode: { type: "string", enum: ["asin", "category", "keyword"] }, query: { type: "string", minLength: 1, maxLength: 120 }, marketplace: { type: "string", maxLength: 12 }, snapshot: { type: "object" } },
  },
});

const ADMIN_CAPABILITIES = new Set([
  "lingxing.status", "lingxing.accounts", "lingxing.datasets", "lingxing.read",
  "store.inventory", "store.profit", "cockpit.promotions", "cockpit.ads", "cockpit.ads_hourly", "cockpit.status",
  "lingxing.audit", "lingxing.dashboard", "lingxing.optimizer.runs", "lingxing.optimizer.run", "lingxing.optimizer.findings",
  "lingxing.auto.config", "lingxing.auto.runs", "lingxing.auto.run", "lingxing.help", "lingxing.review.providers", "lingxing.operate.op-types",
]);

function object(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

function text(value, max = 240) {
  return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max);
}

function caller(execution = {}) {
  const principal = object(execution.principal);
  const context = object(execution.context);
  const owner = text(context.owner || principal.email || principal.id || "anonymous", 200) || "anonymous";
  const sessionId = text(execution.session_id || context.session_id || context.sessionId || "mcp-default", 160) || "mcp-default";
  return { principal, context, owner, sessionId, admin: String(principal.role || "").toLowerCase() === "admin" || context.admin === true };
}

function stringQuery(value) {
  return Array.isArray(value) ? value.join(",") : String(value ?? "");
}

function queryUrl(path, values = {}) {
  const url = new URL(path, "http://ivyea-ops.local");
  for (const [key, value] of Object.entries(values)) {
    if (value === undefined || value === null || value === "") continue;
    url.searchParams.set(key, stringQuery(value));
  }
  return url;
}

function businessFailure(error, capability) {
  if (error instanceof RuntimeMcpError) throw error;
  const status = Number(error?.status);
  const code = text(error?.code || "business_tool_failed", 80) || "business_tool_failed";
  return {
    ok: false,
    error: code,
    detail: "Node native business fixture is unavailable",
    capability,
    surface: "read",
    boundary: "fastapi_sidecar",
    data_gap: { code, reason: "business fixture request failed" },
    query_id: "",
    provenance: { runtime: "node-native", source: "node-fixture", fixture: true, status: "failed" },
    ...(Number.isInteger(status) ? { http_status: status } : {}),
  };
}

function resultBody(result) {
  const body = result && Object.hasOwn(result, "body") ? result.body : result;
  const httpStatus = Number(result?.status) || 200;
  if (Array.isArray(body)) {
    const queryId = result?.headers?.["x-ivyea-query-id"] || "";
    let provenance = null;
    try { provenance = result?.headers?.["x-ivyea-provenance"] ? JSON.parse(result.headers["x-ivyea-provenance"]) : null; } catch { provenance = null; }
    return {
      items: body,
      count: body.length,
      response_kind: "array",
      http_status: httpStatus,
      ...(queryId ? { query_id: queryId } : {}),
      ...(provenance ? { provenance } : {}),
    };
  }
  return { ...object(body), http_status: httpStatus };
}

function listingContext(execution) {
  const current = caller(execution);
  return { ...current, owner: current.owner, sessionId: current.sessionId };
}

function readonlyHandler(capability, adapter) {
  return async (args, execution) => {
    const current = caller(execution);
    if (ADMIN_CAPABILITIES.has(capability) && !current.admin) {
      throw new RuntimeMcpError(403, "business read capability requires administrator permission", "admin_required");
    }
    const pathTemplate = BUSINESS_PATHS[capability];
    let path = pathTemplate;
    let body = null;
    let url;
    if (capability === "lingxing.read") {
      path = `/v1/lingxing/read/${encodeURIComponent(text(args.dataset, 120))}`;
      body = { params: object(args.params), force: args.force === true };
      url = new URL(path, "http://ivyea-ops.local");
    } else if (["lingxing.optimizer.run", "lingxing.optimizer.findings"].includes(capability)) {
      path = `/v1/lingxing/optimizer/runs/${encodeURIComponent(text(args.run_id, 160))}${capability.endsWith("findings") ? "/findings" : ""}`;
      url = new URL(path, "http://ivyea-ops.local");
    } else if (capability === "lingxing.auto.run") {
      path = `/v1/lingxing/auto/runs/${encodeURIComponent(text(args.run_id, 160))}`;
      url = new URL(path, "http://ivyea-ops.local");
    } else if (capability === "amazon.audit.detail") {
      path = `/v1/amazon/audit/${encodeURIComponent(text(args.job_id, 160))}`;
      url = new URL(path, "http://ivyea-ops.local");
    } else if (capability === "asin.inspect") {
      url = new URL(path, "http://ivyea-ops.local");
      body = { asin: text(args.asin, 20) };
    } else if (capability === "asin.detail") {
      path = `/v1/asin/${encodeURIComponent(text(args.asin, 20))}`;
      url = queryUrl(path, { marketplace: args.marketplace });
    } else {
      const query = {};
      for (const [key, value] of Object.entries(args || {})) query[key] = value;
      url = queryUrl(path, query);
    }
    try {
      const route = businessReadonlyRoute(url.pathname);
      if (!route) throw new RuntimeMcpError(503, "business route is not registered", "business_route_unavailable");
      const request = normalizeBusinessReadonlyRequest(route, { url, body });
      const response = await adapter.read({
        route,
        request,
        context: {
          owner: current.owner,
          sessionId: current.sessionId,
          admin: current.admin,
          audit: execution.context?.audit,
        },
      });
      return resultBody(response);
    } catch (error) {
      return businessFailure(error, capability);
    }
  };
}

function listingHandler(kind, listing) {
  return async (args, execution) => {
    const current = listingContext(execution);
    try {
      let result;
      if (kind === "stores") result = listing.stores(current);
      else if (kind === "product_search") result = listing.searchProduct({ ...current, body: args });
      else if (kind === "product_type") result = listing.productType({ ...current, body: args });
      else if (kind === "erp_evidence") result = listing.erpEvidence({ ...current, body: args });
      else if (kind === "preview") result = listing.preview({ ...current, body: args });
      else if (kind === "capability") return listing.capability();
      else throw new RuntimeMcpError(404, "listing operation is not registered", "tool_not_found");
      return resultBody(result);
    } catch (error) {
      return businessFailure(error, `listing.${kind}`);
    }
  };
}

function sellerSpriteHandler({ enabled = false } = {}) {
  return async (args, execution) => {
    const current = caller(execution);
    if (!enabled) {
      return {
        ok: false,
        error: "browser_bridge_disabled",
        capability: "sellersprite.evidence.query",
        detail: "SellerSprite visible-DOM bridge is disabled; no browser storage, cookie, token or API access is used",
        boundary: "node_user_provided_snapshot_only",
        data_gap: { code: "browser_bridge_disabled", fields: ["snapshot"] },
        query_id: "",
        provenance: { runtime: "node-native", source: "user-provided-visible-dom", fixture: true, status: "disabled", scope: { owner: current.owner, session_id: current.sessionId } },
      };
    }
    try {
      const parsed = parseVisibleSnapshot(args.snapshot, args.mode, args.query, args.marketplace || "US", { source: "visible_dom" });
      return { ok: true, evidence: parsed, query_id: "", provenance: { runtime: "node-native", source: "user-provided-visible-dom", fixture: true, status: "verified", scope: { owner: current.owner, session_id: current.sessionId } } };
    } catch (error) {
      if (error instanceof SellerSpriteError) return { ok: false, error: error.code, detail: "SellerSprite visible-DOM evidence was rejected", data_gap: { code: error.code, fields: ["snapshot"] }, query_id: "", provenance: { runtime: "node-native", source: "user-provided-visible-dom", fixture: true, status: "rejected" } };
      throw error;
    }
  };
}

function tool(name, description, inputSchema, handler, extra = {}) {
  return {
    name,
    description,
    inputSchema,
    handler,
    scopes: ["read"],
    access: "read",
    risk: "R0",
    source: "node-fixture",
    ownership: "node_native",
    fixture: true,
    trust: "builtin_fixture",
    isolation: "owner_session",
    authRequired: true,
    provenance: { runtime: "node-native", source: "node-fixture", fixture: true },
    ...extra,
  };
}

export function ivyeaBusinessToolDefinitions({ businessReadonly, listing, sellerspriteEnabled = false } = {}) {
  if (!businessReadonly || !listing) throw new TypeError("businessReadonly and listing facades are required");
  const definitions = [];
  for (const capability of Object.keys(BUSINESS_PATHS)) {
    definitions.push(tool(capability === "asin.inspect" ? "amazon.asin.inspect" : capability, `${capability} read-only fixture adapter`, SCHEMAS[capability], readonlyHandler(capability, businessReadonly), { capability: [capability, "business_readonly"] }));
  }
  definitions.push(tool("listing.stores", "Listing store evidence read-only fixture adapter", SCHEMAS["listing.stores"], listingHandler("stores", listing), { capability: ["listing.stores", "listing_readonly"] }));
  definitions.push(tool("listing.product.search", "Listing product/search evidence read-only fixture adapter", SCHEMAS["listing.product.search"], listingHandler("product_search", listing), { capability: ["listing.product.search", "listing_readonly"] }));
  definitions.push(tool("listing.product.type", "Listing product type schema read-only fixture adapter", SCHEMAS["listing.product.type"], listingHandler("product_type", listing), { capability: ["listing.product.type", "listing_readonly"] }));
  definitions.push(tool("listing.erp.evidence", "ERP Listing evidence read-only candidate adapter", SCHEMAS["listing.erp.evidence"], listingHandler("erp_evidence", listing), { capability: ["listing.erp.evidence", "erp_listing_candidate_only"], risk: "R1" }));
  definitions.push(tool("listing.preview", "Listing candidate-only preview adapter; never publishes", SCHEMAS["listing.preview"], listingHandler("preview", listing), { capability: ["listing.preview", "erp_listing_candidate_only"], risk: "R1" }));
  definitions.push(tool("listing.capability", "Listing safety and write-gate capability report", { type: "object", properties: {} }, listingHandler("capability", listing), { capability: ["listing.capability", "listing_readonly"] }));
  definitions.push(tool("sellersprite.evidence.query", "SellerSprite user-provided visible-DOM evidence query; browser/API credentials are never read", SCHEMAS["sellersprite.evidence.query"], sellerSpriteHandler({ enabled: sellerspriteEnabled }), { capability: ["sellersprite.evidence.query", "sellersprite_visible_dom"], source: "node-user-provided-dom", fixture: true, provenance: { runtime: "node-native", source: "node-user-provided-dom", fixture: true }, status: "active" }));
  return definitions;
}

export function registerIvyeaBusinessTools(registry, options = {}) {
  if (!registry || typeof registry.register !== "function") throw new TypeError("MCP registry is required");
  return ivyeaBusinessToolDefinitions(options).map((definition) => registry.register(definition));
}

export { BUSINESS_PATHS, SCHEMAS };
