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
      const user = String(request.headers["x-phase40-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: String(request.headers["x-phase40-role"] || "user"),
        tenant_id: String(request.headers["x-phase40-tenant"] || "tenant-a"),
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
    "x-phase40-user": options.user === undefined ? "alice" : options.user,
    "x-phase40-tenant": options.tenant || "tenant-a",
    ...(options.role ? { "x-phase40-role": options.role } : {}),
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

async function child(dataDir, mode) {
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
    const seeded = {};
    if (mode === "seed") {
      seeded.alpha = await createSession(base, {
        title: "Alpha Bearer phase40-process-title",
        workspace: "ops",
        source: "console",
        message: "alpha password=phase40-process-password visible alpha",
      });
      seeded.beta = await createSession(base, {
        title: "Beta research",
        workspace: "research",
        source: "brain",
        message: "beta visible",
      });
      seeded.aliceTenantB = await createSession(base, {
        title: "Alice second ops",
        workspace: "ops",
        source: "assistant",
        message: "same owner different tenant",
      }, { tenant: "tenant-b" });
      seeded.bob = await createSession(base, {
        title: "Bob private",
        workspace: "ops",
        source: "console",
        message: "bob private",
      }, { user: "bob" });
    }

    const own = await json(base, "/api/ivyea-agent/console/sessions?workspace=ops&limit=1&offset=0", {
      user: "alice",
      tenant: "tenant-a",
      headers: { "x-ivyea-session": "unrelated-session" },
    });
    const query = await json(base, "/api/ivyea-agent/console/sessions?q=alpha", { user: "alice" });
    const page = await json(base, "/api/ivyea-agent/console/sessions?limit=1&offset=1", { user: "alice" });
    const bob = await json(base, "/api/ivyea-agent/console/sessions", { user: "bob" });
    const tenantB = await json(base, "/api/ivyea-agent/console/sessions", { user: "alice", tenant: "tenant-b" });
    const unauthenticated = await json(base, "/api/ivyea-agent/console/sessions", { user: "" });
    const sourceFilter = await json(base, "/api/ivyea-agent/console/sessions?source=brain", { user: "alice" });

    if (mode === "isolated") {
      for (const result of [own, query, page, bob, tenantB, sourceFilter]) {
        assert.equal(result.response.status, 200, JSON.stringify(result.body));
        assert.deepEqual(result.body.sessions, []);
        assert.equal(result.body.total, 0);
      }
      assert.equal(unauthenticated.response.status, 401);
      assert.equal(networkCalls.length, 0);
      process.stdout.write(JSON.stringify({
        mode,
        own_ids: [],
        query_ids: [],
        page_ids: [],
        bob_ids: [],
        source_ids: [],
        tenant_total: 0,
        header_total: 0,
        redacted: true,
        network_calls: networkCalls.length,
      }) + "\n");
      return;
    }

    const ownIds = own.body.sessions.map((row) => row.id);
    const queryIds = query.body.sessions.map((row) => row.id);
    const pageIds = page.body.sessions.map((row) => row.id);
    const bobIds = bob.body.sessions.map((row) => row.id);
    const sourceIds = sourceFilter.body.sessions.map((row) => row.id);
    assert.equal(own.response.status, 200, JSON.stringify(own.body));
    assert.equal(own.body.total, 2);
    assert.equal(ownIds.length, 1);
    assert.equal(query.response.status, 200);
    assert.deepEqual(queryIds, [seeded.alpha?.id || queryIds[0]]);
    assert.equal(page.response.status, 200);
    assert.equal(page.body.total, 3);
    assert.equal(pageIds.length, 1);
    assert.equal(bob.response.status, 200);
    assert.equal(bob.body.total, 1);
    assert.deepEqual(bobIds, [seeded.bob?.id || bobIds[0]]);
    assert.equal(tenantB.response.status, 200);
    assert.equal(tenantB.body.total, 3);
    assert.equal(sourceFilter.response.status, 200);
    assert.deepEqual(sourceIds, [seeded.beta?.id || sourceIds[0]]);
    assert.equal(unauthenticated.response.status, 401);
    assert.equal(own.body.owner_scoped, true);
    assert.equal(own.body.tenant_scoped, false);
    assert.equal(own.body.sessions[0].workspace, "ops");
    assert.equal(own.body.sessions[0].owner, "alice@example.test");
    assert.doesNotMatch(query.raw, /phase40-process-title|phase40-process-password/);
    assert.equal(networkCalls.length, 0);

    process.stdout.write(JSON.stringify({
      mode,
      alpha_id: seeded.alpha?.id || queryIds[0],
      beta_id: seeded.beta?.id || sourceIds[0],
      bob_id: seeded.bob?.id || bobIds[0],
      own_ids: ownIds,
      query_ids: queryIds,
      page_ids: pageIds,
      bob_ids: bobIds,
      source_ids: sourceIds,
      tenant_total: tenantB.body.total,
      header_total: own.body.total,
      redacted: !/phase40-process-title|phase40-process-password/.test(query.raw),
      network_calls: networkCalls.length,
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
      if (code !== 0) reject(new Error(`phase40 child ${mode} exited ${code ?? signal}: ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

function output(result) {
  const line = result.stdout.trim().split("\n").filter(Boolean).at(-1) || "";
  return JSON.parse(line);
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase40-process-"));
  const shared = join(root, "shared");
  const isolated = join(root, "isolated");
  try {
    const seeded = output(await spawnChild(shared, "seed"));
    const replay = output(await spawnChild(shared, "replay"));
    const isolatedResult = output(await spawnChild(isolated, "isolated"));

    assert.deepEqual(replay.own_ids, seeded.own_ids);
    assert.deepEqual(replay.query_ids, seeded.query_ids);
    assert.deepEqual(replay.page_ids, seeded.page_ids);
    assert.deepEqual(replay.bob_ids, seeded.bob_ids);
    assert.deepEqual(replay.source_ids, seeded.source_ids);
    assert.equal(replay.alpha_id, seeded.alpha_id);
    assert.equal(replay.beta_id, seeded.beta_id);
    assert.equal(replay.bob_id, seeded.bob_id);
    assert.equal(replay.tenant_total, seeded.tenant_total);
    assert.equal(replay.header_total, seeded.header_total);
    assert.equal(seeded.redacted, true);
    assert.equal(replay.redacted, true);
    assert.equal(seeded.network_calls, 0);
    assert.equal(replay.network_calls, 0);
    assert.deepEqual(isolatedResult.own_ids, []);
    assert.deepEqual(isolatedResult.query_ids, []);
    assert.deepEqual(isolatedResult.page_ids, []);
    assert.deepEqual(isolatedResult.bob_ids, []);
    assert.deepEqual(isolatedResult.source_ids, []);
    assert.equal(isolatedResult.tenant_total, 0);
    assert.equal(isolatedResult.header_total, 0);
    assert.equal(isolatedResult.network_calls, 0);
    process.stdout.write("phase40-process-probe: passed; fresh processes persisted owner-scoped console session fixtures, preserved query filters/pagination/redaction, ignored session-header escalation, kept tenant scope not applicable, isolated data roots, and network_calls=0\n");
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
