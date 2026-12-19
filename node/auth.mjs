import { createHash, createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { readFileSync, mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { URL } from "node:url";
import { deflateSync, inflateSync } from "node:zlib";
import { DatabaseSync } from "node:sqlite";
import bcrypt from "bcryptjs";

export const SESSION_COOKIE = "ivyea_ops_session";
export const SESSION_MAX_AGE_SECONDS = 60 * 60 * 24 * 7;
export const ADMIN_ID = "admin";
const SESSION_SALT = "ivyea-ops.session";
const LOGIN_WINDOW_SECONDS = 300;
const LOGIN_MAX_FAILURES = 8;
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const AUTH_PATHS = new Set([
  "/api/auth/login",
  "/api/auth/register",
  "/api/auth/logout",
  "/api/auth/me",
  "/api/auth/verify",
]);
const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

class AuthError extends Error {
  constructor(status, detail) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

function base64urlEncode(value) {
  return Buffer.from(value)
    .toString("base64")
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .replace(/=+$/, "");
}

function base64urlDecode(value) {
  if (typeof value !== "string" || !/^[A-Za-z0-9_-]*$/.test(value)) return null;
  try {
    const padded = value + "=".repeat((4 - (value.length % 4)) % 4);
    return Buffer.from(padded.replaceAll("-", "+").replaceAll("_", "/"), "base64");
  } catch {
    return null;
  }
}

function intToBytes(value) {
  let number = BigInt(value);
  if (number < 0n) throw new TypeError("timestamp must be non-negative");
  if (number === 0n) return Buffer.from([0]);
  let hex = number.toString(16);
  if (hex.length % 2) hex = `0${hex}`;
  return Buffer.from(hex, "hex");
}

function bytesToInt(value) {
  if (!value || value.length === 0 || value.length > 8) return null;
  let number = 0n;
  for (const byte of value) number = (number << 8n) | BigInt(byte);
  return Number(number);
}

function signerKey(secret) {
  return createHash("sha1")
    .update(Buffer.from(SESSION_SALT, "utf8"))
    .update(Buffer.from("signer", "utf8"))
    .update(Buffer.from(secret, "utf8"))
    .digest();
}

/**
 * Issue the same URLSafeTimedSerializer token used by Python's
 * itsdangerous.URLSafeTimedSerializer(secret, salt="ivyea-ops.session").
 * Keeping this format lets an unmigrated FastAPI route validate a Node login.
 */
export function issueSession(userId, role, secret, options = {}) {
  const issuedAt = Number.isInteger(options.issuedAt)
    ? options.issuedAt
    : Math.floor(Date.now() / 1000);
  const payload = Buffer.from(JSON.stringify({ id: userId, r: role, t: issuedAt }), "utf8");
  const compressed = deflateSync(payload);
  const payloadPart = compressed.length < payload.length - 1
    ? `.${base64urlEncode(compressed)}`
    : base64urlEncode(payload);
  const timestampPart = base64urlEncode(intToBytes(issuedAt));
  const value = `${payloadPart}.${timestampPart}`;
  const signature = base64urlEncode(createHmac("sha1", signerKey(secret)).update(value).digest());
  return `${value}.${signature}`;
}

/** Return the decoded payload, or null for a bad/expired token. */
export function decodeSession(token, secret, maxAge = SESSION_MAX_AGE_SECONDS) {
  if (!secret || typeof token !== "string") return null;
  const parts = token.split(".");
  let payloadPart;
  let timestampPart;
  let signaturePart;
  if (parts.length === 3) {
    [payloadPart, timestampPart, signaturePart] = parts;
  } else if (parts.length === 4 && parts[0] === "") {
    // URLSafeSerializerMixin prefixes compressed payloads with a literal dot,
    // which becomes an empty first item when the signed value is split.
    payloadPart = `.${parts[1]}`;
    timestampPart = parts[2];
    signaturePart = parts[3];
  } else {
    return null;
  }
  const signature = base64urlDecode(signaturePart);
  if (!signature) return null;
  const value = `${payloadPart}.${timestampPart}`;
  const expected = createHmac("sha1", signerKey(secret)).update(value).digest();
  if (signature.length !== expected.length || !timingSafeEqual(signature, expected)) return null;

  const timestamp = bytesToInt(base64urlDecode(timestampPart));
  if (timestamp === null) return null;
  const age = Math.floor(Date.now() / 1000) - timestamp;
  if (age > maxAge || age < 0) return null;

  const compressedPayload = payloadPart.startsWith(".");
  let payload = base64urlDecode(compressedPayload ? payloadPart.slice(1) : payloadPart);
  if (!payload) return null;
  try {
    if (compressedPayload) payload = inflateSync(payload);
    const parsed = JSON.parse(payload.toString("utf8"));
    if (!parsed || typeof parsed !== "object" || !Object.hasOwn(parsed, "id")) return null;
    return parsed;
  } catch {
    return null;
  }
}

function parseCookies(header) {
  const cookies = new Map();
  for (const item of String(header || "").split(";")) {
    const index = item.indexOf("=");
    if (index < 0) continue;
    const key = item.slice(0, index).trim();
    const value = item.slice(index + 1).trim();
    if (key) cookies.set(key, value);
  }
  return cookies;
}

function cookieHeader(name, value, options = {}) {
  let result = `${name}=${value}`;
  if (options.maxAge !== undefined) result += `; Max-Age=${options.maxAge}`;
  if (options.expires) result += `; Expires=${options.expires}`;
  result += `; Path=${options.path || "/"}`;
  if (options.domain) result += `; Domain=${options.domain}`;
  if (options.secure) result += "; Secure";
  result += "; HttpOnly; SameSite=Lax";
  return result;
}

function writeJson(response, status, payload, headers = {}) {
  if (response.writableEnded) return;
  const body = JSON.stringify(payload);
  response.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "content-length": Buffer.byteLength(body),
    ...headers,
  });
  response.end(body);
}

function writeEmpty(response, status, headers = {}) {
  if (response.writableEnded) return;
  response.writeHead(status, { "content-length": 0, ...headers });
  response.end();
}

function readJson(request, maxBytes = 1024 * 1024) {
  return new Promise((resolveBody, reject) => {
    let size = 0;
    const chunks = [];
    let settled = false;
    const fail = (error) => {
      if (settled) return;
      settled = true;
      reject(error);
    };
    request.on("data", (chunk) => {
      if (settled) return;
      size += chunk.length;
      if (size > maxBytes) {
        // Keep the request readable so the client can still receive the JSON
        // error response. Destroying it here can turn a valid 413 into a
        // connection-level failure in fetch clients.
        fail(new AuthError(413, "请求体过大"));
        return;
      }
      chunks.push(chunk);
    });
    request.on("error", fail);
    request.on("end", () => {
      if (settled) return;
      settled = true;
      if (!chunks.length) {
        resolveBody({});
        return;
      }
      try {
        resolveBody(JSON.parse(Buffer.concat(chunks).toString("utf8")));
      } catch {
        reject(new AuthError(422, "请求体不是有效 JSON"));
      }
    });
  });
}

function passwordLength(value) {
  return Array.from(value).length;
}

function parsePermissions(value) {
  if (Array.isArray(value)) return value;
  if (typeof value !== "string" || !value) return [];
  try {
    const parsed = JSON.parse(value);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function publicUser(row) {
  if (!row) return null;
  return {
    id: Number(row.id),
    email: String(row.email),
    role: String(row.role || "user"),
    status: String(row.status || "pending"),
    created_at: Number(row.created_at),
    approved_at: row.approved_at === null || row.approved_at === undefined ? null : Number(row.approved_at),
    position: String(row.position || ""),
    permissions: parsePermissions(row.permissions),
  };
}

function authUser(principal) {
  return {
    username: principal.email,
    role: principal.role,
    permissions: principal.permissions || [],
    position: principal.position || "",
  };
}

function originFromRequest(request) {
  const direct = request.headers.origin;
  if (direct) return Array.isArray(direct) ? direct[0] : direct;
  const referer = request.headers.referer;
  if (!referer) return "";
  try {
    const parsed = new URL(Array.isArray(referer) ? referer[0] : referer);
    return parsed.origin;
  } catch {
    return "";
  }
}

export class AuthService {
  constructor(options = {}) {
    this.dataDir = resolve(String(options.dataDir || process.env.IVYEA_OPS_DATA_DIR || join(process.cwd(), "data")));
    this.dbPath = join(this.dataDir, "users.sqlite3");
    this.secret = String(options.secret ?? process.env.IVYEA_OPS_SECRET ?? "").trim() || randomBytes(32).toString("base64url");
    this.adminUser = String(options.adminUser ?? process.env.IVYEA_OPS_USER ?? "admin");
    this.adminPasswordHash = String(options.adminPasswordHash ?? process.env.IVYEA_OPS_PASSWORD_HASH ?? "");
    if (!this.adminPasswordHash && process.env.ADMIN_PASSWORD) {
      this.adminPasswordHash = bcrypt.hashSync(String(process.env.ADMIN_PASSWORD), 12);
    }
    this.cookieName = String(options.cookieName || SESSION_COOKIE);
    this.cookieMaxAge = Number.isInteger(options.cookieMaxAge) ? options.cookieMaxAge : SESSION_MAX_AGE_SECONDS;
    this.cookieDomain = String(options.cookieDomain ?? process.env.IVYEA_OPS_COOKIE_DOMAIN ?? "");
    const configuredOrigins = options.allowedOrigins ?? process.env.IVYEA_OPS_ALLOWED_ORIGINS ?? "";
    this.allowedOrigins = new Set(
      (Array.isArray(configuredOrigins) ? configuredOrigins : String(configuredOrigins).split(","))
        .map((value) => String(value).trim())
        .filter(Boolean),
    );
    if (String(options.devMode ?? process.env.IVYEA_OPS_DEV ?? "") === "1") {
      this.allowedOrigins.add("http://localhost:5174");
      this.allowedOrigins.add("http://127.0.0.1:5174");
    }
    this.failures = new Map();
    this.db = null;
  }

  close() {
    if (this.db) {
      this.db.close();
      this.db = null;
    }
  }

  _database() {
    if (this.db) return this.db;
    mkdirSync(this.dataDir, { recursive: true });
    this.db = new DatabaseSync(this.dbPath);
    this.db.exec("PRAGMA journal_mode=WAL; PRAGMA busy_timeout=10000;");
    this.db.exec(`
      CREATE TABLE IF NOT EXISTS users (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        email         TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        role          TEXT NOT NULL DEFAULT 'user',
        status        TEXT NOT NULL DEFAULT 'pending',
        created_at    INTEGER NOT NULL,
        approved_at   INTEGER,
        position      TEXT NOT NULL DEFAULT '',
        permissions   TEXT NOT NULL DEFAULT '[]'
      )
    `);
    for (const [column, definition] of [["position", "TEXT NOT NULL DEFAULT ''"], ["permissions", "TEXT NOT NULL DEFAULT '[]'"]]) {
      try {
        this.db.exec(`ALTER TABLE users ADD COLUMN ${column} ${definition}`);
      } catch (error) {
        if (!String(error?.message || error).toLowerCase().includes("duplicate column")) throw error;
      }
    }
    return this.db;
  }

  _storedAdminPasswordHash() {
    const path = join(this.dataDir, "hub_settings.json");
    try {
      const settings = JSON.parse(readFileSync(path, "utf8"));
      const value = settings?.password_hash;
      return typeof value === "string" && value && !value.startsWith("enc:v1:") ? value : "";
    } catch {
      return "";
    }
  }

  _effectiveAdminPasswordHash() {
    return this._storedAdminPasswordHash() || this.adminPasswordHash;
  }

  _userById(id) {
    const row = this._database().prepare("SELECT * FROM users WHERE id=?").get(id);
    return row || null;
  }

  _verifyRegisteredUser(email, password) {
    const row = this._database().prepare("SELECT * FROM users WHERE email=?").get(email);
    if (!row) throw new AuthError(401, "账号或密码错误");
    let ok = false;
    try {
      ok = bcrypt.compareSync(password, String(row.password_hash || ""));
    } catch {
      ok = false;
    }
    if (!ok) throw new AuthError(401, "账号或密码错误");
    if (row.status === "pending") throw new AuthError(401, "账号待管理员审批");
    if (row.status === "suspended") throw new AuthError(401, "账号已被停用");
    return publicUser(row);
  }

  _createUser(email, password) {
    const normalized = email.trim().toLowerCase();
    if (!EMAIL_RE.test(normalized)) throw new AuthError(400, "邮箱格式不正确");
    if (passwordLength(password) < 8) throw new AuthError(400, "密码至少 8 位");
    const db = this._database();
    if (db.prepare("SELECT 1 FROM users WHERE email=?").get(normalized)) {
      throw new AuthError(400, "该邮箱已注册");
    }
    const now = Date.now();
    const passwordHash = bcrypt.hashSync(password, 12);
    let result;
    try {
      result = db.prepare(
        "INSERT INTO users (email,password_hash,role,status,created_at) VALUES (?,?,?,?,?)",
      ).run(normalized, passwordHash, "user", "pending", now);
    } catch (error) {
      // The preflight lookup and INSERT are intentionally both kept: the
      // lookup gives the usual message, while this catch closes the race when
      // two registration requests arrive together.
      if (String(error?.message || error).toLowerCase().includes("unique")) {
        throw new AuthError(400, "该邮箱已注册");
      }
      throw error;
    }
    return {
      id: Number(result.lastInsertRowid),
      email: normalized,
      role: "user",
      status: "pending",
    };
  }

  _principal(request) {
    const token = parseCookies(request.headers.cookie).get(this.cookieName) || "";
    const payload = decodeSession(token, this.secret, this.cookieMaxAge);
    if (!payload) throw new AuthError(401, "not authenticated");
    const tokenRole = String(payload.r || "").trim().toLowerCase();
    if (payload.id === ADMIN_ID) {
      return { id: ADMIN_ID, role: tokenRole || "admin", email: this.adminUser, permissions: [], position: "" };
    }
    const uid = typeof payload.id === "number" ? payload.id : Number(payload.id);
    if (!Number.isSafeInteger(uid) || uid <= 0) throw new AuthError(401, "invalid session");
    const user = publicUser(this._userById(uid));
    if (!user) throw new AuthError(401, "invalid session");
    if (user.status !== "active") throw new AuthError(403, "账号未激活或已停用");
    return {
      id: user.id,
      role: user.role,
      email: user.email,
      permissions: user.permissions,
      position: user.position,
    };
  }

  _clientKey(request) {
    const forwarded = request.headers["x-forwarded-for"];
    const first = Array.isArray(forwarded) ? forwarded[0] : forwarded;
    return String(first || request.socket.remoteAddress || "unknown").split(",")[0].trim() || "unknown";
  }

  _loginGuard(key) {
    const now = Math.floor(Date.now() / 1000);
    if (this.failures.size > 5000) {
      for (const [candidate, timestamps] of this.failures) {
        if (timestamps.every((timestamp) => now - timestamp >= LOGIN_WINDOW_SECONDS)) this.failures.delete(candidate);
      }
    }
    const timestamps = (this.failures.get(key) || []).filter((timestamp) => now - timestamp < LOGIN_WINDOW_SECONDS);
    this.failures.set(key, timestamps);
    if (timestamps.length >= LOGIN_MAX_FAILURES) {
      throw new AuthError(429, "登录尝试过于频繁，请稍后再试（约 5 分钟）。");
    }
  }

  _loginFail(key) {
    const timestamps = this.failures.get(key) || [];
    timestamps.push(Math.floor(Date.now() / 1000));
    this.failures.set(key, timestamps);
  }

  _loginOk(key) {
    this.failures.delete(key);
  }

  _originAllowed(request) {
    if (!this.allowedOrigins.size) return true;
    const userAgent = String(request.headers["user-agent"] || "");
    if (userAgent.includes("IvyeaOpsAndroid")) return true;
    return this.allowedOrigins.has(originFromRequest(request));
  }

  _setSessionCookie(response, token) {
    response.setHeader("Set-Cookie", cookieHeader(this.cookieName, token, {
      maxAge: this.cookieMaxAge,
      domain: this.cookieDomain || undefined,
      secure: Boolean(this.cookieDomain),
    }));
  }

  _deleteSessionCookie(response) {
    response.setHeader("Set-Cookie", cookieHeader(this.cookieName, "", {
      maxAge: 0,
      expires: "Thu, 01 Jan 1970 00:00:00 GMT",
      domain: this.cookieDomain || undefined,
      secure: Boolean(this.cookieDomain),
    }));
  }

  async handle(request, response, pathname) {
    if (!AUTH_PATHS.has(pathname)) return false;
    if (request.method === "OPTIONS") {
      writeEmpty(response, 204, { allow: "GET, POST, OPTIONS" });
      return true;
    }
    if (UNSAFE_METHODS.has(request.method) && !this._originAllowed(request)) {
      writeJson(response, 403, { detail: "origin not allowed" });
      return true;
    }

    try {
      if (pathname === "/api/auth/login" && request.method === "POST") {
        await this._login(request, response);
      } else if (pathname === "/api/auth/register" && request.method === "POST") {
        await this._register(request, response);
      } else if (pathname === "/api/auth/logout" && request.method === "POST") {
        this._deleteSessionCookie(response);
        writeJson(response, 200, { ok: true });
      } else if (pathname === "/api/auth/me" && request.method === "GET") {
        writeJson(response, 200, authUser(this._principal(request)));
      } else if (pathname === "/api/auth/verify" && request.method === "GET") {
        this._principal(request);
        writeEmpty(response, 204);
      } else {
        writeJson(response, 405, { detail: "Method Not Allowed" }, { allow: this._allowedMethods(pathname) });
      }
    } catch (error) {
      if (error instanceof AuthError) {
        writeJson(response, error.status, { detail: error.detail });
      } else if (!response.headersSent) {
        writeJson(response, 500, { detail: "认证服务内部错误" });
      } else {
        response.destroy(error);
      }
    }
    return true;
  }

  _allowedMethods(pathname) {
    if (pathname.endsWith("/me") || pathname.endsWith("/verify")) return "GET, OPTIONS";
    return "POST, OPTIONS";
  }

  async _login(request, response) {
    const body = await readJson(request);
    if (!body || typeof body !== "object" || Array.isArray(body)) {
      throw new AuthError(422, "请求体不是有效对象");
    }
    const account = typeof body.username === "string" ? body.username.trim() : "";
    const password = typeof body.password === "string" ? body.password : "";
    if (!account || !password) throw new AuthError(422, "用户名和密码不能为空");
    const key = this._clientKey(request);
    this._loginGuard(key);

    const adminHash = this._effectiveAdminPasswordHash();
    let adminOk = false;
    if (account === this.adminUser && adminHash) {
      try {
        adminOk = bcrypt.compareSync(password, adminHash);
      } catch {
        adminOk = false;
      }
    }
    if (adminOk) {
      this._loginOk(key);
      this._setSessionCookie(response, issueSession(ADMIN_ID, "admin", this.secret));
      writeJson(response, 200, authUser({ email: this.adminUser, role: "admin", permissions: [], position: "" }));
      return;
    }

    try {
      const user = this._verifyRegisteredUser(account.toLowerCase(), password);
      this._loginOk(key);
      this._setSessionCookie(response, issueSession(user.id, user.role, this.secret));
      writeJson(response, 200, authUser({ email: user.email, role: user.role, permissions: user.permissions, position: user.position }));
    } catch (error) {
      if (error instanceof AuthError && error.status === 401) this._loginFail(key);
      throw error;
    }
  }

  async _register(request, response) {
    const body = await readJson(request);
    if (!body || typeof body !== "object" || Array.isArray(body)) {
      throw new AuthError(422, "请求体不是有效对象");
    }
    const email = typeof body.email === "string" ? body.email : "";
    const password = typeof body.password === "string" ? body.password : "";
    if (!email || !password) throw new AuthError(422, "邮箱和密码不能为空");
    this._createUser(email, password);
    writeJson(response, 200, { ok: true, message: "注册成功，待管理员审批后即可登录" });
  }
}

export { AuthError, parseCookies, cookieHeader };
