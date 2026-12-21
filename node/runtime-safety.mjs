const TRUE_VALUES = new Set(["1", "true", "yes", "on"]);

function boolValue(value, fallback = false) {
  if (typeof value === "boolean") return value;
  const text = String(value ?? "").trim().toLowerCase();
  return text ? TRUE_VALUES.has(text) : fallback;
}

/**
 * Node only exposes the compatibility contract for these business areas.
 * Browser automation, browser storage/credentials, external SellerSprite API
 * calls, and Listing publish execution remain deliberately unavailable.
 */
export function runtimeSafety({ env = process.env, settings = {} } = {}) {
  const requestedBrowser = boolValue(
    settings.sellersprite_browser_enabled ?? env.SELLERSPRITE_BROWSER_ENABLED ?? env.sellersprite_browser_enabled,
  );
  const requestedPublish = boolValue(
    settings.listing_publish_execution_enabled ?? env.LISTING_PUBLISH_EXECUTION_ENABLED ?? env.listing_publish_execution_enabled,
  );
  const requestedLingxingOperate = boolValue(
    settings.lingxing_operate_enabled ?? env.LINGXING_OPERATE_ENABLED ?? env.lingxing_operate_enabled,
  );
  return {
    sellersprite_browser_enabled: requestedBrowser,
    sellersprite_browser_requested: requestedBrowser,
    sellersprite: {
      mode: "visible_dom_upload",
      browser_enabled: requestedBrowser,
      read_only: true,
      browser_plugins: false,
      browser_storage_access: false,
      cookie_access: false,
      local_storage_access: false,
      session_storage_access: false,
      token_access: false,
      api_proxy: false,
    },
    listing_publish_execution_enabled: false,
    listing_publish_execution_requested: requestedPublish,
    lingxing_operate_enabled: false,
    lingxing_operate_requested: requestedLingxingOperate,
    listing: {
      publish_execution: false,
      product_publish_path: "disabled",
      erp_evidence: "candidate_only_preview",
      external_writes: false,
    },
    sidecar: {
      listing: "/api/listing/*; real publish and complex workflows",
      sellersprite: "/api/sellersprite-browser/*; real API and legacy helper",
      erp: "FastAPI-only",
      operations: "Amazon/LingXing/ERP writes, sync, automation and real transports remain FastAPI-owned",
    },
  };
}

export function blockedBusinessRoute(pathname, method = "") {
  const path = String(pathname || "");
  if (/^\/v1\/sellersprite(?:\/|$)/i.test(path)) {
    return {
      status: 501,
      code: "sellersprite_node_not_migrated",
      detail: "SellerSprite browser/API access remains on the FastAPI sidecar",
      boundary: "browser_disabled_read_only_sidecar",
    };
  }
  const listingReadRoutes = new Set([
    "/v1/listing/publish/capability",
    "/v1/listing/publish/products/search",
    "/v1/listing/publish/product-type",
    "/v1/listing/publish/erp-evidence",
    "/v1/listing/publish/stores",
    "/v1/listing/publish/preview",
  ]);
  if (/^\/v1\/listing\/publish(?:\/|$)/i.test(path) && !listingReadRoutes.has(path)) {
    return {
      status: 501,
      code: "listing_publish_not_migrated",
      detail: "Listing publish execution is disabled; ERP evidence is candidate-only preview",
      boundary: "candidate_only_preview",
    };
  }
  if (/\/product\/publish(?:\/|$)/i.test(path)) {
    return {
      status: 501,
      code: "listing_publish_not_migrated",
      detail: "Listing publish execution is disabled; ERP evidence is candidate-only preview",
      boundary: "candidate_only_preview",
    };
  }
  if (/^\/v1\/erp(?:\/|$)/i.test(path)) {
    return {
      status: 501,
      code: "erp_node_not_migrated",
      detail: "ERP operations remain on the FastAPI sidecar and are not proxied by Node",
      boundary: "candidate_only_preview",
    };
  }
  const unsupported = [
    [/^\/v1\/lingxing\/(?:probe|optimizer|automation|auto|operate)(?:\/|$)/i, "lingxing_operation_not_migrated", "LingXing probe, operate, optimizer and automation remain on the FastAPI sidecar"],
    [/^\/v1\/lingxing\/accounts\/[^/]+\/(?:test|delete|remove|update|operate)(?:\/|$)/i, "lingxing_account_write_not_migrated", "LingXing account changes remain on the FastAPI sidecar"],
    [/^\/v1\/cockpit\/(?:ads\/adjust|sync)(?:\/|$)/i, "cockpit_write_not_migrated", "Cockpit advertising adjustments and sync remain on the FastAPI sidecar"],
    [/^\/v1\/(?:amazon|asin)\/(?:audit|audits|listing|refresh|crawl|job)(?:\/|$)/i, "amazon_write_not_migrated", "Amazon audit, listing and refresh jobs remain on the FastAPI sidecar"],
    [/^\/v1\/(?:inventory|orders?|stock)(?:\/|$)/i, "operations_write_not_migrated", "Inventory and order updates remain on the FastAPI sidecar"],
    [/^\/v1\/automation(?:\/|$)/i, "automation_not_migrated", "Automation tasks remain on the FastAPI sidecar"],
  ];
  for (const [pattern, code, detail] of unsupported) {
    if (pattern.test(path)) {
      return {
        status: 501,
        code,
        detail,
        boundary: "fastapi_sidecar",
        method: String(method || ""),
      };
    }
  }
  return null;
}

export { boolValue };
