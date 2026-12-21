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
      const user = String(request.headers["x-phase38-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: "user",
        tenant_id: String(request.headers["x-phase38-tenant"] || "tenant-a"),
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

function headers(user = "alice", tenant = "tenant-a", extra = {}) {
  return {
    "x-phase38-user": user,
    "x-phase38-tenant": tenant,
    ...extra,
  };
}

async function json(base, path, options = {}) {
  const init = {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: headers(options.user || "alice", options.tenant || "tenant-a", options.headers || {}),
  };
  if (options.body !== undefined) {
    init.headers["content-type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  const response = await fetch(`${base}${path}`, init);
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, raw, body };
}

async function createWorkspace(base, name, options = {}) {
  const result = await json(base, "/v1/console/workspaces", {
    method: "POST",
    user: options.user,
    tenant: options.tenant,
    body: { name },
  });
  assert.equal(result.response.status, 200, JSON.stringify(result.body));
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
    if (mode === "seed") {
      await createWorkspace(base, "shared-alice", { user: "alice" });
      await createWorkspace(base, "shared-bob", { user: "bob" });
      await createWorkspace(base, "shared-tenant-b", { user: "alice", tenant: "tenant-b" });
      server.ivyeaConfig.runtime.compat.db.prepare(
        "INSERT INTO compat_workspaces (name, owner, tenant_id, path_display, created_at) VALUES (?, ?, ?, ?, ?)",
      ).run("shared-path-bound", "alice@example.test", "tenant-a", "/srv/phase38-secret-path", Date.now());
    }

    const aliceOne = await json(base, "/api/ivyea-agent/console/workspaces", {
      user: "alice",
      headers: { "x-ivyea-session": "one" },
    });
    const aliceTwo = await json(base, "/api/ivyea-agent/console/workspaces", {
      user: "alice",
      headers: { "x-ivyea-session": "two" },
    });
    const bob = await json(base, "/api/ivyea-agent/console/workspaces", { user: "bob" });
    const tenantB = await json(base, "/api/ivyea-agent/console/workspaces", { user: "alice", tenant: "tenant-b" });
    for (const result of [aliceOne, aliceTwo, bob, tenantB]) {
      assert.equal(result.response.status, 200, JSON.stringify(result.body));
      assert.equal(result.body.external_transport, false);
      assert.equal(result.body.sidecar_required, false);
      assert.equal(result.body.session_scoped, false);
      assert.ok(result.body.workspaces.every((row) => row.path === ""));
      assert.doesNotMatch(result.raw, /phase38-secret|srv\/phase38|path_display|Bearer\s+/i);
    }
    assert.deepEqual(aliceOne.body.workspaces, aliceTwo.body.workspaces);

    const post = await json(base, "/api/ivyea-agent/console/workspaces", {
      method: "POST",
      body: { name: "must-stay-sidecar", path: "/srv/production" },
    });
    const deletion = await json(base, "/api/ivyea-agent/console/workspaces/shared-alice", { method: "DELETE" });
    assert.equal(post.response.status, 501);
    assert.equal(post.body.executed, false);
    assert.equal(post.body.error, "sidecar_required");
    assert.equal(deletion.response.status, 501);
    assert.equal(deletion.body.executed, false);
    assert.equal(deletion.body.error, "sidecar_required");

    process.stdout.write(JSON.stringify({
      mode,
      alice: aliceOne.body.workspaces,
      alice_replay: aliceTwo.body.workspaces,
      bob: bob.body.workspaces,
      tenant_b: tenantB.body.workspaces,
      post_status: post.response.status,
      delete_status: deletion.response.status,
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
      if (code !== 0) reject(new Error(`phase38 child ${mode} exited ${code ?? signal}: ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

function output(result) {
  const line = result.stdout.trim().split("\n").filter(Boolean).at(-1) || "";
  return JSON.parse(line);
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase38-process-"));
  const shared = join(root, "shared");
  const isolated = join(root, "isolated");
  try {
    const seeded = output(await spawnChild(shared, "seed"));
    const replay = output(await spawnChild(shared, "replay"));
    const isolatedResult = output(await spawnChild(isolated, "isolated"));

    assert.deepEqual(seeded.alice, replay.alice);
    assert.deepEqual(seeded.alice_replay, replay.alice_replay);
    assert.deepEqual(seeded.bob, replay.bob);
    assert.deepEqual(seeded.tenant_b, replay.tenant_b);
    assert.deepEqual(seeded.alice, [
      { name: "默认工作区", path: "", builtin: true },
      { name: "shared-alice", path: "", builtin: false },
      { name: "shared-path-bound", path: "", builtin: false },
    ]);
    assert.deepEqual(seeded.bob, [
      { name: "默认工作区", path: "", builtin: true },
      { name: "shared-bob", path: "", builtin: false },
    ]);
    assert.deepEqual(seeded.tenant_b, [
      { name: "默认工作区", path: "", builtin: true },
      { name: "shared-tenant-b", path: "", builtin: false },
    ]);
    assert.deepEqual(isolatedResult.alice, [{ name: "默认工作区", path: "", builtin: true }]);
    assert.deepEqual(isolatedResult.bob, [{ name: "默认工作区", path: "", builtin: true }]);
    assert.deepEqual(isolatedResult.tenant_b, [{ name: "默认工作区", path: "", builtin: true }]);
    assert.equal(seeded.network_calls, 0);
    assert.equal(replay.network_calls, 0);
    assert.equal(isolatedResult.network_calls, 0);
    assert.equal(seeded.post_status, 501);
    assert.equal(seeded.delete_status, 501);
    assert.equal(replay.post_status, 501);
    assert.equal(replay.delete_status, 501);
    assert.equal(isolatedResult.post_status, 501);
    assert.equal(isolatedResult.delete_status, 501);
    process.stdout.write("phase38-process-probe: passed; owner/tenant workspace fixtures replayed across fresh processes, x-ivyea-session did not alter scope, isolated roots stayed empty, writes remained sidecar_required, and network_calls=0\n");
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
