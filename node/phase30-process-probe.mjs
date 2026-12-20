import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { createServer } from "./server.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
};

function listen(server) {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolve(`http://127.0.0.1:${server.address().port}`));
  });
}

async function json(base, path, options = {}) {
  const response = await fetch(`${base}${path}`, {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: { ...(options.body === undefined ? {} : { "content-type": "application/json" }), ...(options.headers || {}) },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, raw, body };
}

async function child(dataDir, mode) {
  const headers = { "content-type": "application/json", "x-ivyea-session": "phase30-process" };
  const server = createServer({ auth: false, dataDir, runtimeEnv });
  const base = await listen(server);
  try {
    const health = await json(base, "/v1/health");
    const bootstrap = await json(base, "/v1/system/bootstrap");
    const manifest = await json(base, "/v1/manifest");
    assert.equal(health.response.status, 200);
    assert.equal(health.body.compatibility.complete, false);
    assert.equal(health.body.compatibility.capabilities.service_logs, true);
    assert.equal(health.body.compatibility.boundaries.service_diagnostics.sidecar_logs, false);
    assert.equal(bootstrap.body.complete, false);
    assert.equal(manifest.body.complete, false);
    assert.ok(manifest.body.routes.runtime_native.includes("/v1/system/service/status|health|config|logs"));

    if (mode === "write") {
      const control = await json(base, "/v1/system/service/start", {
        method: "POST", headers,
        body: { host: "127.0.0.1", api_token: "must-not-persist" },
      });
      assert.equal(control.response.status, 501);
      assert.equal(control.body.error, "sidecar_required");
      const logs = await json(base, "/v1/system/service/logs?lines=20", { headers });
      assert.equal(logs.response.status, 200);
      assert.equal(logs.body.status, "sidecar_required");
      assert.equal(logs.body.logs.entries.length, 1);
      assert.equal(logs.body.logs.entries[0].action, "compat.service_start");
      assert.doesNotMatch(logs.raw, /must-not-persist/);
      process.stdout.write(JSON.stringify({ action: logs.body.logs.entries[0].action, session: logs.body.logs.entries[0].session_id }));
      return;
    }

    if (mode === "replay") {
      const logs = await json(base, "/v1/system/service/logs?lines=20", { headers });
      assert.equal(logs.response.status, 200);
      assert.equal(logs.body.logs.entries.length, 1);
      assert.equal(logs.body.logs.entries[0].action, "compat.service_start");
      assert.equal(logs.body.logs.entries[0].session_id, "phase30-process");
      assert.equal(logs.body.logs.source, "node_compat_audit");
      assert.equal(logs.body.sidecar_logs_available, false);
      assert.equal(logs.body.provenance.sidecar_probe, false);
      assert.doesNotMatch(logs.raw, /must-not-persist|anonymous@example/);
      process.stdout.write(`phase30 replay child: local diagnostics survived a fresh process at ${dataDir}`);
      return;
    }

    if (mode === "empty") {
      const logs = await json(base, "/v1/system/service/logs", { headers });
      assert.equal(logs.response.status, 200);
      assert.deepEqual(logs.body.logs.entries, []);
      assert.deepEqual(logs.body.logs.lines, []);
      process.stdout.write("phase30 isolated child: local diagnostics are empty");
      return;
    }
    throw new Error(`unknown probe mode ${mode}`);
  } finally {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
}

function runChild(dataDir, mode) {
  return new Promise((resolve, reject) => {
    const childProcess = spawn(process.execPath, [SCRIPT, "child", dataDir, mode], {
      cwd: process.cwd(),
      env: { ...process.env, ...runtimeEnv },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    childProcess.stdout.on("data", (chunk) => { stdout += chunk; });
    childProcess.stderr.on("data", (chunk) => { stderr += chunk; });
    childProcess.once("error", reject);
    childProcess.once("exit", (code, signal) => {
      if (code !== 0) reject(new Error(`phase30 child failed (${code ?? signal}): ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase30-process-"));
  try {
    const dataDir = join(root, "shared");
    const written = await runChild(dataDir, "write");
    assert.match(written.stdout, /compat\.service_start/);
    const replayed = await runChild(dataDir, "replay");
    assert.match(replayed.stdout, /local diagnostics survived a fresh process/);
    const isolated = await runChild(join(root, "isolated"), "empty");
    assert.match(isolated.stdout, /local diagnostics are empty/);
    process.stdout.write("phase30-process-probe: passed; principal-scoped local diagnostics replayed across fresh processes and isolated dataDir remained empty\n");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}

if ((process.argv[2] || "") === "child") await child(process.argv[3], process.argv[4]);
else await main();
