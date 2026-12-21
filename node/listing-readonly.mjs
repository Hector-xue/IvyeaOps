import { redactValue } from "./business-store.mjs";

export const LISTING_DOCS_URL = "https://apidoc.lingxing.com/api-docs/Sale/PublishHelperV2/";
export const LISTING_PUBLISH_ROUTE = "/listing/publish/openapi/amazon/product/publish";
export const LISTING_PRODUCT_LIST_ROUTE = "/listing/publish/openapi/amazon/product/list";
export const LISTING_PRODUCT_SEARCH_ROUTE = "/listing/publish/openapi/amazon/product/search";
export const LISTING_PRODUCT_TYPE_ROUTE = "/basicOpen/openapi/publish/manage/getProductType";
export const LISTING_RATE_LIMIT_MIN_INTERVAL_S = 1.05;
export const LISTING_OFFICIAL_ERROR_CODES = {
  "2001004": "API未授权",
  "3001002": "IP未放行",
  "3001008": "限流",
  "3001022": "头/Query token不一致",
  "3001025": "Bearer不合法",
};
const SUMMARY_FIELDS = ["sku", "asin", "product_type", "marketplace_id", "price", "currency", "fulfillment_channel"];
const ERP_FIELDS = {
  seller_name: ["seller_name", "store_name", "shop"],
  asin: ["asin", "amz_product_id", "item_asin"],
  marketplace_id: ["marketplace_id", "marketplaceId"],
  product_type: ["amz_product_type", "product_type"],
  brand: ["seller_brand", "product_brand_text", "brand"],
  item_name: ["item_name", "title", "product_name"],
  price: ["listing_price", "price", "regular_price", "landed_price"],
  currency: ["listing_price_currency_code", "currency", "landed_price_currency_code"],
  fulfillment_channel: ["fulfillment_channel_type", "fulfillment_channel"],
  image_url: ["small_image_url", "image_url"],
};

function stringValue(value, max = 200) {
  return String(value ?? "").trim().slice(0, max);
}

function object(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

function scalar(row, keys) {
  for (const key of keys) if (row?.[key] !== undefined && row[key] !== null && row[key] !== "") return row[key];
  return undefined;
}

function fixtureEntry(fixtures, kind, request) {
  const aliases = {
    product_search: ["product_search", "productSearch", "search"],
    product_type: ["product_type", "productType", "schema"],
    erp_evidence: ["erp_evidence", "erpEvidence", "erp_listing"],
    stores: ["stores", "sellers"],
  }[kind] || [kind];
  let value;
  for (const alias of aliases) if (fixtures && Object.hasOwn(fixtures, alias)) value = fixtures[alias];
  if (value === undefined) return null;
  const keyCandidates = [request.sku, `${request.store_id}:${request.sku}`, request.product_type, `${request.marketplace_id}:${request.product_type}`].filter(Boolean);
  if (Array.isArray(value)) {
    const found = value.find((item) => keyCandidates.includes(String(item?.sku || item?.product_type || "")));
    if (found !== undefined) return found;
    return value.length === 1 && value[0] && typeof value[0] === "object" && !scalar(value[0], ["sku", "product_type", "productType"]) ? value[0] : null;
  }
  if (value && typeof value === "object" && !Array.isArray(value)) {
    for (const key of keyCandidates) if (value[key] !== undefined) return value[key];
    if (["response", "error", "info", "data", "properties", "rows", "stores"].some((key) => Object.hasOwn(value, key))) return value;
    return null;
  }
  return value;
}

function fixtureResponse(entry) {
  if (!entry) return { present: false, response: null, error: null };
  if (entry.error) return { present: true, response: entry.response || {}, error: object(entry.error) };
  return { present: true, response: entry.response === undefined ? entry : entry.response, error: null };
}

function unavailable(kind, request, detail = "真实 Listing 查询仍由 FastAPI sidecar 提供") {
  const source = kind === "product_search" ? "product/search" : kind === "product_type" ? "getProductType" : "erp_listing";
  return {
    request,
    ...(kind === "product_search" ? { attributes: {}, summary: {}, response: {} } : {}),
    ...(kind === "product_type" ? { schema: {}, summary: {}, response: {} } : {}),
    ...(kind === "erp_evidence" ? { evidence: {} } : {}),
    source,
    query_id: "",
    identity_mismatches: kind === "erp_evidence" ? [] : undefined,
    provenance: { source, route: source === "product/search" ? LISTING_PRODUCT_SEARCH_ROUTE : source === "getProductType" ? LISTING_PRODUCT_TYPE_ROUTE : "erp_listing", fixture: false, status: "unavailable" },
    data_gap: { code: "sidecar_required", fields: kind === "product_search" ? ["attributes", "summary"] : kind === "product_type" ? ["schema"] : ["evidence"], detail },
    error: { code: "listing_query_unavailable", detail },
  };
}

function failed(kind, request, response, error) {
  const source = kind === "product_search" ? "product/search" : kind === "product_type" ? "getProductType" : "erp_listing";
  return {
    ...unavailable(kind, request, `fixture query failed: ${stringValue(error?.message || error || "unknown error", 300)}`),
    response: redactValue(response || {}),
    provenance: { source, route: kind === "product_search" ? LISTING_PRODUCT_SEARCH_ROUTE : kind === "product_type" ? LISTING_PRODUCT_TYPE_ROUTE : "erp_listing", fixture: true, status: "failed" },
    data_gap: { code: String(error?.code || "listing_query_failed"), fields: kind === "product_search" ? ["attributes", "summary"] : kind === "product_type" ? ["schema"] : ["evidence"], detail: stringValue(error?.message || "fixture query failed", 300) },
    error: { code: String(error?.code || "listing_query_failed"), detail: stringValue(error?.message || "fixture query failed", 300) },
  };
}

function unwrapInfo(response) {
  let value = response;
  for (let index = 0; index < 6; index += 1) {
    if (!value || typeof value !== "object") break;
    if (value.info && typeof value.info === "object") return value.info;
    if (value.data && typeof value.data === "object" && !Array.isArray(value.data)) {
      if (value.data.info && typeof value.data.info === "object") return value.data.info;
      if (value.data.attributes || value.data.summaries) return value.data;
    }
    if (value.result && typeof value.result === "object") { value = value.result; continue; }
    break;
  }
  return object(value);
}

function records(value) {
  if (Array.isArray(value)) return value.filter((item) => item && typeof item === "object");
  if (value && typeof value === "object") return [value];
  return [];
}

function extractAttributes(response, sku) {
  const info = unwrapInfo(response);
  const values = records(info.attributes || response?.attributes || response?.data?.attributes);
  for (const item of values) {
    const identity = scalar(item, ["sku", "sellerSku", "seller_sku", "msku"]);
    if (identity !== undefined && String(identity).trim() !== sku) continue;
    if (item.attributes && typeof item.attributes === "object" && !Array.isArray(item.attributes)) return redactValue(item.attributes);
    if (item.attributes && typeof item.attributes === "string") {
      try { return redactValue(JSON.parse(item.attributes)); } catch { return {}; }
    }
    return redactValue(item);
  }
  if (info.attributes && typeof info.attributes === "object" && !Array.isArray(info.attributes)) return redactValue(info.attributes);
  return {};
}

function summaryProjection(record) {
  const output = {};
  const aliases = {
    sku: ["sku", "sellerSku", "seller_sku", "msku"], asin: ["asin", "amz_product_id", "item_asin"],
    product_type: ["product_type", "productType", "amz_product_type"], marketplace_id: ["marketplace_id", "marketplaceId"],
    price: ["price", "listing_price", "regular_price"], currency: ["currency", "currency_code", "listing_price_currency_code"],
    fulfillment_channel: ["fulfillment_channel", "fulfillment_channel_type"],
  };
  for (const [name, keys] of Object.entries(aliases)) {
    const value = scalar(record, keys);
    if (value !== undefined && value !== "") output[name] = typeof value === "string" ? stringValue(value, 300) : value;
  }
  return output;
}

function observedSummary(response, sku) {
  const info = unwrapInfo(response);
  const values = records(info.summaries || response?.summaries || response?.data?.summaries);
  for (const item of values) {
    const identity = scalar(item, ["sku", "sellerSku", "seller_sku", "msku"]);
    if (identity !== undefined && String(identity).trim() === sku) return summaryProjection(item);
  }
  return values.length === 1 ? summaryProjection(values[0]) : {};
}

function identityMismatches(summary, { sku, asin = "", product_type = "", marketplace_id = "" }) {
  const expected = { sku, asin: String(asin).toUpperCase(), product_type, marketplace_id };
  const mismatches = [];
  for (const [field, wantedRaw] of Object.entries(expected)) {
    const wanted = String(wantedRaw || "").trim();
    if (!wanted) continue;
    const observed = String(summary?.[field] || "").trim();
    if (!observed || (field === "asin" ? observed.toUpperCase() : observed) !== (field === "asin" ? wanted.toUpperCase() : wanted)) mismatches.push(field);
  }
  return mismatches;
}

function normalizeSchema(value) {
  let candidate = value;
  if (typeof candidate === "string") {
    try { candidate = JSON.parse(candidate); } catch { throw new Error("productType JSON Schema 不是有效 JSON"); }
  }
  for (let index = 0; index < 4; index += 1) {
    if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) break;
    if (candidate.properties !== undefined) break;
    if (candidate.productType && typeof candidate.productType === "object") { candidate = candidate.productType; continue; }
    if (candidate.product_type && typeof candidate.product_type === "object") { candidate = candidate.product_type; continue; }
    if (candidate.data && typeof candidate.data === "object") { candidate = candidate.data; continue; }
    break;
  }
  if (!candidate || typeof candidate !== "object" || Array.isArray(candidate) || !candidate.properties || typeof candidate.properties !== "object" || Array.isArray(candidate.properties)) {
    throw new Error("productType JSON Schema 必须包含 Object properties");
  }
  if (candidate.required !== undefined && (!Array.isArray(candidate.required) || candidate.required.some((item) => typeof item !== "string"))) throw new Error("productType JSON Schema required 无效");
  if (candidate.allOf !== undefined && !Array.isArray(candidate.allOf)) throw new Error("productType JSON Schema allOf 无效");
  return redactValue(candidate);
}

function schemaSummary(schema) {
  return { source: "getProductType", properties_count: Object.keys(schema?.properties || {}).length, all_of_count: Array.isArray(schema?.allOf) ? schema.allOf.length : 0, required: Array.isArray(schema?.required) ? schema.required.slice(0, 1_000) : [] };
}

function numericStoreId(value, sid) {
  const candidate = value === undefined || value === null || value === "" ? sid : value;
  const number = typeof candidate === "number" ? candidate : Number(String(candidate).trim());
  return Number.isSafeInteger(number) && number >= 0 ? number : null;
}

function baseRequest(body, fields) {
  if (!body || typeof body !== "object" || Array.isArray(body)) return { error: { code: "invalid_body", detail: "request body must be an object" } };
  const allowed = new Set(["sid", "store_id", "sku", "asin", "marketplace_id", "product_type"]);
  const unknown = Object.keys(body).filter((key) => !allowed.has(key));
  if (unknown.length) return { error: { code: "invalid_body", detail: `unknown fields: ${unknown.join(",")}` } };
  const output = {};
  for (const field of fields) {
    if (field === "store_id") continue;
    output[field] = stringValue(body[field], field === "sid" ? 80 : 240);
  }
  if (!output.sid) return { error: { code: "invalid_sid", detail: "sid is required" } };
  if (fields.includes("sku") && !output.sku) return { error: { code: "invalid_sku", detail: "sku is required" } };
  if (fields.includes("marketplace_id") && !output.marketplace_id) return { error: { code: "invalid_marketplace_id", detail: "marketplace_id is required" } };
  if (fields.includes("product_type") && !output.product_type) return { error: { code: "invalid_product_type", detail: "product_type is required" } };
  output.store_id = numericStoreId(body.store_id, output.sid);
  return { value: output };
}

export function capability() {
  return {
    key: "listing_content_publish", available: false, status: "blocked", official_contract_verified: true,
    execution_enabled: false, official_docs_url: LISTING_DOCS_URL,
    verified_write_routes: [LISTING_PUBLISH_ROUTE], registered_write_routes: [LISTING_PUBLISH_ROUTE],
    checked_read_routes: [
      { route: LISTING_PRODUCT_LIST_ROUTE, classification: "read", supports: "刊登结果轮询（sidecar only）" },
      { route: LISTING_PRODUCT_SEARCH_ROUTE, classification: "read", supports: "已有商品与全量属性（fixture read only）" },
      { route: LISTING_PRODUCT_TYPE_ROUTE, classification: "read", supports: "productType JSON Schema（fixture read only）" },
    ],
    contract: {
      product_search: { route: LISTING_PRODUCT_SEARCH_ROUTE, method: "POST", request: { store_id: "Number", skus: "Array<String>, max 20" }, response: "info.summaries + info.attributes" },
      product_type: { route: LISTING_PRODUCT_TYPE_ROUTE, method: "POST", request: { marketplaceId: "String", productTypeOrigin: "String", store_id: "Number (optional)" } },
      publish: { route: LISTING_PUBLISH_ROUTE, method: "POST", enabled: false },
    },
    operation_types: { 0: "新品", 1: "更新已有商品", 2: "跟卖" }, official_error_codes: LISTING_OFFICIAL_ERROR_CODES,
    required_api: "已核实领星 PublishHelperV2；Node 仅保留 fixture-backed read/preview，真实请求仍由 FastAPI sidecar 提供。",
    required_permissions: ["领星开放平台 Amazon Listing 内容写入权限", "目标店铺/站点授权", "人工确认、审批工单、店铺白名单和审计"],
    block_reason: "官方 Listing PublishHelperV2 契约已登记，但 Node product/publish 执行器关闭，不会调用真实 product/publish。",
  };
}

export class ListingReadonly {
  constructor({ store, fixtures = {} } = {}) {
    if (!fixtures || typeof fixtures !== "object" || Array.isArray(fixtures)) {
      throw new TypeError("listingFixtures must be an object");
    }
    this.store = store;
    this.fixtures = fixtures;
  }

  capability() {
    return capability();
  }

  stores({ owner, sessionId } = {}) {
    const entry = fixtureResponse(fixtureEntry(this.fixtures, "stores", {}));
    if (!entry.present) {
      return {
        status: 503,
        body: {
          stores: [],
          source: "sellers",
          query_id: "",
          provenance: this._provenance("sellers", false, "unavailable"),
          data_gap: { code: "sidecar_required", fields: ["stores"], detail: "真实店铺只读数据仍由 FastAPI sidecar 提供" },
          error: { code: "listing_query_unavailable", detail: "真实店铺只读数据仍由 FastAPI sidecar 提供" },
        },
      };
    }
    if (entry.error) {
      return {
        status: Number(entry.error.status) >= 400 ? Number(entry.error.status) : 502,
        body: {
          stores: [],
          source: "sellers",
          query_id: "",
          provenance: this._provenance("sellers", true, "failed"),
          data_gap: { code: String(entry.error.code || "listing_query_failed"), fields: ["stores"], detail: stringValue(entry.error.message || "fixture query failed", 300) },
          error: { code: String(entry.error.code || "listing_query_failed"), detail: stringValue(entry.error.message || "fixture query failed", 300) },
        },
      };
    }
    const raw = entry.response;
    const rows = Array.isArray(raw) ? raw : Array.isArray(raw?.rows) ? raw.rows : Array.isArray(raw?.stores) ? raw.stores : Array.isArray(raw?.data) ? raw.data : [];
    return {
      status: 200,
      body: {
        stores: redactValue(rows.slice(0, 100)),
        source: "sellers",
        query_id: "",
        provenance: this._provenance("sellers", true, "verified"),
      },
    };
  }

  _provenance(source, fixture, status, queryId = "") {
    return { source, fixture: Boolean(fixture), status, query_id: queryId, external_transport: false };
  }

  searchProduct({ owner, sessionId, body }) {
    const parsed = baseRequest(body, ["sid", "store_id", "sku"]);
    if (parsed.error) return { status: 422, body: { ok: false, ...parsed.error, source: "product/search", query_id: "", provenance: this._provenance("product/search", false, "invalid") } };
    const requestBody = parsed.value;
    for (const field of ["asin", "marketplace_id", "product_type"]) {
      if (body[field] !== undefined && (typeof body[field] !== "string" || body[field].length > 240)) {
        return { status: 422, body: { ok: false, error: { code: `invalid_${field}`, detail: `${field} is invalid` }, source: "product/search", query_id: "", provenance: this._provenance("product/search", false, "invalid") } };
      }
      if (body[field] !== undefined) requestBody[field] = stringValue(body[field], 240);
    }
    const request = { store_id: requestBody.store_id, skus: [requestBody.sku] };
    const entry = fixtureResponse(fixtureEntry(this.fixtures, "product_search", requestBody));
    if (!entry.present) return { status: 503, body: unavailable("product_search", request) };
    if (entry.error) return { status: Number(entry.error.status) >= 400 ? Number(entry.error.status) : 502, body: failed("product_search", request, entry.response, entry.error) };
    const response = redactValue(entry.response || {});
    const attributes = extractAttributes(response, requestBody.sku);
    const summary = observedSummary(response, requestBody.sku);
    const mismatches = identityMismatches(summary, requestBody);
    let queryId = "";
    if (Object.keys(attributes).length && mismatches.length === 0) {
      const provenance = this._provenance("product/search", true, "verified");
      queryId = this.store.saveListingQuery({ owner, sessionId, kind: "product_search", request, payload: { attributes, summary }, provenance });
      provenance.query_id = queryId;
      return { status: 200, body: { request, attributes, summary, response, source: "product/search", query_id: queryId, identity_mismatches: [], provenance } };
    }
    const dataGap = { code: mismatches.length ? "identity_mismatch" : "attributes_missing", fields: mismatches.length ? mismatches : ["attributes"], detail: mismatches.length ? "query response identity does not match requested target" : "product/search returned no bindable attributes" };
    return { status: 200, body: { request, attributes: {}, summary, response, source: "product/search", query_id: "", identity_mismatches: mismatches, provenance: this._provenance("product/search", true, "unbound"), data_gap: dataGap, error: { code: dataGap.code, detail: dataGap.detail } } };
  }

  productType({ owner, sessionId, body }) {
    const parsed = baseRequest(body, ["sid", "store_id", "marketplace_id", "product_type"]);
    if (parsed.error) return { status: 422, body: { ok: false, ...parsed.error, source: "getProductType", query_id: "", provenance: this._provenance("getProductType", false, "invalid") } };
    const input = parsed.value;
    const request = { marketplaceId: input.marketplace_id, productTypeOrigin: input.product_type, ...(input.store_id === null ? {} : { store_id: input.store_id }) };
    const entry = fixtureResponse(fixtureEntry(this.fixtures, "product_type", input));
    if (!entry.present) return { status: 503, body: unavailable("product_type", request) };
    if (entry.error) return { status: Number(entry.error.status) >= 400 ? Number(entry.error.status) : 502, body: failed("product_type", request, entry.response, entry.error) };
    let schema;
    try { schema = normalizeSchema(entry.response); } catch (error) {
      return { status: 422, body: { request, schema: {}, summary: {}, response: redactValue(entry.response || {}), source: "getProductType", query_id: "", provenance: this._provenance("getProductType", true, "invalid_schema"), data_gap: { code: "invalid_schema", fields: ["schema"], detail: stringValue(error.message, 300) }, error: { code: "invalid_schema", detail: stringValue(error.message, 300) } } };
    }
    const summary = schemaSummary(schema);
    const provenance = this._provenance("getProductType", true, "verified");
    const queryId = this.store.saveListingQuery({ owner, sessionId, kind: "product_type", request, payload: { schema, summary }, provenance });
    provenance.query_id = queryId;
    return { status: 200, body: { request, schema, summary, response: redactValue(entry.response || {}), source: "getProductType", query_id: queryId, provenance } };
  }

  erpEvidence({ owner, sessionId, body }) {
    const parsed = baseRequest(body, ["sid", "store_id", "sku", "asin", "marketplace_id", "product_type"]);
    if (parsed.error) return { status: 422, body: { ok: false, ...parsed.error, source: "erp_listing", query_id: "", evidence: {}, identity_mismatches: [], provenance: this._provenance("erp_listing", false, "invalid") } };
    const input = parsed.value;
    const missing = ["sku", "asin", "marketplace_id", "product_type"].filter((key) => !input[key]);
    const request = missing.length ? {} : { offset: 0, length: 20, pvi_ids: "", search_value: [input.sku], search_field: "msku", sids: String(input.store_id ?? input.sid), exact_search: "1" };
    if (missing.length) return { status: 200, body: { request, evidence: {}, source: "erp_listing", query_id: "", identity_mismatches: missing, provenance: this._provenance("erp_listing", false, "missing_identity"), data_gap: { code: "missing_identity", fields: missing, detail: "ERP evidence requires complete target identity" }, error: { code: "missing_identity", detail: "ERP evidence requires complete target identity" } } };
    const entry = fixtureResponse(fixtureEntry(this.fixtures, "erp_evidence", input));
    if (!entry.present) return { status: 503, body: unavailable("erp_evidence", request) };
    if (entry.error) return { status: Number(entry.error.status) >= 400 ? Number(entry.error.status) : 502, body: failed("erp_evidence", request, entry.response, entry.error) };
    const raw = entry.response;
    const rows = Array.isArray(raw) ? raw : Array.isArray(raw?.rows) ? raw.rows : Array.isArray(raw?.items) ? raw.items : Array.isArray(raw?.data) ? raw.data : raw && typeof raw === "object" ? [raw] : [];
    const selected = rows.find((row) => String(scalar(row, ["msku", "sku", "seller_sku"]) || "").trim() === input.sku);
    if (!selected) return { status: 200, body: { request, evidence: {}, source: "erp_listing", query_id: "", identity_mismatches: ["sku"], provenance: this._provenance("erp_listing", true, "unbound"), data_gap: { code: "sku_not_found", fields: ["sku"], detail: "fixture ERP Listing has no exact SKU" }, error: { code: "sku_not_found", detail: "fixture ERP Listing has no exact SKU" } } };
    const evidence = { source: "erp_listing", sid: input.sid, store_id: String(scalar(selected, ["store_id", "sid"]) || input.store_id || input.sid), sku: input.sku };
    for (const [field, keys] of Object.entries(ERP_FIELDS)) { const value = scalar(selected, keys); if (value !== undefined && value !== "") evidence[field] = redactValue(value); }
    const variant = scalar(selected, ["variant_text", "variants"]);
    if (Array.isArray(variant)) evidence.variant_text = variant.map((item) => ({ name: stringValue(item?.attr_name || item?.name, 100), value: stringValue(item?.attr_value || item?.value, 500) })).filter((item) => item.name || item.value);
    else if (variant) evidence.variant_text = String(variant).split(",").map((item) => { const [name, value] = item.split("="); return { name: stringValue(value === undefined ? "variant" : name, 100), value: stringValue(value === undefined ? name : value, 500) }; });
    const inventory = {};
    for (const key of ["afn_fulfillable_quantity", "quantity", "afn_unsellable_quantity"]) if (selected[key] !== undefined && selected[key] !== "") inventory[key] = selected[key];
    if (Object.keys(inventory).length) evidence.inventory = inventory;
    evidence.source_fields = Object.keys(evidence).filter((key) => !["source", "source_fields", "sid", "store_id", "sku"].includes(key)).sort();
    const observed = { sku: evidence.sku, asin: String(evidence.asin || "").toUpperCase(), marketplace_id: String(evidence.marketplace_id || ""), product_type: String(evidence.product_type || "") };
    const mismatches = identityMismatches(observed, input);
    if (String(evidence.store_id) !== String(input.store_id)) mismatches.push("store_id");
    if (mismatches.length) return { status: 200, body: { request, evidence: {}, source: "erp_listing", query_id: "", identity_mismatches: [...new Set(mismatches)], provenance: this._provenance("erp_listing", true, "unbound"), data_gap: { code: "identity_mismatch", fields: [...new Set(mismatches)], detail: "ERP evidence identity does not match requested target" }, error: { code: "identity_mismatch", detail: "ERP evidence identity does not match requested target" } } };
    const provenance = this._provenance("erp_listing", true, "verified");
    const queryId = this.store.saveListingQuery({ owner, sessionId, kind: "erp_evidence", request, payload: { evidence }, provenance });
    provenance.query_id = queryId;
    return { status: 200, body: { request, evidence, source: "erp_listing", query_id: queryId, identity_mismatches: [], provenance } };
  }

  preview({ owner, sessionId, body }) {
    const payload = object(body?.draft?.payload || body?.payload || body);
    const schema = object(payload.product_type_schema || payload.schema);
    const properties = object(schema.properties);
    const attributes = object(payload.attributes);
    const erp = object(payload.erp_evidence);
    const entries = [];
    const candidate = (source, target, present, reason) => entries.push({ source, target, status: Object.hasOwn(properties, target) ? (present ? "candidate_only" : "source_missing") : "not_in_schema", reason, source_present: Boolean(present) });
    candidate("Listing 标题", "item_name", Boolean(payload.title), "标题只能作为 item_name candidate_only，未自动写入 attributes");
    candidate("Listing 五点", "bullet_point", Boolean(payload.bullets?.length || payload.bullets), "五点只能作为 bullet_point candidate_only，未自动写入 attributes");
    candidate("Listing 描述", "product_description", Boolean(payload.description), "描述只能作为 product_description candidate_only，未自动写入 attributes");
    entries.push({ source: "Listing 图片素材", target: "official image locator", status: payload.images ? "not_mapped" : "source_missing", reason: "图片 URL 不是官方 image locator，必须人工取得并核对 locator", source_present: Boolean(payload.images) });
    for (const field of ["brand", "item_name", "price", "inventory", "fulfillment_channel"]) if (erp[field] !== undefined && erp[field] !== "") entries.push({ source: "ERP erp_listing（只读证据）", target: field, status: "candidate_only", reason: "ERP 证据只用于预览，不能自动提升为 Amazon attributes", source_present: true, observed_value: redactValue(erp[field]) });
    const required = Array.isArray(schema.required) ? schema.required : [];
    const requiredStatus = required.map((field) => ({ field, status: Object.hasOwn(attributes, field) ? "provided" : "missing" }));
    const mappingReport = { entries, required, required_status: requiredStatus, missing_required: requiredStatus.filter((item) => item.status === "missing").map((item) => item.field), verified_evidence: [], missing_evidence: [], note: "候选映射只用于审阅，不会自动写入 attributes；正式请求只包含已核实的 opaque attributes。" };
    const current = object(body?.current);
    const proposed = { ...attributes };
    const changes = ["title", "bullets", "description", "images"].map((field) => ({ field, before: current[field] ?? null, after: payload[field] ?? null, changed: JSON.stringify(current[field] ?? null) !== JSON.stringify(payload[field] ?? null) }));
    return {
      status: 200,
      body: {
        draft: redactValue(body?.draft || { payload }), current: redactValue(current), proposed: redactValue(proposed), changes,
        validation: { ready: false, content_ready: mappingReport.missing_required.length === 0, request_ready: false, errors: [], warnings: [], request_blockers: [{ code: "listing_publish_disabled", message: "Node 不执行真实 product/publish", severity: "error", group: "request" }], official_request: null, target_summary: redactValue(payload.existing_product_summary || {}), schema_summary: { source: "getProductType", properties_count: Object.keys(properties).length, all_of_count: Array.isArray(schema.allOf) ? schema.allOf.length : 0, required }, mapping_report: mappingReport, checked_fields: ["product/search query_id", "getProductType query_id", "ERP erp_listing query_id", "candidate-only mapping"] },
        official_request: null, target_summary: redactValue(payload.existing_product_summary || {}), schema_summary: { source: "getProductType", properties_count: Object.keys(properties).length, all_of_count: Array.isArray(schema.allOf) ? schema.allOf.length : 0, required }, mapping_report: mappingReport,
        capability: capability(), write_gate: { ready: false, execution_enabled: false, external_writes: false, lingxing_operate_enabled: false, blocked_reasons: ["Node product/publish executor disabled", "ERP evidence is candidate_only_preview"] },
      },
    };
  }
}
