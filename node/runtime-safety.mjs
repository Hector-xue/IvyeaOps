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
  return {
    sellersprite_browser_enabled: false,
    sellersprite_browser_requested: requestedBrowser,
    sellersprite: {
      mode: "sidecar",
      browser_enabled: false,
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
    listing: {
      publish_execution: false,
      product_publish_path: "disabled",
      erp_evidence: "candidate_only_preview",
      external_writes: false,
    },
    sidecar: {
      listing: "/api/listing/*",
      sellersprite: "FastAPI-only",
      erp: "FastAPI-only",
    },
  };
}

export function blockedBusinessRoute(pathname) {
  const path = String(pathname || "");
  if (/^\/v1\/sellersprite(?:\/|$)/i.test(path)) {
    return {
      status: 501,
      code: "sellersprite_node_not_migrated",
      detail: "SellerSprite browser/API access remains on the FastAPI sidecar",
      boundary: "browser_disabled_read_only_sidecar",
    };
  }
  if (/^\/v1\/listing\/publish(?:\/|$)/i.test(path) || /\/product\/publish(?:\/|$)/i.test(path)) {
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
  return null;
}

export { boolValue };
