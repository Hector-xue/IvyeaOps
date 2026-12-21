import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { AuthError } from "./auth.mjs";
import { createServer } from "./server.mjs";
import { FixtureProvider } from "./runtime-provider.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
  lingxing_operate_enabled: "false",
};

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase37-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: "user",
        tenant_id: String(request.headers["x-phase37-tenant"] || "tenant-a"),
        permissions: [],
      };
    },
    ensureOrigin() {},
    close() {},
  };
}

function fixtureProvider(dataDir) {
  return new FixtureProvider({
    dataDir,
    env: runtimeEnv,
    settings: { ivyea_agent_provider: "fixture", ivyea_agent_model: "fixture-chat" },
  });
}

function listen(server) {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolve(`http://127.0.0.1:${server.address().port}`));
  });
}

async function close(server) {
  if (server?.listening) await new Promise((resolve) => server.close(resolve));
}

async function json(base, path) {
  const response = await fetch(`${base}${path}`, {
    headers: { "x-phase37-user": "alice", "x-phase37-tenant": "tenant-a" },
  });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, raw, body };
}

async function child(dataDir, mode) {
  const calls = [];
  const server = createServer({
    auth: fixtureAuth(),
    dataDir,
    provider: fixtureProvider(dataDir),
    runtimeEnv,
    fetchImpl: async () => {
      calls.push("network");
      throw new Error("network forbidden");
    },
  });
  const base = await listen(server);
  try {
    const all = await json(base, "/api/ivyea-agent/ops-tools");
    assert.equal(all.response.status, 200, JSON.stringify(all.body));
    assert.equal(all.body.source, "node_ivyea_ops_tools_fixture");
    assert.equal(all.body.fixture_only, true);
    assert.equal(all.body.external_transport, false);
    assert.equal(all.body.execution_available, false);
    assert.equal(all.body.execution_delegation, "fastapi_sidecar");
    assert.equal(all.body.total, all.body.tools.length);
    assert.ok(all.body.tools.length >= 20);
    assert.doesNotMatch(all.raw, /phase37-process-secret|Bearer\s+/i);

    const listing = await json(base, "/api/ivyea-agent/ops-tools?module=listing&query=project");
    assert.equal(listing.response.status, 200, JSON.stringify(listing.body));
    assert.ok(listing.body.tools.length >= 2);
    assert.ok(listing.body.tools.every((tool) => tool.module === "listing"));
    assert.deepEqual(listing.body.modules, ["listing"]);
    assert.deepEqual(calls, []);

    const health = await json(base, "/v1/health");
    assert.equal(health.response.status, 200);
    assert.equal(health.body.compatibility.complete, false);
    assert.equal(health.body.compatibility.not_complete, true);
    assert.equal(health.body.compatibility.capabilities.ivyea_agent_ops_tools_local, true);
    assert.equal(health.body.compatibility.capabilities.ivyea_agent_ops_tools_execution, false);

    process.stdout.write(JSON.stringify({
      mode,
      tools: all.body.tools,
      modules: all.body.modules,
      total: all.body.total,
      filtered: listing.body.tools,
      network_calls: calls.length,
      data_dir: dataDir,
    }) + "\n");
  } finally {
    await close(server);
  }
}

function spawnChild(dataDir, mode) {
  return new Promise((resolve, reject) => {
    const childProcess = spawn(process.execPath, [SCRIPT, dataDir, mode], {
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
      if (code !== 0) reject(new Error(`phase37 child ${mode} exited ${code ?? signal}: ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

function output(result) {
  const line = result.stdout.trim().split("\n").filter(Boolean).at(-1) || "";
  return JSON.parse(line);
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase37-process-"));
  const shared = join(root, "shared");
  const isolated = join(root, "isolated");
  try {
    const first = output(await spawnChild(shared, "catalog"));
    const replay = output(await spawnChild(shared, "replay"));
    const isolatedResult = output(await spawnChild(isolated, "isolated"));
    assert.deepEqual(first.tools, replay.tools);
    assert.deepEqual(first.tools, isolatedResult.tools);
    assert.deepEqual(first.filtered, replay.filtered);
    assert.deepEqual(first.filtered, isolatedResult.filtered);
    assert.deepEqual(first.modules, replay.modules);
    assert.deepEqual(first.modules, isolatedResult.modules);
    assert.equal(first.network_calls, 0);
    assert.equal(replay.network_calls, 0);
    assert.equal(isolatedResult.network_calls, 0);
    process.stdout.write("phase37-process-probe: passed; static ops-tools metadata and filtering were identical across fresh processes/shared and isolated data roots, execution stayed sidecar_required, and no network was used\n");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const mode = process.argv[3] || "";
  const run = mode ? child(process.argv[2], mode) : main();
  run.catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
}
