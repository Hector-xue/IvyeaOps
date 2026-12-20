import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { lstat, mkdtemp, rm, stat, symlink, unlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { Readable } from "node:stream";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

import { IvyeaCompatibilityService } from "./ivyea-compat.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const OWNER = "probe-owner@example.com";
const OTHER_OWNER = "probe-other@example.com";

function requestFor(method, pathname, body = "", headers = {}) {
  const stream = Readable.from(body ? [Buffer.from(body)] : []);
  stream.method = method;
  stream.url = pathname;
  stream.headers = { ...headers };
  return stream;
}

function responseFor() {
  return {
    headersSent: false,
    headers: {},
    status: 0,
    body: Buffer.alloc(0),
    setHeader(name, value) { this.headers[String(name).toLowerCase()] = value; },
    writeHead(status, headers = {}) {
      this.status = status;
      this.headersSent = true;
      for (const [name, value] of Object.entries(headers)) this.headers[String(name).toLowerCase()] = value;
    },
    end(body = "") {
      this.body = Buffer.isBuffer(body) ? body : Buffer.from(String(body));
      this.headersSent = true;
    },
  };
}

async function invoke(service, { method, pathname, url = pathname, principal, body = "", headers = {} }) {
  const response = responseFor();
  try {
    await service.handle({
      request: requestFor(method, url, body, headers), response, pathname, principal,
    });
    let parsed = null;
    try { parsed = JSON.parse(response.body.toString("utf8")); } catch {}
    return { status: response.status, body: parsed, raw: response.body };
  } catch (error) {
    return { status: error.status || 500, error: error.code || "error", detail: error.detail || error.message };
  }
}

function json(value) {
  return JSON.stringify(value);
}

async function child(mode, dataDir, extra = {}) {
  const result = await new Promise((resolve, reject) => {
    const childProcess = spawn(process.execPath, [SCRIPT], {
      env: { ...process.env, PHASE15_PROBE_MODE: mode, PHASE15_PROBE_DATA_DIR: dataDir, ...extra },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    childProcess.stdout.on("data", (chunk) => { stdout += chunk; });
    childProcess.stderr.on("data", (chunk) => { stderr += chunk; });
    childProcess.on("error", reject);
    childProcess.on("close", (code) => {
      if (code !== 0) reject(new Error(`probe child ${mode} exited ${code}: ${stderr || stdout}`));
      else {
        try { resolve(JSON.parse(stdout.trim())); } catch (error) { reject(new Error(`probe child ${mode} returned invalid JSON: ${stdout} ${stderr}`, { cause: error })); }
      }
    });
  });
  return result;
}

async function runChild() {
  const mode = process.env.PHASE15_PROBE_MODE;
  const dataDir = process.env.PHASE15_PROBE_DATA_DIR;
  try {
    if (mode === "future") {
      try {
        const service = new IvyeaCompatibilityService({ dataDir });
        service.close();
        process.stdout.write(json({ ok: false, reason: "future schema was accepted" }));
      } catch (error) {
        process.stdout.write(json({ ok: true, status: error.status, error: error.code }));
      }
      return;
    }
    const service = new IvyeaCompatibilityService({ dataDir });
    const admin = { id: "admin", email: "admin", role: "admin" };
    if (mode === "seed") {
      const result = await invoke(service, {
        method: "POST", pathname: "/v1/files", principal: { email: OWNER, role: "user" },
        body: json({ filename: "seed.txt", content: "seed survives restart", session_id: "seed-session", idempotency_key: "seed-key" }),
        headers: { "content-type": "application/json" },
      });
      assert.equal(result.status, 200, JSON.stringify(result));
      process.stdout.write(json({ ok: true, id: result.body.file.id }));
    } else if (mode === "concurrent") {
      const index = process.env.PHASE15_INDEX || "0";
      const result = await invoke(service, {
        method: "POST", pathname: "/v1/files", principal: { email: OWNER, role: "user" },
        body: json({ filename: `parallel-${index}.txt`, content: `parallel-${index}`, session_id: `parallel-${index}`, idempotency_key: `parallel-${index}` }),
        headers: { "content-type": "application/json" },
      });
      assert.equal(result.status, 200, JSON.stringify(result));
      process.stdout.write(json({ ok: true, id: result.body.file.id }));
    } else if (mode === "inspect") {
      const result = await invoke(service, { method: "GET", pathname: "/v1/files", url: "/v1/files?limit=100", principal: admin });
      assert.equal(result.status, 200, JSON.stringify(result));
      process.stdout.write(json({ ok: true, count: result.body.files.length, ids: result.body.files.map((row) => row.id) }));
    } else if (mode === "read") {
      const id = process.env.PHASE15_FILE_ID;
      const result = await invoke(service, {
        method: "GET", pathname: `/v1/files/${encodeURIComponent(id)}/read`, principal: { email: OWNER, role: "user" },
        headers: { "x-ivyea-session": "seed-session" },
      });
      process.stdout.write(json({ ok: result.status === 200, status: result.status, text: result.body?.text || "", error: result.error || "" }));
    } else if (mode === "foreign") {
      const id = process.env.PHASE15_FILE_ID;
      const result = await invoke(service, {
        method: "GET", pathname: `/v1/files/${encodeURIComponent(id)}/read`, principal: { email: OTHER_OWNER, role: "user" },
        headers: { "x-ivyea-session": "seed-session" },
      });
      process.stdout.write(json({ ok: result.status === 404, status: result.status, error: result.error || "" }));
    } else if (mode === "symlink") {
      const id = process.env.PHASE15_FILE_ID;
      const result = await invoke(service, {
        method: "GET", pathname: `/v1/files/${encodeURIComponent(id)}/download`, principal: { email: OWNER, role: "user" },
        headers: { "x-ivyea-session": "seed-session" },
      });
      process.stdout.write(json({ ok: result.status === 409, status: result.status, error: result.error || "" }));
    } else if (mode === "traversal") {
      const result = await invoke(service, {
        method: "GET", pathname: "/v1/files/%2e%2e%2fetc%2fpasswd", principal: { email: OWNER, role: "user" },
      });
      process.stdout.write(json({ ok: result.status === 400, status: result.status, error: result.error || "" }));
    } else if (mode === "cleanup") {
      const result = await invoke(service, {
        method: "POST", pathname: "/v1/files/cleanup", principal: { email: OWNER, role: "user" },
        body: json({ session_id: "seed-session", before: Date.now() + 1 }), headers: { "content-type": "application/json" },
      });
      process.stdout.write(json({ ok: result.status === 200, status: result.status, removed: result.body?.removed || 0 }));
    } else {
      throw new Error(`unknown probe mode: ${mode}`);
    }
    service.close();
  } catch (error) {
    process.stderr.write(`${error.stack || error}\n`);
    process.exitCode = 1;
  }
}

async function runParent() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase15-probe-"));
  try {
    const seeded = await child("seed", dataDir);
    assert.equal(seeded.ok, true);
    const seedId = seeded.id;

    const children = await Promise.all(Array.from({ length: 8 }, (_, index) => child("concurrent", dataDir, { PHASE15_INDEX: String(index) })));
    assert.equal(children.length, 8);
    assert.ok(children.every((result) => result.ok && result.id));

    const inspected = await child("inspect", dataDir);
    assert.equal(inspected.ok, true);
    assert.equal(inspected.count, 9);
    assert.equal(new Set(inspected.ids).size, 9);

    const ownerHash = createHash("sha256").update(OWNER).digest("hex").slice(0, 32);
    const storedPath = join(dataDir, "ivyea-compat-files", ownerHash, `${seedId}.bin`);
    const rootStat = await stat(join(dataDir, "ivyea-compat-files"));
    const ownerStat = await stat(join(dataDir, "ivyea-compat-files", ownerHash));
    const fileStat = await stat(storedPath);
    assert.equal(rootStat.mode & 0o777, 0o700);
    assert.equal(ownerStat.mode & 0o777, 0o700);
    assert.equal(fileStat.mode & 0o777, 0o600);
    assert.equal((await lstat(storedPath)).isSymbolicLink(), false);

    const restarted = await child("read", dataDir, { PHASE15_FILE_ID: seedId });
    assert.deepEqual(restarted, { ok: true, status: 200, text: "seed survives restart", error: "" });
    const foreign = await child("foreign", dataDir, { PHASE15_FILE_ID: seedId });
    assert.deepEqual(foreign, { ok: true, status: 404, error: "file_not_found" });

    const outside = join(dataDir, "outside.txt");
    await writeFile(outside, "must not be served");
    await unlink(storedPath);
    await symlink(outside, storedPath);
    const symlinkResult = await child("symlink", dataDir, { PHASE15_FILE_ID: seedId });
    assert.deepEqual(symlinkResult, { ok: true, status: 409, error: "symlink_not_allowed" });
    await unlink(storedPath);

    const traversal = await child("traversal", dataDir);
    assert.deepEqual(traversal, { ok: true, status: 400, error: "invalid_file_id" });
    const cleaned = await child("cleanup", dataDir);
    assert.equal(cleaned.ok, true);
    assert.equal(cleaned.removed, 1);

    const db = new DatabaseSync(join(dataDir, "ivyea_compat.sqlite3"));
    db.prepare("UPDATE compat_meta SET value=? WHERE key=?").run("99", "schema_version");
    db.close();
    const future = await child("future", dataDir);
    assert.deepEqual(future, { ok: true, status: 503, error: "future_schema" });
    process.stdout.write("phase15-process-probe: ok\n");
  } finally {
    await rm(dataDir, { recursive: true, force: true });
  }
}

if (process.env.PHASE15_PROBE_MODE) await runChild();
else await runParent();
