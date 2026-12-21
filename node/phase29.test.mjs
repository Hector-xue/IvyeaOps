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
};

async function dataDir(prefix = "ivyea-ops-phase29-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function fixtureAuth() {
  return {
    principal(request) {
      const user = String(request.headers["x-phase29-user"] || "alice");
      const role = String(request.headers["x-phase29-role"] || "user");
      const tenant = String(request.headers["x-phase29-tenant"] || "tenant-a");
      return { id: user, email: `${user}@example.test`, role, tenant_id: tenant, permissions: [] };
    },
    ensureOrigin() {},
  };
}

function fixtureProvider(dataDir) {
  return new FixtureProvider({
    dataDir,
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
    jobOptions: { autoStart: true, tickMs: 20, ...(options.jobOptions || {}) },
  });
  const server = createHttpServer(async (request, response) => {
    const pathname = new URL(request.url || "/", "http://phase29.local").pathname;
    try {
      if (!(await runtime.handle(request, response, pathname))) {
        response.writeHead(404, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: "not_found" }));
      }
    } catch (error) {
      if (!response.headersSent) {
        response.writeHead(error.status || 500, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: error.code || "phase29_runtime_error", detail: error.detail || error.message }));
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
    "x-phase29-user": options.user || "alice",
    "x-phase29-tenant": options.tenant || "tenant-a",
    ...(options.role ? { "x-phase29-role": options.role } : {}),
    ...(options.session ? { "x-ivyea-session": options.session } : {}),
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

async function wait(ms) {
  await new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForJob(base, id, options = {}, expected = ["succeeded", "failed", "cancelled", "timed_out", "orphaned", "delegated"]) {
  let latest;
  for (let index = 0; index < 250; index += 1) {
    latest = await request(base, `/v1/jobs/${encodeURIComponent(id)}`, options);
    if (expected.includes(latest.body?.run?.status)) return latest.body.run;
    await wait(20);
  }
  throw new Error(`phase29 job did not reach ${expected.join(",")}: ${JSON.stringify(latest?.body)}`);
}

function eventNames(raw) {
  return [...String(raw).matchAll(/^event: ([^\r\n]+)$/gm)].map((match) => match[1]);
}

async function waitForExport(base, id, options = {}) {
  let latest;
  for (let index = 0; index < 250; index += 1) {
    latest = await request(base, `/v1/exports/jobs/${encodeURIComponent(id)}`, options);
    if (["succeeded", "failed", "cancelled", "timed_out", "delegated"].includes(latest.body?.run?.status)) return latest.body.run;
    await wait(20);
  }
  throw new Error(`phase29 export did not reach terminal state: ${JSON.stringify(latest?.body)}`);
}

afterEach(async () => {
  for (const server of servers.splice(0)) {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("Phase 29 shares media/export/background/desktop metadata across health bootstrap and manifest", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const health = await request(base, "/v1/health");
    const bootstrap = await request(base, "/v1/system/bootstrap");
    const manifest = await request(base, "/v1/manifest");
    assert.equal(health.response.status, 200);
    assert.equal(bootstrap.response.status, 200);
    assert.equal(manifest.response.status, 200);

    const shared = health.body.compatibility;
    assert.deepEqual(bootstrap.body.runtime_compatibility.routes, shared.routes);
    assert.deepEqual(manifest.body.runtime_compatibility.routes, shared.routes);
    assert.deepEqual(bootstrap.body.runtime_compatibility.capabilities, shared.capabilities);
    assert.deepEqual(manifest.body.runtime_compatibility.boundaries, shared.boundaries);
    for (const route of [
      "/v1/jobs",
      "/v1/media/process/jobs|:job_id|events|cancel|resume",
      "/v1/exports/jobs|:job_id|events|cancel|resume",
      "/v1/desktop/capabilities|status|plan",
      "/v1/windows/capabilities|status|plan",
    ]) assert.ok(shared.routes.native.includes(route), `missing native route ${route}`);
    assert.ok(shared.routes.fixture_only.some((route) => route.includes("media/process/jobs")));
    assert.ok(shared.routes.fixture_only.some((route) => route.includes("exports/jobs")));
    assert.ok(shared.routes.sidecar_required.some((route) => route.includes("video")));
    assert.ok(shared.routes.sidecar_required.some((route) => route.includes("desktop|windows execution")));

    assert.equal(shared.complete, false);
    assert.equal(shared.not_complete, true);
    assert.equal(shared.capabilities.background_job_recovery, true);
    assert.equal(shared.capabilities.background_job_sse_replay, true);
    assert.equal(shared.capabilities.background_job_external_transport, false);
    assert.deepEqual(shared.capabilities.native_export_formats, ["csv", "json", "md", "markdown", "html"]);
    assert.deepEqual(shared.capabilities.delegated_export_formats, ["xlsx", "pdf", "pptx", "psd", "deliverable", "brief"]);
    assert.equal(shared.boundaries.media_exports.media_processing, "scoped opaque file_id inspection only");
    assert.equal(shared.boundaries.desktop.plan_only, true);
    assert.equal(shared.boundaries.desktop.executed, false);
    assert.equal(health.body.capabilities.background_jobs, true);
    assert.equal(health.body.capabilities.native_exports, true);
    assert.equal(health.body.capabilities.desktop_execution, false);
    assert.equal(bootstrap.body.safety.no_external_network, true);
    assert.equal(bootstrap.body.safety.sellersprite_browser_enabled, false);
    assert.equal(bootstrap.body.safety.listing_publish_execution_enabled, false);
    assert.equal(runtime.health().compatibility.complete, false);
  } finally {
    runtime.close();
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
});

test("Phase 29 runs native export jobs with durable artifacts, redaction, idempotency and SSE replay", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  const options = { session: "phase29-export" };
  try {
    const body = {
      session_id: "phase29-export",
      idempotency_key: "phase29-export-job",
      payload: {
        format: "json",
        name: "phase29-export",
        rows: [{ sku: "A-1", quantity: 2, token: "export-secret", nested: { password: "hidden" } }],
        columns: ["sku", "quantity", "token", "nested"],
      },
    };
    const created = await request(base, "/v1/exports/jobs", { body, ...options });
    assert.equal(created.response.status, 202);
    assert.equal(created.body.fixture_only, true);
    const run = await waitForExport(base, created.body.run.id, options);
    assert.equal(run.status, "succeeded");
    assert.equal(run.result.fixture_only, true);
    assert.equal(run.result.format, "json");
    assert.match(run.result.artifact.id, /^[0-9a-f-]{36}$/);

    const artifact = await request(base, `/v1/exports/artifacts/${encodeURIComponent(run.result.artifact.id)}`, options);
    assert.equal(artifact.response.status, 200);
    assert.equal(artifact.body.artifact.id, run.result.artifact.id);
    assert.equal(artifact.body.artifact.media_kind, "text");
    const download = await fetch(`${base}/v1/exports/artifacts/${encodeURIComponent(run.result.artifact.id)}/download`, { headers: headers(options) });
    const downloaded = await download.text();
    assert.equal(download.status, 200);
    assert.doesNotMatch(downloaded, /export-secret|hidden/);

    const events = await fetch(`${base}/v1/exports/jobs/${encodeURIComponent(run.id)}/events?from=0`, { headers: headers(options) });
    const eventText = await events.text();
    assert.equal(events.status, 200);
    assert.ok(eventNames(eventText).includes("queued"));
    assert.ok(eventNames(eventText).includes("started"));
    assert.ok(eventNames(eventText).includes("progress"));
    assert.ok(eventNames(eventText).includes("final"));
    assert.doesNotMatch(eventText, /export-secret|hidden/);

    const replay = await request(base, "/v1/exports/jobs", { body, ...options });
    assert.equal(replay.response.status, 202);
    assert.equal(replay.body.replayed, true);
    assert.equal(replay.body.run.id, run.id);

    const foreignJob = await request(base, `/v1/exports/jobs/${encodeURIComponent(run.id)}`, { user: "bob", session: "phase29-export" });
    const foreignArtifact = await request(base, `/v1/exports/artifacts/${encodeURIComponent(run.result.artifact.id)}`, { user: "bob", session: "phase29-export" });
    const wrongSessionArtifact = await request(base, `/v1/exports/artifacts/${encodeURIComponent(run.result.artifact.id)}`, { session: "other-session" });
    assert.equal(foreignJob.response.status, 404);
    assert.equal(foreignArtifact.response.status, 404);
    assert.equal(wrongSessionArtifact.response.status, 404);
  } finally {
    runtime.close();
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
});

test("Phase 29 keeps media processing opaque and verifies durable recovery, cancellation and scope", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory, { jobOptions: { autoStart: false, leaseMs: 1_000 } });
  const options = { session: "phase29-media" };
  try {
    const upload = await request(base, "/v1/media/files", {
      method: "POST",
      ...options,
      body: { filename: "phase29.txt", content: "fixture media\nAuthorization: Bearer media-secret" },
    });
    assert.equal(upload.response.status, 201);
    const fileId = upload.body.file.id;
    const pathAttempt = await request(base, `/v1/media/files/${encodeURIComponent(fileId)}/process`, {
      method: "POST", ...options, body: { path: "/etc/passwd" },
    });
    assert.equal(pathAttempt.response.status, 422);
    assert.equal(pathAttempt.body.error, "opaque_file_id_required");

    const created = await request(base, `/v1/media/files/${encodeURIComponent(fileId)}/process`, {
      method: "POST", ...options, body: { session_id: "phase29-media", idempotency_key: "phase29-media-job" },
    });
    assert.equal(created.response.status, 202);
    const claimed = runtime.jobs.store.claimRun(created.body.run.id, { workerId: "phase29-crashed-worker", leaseMs: 1_000 });
    assert.equal(claimed.state, "claimed");
    const recovered = runtime.jobs.store.recoverStaleRuns({ now: Date.now() + 2_000 });
    assert.equal(recovered[0].status, "orphaned");
    assert.ok(runtime.jobs.store.listEvents(created.body.run.id, { from: 0 }).some((event) => event.event === "recovered"));

    const resumed = await request(base, `/v1/media/process/jobs/${encodeURIComponent(created.body.run.id)}/resume`, { method: "POST", ...options, body: {} });
    assert.equal(resumed.response.status, 200);
    runtime.jobs.start();
    const run = await waitForJob(base, created.body.run.id, options, ["succeeded"]);
    assert.equal(run.result.provenance.source, "node_phase25_file_processing");
    assert.equal(run.result.preview.text.includes("media-secret"), false);

    const cancelledFile = await request(base, "/v1/media/files", {
      method: "POST", ...options, body: { filename: "cancel.txt", content: "cancel fixture" },
    });
    const cancellation = await request(base, `/v1/media/files/${encodeURIComponent(cancelledFile.body.file.id)}/process`, {
      method: "POST", ...options, body: { delay_ms: 600, idempotency_key: "phase29-cancel" },
    });
    const cancelled = await request(base, `/v1/media/process/jobs/${encodeURIComponent(cancellation.body.run.id)}/cancel`, { method: "POST", ...options, body: {} });
    assert.equal(cancelled.response.status, 200);
    const cancelledRun = await waitForJob(base, cancellation.body.run.id, options, ["cancelled"]);
    assert.equal(cancelledRun.status, "cancelled");

    const foreign = await request(base, `/v1/media/process/jobs/${encodeURIComponent(run.id)}`, { session: "other-session" });
    const foreignFile = await request(base, `/v1/media/files/${encodeURIComponent(fileId)}`, { user: "bob", session: "phase29-media" });
    assert.equal(foreign.response.status, 404);
    assert.equal(foreignFile.response.status, 404);
  } finally {
    runtime.close();
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
});

test("Phase 29 keeps delegated export and desktop actions explicit and fail-closed", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const delegated = await request(base, "/v1/exports", {
      body: { format: "pdf", rows: [{ name: "fixture" }] },
    });
    assert.equal(delegated.response.status, 503);
    assert.equal(delegated.body.error, "sidecar_required");

    const capabilities = await request(base, "/v1/desktop/capabilities");
    const status = await request(base, "/v1/windows/status");
    const plan = await request(base, "/v1/desktop/plan", { method: "POST", body: { action: "open_shell", details: { token: "do-not-leak", target: "fixture" } } });
    assert.equal(capabilities.response.status, 200);
    assert.equal(capabilities.body.plan_only, true);
    assert.equal(capabilities.body.executed, false);
    assert.equal(capabilities.body.child_process, false);
    assert.equal(status.response.status, 200);
    assert.equal(status.body.sidecar_required, true);
    assert.equal(plan.response.status, 501);
    assert.equal(plan.body.error, "sidecar_required");
    assert.equal(plan.body.executed, false);
    assert.equal(plan.body.requested.token, "[redacted]");
    assert.doesNotMatch(JSON.stringify(plan.body), /do-not-leak/);
  } finally {
    runtime.close();
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
});
