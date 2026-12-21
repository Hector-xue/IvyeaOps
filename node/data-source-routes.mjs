import { AuthError, readJson, writeJson } from "./auth.mjs";
import { DataSourceError } from "./data-sources.mjs";
import * as registry from "./custom-source-registry.mjs";
import * as mcp from "./custom-source-mcp.mjs";
import { redactValue } from "./business-store.mjs";
import {
  OAuthError,
  oauthFinish,
  oauthLogout,
  oauthStart,
  oauthStatus,
} from "./mcp-oauth.mjs";

const CALLBACK_PATH = "/api/data-sources/oauth/callback";
const BASE_PATH = "/api/data-sources";

function text(value) {
  return value === null || value === undefined ? "" : String(value);
}

function errorDetail(error) {
  return error?.detail || error?.message || "Node 数据源服务内部错误";
}

function sourceBody(body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new DataSourceError(422, "请求体不是有效对象");
  if (body.source === undefined) return {};
  if (!body.source || typeof body.source !== "object" || Array.isArray(body.source)) throw new DataSourceError(422, "source 必须是对象");
  return body.source;
}

function testBody(body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new DataSourceError(422, "请求体不是有效对象");
  return {
    source: sourceBody(body),
    capability: text(body.capability || "home_asin_pulse"),
    query: text(body.query),
    marketplace: text(body.marketplace || "US"),
  };
}

function originValue(raw) {
  const value = text(raw).trim().replace(/\/$/, "");
  let parsed;
  try { parsed = new URL(value); } catch { parsed = null; }
  const local = parsed?.hostname === "localhost" || parsed?.hostname === "127.0.0.1";
  if (!parsed || !["https:", "http:"].includes(parsed.protocol) || (parsed.protocol === "http:" && !local)
    || !["", "/"].includes(parsed.pathname) || parsed.search || parsed.hash || parsed.username || parsed.password) {
    throw new DataSourceError(400, "回调地址必须是 https 的站点根地址（本机调试可用 http://localhost）");
  }
  return parsed.origin;
}

function callbackPage(ok, message) {
  const escaped = text(message)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
  const payload = JSON.stringify({ type: "ivyea-mcp-oauth", ok, message: text(message) })
    .replaceAll("<", "\\u003c")
    .replaceAll(">", "\\u003e")
    .replaceAll("&", "\\u0026")
    .replaceAll("\u2028", "\\u2028")
    .replaceAll("\u2029", "\\u2029");
  const title = ok ? "已授权" : "授权失败";
  const color = ok ? "#12a150" : "#d64545";
  const body = `<!doctype html><html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${title}</title><style>body{font:15px/1.7 system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#fff;color:#1f2329;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}.b{max-width:420px;padding:28px 32px;border:1px solid #e5e7eb;border-radius:12px}.t{font-size:18px;font-weight:600;color:${color};margin-bottom:6px}</style></head><body><div class="b"><div class="t">${title}</div><div>${escaped}</div></div><script>try{if(window.opener){window.opener.postMessage(${payload},location.origin);setTimeout(function(){window.close()},${ok ? 900 : 6000});}}catch(e){}</script></body></html>`;
  return { body, status: ok ? 200 : 400 };
}

function requireAdmin(authService, request) {
  authService.ensureOrigin(request);
  return authService.requireAdmin(request);
}

async function relayEffect(effectService, request, owner, operation) {
  if (!effectService) {
    return {
      status: "sidecar_required",
      boundary: "fastapi_sidecar",
      delegation: "fastapi_sidecar",
      operation,
      error: { code: "sidecar_required", status: 501 },
    };
  }
  const result = await effectService.planAndApply({
    settings: { custom_data_sources: operation },
    actions: ["data_sources.sync_relay"],
    owner,
    idempotencyKey: String(request.headers["idempotency-key"] || "").trim(),
    source: `data_source_${operation}`,
  });
  return {
    ...result,
    operation,
    relay: {
      status: result.status === "completed" ? "fixture_only" : "delegated",
      boundary: result.status === "completed" ? "node_fixture" : "fastapi_sidecar",
      sidecar_required: result.status !== "completed",
      writes_external_config: false,
    },
  };
}

function fixtureAdapter(adapters, operation) {
  if (!adapters || typeof adapters !== "object") return null;
  const candidate = adapters[operation] || adapters[`data_sources.${operation}`];
  if (typeof candidate === "function") return candidate;
  if (candidate && typeof candidate.run === "function") return candidate.run.bind(candidate);
  if (candidate && typeof candidate.apply === "function") return candidate.apply.bind(candidate);
  return null;
}

function sidecarDiagnostic(operation) {
  return {
    ok: false,
    runtime: "node-edge",
    operation,
    status: "sidecar_required",
    error: "sidecar_required",
    delegation: "fastapi_sidecar",
    boundary: "fastapi_sidecar",
    sidecar_required: true,
    external_network: false,
    hint: "Set IVYEA_OPS_BACKEND_URL to a reachable IvyeaOps FastAPI service, or inject a node fixture adapter for offline tests",
    detail: `data-source ${operation} remains on the FastAPI sidecar unless a fixture adapter is injected`,
  };
}

function safeAdapterError(error) {
  const detail = redactValue(errorDetail(error));
  return typeof detail === "string" ? detail.slice(0, 500) : "fixture data-source adapter failed";
}

async function runDiagnostic(operation, body, owner, dataDir, adapter) {
  const source = registry.validate(sourceBody(body));
  const redactedSource = registry.redact(source);
  let result;
  try {
    result = await adapter({
      operation,
      owner,
      dataDir,
      source: redactedSource,
      sample_keyword: text(body.sample_keyword).slice(0, 500),
      sample_asin: text(body.sample_asin).slice(0, 80),
      marketplace: text(body.marketplace || "US").slice(0, 20),
      capability: text(body.capability).slice(0, 120),
      tool: text(body.tool).slice(0, 160),
    });
  } catch (error) {
    return operation === "autoconfig"
      ? { source: null, report: { ok: false, error: safeAdapterError(error), boundary: "node_fixture" } }
      : { ok: false, spec: null, matched: 0, missing: [], error: safeAdapterError(error), boundary: "node_fixture" };
  }
  if (operation === "autoconfig") {
    const configured = result?.source ? registry.redact(registry.validate(result.source)) : null;
    if (configured) {
      configured.auth.value_set = redactedSource.auth.value_set;
      configured.headers_set = redactedSource.headers_set;
    }
    return {
      source: configured,
      report: redactValue(result?.report && typeof result.report === "object" ? result.report : { ok: Boolean(configured), boundary: "node_fixture" }),
      boundary: "node_fixture",
      sidecar_required: false,
    };
  }
  return {
    ok: result?.ok !== false,
    spec: result?.spec && typeof result.spec === "object" && !Array.isArray(result.spec) ? redactValue(result.spec) : null,
    matched: Number.isFinite(Number(result?.matched)) ? Number(result.matched) : 0,
    missing: Array.isArray(result?.missing) ? result.missing.map((item) => text(item).slice(0, 160)) : [],
    error: result?.error ? safeAdapterError(result.error) : null,
    boundary: "node_fixture",
    sidecar_required: false,
  };
}

function respondError(response, error) {
  if (error instanceof AuthError || error instanceof DataSourceError || error instanceof OAuthError || Number.isInteger(error?.status)) {
    writeJson(response, error.status || 400, { detail: errorDetail(error) });
  } else if (!response.headersSent) {
    writeJson(response, 500, { detail: "Node 数据源服务内部错误" });
  } else {
    response.destroy(error);
  }
}

function validateCapability(capability) {
  if (!registry.CAPABILITIES.includes(capability)) throw new DataSourceError(400, `未知能力：${capability}`);
}

export async function handleDataSourceRoute(request, response, pathname, { authService, dataDir, effectService, dataSourceAdapters, backendUrl } = {}) {
  if (!authService) return false;
  const isCallback = pathname === CALLBACK_PATH && request.method === "GET";
  const isStatus = pathname === `${BASE_PATH}/oauth/status` && request.method === "GET";
  const isStart = pathname === `${BASE_PATH}/oauth/start` && request.method === "POST";
  const isLogout = pathname === `${BASE_PATH}/oauth/logout` && request.method === "POST";
  const isSave = pathname === BASE_PATH && request.method === "POST";
  const isProbe = pathname === `${BASE_PATH}/probe` && request.method === "POST";
  const isTest = pathname === `${BASE_PATH}/test` && request.method === "POST";
  const isAutoconfig = pathname === `${BASE_PATH}/autoconfig` && request.method === "POST";
  const isRemap = pathname === `${BASE_PATH}/remap` && request.method === "POST";
  const deleteMatch = pathname.startsWith(`${BASE_PATH}/`) && request.method === "DELETE"
    ? /^\/api\/data-sources\/([^/]+)$/.exec(pathname) : null;
  if (!isCallback && !isStatus && !isStart && !isLogout && !isSave && !isProbe && !isTest && !isAutoconfig && !isRemap && !deleteMatch) return false;

  const diagnosticOperation = isAutoconfig ? "autoconfig" : isRemap ? "remap" : "";
  const diagnosticAdapter = diagnosticOperation ? fixtureAdapter(dataSourceAdapters, diagnosticOperation) : null;
  if (diagnosticOperation && !diagnosticAdapter && backendUrl) return false;

  try {
    const principal = requireAdmin(authService, request);
    const user = principal.email || principal.username || principal.id || "";
    if (diagnosticOperation && !diagnosticAdapter) {
      writeJson(response, 503, sidecarDiagnostic(diagnosticOperation));
      return true;
    }
    if (isAutoconfig || isRemap) {
      const body = await readJson(request);
      writeJson(response, 200, await runDiagnostic(diagnosticOperation, body, user, dataDir, diagnosticAdapter));
      return true;
    }
    if (isSave) {
      const body = await readJson(request);
      const source = sourceBody(body);
      const saved = registry.save(source, { dataDir });
      const sideEffects = await relayEffect(effectService, request, user, "save");
      writeJson(response, 200, { source: saved, side_effects: sideEffects });
      return true;
    }
    if (deleteMatch) {
      const slug = decodeURIComponent(deleteMatch[1]);
      if (!registry.remove(slug, { dataDir })) throw new DataSourceError(404, "该数据源不存在");
      const sideEffects = await relayEffect(effectService, request, user, "delete");
      writeJson(response, 200, { ok: true, side_effects: sideEffects });
      return true;
    }
    if (isProbe) {
      const body = await readJson(request);
      const config = registry.hydrate(sourceBody(body), { dataDir });
      try {
        const result = await mcp.probe({ ...config, dataDir });
        result.note = "工具清单通常不需要鉴权即可读取，能列出工具不代表密钥有效；请用「试跑」验证。";
        writeJson(response, 200, result);
      } catch (error) {
        writeJson(response, 200, { ok: false, error: errorDetail(error), tools: [], count: 0 });
      }
      return true;
    }
    if (isTest) {
      const body = testBody(await readJson(request));
      validateCapability(body.capability);
      const config = registry.hydrate(body.source, { dataDir });
      if (!Object.hasOwn(config.capabilities, body.capability)) throw new DataSourceError(400, `该数据源没有配置 ${body.capability}`);
      if (!body.query.trim()) throw new DataSourceError(400, "请填一个用于试跑的关键词或 ASIN");
      try {
        writeJson(response, 200, await mcp.test({ ...config, dataDir }, body.capability, body.query.trim(), body.marketplace));
      } catch (error) {
        writeJson(response, 200, { ok: false, errors: [errorDetail(error)], result: null });
      }
      return true;
    }
    if (isStatus) {
      const url = new URL(request.url || "/", "http://ivyea-ops.local").searchParams.get("url") || "";
      writeJson(response, 200, oauthStatus(url, { dataDir }));
      return true;
    }
    if (isLogout) {
      const body = await readJson(request);
      if (!body || typeof body !== "object" || Array.isArray(body)) throw new DataSourceError(422, "请求体不是有效对象");
      writeJson(response, 200, { ok: oauthLogout(text(body.url), { dataDir }) });
      return true;
    }
    if (isStart) {
      const body = await readJson(request);
      if (!body || typeof body !== "object" || Array.isArray(body)) throw new DataSourceError(422, "请求体不是有效对象");
      const url = text(body.url).trim();
      const origin = originValue(body.origin);
      writeJson(response, 200, await oauthStart(url, `${origin}${CALLBACK_PATH}`, user, { dataDir }));
      return true;
    }
    const query = new URL(request.url || "/", "http://ivyea-ops.local").searchParams;
    let ok;
    let message;
    if (query.get("error")) {
      ok = false;
      message = `对方返回：${query.get("error_description") || query.get("error")}。回到数据源页面可以重新登录。`;
    } else {
      try {
        await oauthFinish(query.get("state") || "", query.get("code") || "", user, { dataDir });
        ok = true;
        message = "已经连上了。这个窗口会自动关闭，回到数据源页面点「自动配置」即可。";
      } catch (error) {
        ok = false;
        message = errorDetail(error);
      }
    }
    const page = callbackPage(ok, message);
    response.writeHead(page.status, {
      "content-type": "text/html; charset=utf-8",
      "content-length": Buffer.byteLength(page.body),
      "cache-control": "no-store",
    });
    response.end(page.body);
    return true;
  } catch (error) {
    respondError(response, error);
    return true;
  }
}

export { callbackPage, originValue };
