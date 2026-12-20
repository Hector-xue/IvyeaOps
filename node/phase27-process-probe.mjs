import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import bcrypt from "bcryptjs";

import { AuthService } from "./auth.mjs";
import { createServer } from "./server.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
};

function fixtureScope(sessionId = "phase27-process") {
  return { owner: "admin", session_id: sessionId };
}

function fixtures() {
  const scope = fixtureScope();
  return {
    "lingxing.optimizer.runs": { scope, response: { runs: [{ id: "opt-process", sid: 1, status: "done", started_at: "2026-12-20T00:00:00Z", finished_at: "2026-12-20T00:01:00Z", phase: "complete", done: 1, total: 1, summary: "process fixture", error: "" }] } },
    "amazon.audit.list": { scope, response: { items: [{ job_id: "audit-process", asin: "B000FIXT01", marketplace: "US", mode: "fixture", status: "succeeded", created_at: "2026-12-20T00:00:00Z" }], busy: false } },
    "amazon.audit.detail:audit-process": { scope, response: { job_id: "audit-process", asin: "B000FIXT01", marketplace: "US", mode: "fixture", status: "succeeded", created_at: "2026-12-20T00:00:00Z" } },
  };
}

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
  return { response, body, raw };
}

async function login(base) {
  const response = await fetch(`${base}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password: "admin-password" }),
  });
  assert.equal(response.status, 200);
  return response.headers.get("set-cookie").split(";", 1)[0];
}

async function child(dataDir) {
  await mkdir(dataDir, { recursive: true });
  const distDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase27-probe-dist-"));
  await writeFile(join(distDir, "index.html"), "<!doctype html><title>phase27 probe</title>");
  const auth = new AuthService({ dataDir, secret: "phase27-probe-secret", adminUser: "admin", adminPasswordHash: bcrypt.hashSync("admin-password", 4) });
  const server = createServer({ dataDir, distDir, auth, businessFixtures: fixtures(), runtimeEnv });
  const base = await listen(server);
  try {
    const cookie = await login(base);
    const headers = { cookie, "x-ivyea-session": "phase27-process" };
    const health = await json(base, "/v1/health", { headers });
    assert.equal(health.response.status, 200);
    assert.equal(health.body.capabilities.business_read_contracts_phase27, true);
    assert.equal(health.body.capabilities.external_network, undefined);
    assert.equal(health.body.capabilities.feishu_external_transport, false);
    assert.equal(health.body.capabilities.sif_external_transport, false);
    assert.equal(health.body.boundaries.business_integrations.sif.status_only, true);
    assert.equal(health.body.boundaries.listing_sellersprite.sellersprite.browser_enabled, false);

    const bootstrap = await json(base, "/v1/system/bootstrap", { headers });
    assert.equal(bootstrap.body.complete, false);
    assert.equal(bootstrap.body.not_complete, true);
    assert.equal(bootstrap.body.safety.sellersprite_browser_enabled, false);
    assert.equal(bootstrap.body.safety.listing_publish_execution_enabled, false);
    const manifest = await json(base, "/v1/manifest", { headers });
    assert.equal(manifest.body.complete, false);
    assert.ok(manifest.body.routes.fixture_readonly.some((item) => item.includes("optimizer/runs")));
    assert.ok(manifest.body.routes.sidecar_required.includes("/v1/config/sif*"));

    const runs = await json(base, "/v1/lingxing/optimizer/runs?sid=1&limit=1", { headers });
    assert.equal(runs.response.status, 200);
    assert.equal(runs.body.runs[0].id, "opt-process");
    const list = await json(base, "/v1/amazon/audit/list?limit=1", { headers });
    assert.equal(list.response.status, 200);
    assert.equal(list.body.items[0].job_id, "audit-process");
    const detail = await json(base, "/v1/amazon/audit/audit-process", { headers });
    assert.equal(detail.response.status, 200);
    assert.equal(detail.body.status, "succeeded");

    const sif = await json(base, "/v1/config/sif", { headers });
    assert.equal(sif.response.status, 200);
    assert.equal(sif.body.status_only, true);
    assert.equal(sif.body.local_settings.fields.sif_key.value, "");
    const sifWrite = await json(base, "/v1/config/sif", { method: "POST", headers, body: { sif_key: "probe-secret" } });
    assert.equal(sifWrite.response.status, 501);
    assert.equal(sifWrite.body.executed, false);
    assert.doesNotMatch(sifWrite.raw, /probe-secret/);

    for (const path of ["/v1/amazon/audit/start", "/v1/amazon/audit/audit-process/download", "/v1/lingxing/optimizer/run", "/v1/erp/listing/publish", "/v1/listing/publish", "/v1/sellersprite/api/query", "/v1/orders/order-1/cancel"]) {
      const blocked = await json(base, path, { method: "POST", headers, body: { value: "write" } });
      assert.equal(blocked.response.status, 501, path);
      assert.equal(blocked.body.runtime, "node-native", path);
    }
    await writeFile(join(dataDir, "phase27-process.marker"), JSON.stringify({ runtime: "node-native", external_network: false }));
    process.stdout.write(`phase27-process-probe child: fixture reads, SIF policy and write gates passed (${dataDir})\n`);
  } finally {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
    await rm(distDir, { recursive: true, force: true });
  }
}

function runChild(dataDir) {
  return new Promise((resolve, reject) => {
    const processChild = spawn(process.execPath, [SCRIPT, "child", dataDir], {
      cwd: process.cwd(),
      env: { ...process.env, ...runtimeEnv },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    processChild.stdout.on("data", (chunk) => { stdout += chunk; });
    processChild.stderr.on("data", (chunk) => { stderr += chunk; });
    processChild.once("error", reject);
    processChild.once("exit", (code, signal) => {
      if (code !== 0) reject(new Error(`phase27 child failed (${code ?? signal}): ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase27-process-"));
  try {
    const first = await runChild(join(root, "child-a"));
    const second = await runChild(join(root, "child-b"));
    assert.match(first.stdout, /fixture reads, SIF policy and write gates passed/);
    assert.match(second.stdout, /fixture reads, SIF policy and write gates passed/);
    process.stdout.write("phase27-process-probe: passed; isolated children used offline fixture transports only\n");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}

if (process.argv[2] === "child") await child(process.argv[3]);
else await main();
