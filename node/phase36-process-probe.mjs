import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { AuthError } from "./auth.mjs";
import { createServer } from "./server.mjs";
import { ChatCompletionsProvider } from "./runtime-provider.mjs";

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
      const user = String(request.headers["x-phase36-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: "user",
        tenant_id: String(request.headers["x-phase36-tenant"] || "tenant-a"),
        permissions: [],
      };
    },
    ensureOrigin() {},
    close() {},
  };
}

function fixtureProvider(dataDir, calls) {
  return new ChatCompletionsProvider({
    dataDir,
    env: runtimeEnv,
    settings: {
      ivyea_agent_provider: "deepseek",
      ivyea_agent_model: "deepseek-chat",
      ivyea_agent_api_key: "phase36-process-secret",
      ivyea_agent_base_url: "https://api.deepseek.com/v1",
      ivyea_agent_external_enabled: false,
    },
    fetchImpl: async () => {
      calls.push("network");
      throw new Error("network forbidden");
    },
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
    headers: { "x-phase36-user": "alice", "x-phase36-tenant": "tenant-a" },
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
    provider: fixtureProvider(dataDir, calls),
    runtimeEnv,
    fetchImpl: async () => {
      calls.push("server-network");
      throw new Error("network forbidden");
    },
  });
  const base = await listen(server);
  try {
    const list = await json(base, "/api/ivyea-agent/model/providers");
    assert.equal(list.response.status, 200, JSON.stringify(list.body));
    assert.deepEqual(list.body.supported, ["fixture", "deepseek", "openai", "openai-compatible"]);
    assert.equal(list.body.source, "node_model_catalog");
    assert.equal(list.body.external_transport, false);
    assert.equal(list.body.sidecar_required, false);
    assert.equal(list.body.active.provider, "deepseek");
    assert.doesNotMatch(list.raw, /phase36-process-secret/);

    const models = await json(base, "/api/ivyea-agent/model/providers/fixture/models?refresh=0");
    assert.equal(models.response.status, 200, JSON.stringify(models.body));
    assert.equal(models.body.catalog.provider_id, "fixture");
    assert.deepEqual(models.body.catalog.models, ["fixture-chat"]);
    assert.equal(models.body.refresh_executed, false);

    const refresh = await json(base, "/api/ivyea-agent/model/providers/deepseek/models?refresh=1");
    assert.equal(refresh.response.status, 501);
    assert.equal(refresh.body.error, "sidecar_required");
    assert.equal(refresh.body.refresh_executed, false);
    assert.deepEqual(calls, []);

    process.stdout.write(JSON.stringify({
      mode,
      providers: list.body.providers.length,
      fixture_models: models.body.catalog.models,
      refresh: refresh.body.error,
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
      if (code !== 0) reject(new Error(`phase36 child ${mode} exited ${code ?? signal}: ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase36-process-"));
  const shared = join(root, "shared");
  const isolated = join(root, "isolated");
  try {
    const first = await spawnChild(shared, "catalog");
    assert.match(first.stdout, /"mode":"catalog"/);
    assert.match(first.stdout, /"network_calls":0/);
    const replay = await spawnChild(shared, "replay");
    assert.match(replay.stdout, /"mode":"replay"/);
    assert.match(replay.stdout, /"refresh":"sidecar_required"/);
    const isolatedResult = await spawnChild(isolated, "isolated");
    assert.match(isolatedResult.stdout, /"mode":"isolated"/);
    assert.match(isolatedResult.stdout, /"data_dir"/);
    process.stdout.write("phase36-process-probe: passed; sanitized provider metadata and fixture models were identical across fresh processes/data roots, refresh stayed sidecar_required, and no network was used\n");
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
