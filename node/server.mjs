import { createServer as createHttpServer, request as httpRequest } from "node:http";
import { request as httpsRequest } from "node:https";
import { connect as netConnect } from "node:net";
import { connect as tlsConnect } from "node:tls";
import { promises as fs, createReadStream } from "node:fs";
import { dirname, extname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { URL } from "node:url";
import { AuthService } from "./auth.mjs";
import { handleReadRoute } from "./data-sources.mjs";
import { handleBackupRoute } from "./backup-routes.mjs";
import { handleDataSourceRoute } from "./data-source-routes.mjs";
import { handleSettingsRoute } from "./settings.mjs";
import { handleIvyeaAgentRoute } from "./ivyea-agent-compat.mjs";
import { SettingsEffectService } from "./settings-side-effects.mjs";
import { runSettingsMigration } from "./config.mjs";
import { resolveRelayUrl } from "./mcp-relay.mjs";
import { createRuntime, handleRuntimeRoute } from "./runtime.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const REPO_ROOT = resolve(__dirname, "..");
const DEFAULT_DIST_DIR = resolve(REPO_ROOT, "client/dist");
const DEFAULT_HOST = "0.0.0.0";
const DEFAULT_PORT = 3000;
const DEFAULT_PROXY_TIMEOUT_MS = 10 * 60 * 1000;
const HOP_BY_HOP_HEADERS = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

const MIME_TYPES = {
  ".css": "text/css; charset=utf-8",
  ".gif": "image/gif",
  ".html": "text/html; charset=utf-8",
  ".ico": "image/x-icon",
  ".jpeg": "image/jpeg",
  ".jpg": "image/jpeg",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".map": "application/json; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".mp3": "audio/mpeg",
  ".mp4": "video/mp4",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".txt": "text/plain; charset=utf-8",
  ".webmanifest": "application/manifest+json; charset=utf-8",
  ".webp": "image/webp",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
};

function parsePort(value, fallback = DEFAULT_PORT) {
  const parsed = Number.parseInt(String(value ?? ""), 10);
  if (!Number.isInteger(parsed) || parsed < 0 || parsed > 65535) return fallback;
  return parsed;
}

function parseProxyTimeout(value) {
  const parsed = Number.parseInt(String(value ?? ""), 10);
  if (!Number.isInteger(parsed) || parsed < 0) return DEFAULT_PROXY_TIMEOUT_MS;
  return parsed;
}

/**
 * Parse the optional FastAPI sidecar URL once at process startup.
 * Credentials are deliberately rejected so they cannot leak through logs or
 * accidentally become part of a browser-visible proxy URL.
 */
export function parseBackendUrl(raw) {
  const value = String(raw ?? "").trim();
  if (!value) return null;

  let parsed;
  try {
    parsed = new URL(value);
  } catch {
    throw new Error("IVYEA_OPS_BACKEND_URL must be an absolute http:// or https:// URL");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error("IVYEA_OPS_BACKEND_URL must use http:// or https://");
  }
  if (parsed.username || parsed.password || parsed.search || parsed.hash) {
    throw new Error("IVYEA_OPS_BACKEND_URL may contain only scheme, host, port, and an optional path");
  }
  if (parsed.pathname === "/") parsed.pathname = "";
  return parsed;
}

export function runtimeConfig(env = process.env) {
  const host = String(env.HOST || env.IVYEA_OPS_NODE_HOST || DEFAULT_HOST);
  const port = parsePort(env.PORT || env.IVYEA_OPS_NODE_PORT, DEFAULT_PORT);
  const distDir = resolve(String(env.IVYEA_OPS_DIST_DIR || DEFAULT_DIST_DIR));
  const backendUrl = parseBackendUrl(env.IVYEA_OPS_BACKEND_URL);
  const proxyTimeoutMs = parseProxyTimeout(env.IVYEA_OPS_PROXY_TIMEOUT_MS);
  return { host, port, distDir, backendUrl, proxyTimeoutMs };
}

function isWithin(root, candidate) {
  const relativePath = relative(root, candidate);
  return relativePath === "" || (relativePath !== ".." && !relativePath.startsWith(`..${sep}`) && !relativePath.startsWith(sep));
}

function requestUrl(requestPath) {
  return new URL(requestPath || "/", "http://ivyea-ops.local");
}

/** Build a sidecar URL while preserving the original API path and query. */
export function buildBackendUrl(requestPath, backendUrl) {
  const incoming = requestUrl(requestPath);
  const target = new URL(backendUrl.toString());
  const prefix = target.pathname.replace(/\/$/, "");
  target.pathname = `${prefix}${incoming.pathname}` || "/";
  target.search = incoming.search;
  return target;
}

function sendJson(response, statusCode, payload, extraHeaders = {}) {
  if (response.writableEnded) return;
  const body = JSON.stringify(payload);
  response.writeHead(statusCode, {
    "content-type": "application/json; charset=utf-8",
    "content-length": Buffer.byteLength(body),
    ...extraHeaders,
  });
  response.end(body);
}

function healthResponse(request, response) {
  if (request.method !== "GET" && request.method !== "HEAD") {
    response.setHeader("allow", "GET, HEAD");
    sendJson(response, 405, { detail: "Method Not Allowed" });
    return;
  }
  const body = JSON.stringify({ status: "ok" });
  response.writeHead(200, {
    "cache-control": "no-store",
    "content-type": "application/json; charset=utf-8",
    "content-length": Buffer.byteLength(body),
  });
  if (request.method === "HEAD") response.end();
  else response.end(body);
}

function apiUnavailable(response) {
  sendJson(
    response,
    503,
    {
      detail: "This API capability remains on the FastAPI sidecar; no backend is configured",
      error: "sidecar_required",
      delegation: "fastapi_sidecar",
      boundary: "fastapi_sidecar",
      hint: "Set IVYEA_OPS_BACKEND_URL to a reachable IvyeaOps FastAPI service for business APIs",
      runtime: "node-edge",
    },
    { "cache-control": "no-store", "retry-after": "60" },
  );
}

function copyRequestHeaders(request, target) {
  const headers = {};
  for (const [name, value] of Object.entries(request.headers)) {
    const lower = name.toLowerCase();
    if (HOP_BY_HOP_HEADERS.has(lower)) continue;
    headers[name] = value;
  }
  headers.host = target.host;
  headers["x-forwarded-host"] = request.headers.host || "";
  headers["x-forwarded-proto"] = request.socket.encrypted ? "https" : "http";
  return headers;
}

function copyResponseHeaders(response, upstreamHeaders) {
  for (const [name, value] of Object.entries(upstreamHeaders)) {
    if (HOP_BY_HOP_HEADERS.has(name.toLowerCase()) || value === undefined) continue;
    response.setHeader(name, value);
  }
}

function proxyHttp(request, response, backendUrl, timeoutMs) {
  const target = buildBackendUrl(request.url, backendUrl);
  const requestImpl = target.protocol === "https:" ? httpsRequest : httpRequest;
  const upstream = requestImpl(
    target,
    {
      method: request.method,
      headers: copyRequestHeaders(request, target),
      timeout: timeoutMs,
    },
    (upstreamResponse) => {
      copyResponseHeaders(response, upstreamResponse.headers);
      response.writeHead(upstreamResponse.statusCode || 502, upstreamResponse.statusMessage);
      upstreamResponse.pipe(response);
    },
  );

  upstream.on("timeout", () => {
    upstream.destroy(new Error("backend proxy timeout"));
  });
  upstream.on("error", (error) => {
    if (response.headersSent || response.writableEnded) {
      response.destroy(error);
      return;
    }
    sendJson(response, 502, {
      detail: "IvyeaOps FastAPI backend is unreachable",
      error: error.code || "backend_error",
    });
  });
  request.on("aborted", () => upstream.destroy());
  request.pipe(upstream);
}

function contentType(filePath) {
  return MIME_TYPES[extname(filePath).toLowerCase()] || "application/octet-stream";
}

function isLikelyAsset(pathname) {
  return pathname.startsWith("/assets/") || Boolean(extname(pathname));
}

async function findPublicFile(pathname, distDir) {
  let decodedPath;
  try {
    decodedPath = decodeURIComponent(pathname);
  } catch {
    return { error: 400 };
  }
  const cleanPath = decodedPath === "/" ? "/index.html" : decodedPath;
  const candidate = resolve(distDir, `.${cleanPath}`);
  if (!isWithin(distDir, candidate)) return { error: 403 };

  try {
    const info = await fs.stat(candidate);
    if (info.isFile()) return { filePath: candidate, info, spa: false };
  } catch {
    // A client-side route may not exist as a file; fall through to index.html.
  }

  if (isLikelyAsset(decodedPath)) return { error: 404 };
  const indexPath = join(distDir, "index.html");
  try {
    const info = await fs.stat(indexPath);
    if (info.isFile()) return { filePath: indexPath, info, spa: true };
  } catch {
    // Let the caller turn a missing build into an actionable 503.
  }
  return { error: 503 };
}

async function serveStatic(request, response, pathname, distDir) {
  if (request.method !== "GET" && request.method !== "HEAD") {
    response.setHeader("allow", "GET, HEAD");
    sendJson(response, 405, { detail: "Method Not Allowed" });
    return;
  }
  const result = await findPublicFile(pathname, distDir);
  if (result.error) {
    const detail = result.error === 503 ? "client/dist is missing; run npm run build first" : "Not Found";
    sendJson(response, result.error, { detail });
    return;
  }

  response.writeHead(200, {
    "cache-control": pathname.startsWith("/assets/") ? "public, max-age=31536000, immutable" : "no-cache",
    "content-length": result.info.size,
    "content-type": contentType(result.filePath),
  });
  if (request.method === "HEAD") {
    response.end();
    return;
  }
  const stream = createReadStream(result.filePath);
  stream.on("error", (error) => response.destroy(error));
  stream.pipe(response);
}

function rejectUpgrade(socket, statusCode, message) {
  const body = `${message}\n`;
  const reason = statusCode === 404 ? "Not Found" : "Service Unavailable";
  socket.end(
    `HTTP/1.1 ${statusCode} ${reason}\r\n` +
      "Connection: close\r\n" +
      "Content-Type: text/plain; charset=utf-8\r\n" +
      `Content-Length: ${Buffer.byteLength(body)}\r\n` +
      "\r\n" +
      body,
  );
}

function copyUpgradeHeaders(request, target) {
  const headers = {};
  for (const [name, value] of Object.entries(request.headers)) {
    const lower = name.toLowerCase();
    if (lower === "host" || lower === "connection" || lower === "upgrade") continue;
    headers[name] = value;
  }
  headers.host = target.host;
  headers.connection = "Upgrade";
  headers.upgrade = "websocket";
  return headers;
}

function writeUpgradeRequest(upstream, request, target) {
  const headers = copyUpgradeHeaders(request, target);
  const lines = [`GET ${target.pathname}${target.search} HTTP/1.1`];
  for (const [name, value] of Object.entries(headers)) {
    if (Array.isArray(value)) {
      for (const item of value) lines.push(`${name}: ${item}`);
    } else if (value !== undefined) {
      lines.push(`${name}: ${value}`);
    }
  }
  lines.push("", "");
  upstream.write(lines.join("\r\n"));
}

function proxyUpgrade(request, socket, head, backendUrl) {
  const target = buildBackendUrl(request.url, backendUrl);
  const port = Number.parseInt(target.port, 10) || (target.protocol === "https:" ? 443 : 80);
  const connectOptions = {
    host: target.hostname,
    port,
    ...(target.protocol === "https:" ? { servername: target.hostname } : {}),
  };
  const upstream = target.protocol === "https:" ? tlsConnect(connectOptions) : netConnect(connectOptions);
  let connected = false;

  const fail = () => {
    if (!connected) socket.destroy();
    upstream.destroy();
  };
  socket.on("error", fail);
  upstream.on("error", fail);

  const onConnected = () => {
    connected = true;
    writeUpgradeRequest(upstream, request, target);
    if (head?.length) upstream.write(head);
    socket.pipe(upstream);
    upstream.pipe(socket);
    socket.on("close", () => upstream.destroy());
    upstream.on("close", () => socket.destroy());
  };
  upstream.once(target.protocol === "https:" ? "secureConnect" : "connect", onConnected);
}

export function createServer(options = {}) {
  const distDir = resolve(options.distDir || DEFAULT_DIST_DIR);
  const backendUrl = options.backendUrl ? parseBackendUrl(options.backendUrl) : null;
  const relayUrl = options.relayUrl === undefined
    ? resolveRelayUrl({ backendUrl })
    : options.relayUrl;
  const proxyTimeoutMs = options.proxyTimeoutMs ?? DEFAULT_PROXY_TIMEOUT_MS;
  const authService = options.auth === false
    ? null
    : options.auth || new AuthService(options.authOptions);
  const dataDir = resolve(String(options.dataDir || authService?.dataDir || process.env.IVYEA_OPS_DATA_DIR || join(process.cwd(), "data")));
  if (authService) runSettingsMigration({ dataDir });
  const effectService = options.settingsEffectService || new SettingsEffectService({
    dataDir,
    adapters: options.settingsEffectAdapters,
    fixtureOnly: options.settingsEffectFixtureOnly !== false,
  });
  const ownsEffectService = !options.settingsEffectService;
  const suppliedRuntime = options.runtime;
  const runtime = suppliedRuntime === false
    ? null
    : suppliedRuntime && typeof suppliedRuntime.handle === "function"
      ? suppliedRuntime
      : createRuntime({
        ...(suppliedRuntime && typeof suppliedRuntime === "object" ? suppliedRuntime : {}),
        dataDir,
        authService,
        provider: options.provider,
        fetchImpl: options.fetchImpl,
        env: options.runtimeEnv,
        settings: options.runtimeSettings,
        store: options.runtimeStore,
        businessStore: options.businessStore,
        listingFixtures: options.listingFixtures,
        businessFixtures: options.businessFixtures,
        businessTransport: options.businessTransport,
        businessReadonlyOptions: options.businessReadonlyOptions,
        insightFixtures: options.insightFixtures,
        marketFixtures: options.marketFixtures,
        playbookFixtures: options.playbookFixtures,
        homeFixtures: options.homeFixtures,
        resultFixtures: options.resultFixtures,
        mcpRegistry: options.mcpRegistry,
        effectService,
        mcpTools: options.mcpTools,
        mcpSidecarTools: options.mcpSidecarTools,
        terminal: options.terminal,
        terminalOptions: options.terminalOptions,
        media: options.media,
        mediaOptions: options.mediaOptions,
        desktop: options.desktop,
        desktopOptions: options.desktopOptions,
      });

  const server = createHttpServer(async (request, response) => {
    const pathname = requestUrl(request.url).pathname;
    try {
      if (pathname.startsWith("/v1/")) {
        if (runtime && await handleRuntimeRoute(request, response, pathname, runtime)) return;
        sendJson(response, 503, {
          detail: "IvyeaOps Node runtime is disabled",
          runtime: "node-edge",
        });
      } else if (pathname === "/api/health") {
        healthResponse(request, response);
      } else if (pathname === "/api" || pathname.startsWith("/api/")) {
        // Migrated local slices take precedence over the sidecar proxy. All
        // other API paths keep their existing compatibility boundary.
        if (authService && await authService.handle(request, response, pathname)) return;
        if (await handleIvyeaAgentRoute(request, response, pathname, {
          authService,
          backendUrl,
          dataDir,
          env: options.runtimeEnv,
          runtime,
        })) return;
        if (authService && await handleSettingsRoute(request, response, pathname, { authService, dataDir, effectService, backendUrl, runtime })) return;
        if (authService && await handleBackupRoute(request, response, pathname, { authService, dataDir, backupDir: options.backupDir })) return;
        if (authService && await handleDataSourceRoute(request, response, pathname, {
          authService,
          dataDir,
          effectService,
          dataSourceAdapters: options.dataSourceAdapters,
          backendUrl,
        })) return;
        if (authService && await handleReadRoute(request, response, pathname, { authService, dataDir })) return;
        if (runtime && await runtime.handleInsightFixtureRoute?.(request, response, pathname)) return;
        if (runtime && await runtime.handlePhase23FixtureRoute?.(request, response, pathname)) return;
        if (runtime && await runtime.handleResultArchiveRoute?.(request, response, pathname)) return;
        if (runtime && await runtime.handleApiBusinessReadonlyRoute?.(request, response, pathname)) return;
        if (backendUrl) proxyHttp(request, response, backendUrl, proxyTimeoutMs);
        else apiUnavailable(response);
      } else {
        await serveStatic(request, response, pathname, distDir);
      }
    } catch (error) {
      if (!response.headersSent) {
        sendJson(response, 500, { detail: "IvyeaOps Node runtime failed to handle the request" });
      } else {
        response.destroy(error);
      }
    }
  });

  server.on("upgrade", (request, socket, head) => {
    if (runtime?.handleUpgrade?.(request, socket, head)) return;
    const pathname = requestUrl(request.url).pathname;
    if (pathname !== "/api" && !pathname.startsWith("/api/")) {
      rejectUpgrade(socket, 404, "WebSocket endpoint not found");
      return;
    }
    if (!backendUrl) {
      rejectUpgrade(socket, 503, "IvyeaOps FastAPI backend is not configured");
      return;
    }
    proxyUpgrade(request, socket, head, backendUrl);
  });

  server.once("close", () => {
    runtime?.close();
    authService?.close();
    if (ownsEffectService) effectService?.close();
  });
  server.ivyeaConfig = {
    distDir,
    backendUrl,
    relayUrl,
    proxyTimeoutMs,
    dataDir,
    authService,
    runtime,
    effectService,
    dataSourceAdapters: options.dataSourceAdapters || {},
  };
  return server;
}

function start() {
  const config = runtimeConfig();
  const server = createServer(config);
  server.on("error", (error) => {
    console.error(`[ivyea-ops-node] server error: ${error.message}`);
    process.exitCode = 1;
  });
  server.listen(config.port, config.host, () => {
    const address = server.address();
    const actualPort = typeof address === "object" && address ? address.port : config.port;
    console.log(
      `[ivyea-ops-node] listening on ${config.host}:${actualPort}; ` +
        `dist=${config.distDir}; backend=${config.backendUrl ? config.backendUrl.origin : "not configured"}`,
    );
  });
}

if (resolve(process.argv[1] || "") === __filename) start();
