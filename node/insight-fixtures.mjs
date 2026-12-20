import { redactValue } from "./business-store.mjs";

export const INSIGHT_FIXTURE_RUN_KIND = "fixture.insight";
export const INSIGHT_FIXTURE_MAX_RESULT_BYTES = 512 * 1024;
export const INSIGHT_FIXTURE_MAX_DOWNLOAD_BYTES = 512 * 1024;

const INSIGHT_KINDS = new Set(["market", "playbook", "deep"]);
const FORMATS = Object.freeze({
  html: { mime: "text/html; charset=utf-8", ext: "html" },
  md: { mime: "text/markdown; charset=utf-8", ext: "md" },
  xlsx: { mime: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ext: "xlsx" },
  json: { mime: "application/json; charset=utf-8", ext: "json" },
});
const TERMINAL_RUN_STATUS = new Set(["succeeded", "failed", "cancelled", "timed_out", "skipped", "orphaned", "delegated"]);
const STATUS_MAP = Object.freeze({ queued: "queued", running: "running", succeeded: "done", failed: "failed", cancelled: "cancelled", timed_out: "failed", skipped: "cancelled", orphaned: "failed", delegated: "failed" });

function isObject(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function text(value, max = 600) {
  return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max);
}

function jsonBytes(value) {
  let encoded;
  try { encoded = JSON.stringify(value); } catch { throw new InsightFixtureError(422, "invalid insight JSON", "invalid_insight_json"); }
  return Buffer.byteLength(encoded || "", "utf8");
}

function ensureBounded(value, field, max = INSIGHT_FIXTURE_MAX_RESULT_BYTES) {
  if (jsonBytes(value) > max) throw new InsightFixtureError(413, `${field} is too large`, "insight_payload_too_large");
  return value;
}

function iso(value) {
  if (value === null || value === undefined || !Number.isFinite(Number(value)) || Number(value) <= 0) return null;
  return new Date(Number(value)).toISOString();
}

function safeKind(value) {
  const key = text(value, 160).trim();
  if (!/^[A-Za-z0-9_.:-]{1,160}$/.test(key)) throw new InsightFixtureError(400, "kind is invalid", "invalid_insight_kind");
  return key;
}

function safeSteps(value) {
  if (!Array.isArray(value)) return [];
  return value.slice(0, 100).map((step, index) => {
    const key = text(isObject(step) ? step.key : Array.isArray(step) ? step[0] : step || `step-${index + 1}`, 120).trim() || `step-${index + 1}`;
    const title = text(isObject(step) ? step.title : Array.isArray(step) ? step[1] : step || key, 300).trim() || key;
    return { key, title };
  });
}

function normalizeKind(key, value = {}) {
  const raw = isObject(value) ? value : {};
  const group = text(raw.group || (key.startsWith("market") ? "market" : key.startsWith("playbook") ? "playbook" : "deep"), 40);
  return {
    key,
    label: text(raw.label || key, 300),
    group: INSIGHT_KINDS.has(group) ? group : "deep",
    steps: safeSteps(raw.steps),
    sources: Array.isArray(raw.sources) ? redactValue(raw.sources).slice(0, 100) : [],
    estimate: raw.estimate,
    title: raw.title,
    unit: text(raw.unit || "点", 40),
    module: text(raw.module || raw.extra?.module || "", 120),
    ready: raw.ready,
    validate: raw.validate,
    handler: raw.handler || raw.run,
    result: raw.result,
    doc: raw.doc,
    downloads: raw.downloads,
    provenance: raw.provenance,
  };
}

function normalizeDoc(value) {
  if (!isObject(value) || !text(value.title, 500) || !Array.isArray(value.sections)) {
    throw new InsightFixtureError(502, "fixture report doc is incomplete", "incomplete_report_doc");
  }
  return ensureBounded(redactValue(value), "report doc");
}

function base64Bytes(value, field) {
  if (Buffer.isBuffer(value)) return Buffer.from(value);
  if (value instanceof Uint8Array) return Buffer.from(value);
  if (typeof value !== "string" || !value) return null;
  const source = value.startsWith("base64:") ? value.slice(7) : value;
  if (!/^[A-Za-z0-9+/=_-]+$/.test(source)) throw new InsightFixtureError(422, `${field} must be base64`, "invalid_download_fixture");
  const bytes = Buffer.from(source.replaceAll("-", "+").replaceAll("_", "/"), "base64");
  if (!bytes.length) throw new InsightFixtureError(422, `${field} is empty`, "invalid_download_fixture");
  if (bytes.length > INSIGHT_FIXTURE_MAX_DOWNLOAD_BYTES) throw new InsightFixtureError(413, `${field} is too large`, "download_payload_too_large");
  return bytes;
}

function normalizeDownloads(value) {
  if (!isObject(value)) return {};
  const output = {};
  for (const format of Object.keys(FORMATS)) {
    const candidate = value[`${format}_base64`] ?? value[format];
    if (candidate === undefined) continue;
    const bytes = base64Bytes(candidate, `${format} download`);
    if (bytes) output[format] = bytes.toString("base64");
  }
  return output;
}

function escapeHtml(value) {
  return text(value, 200_000).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}

function markdownCell(value) {
  if (isObject(value)) return `${text(value.v || "", 2_000)}${value.sub ? ` (${text(value.sub, 500)})` : ""}`.replaceAll("|", "/").replaceAll("\n", " ");
  return text(value === null || value === undefined ? "-" : value, 2_000).replaceAll("|", "/").replaceAll("\n", " ");
}

function markdownBlock(block, out) {
  if (!isObject(block)) return;
  const type = text(block.t, 40);
  if (block.title && ["table", "bars", "columns"].includes(type)) out.push(`**${text(block.title, 500)}**${block.muted ? `  ${text(block.muted, 1_000)}` : ""}`, "");
  if (type === "stats") {
    out.push("| 指标 | 数值 | 说明 |", "|---|---:|---|");
    for (const item of Array.isArray(block.items) ? block.items : []) out.push(`| ${markdownCell(item?.label)} | ${markdownCell(item?.value)} | ${markdownCell(item?.hint || "")} |`);
    out.push("");
  } else if (type === "table") {
    const head = Array.isArray(block.head) ? block.head : [];
    const rows = Array.isArray(block.rows) ? block.rows : [];
    if (!rows.length) out.push(`_${text(block.empty || "没有数据", 500)}_`, "");
    else {
      out.push(`| ${head.map(markdownCell).join(" | ")} |`, `|${head.map((_, index) => (Array.isArray(block.num) && block.num.includes(index) ? "---:|" : "---|")).join("")}`);
      for (const row of rows) out.push(`| ${(Array.isArray(row) ? row : []).map(markdownCell).join(" | ")} |`);
      out.push("");
    }
  } else if (type === "bars") {
    for (const row of Array.isArray(block.rows) ? block.rows : []) out.push(`- ${markdownCell(row?.label)}: ${markdownCell(row?.text || row?.value)}${row?.sub ? ` (${markdownCell(row.sub)})` : ""}`);
    out.push("");
  } else if (type === "columns") {
    out.push((Array.isArray(block.points) ? block.points : []).map((point) => `${markdownCell(point?.[0])} ${markdownCell(point?.[1])}${text(block.unit, 40)}`).join(", "), "");
  } else if (type === "note") out.push(`> ${text(block.text, 5_000).replaceAll("\n", "\n> ")}`, "");
  else if (type === "md") out.push(text(block.text, 20_000).trim(), "");
  else if (type === "list") { for (const item of Array.isArray(block.items) ? block.items : []) out.push(`- ${text(item, 2_000)}`); out.push(""); }
  else if (type === "two") { for (const child of [...(block.left || []), ...(block.right || [])]) markdownBlock(child, out); }
}

export function renderInsightMarkdown(doc) {
  const out = [`# ${text(doc.title, 500)}`, ""];
  if (doc.kicker) out.push(text(doc.kicker, 500), "");
  if (doc.verdict) out.push(`**结论：${text(doc.verdict.label, 500)}**${doc.verdict_text ? ` - ${text(doc.verdict_text, 1_000)}` : ""}`, "");
  if (doc.meta) out.push(text(doc.meta, 2_000), "");
  for (const section of Array.isArray(doc.sections) ? doc.sections : []) {
    out.push(`## ${text(section.n ? `${section.n} ` : "", 100)}${text(section.title, 500)}`, "");
    if (section.desc) out.push(text(section.desc, 2_000), "");
    for (const block of Array.isArray(section.blocks) ? section.blocks : []) markdownBlock(block, out);
  }
  return `${out.join("\n").replace(/\n{3,}/g, "\n\n").trim()}\n`;
}

function htmlBlock(block) {
  if (!isObject(block)) return "";
  const type = text(block.t, 40);
  if (type === "stats") {
    const rows = (Array.isArray(block.items) ? block.items : []).map((item) => `<tr><th>${escapeHtml(item?.label)}</th><td>${escapeHtml(item?.value)}</td><td>${escapeHtml(item?.hint || "")}</td></tr>`).join("");
    return `<table><tbody>${rows}</tbody></table>`;
  }
  if (type === "table") {
    const head = (Array.isArray(block.head) ? block.head : []).map((item) => `<th>${escapeHtml(item)}</th>`).join("");
    const rows = (Array.isArray(block.rows) ? block.rows : []).map((row) => `<tr>${(Array.isArray(row) ? row : []).map((item) => `<td>${escapeHtml(markdownCell(item))}</td>`).join("")}</tr>`).join("");
    return `<h3>${escapeHtml(block.title || "")}</h3><table><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table>`;
  }
  if (type === "bars") return `<h3>${escapeHtml(block.title || "")}</h3><ul>${(Array.isArray(block.rows) ? block.rows : []).map((row) => `<li><b>${escapeHtml(row?.label)}</b>: ${escapeHtml(row?.text || row?.value)}${row?.sub ? ` (${escapeHtml(row.sub)})` : ""}</li>`).join("")}</ul>`;
  if (type === "columns") return `<h3>${escapeHtml(block.title || "")}</h3><p>${(Array.isArray(block.points) ? block.points : []).map((point) => `${escapeHtml(point?.[0])}: ${escapeHtml(point?.[1])}${escapeHtml(block.unit || "")}`).join(" | ")}</p>`;
  if (type === "note") return `<blockquote>${escapeHtml(block.text)}</blockquote>`;
  if (type === "md") return `<pre>${escapeHtml(block.text)}</pre>`;
  if (type === "list") return `<ul>${(Array.isArray(block.items) ? block.items : []).map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>`;
  if (type === "two") return `<div class="two"><div>${(block.left || []).map(htmlBlock).join("")}</div><div>${(block.right || []).map(htmlBlock).join("")}</div></div>`;
  return "";
}

export function renderInsightHtml(doc) {
  const sections = (Array.isArray(doc.sections) ? doc.sections : []).map((section) => `<section><h2>${escapeHtml(section.n ? `${section.n} ` : "")}${escapeHtml(section.title)}</h2>${section.desc ? `<p class="muted">${escapeHtml(section.desc)}</p>` : ""}${(section.blocks || []).map(htmlBlock).join("")}</section>`).join("");
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>${escapeHtml(doc.title)}</title><style>body{font:14px system-ui,sans-serif;max-width:1080px;margin:32px auto;padding:0 20px;color:#20242a}table{border-collapse:collapse;width:100%;margin:12px 0}th,td{border:1px solid #d6dbe1;padding:7px;text-align:left}th{background:#f4f6f8}blockquote{border-left:3px solid #8a96a3;padding-left:12px;color:#4c5965}.muted{color:#68737f}.two{display:grid;grid-template-columns:1fr 1fr;gap:18px}pre{white-space:pre-wrap}</style></head><body><header><p class="muted">${escapeHtml(doc.kicker || "")}</p><h1>${escapeHtml(doc.title)}</h1>${doc.verdict ? `<p><b>${escapeHtml(doc.verdict.label)}</b> ${escapeHtml(doc.verdict_text || "")}</p>` : ""}<p class="muted">${escapeHtml(doc.meta || "")}</p></header>${sections}</body></html>`;
}

function publicResult(result) {
  const output = isObject(result) ? redactValue(result) : {};
  delete output._downloads;
  delete output._report_md;
  delete output.downloads;
  return output;
}

function stepStatuses(entry, run, events) {
  const steps = entry.steps.map((step) => ({ ...step, status: "pending", note: "" }));
  const status = STATUS_MAP[run.status] || "failed";
  if (status === "done") return steps.map((step) => ({ ...step, status: "done" }));
  let completed = Math.floor((Number(run.progress) || 0) * steps.length / 100);
  for (const event of events || []) {
    if (event.event !== "progress" || !isObject(event.data)) continue;
    const key = text(event.data.step, 120);
    const index = steps.findIndex((step) => step.key === key);
    if (index < 0) continue;
    if (event.data.step_status === "done" || event.data.done === true) { steps[index].status = "done"; completed = Math.max(completed, index + 1); }
    else steps[index].status = status === "running" ? "running" : steps[index].status;
    steps[index].note = text(event.data.note || event.data.message || "", 300);
  }
  if (status === "running" && steps.length) {
    const current = Math.min(steps.length - 1, Math.max(0, completed));
    if (steps[current].status === "pending") steps[current].status = "running";
  }
  if (["failed", "cancelled"].includes(status)) for (const step of steps) if (step.status === "pending") step.status = "skipped";
  return steps;
}

export class InsightFixtureError extends Error {
  constructor(status, detail, code = "insight_fixture_error") {
    super(detail);
    this.name = "InsightFixtureError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

export class InsightFixtureService {
  constructor({ jobs, fixtures = {}, clock = Date.now } = {}) {
    if (!jobs || typeof jobs.registerAdapter !== "function") throw new TypeError("insight fixture service requires BackgroundJobService");
    this.jobs = jobs;
    this.clock = clock;
    this.fixtures = isObject(fixtures) ? fixtures : {};
    this.enabled = true;
    this.kinds = new Map();
    const rawJobs = isObject(this.fixtures.jobs) ? this.fixtures.jobs : isObject(this.fixtures.reports) ? this.fixtures.reports : {};
    const rawKinds = Array.isArray(this.fixtures.kinds) ? this.fixtures.kinds : [];
    for (const item of rawKinds) {
      if (!isObject(item)) continue;
      const key = safeKind(item.key);
      this.kinds.set(key, normalizeKind(key, { ...item, ...(rawJobs[key] || {}) }));
    }
    for (const [key, value] of Object.entries(rawJobs)) if (!this.kinds.has(key)) this.kinds.set(safeKind(key), normalizeKind(safeKind(key), value));
    this.jobs.registerAdapter(INSIGHT_FIXTURE_RUN_KIND, (payload, context) => this._run(payload, context), { fixture: true });
  }

  route(pathname) {
    const match = String(pathname || "").match(/^(?:\/api|\/v1)\/insight(?:\/kinds|\/options|\/estimate|\/jobs(?:\/([^/]+)(?:\/(events|cancel|resume|download))?)?)?$/);
    if (!match) return null;
    const prefix = String(pathname).startsWith("/api/") ? "/api" : "/v1";
    const suffix = String(pathname).slice(`${prefix}/insight`.length).replace(/^\//, "");
    if (!suffix) return { prefix, action: "root" };
    if (suffix === "kinds" || suffix === "options" || suffix === "estimate" || suffix === "jobs") return { prefix, action: suffix };
    const parts = suffix.split("/");
    if (parts[0] !== "jobs" || !parts[1]) return null;
    if (!parts[2]) return { prefix, action: "job", id: parts[1] };
    if (!["events", "cancel", "resume", "download"].includes(parts[2]) || (parts[3] && parts[2] !== "download")) return null;
    return { prefix, action: parts[2], id: parts[1] };
  }

  _entry(key) {
    const normalized = safeKind(key);
    const entry = this.kinds.get(normalized);
    if (!entry) throw new InsightFixtureError(400, `不认识的报告类型：${normalized}`, "unknown_insight_kind");
    return entry;
  }

  _entryFor(key, principal) {
    const entry = this._entry(key);
    if (!this._allowed(entry, principal)) throw new InsightFixtureError(403, "无该板块访问权限", "insight_forbidden");
    return entry;
  }

  _params(entry, raw) {
    if (!isObject(raw)) throw new InsightFixtureError(400, "params must be an object", "invalid_insight_params");
    let params = { ...raw };
    try { if (typeof entry.validate === "function") params = entry.validate({ ...params }); } catch (error) { throw new InsightFixtureError(400, text(error?.message || "params are invalid", 500), "invalid_insight_params"); }
    if (!isObject(params)) throw new InsightFixtureError(400, "params must be an object", "invalid_insight_params");
    return ensureBounded(redactValue(params), "insight params", 128 * 1024);
  }

  _allowed(entry, principal) {
    return !entry.module || String(principal?.role || "").toLowerCase() === "admin" || (Array.isArray(principal?.permissions) && principal.permissions.includes(entry.module));
  }

  _meta(entry, run) {
    const payload = isObject(run?.payload) ? run.payload : {};
    const params = isObject(payload.params) ? payload.params : {};
    const result = isObject(run?.result) ? run.result : null;
    const status = STATUS_MAP[run?.status] || "failed";
    const events = run?.id ? this.jobs.listEvents(run.id, { limit: 2_000 }) : [];
    const steps = stepStatuses(entry, run || {}, events);
    const verdict = result?.doc?.verdict && isObject(result.doc.verdict) ? result.doc.verdict : null;
    return {
      id: String(run?.id || ""), kind: entry.key, kind_label: entry.label, group: entry.group, status,
      created_at: iso(run?.created_at), started_at: iso(run?.started_at), finished_at: iso(run?.finished_at),
      error: run?.error ? text(run.error.detail || run.error.code || run.message || "报告失败", 600) : null,
      title: text(payload.title || entry.title || entry.label, 500), params: redactValue(params), steps,
      estimate: Number.isFinite(Number(payload.estimate)) ? Number(payload.estimate) : 0,
      spent: Number.isFinite(Number(result?.spent)) ? Number(result.spent) : 0,
      unit: text(payload.unit || entry.unit || "点", 40), verdict,
    };
  }

  detail(run) {
    const entry = this._entry(run?.payload?.insight_kind);
    const meta = this._meta(entry, run);
    const result = isObject(run?.result) && run.status === "succeeded" && run.result.doc ? publicResult(run.result) : null;
    return { ...meta, result, report_md: result ? text(run.result._report_md || renderInsightMarkdown(result.doc), 500_000) : "" };
  }

  _resultMeta(entry, params) {
    const estimate = typeof entry.estimate === "function" ? entry.estimate(params) : Number(entry.estimate || 0);
    const title = typeof entry.title === "function" ? entry.title(params) : String(entry.title || entry.label);
    if (!Number.isFinite(Number(estimate)) || Number(estimate) < 0 || Number(estimate) > 1_000_000) throw new InsightFixtureError(422, "fixture estimate is invalid", "invalid_insight_estimate");
    return { estimate: Number(estimate), title: text(title, 500) || entry.label };
  }

  listKinds(principal) {
    const values = [...this.kinds.values()].filter((entry) => this._allowed(entry, principal));
    return { configured: this.fixtures.configured === undefined ? values.length > 0 : Boolean(this.fixtures.configured), kinds: values.map((entry) => ({ key: entry.key, label: entry.label, group: entry.group, steps: entry.steps.map(({ key, title }) => ({ key, title })), sources: entry.sources })) };
  }

  options(principal) {
    const value = isObject(this.fixtures.options) ? redactValue(this.fixtures.options) : {};
    return {
      sources: Array.isArray(value.sources) ? value.sources : [], default_source: text(value.default_source, 120), default_ready: value.default_ready ?? false,
      cross_sources: Array.isArray(value.cross_sources) ? value.cross_sources : [], extra_sources: Array.isArray(value.extra_sources) ? value.extra_sources : [],
      agents: Array.isArray(value.agents) ? value.agents : [], current_agent: text(value.current_agent, 120),
      fixture_only: true, provenance: { fixture: true, external_transport: false, source: "node_insight_fixture" },
      available_kinds: [...this.kinds.values()].filter((entry) => this._allowed(entry, principal)).map((entry) => entry.key),
    };
  }

  estimate(kindKey, rawParams, principal) {
    const entry = this._entryFor(kindKey, principal);
    return { estimate: this._resultMeta(entry, this._params(entry, rawParams)).estimate };
  }

  create({ kind, params, owner, tenantId, sessionId, idempotencyKey = "", principal } = {}) {
    const entry = this._entryFor(kind, principal);
    const normalized = this._params(entry, params);
    const meta = this._resultMeta(entry, normalized);
    if (entry.ready === false) throw new InsightFixtureError(400, "fixture report is not ready", "insight_fixture_not_ready");
    const created = this.jobs.createRun({
      owner, tenantId, sessionId, kind: INSIGHT_FIXTURE_RUN_KIND,
      payload: { insight_kind: entry.key, params: normalized, title: meta.title, estimate: meta.estimate, unit: entry.unit },
      idempotencyKey,
    });
    return { meta: this._meta(entry, created.run), run: created.run, replayed: Boolean(created.replayed) };
  }

  run(id) {
    const run = this.jobs.getRun(id);
    if (!run || run.kind !== INSIGHT_FIXTURE_RUN_KIND || !isObject(run.payload) || !this.kinds.has(String(run.payload.insight_kind || ""))) return null;
    return run;
  }

  list({ owner = "", tenantId = "", admin = false, kind = "", group = "" } = {}) {
    const rows = this.jobs.listRuns({ owner: admin ? "" : owner, tenantId, limit: 500 }).filter((run) => run.kind === INSIGHT_FIXTURE_RUN_KIND && isObject(run.payload) && this.kinds.has(String(run.payload.insight_kind || "")));
    return rows.filter((run) => {
      const entry = this.kinds.get(String(run.payload.insight_kind));
      return (!kind || kind.split(",").includes(entry.key)) && (!group || entry.group === group);
    }).slice(0, 120).map((run) => this._meta(this.kinds.get(String(run.payload.insight_kind)), run));
  }

  async _run(payload, context) {
    const entry = this._entry(payload?.insight_kind);
    const params = this._params(entry, payload?.params);
    context.progress(1, "fixture report started", { step: entry.steps[0]?.key || "", step_status: entry.steps.length ? "running" : "done" });
    context.audit("insight_fixture_started", { kind: entry.key, fixture: true });
    let raw;
    if (typeof entry.handler === "function") {
      raw = await entry.handler({
        kind: entry.key, params, signal: context.signal,
        progress: (value, message, detail = {}) => context.progress(value, text(message, 500), { ...redactValue(detail), fixture: true }),
        audit: (action, detail = {}) => context.audit(`insight_fixture_${text(action, 80)}`, detail),
      });
    } else raw = typeof entry.result === "function" ? await entry.result({ kind: entry.key, params, signal: context.signal }) : entry.result || { doc: entry.doc };
    if (!isObject(raw)) throw new InsightFixtureError(502, "fixture report result must be an object", "invalid_report_result");
    const doc = normalizeDoc(raw.doc);
    const warnings = Array.isArray(raw.warnings) ? raw.warnings.map((item) => text(item, 500)).filter(Boolean).slice(0, 100) : [];
    const spent = raw.spent === undefined ? 0 : Number(raw.spent);
    if (!Number.isFinite(spent) || spent < 0) throw new InsightFixtureError(502, "fixture report spent is invalid", "invalid_report_result");
    const markdown = renderInsightMarkdown(doc);
    const provenance = { fixture: true, external_transport: false, source: text(raw.provenance?.source || entry.provenance?.source || "node_insight_fixture", 120) };
    const dataGap = { code: "fixture_only", detail: "Report values came from an explicit local fixture; no external provider was called." };
    const output = { ...publicResult(raw), doc, warnings, spent, generated_at: new Date(this.clock()).toISOString(), provenance, data_gap: dataGap, _report_md: markdown, _downloads: normalizeDownloads(raw.downloads || entry.downloads) };
    ensureBounded(output, "insight result");
    context.progress(100, "fixture report complete", { step: entry.steps.at(-1)?.key || "", step_status: "done" });
    context.audit("insight_fixture_completed", { kind: entry.key, fixture: true, spent });
    return output;
  }

  download(run, format) {
    const entry = this._entry(run?.payload?.insight_kind);
    const descriptor = FORMATS[format];
    if (!descriptor) throw new InsightFixtureError(400, "fmt 只能是 html / md / xlsx / json", "invalid_report_format");
    if (run.status !== "succeeded" || !run.result?.doc) throw new InsightFixtureError(404, "报告还没生成", "report_not_ready");
    const result = publicResult(run.result);
    let bytes;
    if (format === "html") bytes = Buffer.from(run.result._downloads?.html ? Buffer.from(run.result._downloads.html, "base64") : renderInsightHtml(result.doc), "utf8");
    else if (format === "md") bytes = Buffer.from(run.result._downloads?.md ? Buffer.from(run.result._downloads.md, "base64") : run.result._report_md || renderInsightMarkdown(result.doc), "utf8");
    else if (format === "json") bytes = Buffer.from(JSON.stringify(result, null, 1), "utf8");
    else if (run.result._downloads?.xlsx) bytes = Buffer.from(run.result._downloads.xlsx, "base64");
    else throw new InsightFixtureError(503, "xlsx download needs explicit fixture bytes; the Node runtime does not synthesize office files", "sidecar_required");
    if (bytes.length > INSIGHT_FIXTURE_MAX_DOWNLOAD_BYTES) throw new InsightFixtureError(413, "report download is too large", "download_payload_too_large");
    const base = text(`${entry.key}-${run.payload?.title || run.id}`, 100).replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "") || run.id;
    return { bytes, mime: descriptor.mime, filename: `${run.id}.${descriptor.ext}`, suggested: `${base}.${descriptor.ext}` };
  }
}

export { FORMATS };
