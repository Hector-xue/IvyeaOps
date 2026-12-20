import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { FixtureProvider } from "./runtime-provider.mjs";
import { createServer } from "./server.mjs";
import { RuntimeStore } from "./runtime-store.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const PENDING_APPROVAL = "phase31-pending-approval";
const RESOLVED_APPROVAL = "phase31-resolved-approval";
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
    principal(request) {
      const user = String(request.headers["x-phase31-user"] || "alice");
      const role = String(request.headers["x-phase31-role"] || "user");
      const tenant = String(request.headers["x-phase31-tenant"] || "tenant-a");
      return { id: user, email: `${user}@example.test`, role, tenant_id: tenant, permissions: [] };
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

function headers(options = {}) {
  return {
    "x-phase31-user": options.user || "alice",
    "x-phase31-tenant": options.tenant || "tenant-a",
    ...(options.role ? { "x-phase31-role": options.role } : {}),
    ...(options.headers || {}),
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
    headers: { ...(options.body === undefined ? {} : { "content-type": "application/json" }), ...headers(options) },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, raw, body };
}

async function commonAssertions(base) {
  const health = await json(base, "/v1/health");
  assert.equal(health.response.status, 200);
  assert.equal(health.body.compatibility.complete, false);
  assert.equal(health.body.compatibility.not_complete, true);
  assert.equal(health.body.compatibility.capabilities.console_session_metadata, true);
  assert.equal(health.body.compatibility.capabilities.console_external_index, false);
  assert.equal(health.body.compatibility.capabilities.console_sidecar_index, false);
  assert.equal(health.body.compatibility.boundaries.console.source, "node_fixture");
  assert.equal(health.body.compatibility.boundaries.console.provenance, "runtime_store");
  assert.equal(health.body.compatibility.boundaries.console.fastapi_index, "sidecar_required_data_gap");
  assert.equal(health.body.provider.external_enabled, false);
  assert.equal(health.body.capabilities.mcp_external, false);
  assert.equal(health.body.boundaries.listing_sellersprite.sellersprite_browser_enabled, false);
  assert.equal(health.body.boundaries.listing_sellersprite.listing_publish_execution_enabled, false);
  assert.equal(health.body.boundaries.desktop.executed, false);
  assert.equal(health.body.boundaries.desktop.shell, false);

  const bootstrap = await json(base, "/v1/system/bootstrap");
  assert.equal(bootstrap.response.status, 200);
  assert.equal(bootstrap.body.complete, false);
  assert.equal(bootstrap.body.runtime_compatibility.provider_boundary.network, false);
  const manifest = await json(base, "/v1/manifest");
  assert.equal(manifest.response.status, 200);
  assert.equal(manifest.body.complete, false);
  assert.ok(manifest.body.routes.native.some((route) => String(route).includes("console/agent")));
}

async function child(dataDir, mode) {
  const server = createServer({
    auth: fixtureAuth(),
    dataDir,
    provider: fixtureProvider(dataDir),
    runtimeEnv,
  });
  const base = await listen(server);
  try {
    await commonAssertions(base);
    const aliceHeaders = headers();

    if (mode === "write") {
      const created = await json(base, "/v1/console/sessions", {
        method: "POST",
        body: { title: "Process console token=must-not-leak", workspace: "ops", source: "console", message: "alpha fixture" },
      });
      assert.equal(created.response.status, 200);
      assert.equal(created.body.session.source, "console");
      assert.equal(created.body.session.workspace, "ops");
      assert.doesNotMatch(created.raw, /must-not-leak/);
      const sessionId = created.body.session_id;

      const imported = await json(base, "/v1/console/sessions/import", {
        method: "POST",
        body: {
          source: "brain",
          sessions: [{ id: "process_import", created: 1_700_000_000, messages: [
            { role: "user", content: "imported alpha" },
            { role: "assistant", content: "imported answer" },
          ] }],
        },
      });
      assert.equal(imported.response.status, 200);
      assert.deepEqual(imported.body.imported, ["imp-brain-process_import"]);
      assert.equal(imported.body.provenance.source, "runtime_store");

      const preset = await json(base, "/v1/console/presets", {
        method: "POST",
        body: { name: "process-shared", skill: "fixture", approval: "remote", workspace: "ops", system: "Bearer process-secret", note: "api_key=process-hidden" },
      });
      assert.equal(preset.response.status, 200);
      assert.equal(preset.body.preset.approval, "remote");
      assert.doesNotMatch(preset.raw, /process-secret|process-hidden/);

      const store = new RuntimeStore({ dataDir });
      try {
        store.createInterrupt({
          requestId: PENDING_APPROVAL,
          sessionId,
          owner: "alice@example.test",
          kind: "permission",
          payload: { title: "Pending api_key=process-hidden", op_type: "fixture_tool" },
        });
        store.createInterrupt({
          requestId: RESOLVED_APPROVAL,
          sessionId,
          owner: "alice@example.test",
          kind: "permission",
          payload: { title: "Resolved approval", op_type: "fixture_tool" },
        });
        store.resolveInterrupt(RESOLVED_APPROVAL, {
          sessionId,
          response: { choice: "approve", reason: "process_probe" },
        });
      } finally {
        store.close();
      }

      const sessions = await json(base, "/v1/console/sessions?limit=1&q=alpha", { headers: aliceHeaders });
      assert.equal(sessions.response.status, 200);
      assert.equal(sessions.body.total, 2);
      assert.equal(sessions.body.sessions.length, 1);
      assert.equal(sessions.body.has_more, true);
      const bobSessions = await json(base, "/v1/console/sessions", { user: "bob" });
      assert.equal(bobSessions.body.total, 0);
      const pending = await json(base, "/v1/console/approvals/pending", { headers: aliceHeaders });
      assert.equal(pending.response.status, 200);
      assert.equal(pending.body.approvals.length, 1);
      assert.deepEqual(pending.body.approvals.map((row) => row.request_id), [PENDING_APPROVAL]);
      assert.doesNotMatch(pending.raw, /process-hidden/);
      const history = await json(base, `/v1/console/sessions/${sessionId}/approvals`, { headers: aliceHeaders });
      assert.equal(history.response.status, 200);
      assert.equal(history.body.approvals.length, 2);
      assert.equal(history.body.approvals.find((row) => row.request_id === RESOLVED_APPROVAL).decision, "approve");
      assert.equal((await json(base, "/v1/console/approvals/pending", { user: "bob" })).body.approvals.length, 0);
      assert.equal((await json(base, `/v1/console/sessions/${sessionId}/approvals`, { user: "bob" })).response.status, 403);

      process.stdout.write(`${JSON.stringify({ mode, session_id: sessionId, imported_id: imported.body.imported[0], preset: "process-shared" })}\n`);
      return;
    }

    if (mode === "replay") {
      const sessions = await json(base, "/v1/console/sessions?limit=10&q=alpha", { headers: aliceHeaders });
      assert.equal(sessions.response.status, 200);
      assert.equal(sessions.body.total, 2);
      assert.equal(sessions.body.sessions.some((row) => row.source === "console"), true);
      assert.equal(sessions.body.sessions.some((row) => row.id === "imp-brain-process_import"), true);
      const brain = await json(base, "/v1/console/sessions?source=brain&q=imported");
      assert.equal(brain.body.total, 1);
      const importedDetail = await json(base, "/v1/chat/sessions/imp-brain-process_import");
      assert.equal(importedDetail.response.status, 200);
      assert.deepEqual(importedDetail.body.session.messages.map((message) => message.content), ["imported alpha", "imported answer"]);

      const presets = await json(base, "/v1/console/presets", { headers: aliceHeaders });
      assert.equal(presets.response.status, 200);
      assert.equal(presets.body.presets.length, 1);
      assert.equal(presets.body.presets[0].name, "process-shared");
      assert.equal((await json(base, "/v1/console/presets", { user: "bob" })).body.presets.length, 0);

      const pending = await json(base, "/v1/console/approvals/pending", { headers: aliceHeaders });
      assert.equal(pending.response.status, 200);
      assert.deepEqual(pending.body.approvals.map((row) => row.request_id), [PENDING_APPROVAL]);
      assert.equal(pending.body.approvals[0].decision, "");
      const sessionId = sessions.body.sessions.find((row) => row.source === "console").id;
      const history = await json(base, `/v1/console/sessions/${sessionId}/approvals`, { headers: aliceHeaders });
      assert.equal(history.response.status, 200);
      const resolved = history.body.approvals.find((row) => row.request_id === RESOLVED_APPROVAL);
      assert.equal(resolved.decision, "approve");
      assert.ok(resolved.requested_at > 0);
      assert.ok(resolved.decided_at >= resolved.requested_at);
      assert.doesNotMatch(history.raw, /process-hidden/);

      process.stdout.write(`phase31 replay child: console sessions, owner-scoped preset and approval history replayed across a fresh process at ${dataDir}\n`);
      return;
    }

    if (mode === "empty") {
      const sessions = await json(base, "/v1/console/sessions");
      const presets = await json(base, "/v1/console/presets");
      const pending = await json(base, "/v1/console/approvals/pending");
      assert.equal(sessions.response.status, 200);
      assert.equal(presets.response.status, 200);
      assert.equal(pending.response.status, 200);
      assert.deepEqual(sessions.body.sessions, []);
      assert.equal(sessions.body.total, 0);
      assert.deepEqual(presets.body.presets, []);
      assert.deepEqual(pending.body.approvals, []);
      process.stdout.write("phase31 isolated child: console RuntimeStore metadata, presets and approvals are empty\n");
      return;
    }
    throw new Error(`unknown probe mode ${mode}`);
  } finally {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
}

function runChild(dataDir, mode) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [SCRIPT, "child", dataDir, mode], {
      cwd: process.cwd(),
      env: { ...process.env, ...runtimeEnv },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("exit", (code, signal) => {
      if (code !== 0) reject(new Error(`phase31 child failed (${code ?? signal}): ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase31-process-"));
  try {
    const shared = join(root, "shared");
    const written = await runChild(shared, "write");
    const lines = written.stdout.trim().split("\n");
    const ids = JSON.parse(lines.at(-1));
    assert.equal(ids.mode, "write");
    assert.match(ids.session_id, /^[A-Za-z0-9_-]{1,160}$/);
    assert.equal(ids.imported_id, "imp-brain-process_import");
    const replayed = await runChild(shared, "replay");
    assert.match(replayed.stdout, /console sessions, owner-scoped preset and approval history replayed/);
    const isolated = await runChild(join(root, "isolated"), "empty");
    assert.match(isolated.stdout, /console RuntimeStore metadata, presets and approvals are empty/);
    process.stdout.write("phase31-process-probe: passed; Node-local console metadata, owner scope and approval history replayed across fresh processes while isolated dataDir remained empty\n");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}

if ((process.argv[2] || "") === "child") await child(process.argv[3], process.argv[4]);
else await main();
