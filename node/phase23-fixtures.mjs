import { createHash } from "node:crypto";

import { redactValue } from "./business-store.mjs";
import { BackgroundJobStoreError } from "./runtime-jobs.mjs";

export const MARKET_FIXTURE_RUN_KIND = "fixture.market.research";
export const PLAYBOOK_FIXTURE_RUN_KIND = "fixture.playbook.generate";
export const PHASE23_MAX_RESULT_BYTES = 512 * 1024;
export const PHASE23_MAX_DOWNLOAD_BYTES = 512 * 1024;
export const PHASE23_MAX_HISTORY_ROWS = 5_000;

const TERMINAL_STATUS = new Set(["succeeded", "failed", "cancelled", "timed_out", "skipped", "orphaned", "delegated"]);
const STATUS_MAP = Object.freeze({
  queued: "queued", running: "running", succeeded: "done", failed: "failed", cancelled: "cancelled",
  timed_out: "failed", skipped: "cancelled", orphaned: "failed", delegated: "failed",
});
const STREAM_TYPES = new Set(["phase", "progress", "attempt", "source", "crosscheck", "token", "warn", "error", "done"]);
const SURFACE_CONFIG = Object.freeze({
  market: { runKind: MARKET_FIXTURE_RUN_KIND, action: "research", label: "Market research" },
  playbook: { runKind: PLAYBOOK_FIXTURE_RUN_KIND, action: "generate", label: "Playbook generation" },
});

function isObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function text(value, max = 600) {
  return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max);
}

function clone(value) {
  return structuredClone(value);
}

function fixtureRequest(value) {
  if (!isObject(value)) return value;
  if (typeof value.on === "function" || value.socket || value.rawHeaders) {
    return {
      method: text(value.method, 20),
      url: text(value.url, 2_000),
      headers: isObject(value.headers) ? redactValue(value.headers) : {},
    };
  }
  return clone(value);
}

function jsonBytes(value) {
  let encoded;
  try { encoded = JSON.stringify(value); } catch { throw new Phase23FixtureError(422, "fixture JSON is invalid", "invalid_fixture_json"); }
  return Buffer.byteLength(encoded || "", "utf8");
}

function bounded(value, field, max = PHASE23_MAX_RESULT_BYTES) {
  if (jsonBytes(value) > max) throw new Phase23FixtureError(413, `${field} is too large`, "fixture_payload_too_large");
  return value;
}

function safeKey(value, fallback = "") {
  const key = text(value, 160).trim();
  if (!key && fallback) return fallback;
  if (!/^[A-Za-z0-9_.:-]{1,160}$/.test(key)) throw new Phase23FixtureError(422, "fixture key is invalid", "invalid_fixture_key");
  return key;
}

function ownerOf(principal) {
  return text(principal?.email || principal?.id || "anonymous", 180) || "anonymous";
}

function tenantOf(principal) {
  return text(principal?.tenant_id || principal?.tenant || principal?.organization_id || "", 180);
}

function adminOf(principal) {
  return String(principal?.role || "").toLowerCase() === "admin";
}

function scopeMatches(scope, context) {
  if (!isObject(scope)) return true;
  const owner = text(scope.owner, 180);
  const tenantId = Object.hasOwn(scope, "tenant_id") ? text(scope.tenant_id, 180) : null;
  const sessionId = Object.hasOwn(scope, "session_id") ? text(scope.session_id, 160) : null;
  if (owner && owner !== "*" && owner !== context.owner) return false;
  if (owner === "*" && scope.admin_only === true && !context.admin) return false;
  if (tenantId !== null && tenantId !== "*" && tenantId !== context.tenantId) return false;
  if (sessionId !== null && sessionId !== "*" && sessionId !== context.sessionId) return false;
  if (scope.admin_only === true && !context.admin) return false;
  return true;
}

function candidateList(source) {
  if (isObject(source) && Array.isArray(source.scopes)) return source.scopes;
  return [source];
}

function unwrapCandidate(candidate) {
  if (!isObject(candidate)) return candidate;
  const { scope: _scope, ...rest } = candidate;
  for (const key of ["fixture", "response", "value"]) {
    if (!Object.hasOwn(rest, key)) continue;
    const payload = rest[key];
    const metadata = Object.fromEntries(Object.entries(rest).filter(([name]) => name !== key));
    if (!Object.keys(metadata).length) return payload;
    if (isObject(payload)) return { ...payload, ...metadata };
    return { value: payload, ...metadata };
  }
  return rest;
}

function iso(value) {
  if (value === null || value === undefined || !Number.isFinite(Number(value)) || Number(value) <= 0) return null;
  return new Date(Number(value)).toISOString();
}

function waitWithSignal(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(Object.assign(new Error("fixture stream aborted"), { name: "AbortError", code: "cancelled" }));
      return;
    }
    const timer = setTimeout(resolve, Math.max(0, Number(ms) || 0));
    const abort = () => {
      clearTimeout(timer);
      reject(Object.assign(new Error("fixture stream aborted"), { name: "AbortError", code: "cancelled" }));
    };
    signal?.addEventListener("abort", abort, { once: true });
  });
}

function normalizeCrossSources(value) {
  if (value === undefined) return [];
  if (!Array.isArray(value) || value.length > 20) throw new Phase23FixtureError(400, "cross_sources must contain at most 20 strings", "invalid_cross_sources");
  return [...new Set(value.map((item) => {
    if (typeof item !== "string" || item.length > 80) throw new Phase23FixtureError(400, "cross_sources contains an invalid source", "invalid_cross_sources");
    return text(item, 80).trim();
  }).filter(Boolean))];
}

function normalizeRequest(surface, body = {}, { allowJobOptions = false } = {}) {
  if (!isObject(body)) throw new Phase23FixtureError(422, "request body must be an object", "invalid_body");
  const mode = text(body.mode || "keyword", 20).trim();
  if (!["keyword", "asin"].includes(mode)) throw new Phase23FixtureError(400, "mode must be keyword or asin", "invalid_mode");
  const query = text(body.query, 240).trim();
  if (!query) throw new Phase23FixtureError(400, "query cannot be empty", "invalid_query");
  if (typeof body.query !== "string" || body.query.length > 240) throw new Phase23FixtureError(400, "query is too long", "invalid_query");
  const marketplace = text(body.marketplace || "US", 12).trim();
  if (!marketplace) throw new Phase23FixtureError(400, "marketplace cannot be empty", "invalid_marketplace");
  const dataSource = text(body.data_source || "sorftime", 80).trim() || "sorftime";
  const output = {
    mode, query, marketplace, data_source: dataSource,
    cross_sources: normalizeCrossSources(body.cross_sources), agent: text(body.agent, 160).trim(),
  };
  if (surface === "playbook") {
    const price = text(body.price, 80).trim();
    if (!price) throw new Phase23FixtureError(400, "price cannot be empty", "invalid_price");
    if (typeof body.price !== "string" || body.price.length > 80) throw new Phase23FixtureError(400, "price is too long", "invalid_price");
    output.price = price;
    output.cost = text(body.cost, 80).trim();
    if (body.cost !== undefined && typeof body.cost !== "string") throw new Phase23FixtureError(400, "cost must be a string", "invalid_cost");
  }
  if (allowJobOptions && body.timeout_ms !== undefined) {
    if (!Number.isInteger(body.timeout_ms) || body.timeout_ms < 50 || body.timeout_ms > 15 * 60_000) {
      throw new Phase23FixtureError(422, "timeout_ms must be an integer between 50 and 900000", "invalid_timeout_ms");
    }
    output.timeout_ms = body.timeout_ms;
  }
  return bounded(redactValue(output), "fixture request", 128 * 1024);
}

function normalizeHomeQuery(url, { query = false } = {}) {
  const marketplace = text(url.searchParams.get("marketplace") || "US", 12).trim();
  const dataSource = text(url.searchParams.get("data_source") || "sorftime", 80).trim() || "sorftime";
  const mode = text(url.searchParams.get("mode") || "category", 20).trim() || "category";
  const value = {
    query: text(url.searchParams.get("query"), 240).trim(), marketplace, data_source: dataSource, mode,
  };
  if (query && !value.query) throw new Phase23FixtureError(400, "query cannot be empty", "invalid_query");
  if (!["category", "keyword"].includes(mode)) throw new Phase23FixtureError(400, "mode must be category or keyword", "invalid_mode");
  return value;
}

function normalizeHomeBody(action, body) {
  if (!isObject(body)) throw new Phase23FixtureError(422, "request body must be an object", "invalid_body");
  const key = action === "pulse" ? "asin" : action === "category" ? "query" : "keyword";
  const value = text(body[key], 240).trim();
  if (!value) throw new Phase23FixtureError(400, `${key} cannot be empty`, `invalid_${key}`);
  if (typeof body[key] !== "string" || body[key].length > 240) throw new Phase23FixtureError(400, `${key} is too long`, `invalid_${key}`);
  const marketplace = text(body.marketplace || "US", 12).trim();
  const dataSource = text(body.data_source || "sorftime", 80).trim() || "sorftime";
  return { [key]: value, marketplace, data_source: dataSource };
}

function normalizeMarketPulseBody(body) {
  if (!isObject(body)) throw new Phase23FixtureError(422, "request body must be an object", "invalid_body");
  const keyword = text(body.keyword, 240).trim();
  if (!keyword) throw new Phase23FixtureError(400, "keyword cannot be empty", "invalid_keyword");
  if (typeof body.keyword !== "string" || body.keyword.length > 240) throw new Phase23FixtureError(400, "keyword is too long", "invalid_keyword");
  const marketplace = text(body.marketplace || "US", 12).trim();
  if (!marketplace) throw new Phase23FixtureError(400, "marketplace cannot be empty", "invalid_marketplace");
  return { keyword, marketplace };
}

function normalizeEvent(value, request) {
  const source = isObject(value) ? redactValue(value) : {};
  const type = text(source.type, 40).trim();
  if (!STREAM_TYPES.has(type)) throw new Phase23FixtureError(502, "fixture stream event type is unsupported", "invalid_stream_event");
  source.type = type;
  if (type === "attempt" || type === "token") source.provider = "fixture";
  if (type === "source") {
    source.requested = text(source.requested || request.data_source, 80);
    source.actual = "fixture";
    source.label = "Local fixture";
  }
  if (type === "crosscheck" && source.phase === "source") source.source = "fixture";
  if (type === "warn" || type === "error") source.detail = text(source.detail || "fixture stream event", 600);
  if (type === "token") source.text = text(source.text, 4_000);
  if (type === "progress") {
    source.step = text(source.step, 160);
    source.done = Number.isFinite(Number(source.done)) ? Math.max(0, Number(source.done)) : 0;
    source.total = Number.isFinite(Number(source.total)) ? Math.max(1, Number(source.total)) : 100;
  }
  delete source.run_id;
  delete source.seq;
  return bounded(source, "stream event", 64 * 1024);
}

function eventFrame(event) {
  return `data: ${JSON.stringify(event)}\n\n`;
}

function queryId(pathname, action, request, principal, sessionId) {
  return createHash("sha256").update(JSON.stringify({
    pathname, action, method: request.method, owner: ownerOf(principal), tenant_id: tenantOf(principal), session_id: sessionId,
  })).digest("hex");
}

export class Phase23FixtureError extends Error {
  constructor(status, detail, code = "phase23_fixture_error") {
    super(detail);
    this.name = "Phase23FixtureError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

export function phase23Route(pathname) {
  const match = String(pathname || "").match(/^(\/api|\/v1)\/(market|playbook|home)\/(.+)$/);
  if (!match) return null;
  const prefix = match[1];
  const surface = match[2];
  const parts = match[3].split("/");
  if (surface === "market" && ["research", "history", "pulse"].includes(parts[0]) && parts.length === 1) return { prefix, surface, action: parts[0] };
  if (surface === "playbook" && ["generate", "history"].includes(parts[0]) && parts.length === 1) return { prefix, surface, action: parts[0] };
  if (surface === "home" && ["pulse", "category", "category-result", "market-series", "keyword-pulse"].includes(parts[0]) && parts.length === 1) return { prefix, surface, action: parts[0] };
  if ((surface === "market" || surface === "playbook") && parts[0] === "jobs") {
    if (parts.length === 1) return { prefix, surface, action: "jobs" };
    if (parts.length === 2 && parts[1]) return { prefix, surface, action: "job", id: parts[1] };
    if (parts.length === 3 && ["events", "cancel", "resume", "download"].includes(parts[2])) return { prefix, surface, action: parts[2], id: parts[1] };
  }
  return null;
}

export class Phase23FixtureService {
  constructor({ jobs, marketFixtures, playbookFixtures, homeFixtures, clock = Date.now } = {}) {
    if (!jobs || typeof jobs.registerAdapter !== "function") throw new TypeError("Phase 23 fixture service requires BackgroundJobService");
    this.jobs = jobs;
    this.clock = clock;
    this.market = isObject(marketFixtures) ? marketFixtures : {};
    this.playbook = isObject(playbookFixtures) ? playbookFixtures : {};
    this.home = isObject(homeFixtures) ? homeFixtures : {};
    this.marketEnabled = marketFixtures !== undefined;
    this.playbookEnabled = playbookFixtures !== undefined;
    this.homeEnabled = homeFixtures !== undefined;
    if (this.marketEnabled) this.jobs.registerAdapter(MARKET_FIXTURE_RUN_KIND, (payload, context) => this._run("market", payload, context), { fixture: true });
    if (this.playbookEnabled) this.jobs.registerAdapter(PLAYBOOK_FIXTURE_RUN_KIND, (payload, context) => this._run("playbook", payload, context), { fixture: true });
  }

  _fixturesFor(surface) {
    return surface === "market" ? this.market : surface === "playbook" ? this.playbook : this.home;
  }

  _jobSource(surface) {
    const fixtures = this._fixturesFor(surface);
    if (isObject(fixtures.jobs)) return fixtures.jobs;
    if (isObject(fixtures.research) && surface === "market") return fixtures.research;
    if (isObject(fixtures.generate) && surface === "playbook") return fixtures.generate;
    return {};
  }

  _jobEntry(surface, mode) {
    const source = this._jobSource(surface);
    const keys = [`${surface}.${mode}`, `${surface}_${mode}`, mode, "default"];
    for (const key of keys) {
      if (!Object.hasOwn(source, key)) continue;
      const values = candidateList(source[key]);
      const selected = values.find((candidate) => scopeMatches(candidate?.scope, { owner: "*", tenantId: "*", sessionId: "*", admin: true }));
      if (selected === undefined) continue;
      return unwrapCandidate(selected);
    }
    return null;
  }

  _entryForContext(surface, mode, context) {
    const source = this._jobSource(surface);
    const keys = [`${surface}.${mode}`, `${surface}_${mode}`, mode, "default"];
    for (const key of keys) {
      if (!Object.hasOwn(source, key)) continue;
      const values = candidateList(source[key]);
      for (const candidate of values) {
        if (!scopeMatches(candidate?.scope, context)) continue;
        return unwrapCandidate(candidate);
      }
    }
    return null;
  }

  _hasJobSurface(surface) {
    return Object.keys(this._jobSource(surface)).length > 0;
  }

  _marketPulseSource() {
    for (const key of ["pulse", "market-pulse", "market_pulse"]) {
      if (Object.hasOwn(this.market, key)) return this.market[key];
    }
    return undefined;
  }

  capabilityFlags() {
    return {
      market: { enabled: this.marketEnabled, jobs: this.marketEnabled && this._hasJobSurface("market"), pulse: this.marketEnabled && this._marketPulseSource() !== undefined },
      playbook: { enabled: this.playbookEnabled, jobs: this.playbookEnabled && this._hasJobSurface("playbook") },
      home: { enabled: this.homeEnabled, structured: this.homeEnabled && ["pulse", "category", "category-result", "market-series", "keyword-pulse"].some((action) => this._homeSource(action) !== undefined) },
    };
  }

  _hasHistory(surface) {
    return Object.hasOwn(this._fixturesFor(surface), "history");
  }

  _homeSource(action) {
    const aliases = {
      "category-result": ["category-result", "category_result"],
      "market-series": ["market-series", "market_series"],
      "keyword-pulse": ["keyword-pulse", "keyword_pulse"],
    };
    for (const key of aliases[action] || [action]) if (Object.hasOwn(this.home, key)) return this.home[key];
    return undefined;
  }

  mayHandle(route) {
    if (!route) return false;
    if (route.surface === "home") return this.homeEnabled && this._homeSource(route.action) !== undefined;
    if (route.surface === "market" && route.action === "pulse") return this.marketEnabled && this._marketPulseSource() !== undefined;
    if (route.action === "history") return (route.surface === "market" || route.surface === "playbook") && this._hasHistory(route.surface);
    if (route.surface === "market" || route.surface === "playbook") {
      if (!this[`${route.surface}Enabled`]) return false;
      return this._hasJobSurface(route.surface);
    }
    return false;
  }

  headers(pathname, action, request, principal, sessionId) {
    const id = queryId(pathname, action, request, principal, sessionId);
    return {
      "x-ivyea-query-id": id,
      "x-ivyea-runtime": "node-native",
      "x-ivyea-provenance": JSON.stringify({
        runtime: "node-native", source: "node_phase23_fixture", fixture: true, external_transport: false,
        data_gap: { code: "fixture_only" }, query_id: id,
        scope: { owner: ownerOf(principal), tenant_id: tenantOf(principal), session_id: sessionId },
      }),
    };
  }

  _context(principal, sessionId) {
    return { owner: ownerOf(principal), tenantId: tenantOf(principal), sessionId: text(sessionId, 160), admin: adminOf(principal) };
  }

  _resolve(source, context, request, signal) {
    const candidates = candidateList(source);
    const selected = candidates.find((candidate) => scopeMatches(candidate?.scope, context));
    if (selected === undefined) return null;
    const value = unwrapCandidate(selected);
    return typeof value === "function" ? value({ request: fixtureRequest(request), context: { ...context }, signal }) : clone(redactValue(value));
  }

  _meta(run, surface) {
    const payload = isObject(run?.payload) ? run.payload : {};
    const request = isObject(payload.request) ? payload.request : {};
    const result = isObject(run?.result) ? run.result : null;
    const status = STATUS_MAP[run?.status] || "failed";
    return {
      id: String(run?.id || ""), kind: surface === "market" ? "market_research" : "playbook_generate", surface,
      status, created_at: iso(run?.created_at), started_at: iso(run?.started_at), finished_at: iso(run?.finished_at),
      error: run?.error ? text(run.error.detail || run.error.code || run.message || "fixture job failed", 600) : null,
      mode: text(request.mode, 20), query: text(request.query, 240), marketplace: text(request.marketplace, 12),
      data_source: text(request.data_source, 80), cross_sources: Array.isArray(request.cross_sources) ? request.cross_sources : [],
      agent: text(request.agent, 160), ...(surface === "playbook" ? { price: text(request.price, 80), cost: text(request.cost, 80) } : {}),
      result: status === "done" && result ? result : null,
      fixture_only: true,
      provenance: { fixture: true, external_transport: false, source: "node_phase23_fixture" },
      data_gap: { code: "fixture_only", detail: "Values came from an explicit local fixture; no provider or external data source was called." },
    };
  }

  run(id, surface, principal, sessionId = "") {
    const run = this.jobs.getRun(id);
    const config = SURFACE_CONFIG[surface];
    if (!run || !config || run.kind !== config.runKind || run.payload?.surface !== surface) return null;
    const scope = this._context(principal, sessionId);
    if (!adminOf(principal) && (run.owner !== scope.owner || run.tenant_id !== scope.tenantId || String(run.session_id || "") !== String(scope.sessionId || ""))) return null;
    return run;
  }

  list(surface, principal, sessionId = "") {
    const scope = this._context(principal, sessionId);
    const rows = this.jobs.listRuns({ owner: adminOf(principal) ? "" : scope.owner, tenantId: scope.tenantId, sessionId: adminOf(principal) ? "" : scope.sessionId, limit: 500 })
      .filter((run) => run.kind === SURFACE_CONFIG[surface].runKind && run.payload?.surface === surface)
      .slice(0, 120);
    return rows.map((run) => this._meta(run, surface));
  }

  create(surface, body, context, idempotencyKey = "") {
    const request = normalizeRequest(surface, body, { allowJobOptions: true });
    const entry = this._entryForContext(surface, request.mode, context);
    if (!isObject(entry)) throw new Phase23FixtureError(503, "matching fixture job is not configured", "sidecar_required");
    const config = SURFACE_CONFIG[surface];
    const timeoutMs = Number(request.timeout_ms || entry.timeout_ms || 5 * 60_000);
    const created = this.jobs.createRun({
      owner: context.owner, tenantId: context.tenantId, sessionId: context.sessionId, kind: config.runKind,
      payload: { surface, request }, idempotencyKey: text(idempotencyKey, 200).trim(), timeoutMs,
    });
    return { meta: this._meta(created.run, surface), run: created.run, replayed: Boolean(created.replayed) };
  }

  detail(surface, run) {
    const meta = this._meta(run, surface);
    return { ...meta, events: this.jobs.listEvents(run.id, { limit: 2_000 }).map((event) => ({ seq: event.seq, event: event.event, created_at: event.created_at, terminal: event.terminal })) };
  }

  cancel(runId) {
    const current = this.jobs.getRun(runId);
    if (!current) return { ok: false };
    const accepted = !TERMINAL_STATUS.has(current.status);
    if (accepted) this.jobs.cancelRun(runId, "api_cancel");
    return { ok: accepted };
  }

  resume(runId) {
    const resumed = this.jobs.resumeRun(runId);
    return { ok: Boolean(resumed && resumed.status === "queued") };
  }

  _normalizeEntryEvents(entry, request, rawEvents = []) {
    if (!Array.isArray(rawEvents)) throw new Phase23FixtureError(502, "fixture stream events must be an array", "invalid_stream_events");
    return rawEvents.slice(0, 500).map((item) => {
      const wrapper = isObject(item) && isObject(item.event) ? item : { event: item };
      return { event: normalizeEvent(wrapper.event, request), delay_ms: Math.max(0, Math.min(10_000, Number(wrapper.delay_ms) || 0)) };
    }).filter((item) => item.event.type !== "done");
  }

  _doneEvent(surface, request, startedAt) {
    return {
      type: "done", provider: "fixture", elapsed_s: Math.max(0, Math.round((this.clock() - Number(startedAt || this.clock())) / 100) / 10),
      data_source: "fixture", data_source_label: "Local fixture", fixture_only: true,
      ...(surface === "market" || surface === "playbook" ? { requested_data_source: request.data_source } : {}),
    };
  }

  _withFixtureMetadata(value) {
    return {
      ...value,
      provenance: { fixture: true, external_transport: false, source: "node_phase23_fixture" },
      data_gap: { code: "fixture_only", detail: "Values came from an explicit local fixture; no provider or external data source was called." },
    };
  }

  async _run(surface, payload, context) {
    const request = normalizeRequest(surface, payload?.request || {});
    const entry = this._entryForContext(surface, request.mode, {
      owner: text(context.run?.owner, 180), tenantId: text(context.run?.tenant_id, 180), sessionId: text(context.run?.session_id, 160), admin: false,
    });
    if (!isObject(entry)) throw new Phase23FixtureError(503, "matching fixture job is not configured", "sidecar_required");
    context.progress(1, "fixture stream started", { fixture: true });
    context.audit(`phase23_${surface}_started`, { mode: request.mode, fixture: true });
    let rawResult;
    let dynamicEvents = [];
    if (typeof entry.handler === "function") {
      rawResult = await entry.handler({
        ...request, signal: context.signal,
        progress: (value, message, detail = {}) => {
          const next = redactValue(detail);
          if (next.stream_data) next.stream_data = normalizeEvent(next.stream_data, request);
          context.progress(value, text(message, 500), { ...next, fixture: true });
        },
        audit: (action, detail = {}) => context.audit(`phase23_${surface}_${text(action, 80)}`, detail),
      });
      if (isObject(rawResult) && Array.isArray(rawResult.events)) {
        dynamicEvents = rawResult.events;
        rawResult = Object.hasOwn(rawResult, "result") ? rawResult.result : {};
      }
    } else {
      const candidate = Object.hasOwn(entry, "result") ? entry.result : Object.hasOwn(entry, "output") ? entry.output : { report: entry.report || "" };
      rawResult = typeof candidate === "function"
        ? await candidate({ ...request, signal: context.signal })
        : candidate;
    }
    const staticEvents = this._normalizeEntryEvents(entry, request, [...(Array.isArray(entry.events) ? entry.events : []), ...dynamicEvents]);
    for (let index = 0; index < staticEvents.length; index += 1) {
      const item = staticEvents[index];
      if (item.delay_ms) await waitWithSignal(item.delay_ms, context.signal);
      const progress = Math.max(2, Math.min(94, Math.round((index + 1) * 90 / (staticEvents.length + 1))));
      context.progress(progress, `fixture ${item.event.type}`, { stream_data: item.event, fixture: true });
    }
    const result = isObject(rawResult) ? redactValue(rawResult) : { value: redactValue(rawResult) };
    const final = this._doneEvent(surface, request, context.run?.started_at || context.run?.created_at);
    const output = {
      ...result,
      provenance: { fixture: true, external_transport: false, source: "node_phase23_fixture" },
      data_gap: { code: "fixture_only", detail: "Values came from an explicit local fixture; no provider or external data source was called." },
      stream_final: final,
    };
    bounded(output, "fixture job result");
    context.progress(100, "fixture stream complete", { fixture: true });
    context.audit(`phase23_${surface}_completed`, { mode: request.mode, fixture: true });
    return output;
  }

  encodeStreamEvent(event, id) {
    if (!event) return "";
    const data = isObject(event.data) ? event.data : {};
    if (event.event === "progress" && data.stream_data) return eventFrame(data.stream_data);
    if (event.event === "queued") return eventFrame({ type: "phase", phase: "queued", fixture_only: true });
    if (event.event === "started") return eventFrame({ type: "phase", phase: "running", fixture_only: true });
    if (event.event === "resumed" || event.event === "recovered") return eventFrame({ type: "phase", phase: "resumed", fixture_only: true });
    if (event.event === "cancel_requested") return eventFrame({ type: "warn", detail: "fixture stream cancellation requested" });
    if (event.event === "retry") return eventFrame({ type: "phase", phase: "retry", fixture_only: true });
    if (event.event === "final") return eventFrame(data.result?.stream_final || { type: "done", provider: "fixture", data_source: "fixture", fixture_only: true });
    if (["error", "timeout", "cancelled", "delegated", "orphaned", "skipped"].includes(event.event)) {
      return eventFrame({ type: "error", detail: text(data.error?.detail || data.detail || data.reason || event.event, 600), fixture_only: true });
    }
    return "";
  }

  async marketPulse(context, body) {
    const params = normalizeMarketPulseBody(body);
    const value = await this._resolve(this._marketPulseSource(), context, params, null);
    if (value === null || value === undefined) throw new Phase23FixtureError(503, "matching market pulse fixture is not configured", "sidecar_required");
    if (!isObject(value)) throw new Phase23FixtureError(502, "market pulse fixture response must be an object", "invalid_market_pulse");
    const required = ["keyword", "marketplace", "detail", "detail_error", "trend", "trend_error"];
    if (required.some((key) => !Object.hasOwn(value, key))) throw new Phase23FixtureError(502, "market pulse fixture response is incomplete", "incomplete_market_pulse");
    return bounded(this._withFixtureMetadata(redactValue(value)), "market pulse fixture response");
  }

  download(run, surface, format) {
    return this._download(run, surface, format);
  }

  _download(run, surface, format) {
    if (!run || run.status !== "succeeded" || !run.result) throw new Phase23FixtureError(404, "fixture result is not ready", "result_not_ready");
    const fmt = text(format || "json", 20).toLowerCase();
    const result = redactValue(run.result);
    let bytes;
    let mime;
    let ext;
    if (fmt === "json") {
      bytes = Buffer.from(JSON.stringify(result, null, 1), "utf8");
      mime = "application/json; charset=utf-8"; ext = "json";
    } else if (fmt === "md") {
      const report = text(result.report || result.text || "", 500_000);
      bytes = Buffer.from(report.endsWith("\n") ? report : `${report}\n`, "utf8");
      mime = "text/markdown; charset=utf-8"; ext = "md";
    } else if (fmt === "html") {
      const report = text(result.report || result.text || "", 500_000)
        .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
      bytes = Buffer.from(`<!doctype html><html><body><pre>${report}</pre></body></html>`, "utf8");
      mime = "text/html; charset=utf-8"; ext = "html";
    } else if (fmt === "xlsx" || fmt === "pdf" || fmt === "pptx") {
      throw new Phase23FixtureError(503, `${fmt} download requires an explicit sidecar artifact; Node does not synthesize office files`, "sidecar_required");
    } else throw new Phase23FixtureError(400, "fmt must be html, md, json, xlsx, pdf or pptx", "invalid_download_format");
    if (bytes.length > PHASE23_MAX_DOWNLOAD_BYTES) throw new Phase23FixtureError(413, "fixture download is too large", "download_payload_too_large");
    return { bytes, mime, filename: `${run.id}.${ext}` };
  }

  async history(surface, context, request) {
    const source = this._fixturesFor(surface).history;
    const value = await this._resolve(source, context, request, null);
    if (!Array.isArray(value)) throw new Phase23FixtureError(502, "fixture history must be an array", "invalid_history");
    bounded(value, "fixture history");
    if (value.length > PHASE23_MAX_HISTORY_ROWS) throw new Phase23FixtureError(413, "fixture history has too many rows", "history_too_large");
    return redactValue(value);
  }

  async homeValue(action, context, request, body) {
    const source = this._homeSource(action);
    const params = action === "category-result" || action === "market-series"
      ? normalizeHomeQuery(new URL(request.url || "/", "http://ivyea-ops.local"), { query: true })
      : normalizeHomeBody(action, body);
    const value = await this._resolve(source, context, { ...params }, null);
    if (value === null || value === undefined) throw new Phase23FixtureError(503, "matching home fixture is not configured", "sidecar_required");
    if (!isObject(value)) throw new Phase23FixtureError(502, "home fixture response must be an object", "invalid_home_response");
    let output = value;
    if (action === "category-result" && (!Object.hasOwn(output, "cached") || !Object.hasOwn(output, "ts"))) output = { cached: output, ts: null };
    const required = {
      pulse: ["current", "delta", "prev_ts"],
      category: ["query", "marketplace", "mode", "node_id", "category_name", "source", "error", "summary", "bands", "top", "changes"],
      "category-result": ["cached", "ts"],
      "market-series": ["query", "marketplace", "market", "own", "competitor"],
      "keyword-pulse": ["keyword", "marketplace", "detail", "detail_error", "trend", "trend_error"],
    }[action];
    if (required && required.some((key) => !Object.hasOwn(output, key))) throw new Phase23FixtureError(502, "home fixture response is incomplete", "incomplete_home_response");
    return bounded(this._withFixtureMetadata(redactValue(output)), "home fixture response");
  }
}

export { TERMINAL_STATUS, STATUS_MAP, STREAM_TYPES };
