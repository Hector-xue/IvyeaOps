import assert from "node:assert/strict";
import { createServer as createHttpServer } from "node:http";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import { FixtureProvider } from "./runtime-provider.mjs";
import { RuntimeService } from "./runtime.mjs";

const directories = [];
const servers = [];
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
  lingxing_operate_enabled: "false",
};

async function dataDir(prefix = "ivyea-ops-phase31-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    principal(request) {
      const user = String(request.headers["x-phase31-user"] || "alice");
      const role = String(request.headers["x-phase31-role"] || "user");
      const tenant = String(request.headers["x-phase31-tenant"] || "tenant-a");
      return { id: user, email: `${user}@example.test`, role, tenant_id: tenant, permissions: [] };
    },
    ensureOrigin() {},
  };
}

function fixtureProvider(directory) {
  return new FixtureProvider({
    dataDir: directory,
    env: runtimeEnv,
    settings: { ivyea_agent_provider: "fixture", ivyea_agent_model: "fixture-chat" },
  });
}

async function runtimeServer(directory, options = {}) {
  const runtime = new RuntimeService({
    dataDir: directory,
    authService: fixtureAuth(),
    env: runtimeEnv,
    provider: options.provider || fixtureProvider(directory),
    jobOptions: { autoStart: false },
  });
  const server = createHttpServer(async (request, response) => {
    const pathname = new URL(request.url || "/", "http://phase31.local").pathname;
    try {
      if (!(await runtime.handle(request, response, pathname))) {
        response.writeHead(404, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: "not_found" }));
      }
    } catch (error) {
      if (!response.headersSent) {
        response.writeHead(error.status || 500, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: error.code || "phase31_runtime_error", detail: error.detail || error.message }));
      } else response.destroy(error);
    }
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  servers.push(server);
  return { runtime, server, base: `http://127.0.0.1:${server.address().port}` };
}

function headers(options = {}) {
  return {
    "x-phase31-user": options.user || "alice",
    "x-phase31-tenant": options.tenant || "tenant-a",
    ...(options.role ? { "x-phase31-role": options.role } : {}),
    ...(options.headers || {}),
  };
}

async function request(base, path, options = {}) {
  const response = await fetch(`${base}${path}`, {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: { ...(options.body === undefined ? {} : { "content-type": "application/json" }), ...headers(options) },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, body, raw };
}

async function stop(runtime, server) {
  runtime?.close();
  if (server?.listening) await new Promise((resolve) => server.close(resolve));
}

afterEach(async () => {
  for (const server of servers.splice(0)) {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("Phase 31 publishes console metadata boundaries and enforces session ownership", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const health = await request(base, "/v1/health");
    const bootstrap = await request(base, "/v1/system/bootstrap");
    const manifest = await request(base, "/v1/manifest");
    for (const result of [health, bootstrap, manifest]) assert.equal(result.response.status, 200);
    assert.equal(health.body.compatibility.complete, false);
    assert.equal(health.body.compatibility.not_complete, true);
    assert.equal(health.body.compatibility.capabilities.console_session_metadata, true);
    assert.equal(health.body.compatibility.capabilities.console_external_index, false);
    assert.equal(health.body.compatibility.boundaries.console.source, "node_fixture");
    assert.equal(health.body.compatibility.boundaries.console.fastapi_index, "sidecar_required_data_gap");
    assert.equal(manifest.body.complete, false);
    assert.ok(manifest.body.routes.native.some((route) => String(route).includes("console/agent")));

    const agent = await request(base, "/v1/console/agent");
    assert.equal(agent.response.status, 200);
    assert.deepEqual(agent.body.agent, "ivyea");
    assert.equal(agent.body.chip, "fixture-chat");
    assert.equal(agent.body.fixture_only, true);
    assert.equal(agent.body.real_ivyea_agent, false);
    assert.equal(agent.body.external_transport, false);

    const created = await request(base, "/v1/console/sessions", {
      method: "POST",
      body: {
        title: "Alpha token=do-not-leak",
        workspace: "ops",
        source: "console",
        message: "search alpha secret=hidden",
      },
    });
    assert.equal(created.response.status, 200);
    assert.equal(created.body.session.workspace, "ops");
    assert.equal(created.body.session.source, "console");
    assert.doesNotMatch(created.raw, /do-not-leak|hidden/);
    const firstId = created.body.session_id;

    const second = await request(base, "/v1/console/sessions", {
      method: "POST",
      body: { title: "Beta report", workspace: "research", source: "brain", message: "beta" },
    });
    assert.equal(second.response.status, 200);

    const filtered = await request(base, "/v1/console/sessions?workspace=ops&source=console&q=alpha&limit=1&offset=0");
    assert.equal(filtered.response.status, 200);
    assert.equal(filtered.body.total, 1);
    assert.equal(filtered.body.sessions[0].id, firstId);
    assert.equal(filtered.body.has_more, false);
    assert.ok(filtered.body.workspaces.some((workspace) => workspace.name === "默认工作区"));

    const bobList = await request(base, "/v1/console/sessions", { user: "bob" });
    assert.equal(bobList.response.status, 200);
    assert.equal(bobList.body.total, 0);
    const adminList = await request(base, "/v1/console/sessions", { user: "root", role: "admin" });
    assert.equal(adminList.body.total, 2);

    const patched = await request(base, `/v1/console/sessions/${firstId}`, {
      method: "PATCH", body: { title: "Renamed alpha", workspace: "ops-2" },
    });
    assert.equal(patched.response.status, 200);
    assert.equal(patched.body.session.title, "Renamed alpha");
    assert.equal(patched.body.session.workspace, "ops-2");
    assert.equal((await request(base, `/v1/console/sessions/${firstId}`, { method: "PATCH", user: "bob", body: { title: "intrude" } })).response.status, 403);
    assert.equal((await request(base, `/v1/console/sessions/${firstId}`, { method: "PATCH", body: { cwd: "/tmp" } })).response.status, 422);
    assert.equal((await request(base, `/v1/console/sessions/${firstId}`, { method: "PATCH", body: { workspace: "/tmp/workspace" } })).response.status, 422);

    const deletedByBob = await request(base, `/v1/console/sessions/${firstId}`, { method: "DELETE", user: "bob" });
    assert.equal(deletedByBob.response.status, 403);
    const deleted = await request(base, `/v1/console/sessions/${firstId}`, { method: "DELETE" });
    assert.equal(deleted.response.status, 200);
    assert.equal(runtime.store.getSession(firstId), null);
  } finally {
    await stop(runtime, server);
  }
});

test("imports are bounded and idempotent, and presets remain owner scoped", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const payload = {
      source: "assistant",
      sessions: [{ id: "legacy_one", created: 1_700_000_000, messages: [
        { role: "user", content: "old question" }, { role: "assistant", content: "old answer" },
      ] }],
    };
    const imported = await request(base, "/v1/console/sessions/import", { method: "POST", body: payload });
    assert.equal(imported.response.status, 200);
    assert.deepEqual(imported.body.imported, ["imp-assistant-legacy_one"]);
    assert.equal(imported.body.provenance.source, "runtime_store");
    const repeated = await request(base, "/v1/console/sessions/import", {
      method: "POST", body: { ...payload, sessions: [{ ...payload.sessions[0], messages: [{ role: "user", content: "new question" }] }] },
    });
    assert.equal(repeated.response.status, 200);
    const detail = await request(base, "/v1/chat/sessions/imp-assistant-legacy_one");
    assert.equal(detail.response.status, 200);
    assert.deepEqual(detail.body.session.messages.map((message) => message.content), ["new question"]);
    assert.equal((await request(base, "/v1/console/sessions?q=new%20question")).body.total, 1);
    assert.equal((await request(base, "/v1/console/sessions/import", { method: "POST", body: { source: "assistant", sessions: [{ id: "bad", cwd: "/tmp", messages: [] }] } })).response.status, 422);

    const saved = await request(base, "/v1/console/presets", {
      method: "POST",
      body: { name: "shared", skill: "fixture", approval: "remote", workspace: "ops", system: "Bearer secret-token", note: "api_key=hidden" },
    });
    assert.equal(saved.response.status, 200);
    assert.equal(saved.body.preset.approval, "remote");
    assert.doesNotMatch(saved.raw, /secret-token|hidden/);
    const updated = await request(base, "/v1/console/presets", {
      method: "POST", body: { name: "shared", skill: "updated", approval: "auto", workspace: "ops", system: "changed" },
    });
    assert.equal(updated.response.status, 200);
    assert.equal(updated.body.preset.skill, "updated");
    const ownPresets = await request(base, "/v1/console/presets");
    assert.equal(ownPresets.body.presets.length, 1);
    const bobPresets = await request(base, "/v1/console/presets", { user: "bob" });
    assert.deepEqual(bobPresets.body.presets, []);
    assert.equal((await request(base, "/v1/console/presets/shared", { method: "DELETE", user: "bob" })).response.status, 404);
    assert.equal((await request(base, "/v1/console/presets/shared", { method: "DELETE" })).response.status, 200);
    assert.equal((await request(base, "/v1/console/presets", { method: "POST", body: { name: "bad", command: "rm -rf /" } })).response.status, 422);
    assert.equal((await request(base, "/v1/console/presets", { method: "POST", body: { name: "bad", workspace: "/tmp" } })).response.status, 422);
    assert.equal(runtime.store.listConsolePresets({ owner: "alice@example.test" }).length, 0);
  } finally {
    await stop(runtime, server);
  }
});

test("permission interrupts provide durable console approval history with isolation and timeout mapping", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const aliceSession = runtime.store.createSession({ id: "approval-alice", owner: "alice@example.test", meta: { source: "console", title: "Approval" } });
    const bobSession = runtime.store.createSession({ id: "approval-bob", owner: "bob@example.test", meta: { source: "console" } });
    runtime.store.createInterrupt({ requestId: "approval-pending", sessionId: aliceSession.id, owner: aliceSession.owner, kind: "permission", payload: { title: "Write api_key=hidden", op_type: "mcp_tool", tool_name: "fixture" } });
    runtime.store.createInterrupt({ requestId: "approval-bob", sessionId: bobSession.id, owner: bobSession.owner, kind: "permission", payload: { title: "Bob approval", op_type: "mcp_tool" } });
    runtime.store.createInterrupt({ requestId: "approval-expired", sessionId: aliceSession.id, owner: aliceSession.owner, kind: "permission", payload: { title: "Expired", op_type: "mcp_tool" }, expiresAt: Date.now() - 1 });

    const pending = await request(base, "/v1/console/approvals/pending");
    assert.equal(pending.response.status, 200);
    assert.equal(pending.body.approvals.length, 1);
    const current = pending.body.approvals.find((row) => row.request_id === "approval-pending");
    assert.equal(current.decision, "");
    assert.equal(current.status, "pending");
    assert.doesNotMatch(pending.raw, /hidden/);
    const bobPending = await request(base, "/v1/console/approvals/pending", { user: "bob" });
    assert.equal(bobPending.body.approvals.length, 1);
    assert.equal((await request(base, "/v1/console/approvals/pending", { user: "root", role: "admin" })).body.approvals.length, 2);
    assert.equal((await request(base, "/v1/console/sessions/approval-alice/approvals", { user: "bob" })).response.status, 403);

    runtime.store.resolveInterrupt("approval-pending", { response: { choice: "approve", reason: "operator" }, sessionId: aliceSession.id });
    assert.equal((await request(base, "/v1/console/approvals/pending")).body.approvals.length, 0);
    const history = await request(base, "/v1/console/sessions/approval-alice/approvals");
    assert.equal(history.response.status, 200);
    const approved = history.body.approvals.find((row) => row.request_id === "approval-pending");
    assert.equal(approved.decision, "approve");
    assert.ok(approved.requested_at > 0);
    assert.ok(approved.decided_at >= approved.requested_at);
    assert.equal(history.body.approvals.find((row) => row.request_id === "approval-expired").decision, "timeout");

    const adminPending = await request(base, "/v1/console/approvals/pending", { user: "root", role: "admin" });
    assert.deepEqual(adminPending.body.approvals.map((row) => row.request_id), ["approval-bob"]);
  } finally {
    await stop(runtime, server);
  }
});

test("console deletion aborts active local work and keeps external execution disabled", async () => {
  const directory = await dataDir();
  let startedResolve;
  const started = new Promise((resolve) => { startedResolve = resolve; });
  const provider = {
    health: () => ({ provider: "fixture", configured: true, available: true, model: "fixture-chat", capabilities: { chat: true } }),
    complete({ signal }) {
      startedResolve();
      return new Promise((resolve, reject) => {
        const abort = () => reject(Object.assign(new Error("cancelled"), { name: "AbortError" }));
        if (signal.aborted) abort();
        else signal.addEventListener("abort", abort, { once: true });
        void resolve;
      });
    },
  };
  const { runtime, server, base } = await runtimeServer(directory, { provider });
  try {
    const created = await request(base, "/v1/console/sessions", { method: "POST", body: { title: "Cancelable" } });
    const sessionId = created.body.session_id;
    const chatPromise = request(base, "/v1/chat", { body: { session_id: sessionId, message: "wait" } });
    await started;
    const deleted = await request(base, `/v1/console/sessions/${sessionId}`, { method: "DELETE" });
    assert.equal(deleted.response.status, 200);
    assert.equal(runtime.store.getSession(sessionId), null);
    const chat = await chatPromise;
    assert.equal(chat.response.status, 200);
    assert.equal(chat.body.cancelled, true);
    const health = await request(base, "/v1/health");
    assert.equal(health.body.capabilities.mcp_external, false);
    assert.equal(health.body.boundaries.desktop.executed, false);
    assert.equal(health.body.boundaries.desktop.shell, false);
    assert.equal(health.body.boundaries.runtime_compatibility.provider_boundary.external_enabled, false);
  } finally {
    await stop(runtime, server);
  }
});
