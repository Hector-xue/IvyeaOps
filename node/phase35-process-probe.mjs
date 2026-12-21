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
      const user = String(request.headers["x-phase35-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: "user",
        tenant_id: String(request.headers["x-phase35-tenant"] || "tenant-a"),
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

async function json(base, path, options = {}) {
  const headers = {
    "x-phase35-user": options.user || "alice",
    "x-phase35-tenant": options.tenant || "tenant-a",
    ...(options.session ? { "x-ivyea-session": options.session } : {}),
  };
  const init = {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers,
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

async function close(server) {
  if (server?.listening) await new Promise((resolve) => server.close(resolve));
}

async function child(dataDir, mode) {
  const calls = [];
  const server = createServer({
    auth: fixtureAuth(),
    dataDir,
    provider: fixtureProvider(dataDir),
    runtimeEnv,
    fetchImpl: async () => { calls.push("network"); throw new Error("network forbidden"); },
  });
  const base = await listen(server);
  try {
    const list = await json(base, "/api/ivyea-agent/skills", { session: "phase35-session" });
    assert.equal(list.response.status, 200);
    assert.equal(list.body.source, "node_fixture");
    assert.equal(list.body.trust_boundary, "builtin_fixture_only");
    assert.equal(list.body.sidecar_required, false);
    assert.ok(list.body.skills.length > 0);
    assert.ok(list.body.skills.every((skill) => skill.executable === false && skill.installable === false));
    assert.deepEqual(calls, []);

    if (mode === "write") {
      const selected = await json(base, "/v1/skills/amazon-listing-review/select", {
        method: "POST",
        session: "phase35-session",
        body: { selected: true },
      });
      assert.equal(selected.response.status, 200, JSON.stringify(selected.body));
      assert.equal(selected.body.selected, true);
      const after = await json(base, "/api/ivyea-agent/skills", { session: "phase35-session" });
      assert.equal(after.body.skills.find((skill) => skill.id === "amazon-listing-review").selected, true);
      process.stdout.write(JSON.stringify({ mode, selected: true, skills: after.body.skills.length }) + "\n");
      return;
    }

    if (mode === "replay") {
      const selected = list.body.skills.find((skill) => skill.id === "amazon-listing-review");
      const bob = await json(base, "/api/ivyea-agent/skills", { user: "bob", session: "phase35-session" });
      assert.equal(selected.selected, true);
      assert.equal(bob.body.skills.find((skill) => skill.id === "amazon-listing-review").selected, false);
      const otherSession = await json(base, "/api/ivyea-agent/skills", { session: "other-session" });
      assert.equal(otherSession.body.skills.find((skill) => skill.id === "amazon-listing-review").selected, false);
      assert.doesNotMatch(list.raw, /token|secret|cookie|password/i);
      process.stdout.write(JSON.stringify({ mode, selected: true, bob_selected: false, other_session_selected: false }) + "\n");
      return;
    }

    if (mode === "isolated") {
      const selected = list.body.skills.find((skill) => skill.id === "amazon-listing-review");
      assert.equal(selected.selected, false);
      process.stdout.write(JSON.stringify({ mode, selected: false, isolated: true }) + "\n");
      return;
    }
    throw new Error(`unknown process probe mode: ${mode}`);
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
      if (code !== 0) reject(new Error(`phase35 child ${mode} exited ${code ?? signal}: ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase35-process-"));
  const shared = join(root, "shared");
  const isolated = join(root, "isolated");
  try {
    const write = await spawnChild(shared, "write");
    assert.match(write.stdout, /"mode":"write"/);
    const replay = await spawnChild(shared, "replay");
    assert.match(replay.stdout, /"selected":true/);
    assert.match(replay.stdout, /"bob_selected":false/);
    const empty = await spawnChild(isolated, "isolated");
    assert.match(empty.stdout, /"isolated":true/);
    process.stdout.write("phase35-process-probe: passed; builtin skills and owner/session selection replayed across a fresh process, isolated dataDir stayed unselected, and no network was used\n");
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
