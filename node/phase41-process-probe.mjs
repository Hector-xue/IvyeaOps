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
      const user = String(request.headers["x-phase41-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: String(request.headers["x-phase41-role"] || "user"),
        tenant_id: String(request.headers["x-phase41-tenant"] || "tenant-a"),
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

function headers(options = {}) {
  return {
    "x-phase41-user": options.user === undefined ? "alice" : options.user,
    "x-phase41-tenant": options.tenant || "tenant-a",
    ...(options.role ? { "x-phase41-role": options.role } : {}),
    ...(options.headers || {}),
  };
}

async function json(base, path, options = {}) {
  const init = {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: headers(options),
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

async function createSession(base, body, options = {}) {
  const result = await json(base, "/v1/console/sessions", {
    method: "POST",
    user: options.user,
    tenant: options.tenant,
    body,
  });
  assert.equal(result.response.status, 200, JSON.stringify(result.body));
  return result.body.session;
}

async function child(dataDir, mode, ids = {}) {
  const networkCalls = [];
  const server = createServer({
    auth: fixtureAuth(),
    dataDir,
    provider: fixtureProvider(dataDir),
    runtimeEnv,
    fetchImpl: async () => {
      networkCalls.push("network");
      throw new Error("network forbidden");
    },
    jobOptions: { autoStart: false },
  });
  const base = await listen(server);
  try {
    let seeded = {};
    if (mode === "seed") {
      seeded.alice = await createSession(base, {
        title: "Alice Bearer phase41-process-secret-title",
        workspace: "ops",
        source: "console",
        message: "alice password=phase41-process-secret-password visible",
      });
      seeded.bob = await createSession(base, {
        title: "Bob private phase41-process-private",
        workspace: "ops",
        source: "console",
        message: "bob private",
      }, { user: "bob" });
    }

    const aliceId = mode === "seed"
      ? seeded.alice.id
      : mode === "isolated" ? "phase41-isolated-alice" : String(ids.alice || "");
    const bobId = mode === "seed"
      ? seeded.bob.id
      : mode === "isolated" ? "phase41-isolated-bob" : String(ids.bob || "");
    const brief = await json(base, "/api/ivyea-agent/console/agent");
    const own = await json(base, `/api/ivyea-agent/console/agent?session_id=${encodeURIComponent(aliceId)}`, {
      headers: { "x-ivyea-session": bobId },
    });
    const foreign = await json(base, `/api/ivyea-agent/console/agent?session_id=${encodeURIComponent(bobId)}`);
    const bobOwn = await json(base, `/api/ivyea-agent/console/agent?session_id=${encodeURIComponent(bobId)}`, { user: "bob" });
    const missing = await json(base, "/api/ivyea-agent/console/agent?session_id=phase41-process-missing");
    const unauthenticated = await json(base, "/api/ivyea-agent/console/agent", { user: "" });

    assert.equal(brief.response.status, 200, JSON.stringify(brief.body));
    assert.equal(brief.body.chip, "fixture-chat");
    assert.equal(brief.body.fixture_only, true);
    assert.equal(brief.body.owner_scoped, true);
    assert.equal(brief.body.tenant_scoped, false);
    assert.equal(brief.body.session_scoped, true);
    assert.equal(brief.body.provenance.external_network, false);
    assert.doesNotMatch(brief.raw, /phase41-process-secret-title|phase41-process-secret-password|phase41-process-private/);
    assert.equal(own.response.status, mode === "isolated" ? 404 : 200, JSON.stringify(own.body));
    assert.equal(foreign.response.status, mode === "isolated" ? 404 : 403, JSON.stringify(foreign.body));
    assert.equal(bobOwn.response.status, mode === "isolated" ? 404 : 200, JSON.stringify(bobOwn.body));
    assert.equal(missing.response.status, 404, JSON.stringify(missing.body));
    assert.equal(unauthenticated.response.status, 401, JSON.stringify(unauthenticated.body));
    if (mode !== "isolated") {
      assert.equal(own.body.agent, "ivyea");
      assert.equal(foreign.body.error, "session_forbidden");
      assert.equal(bobOwn.body.agent, "ivyea");
    }
    assert.equal(networkCalls.length, 0);

    process.stdout.write(JSON.stringify({
      mode,
      alice_id: aliceId,
      bob_id: bobId,
      brief_chip: brief.body.chip,
      own_status: own.response.status,
      foreign_status: foreign.response.status,
      bob_status: bobOwn.response.status,
      missing_status: missing.response.status,
      unauthenticated_status: unauthenticated.response.status,
      redacted: !/phase41-process-secret-title|phase41-process-secret-password|phase41-process-private/.test(brief.raw),
      network_calls: networkCalls.length,
    }) + "\n");
  } finally {
    await close(server);
  }
}

function spawnChild(dataDir, mode, ids = {}) {
  return new Promise((resolve, reject) => {
    const childProcess = spawn(process.execPath, [SCRIPT, dataDir, mode, JSON.stringify(ids)], {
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
      if (code !== 0) reject(new Error(`phase41 child ${mode} exited ${code ?? signal}: ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

function output(result) {
  const line = result.stdout.trim().split("\n").filter(Boolean).at(-1) || "";
  return JSON.parse(line);
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase41-process-"));
  const shared = join(root, "shared");
  const isolated = join(root, "isolated");
  try {
    const seeded = output(await spawnChild(shared, "seed"));
    const replay = output(await spawnChild(shared, "replay", { alice: seeded.alice_id, bob: seeded.bob_id }));
    const isolatedResult = output(await spawnChild(isolated, "isolated", { alice: seeded.alice_id, bob: seeded.bob_id }));

    assert.equal(replay.alice_id, seeded.alice_id);
    assert.equal(replay.bob_id, seeded.bob_id);
    assert.equal(replay.brief_chip, seeded.brief_chip);
    assert.equal(replay.own_status, 200);
    assert.equal(replay.foreign_status, 403);
    assert.equal(replay.bob_status, 200);
    assert.equal(seeded.redacted, true);
    assert.equal(replay.redacted, true);
    assert.equal(seeded.network_calls, 0);
    assert.equal(replay.network_calls, 0);
    assert.equal(isolatedResult.own_status, 404);
    assert.equal(isolatedResult.foreign_status, 404);
    assert.equal(isolatedResult.bob_status, 404);
    assert.equal(isolatedResult.redacted, true);
    assert.equal(isolatedResult.network_calls, 0);
    process.stdout.write("phase41-process-probe: passed; fresh processes persisted owner/session-scoped console-agent fixture access, ignored session-header escalation, redacted session content, isolated data roots, and network_calls=0\n");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const mode = process.argv[3] || "";
  let ids = {};
  try { ids = process.argv[4] ? JSON.parse(process.argv[4]) : {}; } catch { ids = {}; }
  const run = mode ? child(process.argv[2], mode, ids) : main();
  run.catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
}
