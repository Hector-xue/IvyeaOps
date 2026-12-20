import assert from "node:assert/strict";
import { createServer as createHttpServer } from "node:http";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";

import {
  BackgroundJobService,
  BackgroundJobStore,
  TERMINAL_JOB_STATUSES,
  nextCronFire,
  parseCron,
} from "./runtime-jobs.mjs";
import { RuntimeService } from "./runtime.mjs";

const directories = [];

async function dataDir(prefix = "ivyea-ops-phase17-") {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  directories.push(directory);
  return directory;
}

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(read, predicate = (value) => Boolean(value), timeoutMs = 5_000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const value = await read();
    if (await predicate(value)) return value;
    await wait(10);
  }
  throw new Error(`phase17 wait timed out after ${timeoutMs}ms`);
}

function responseHarness() {
  const chunks = [];
  const listeners = new Map();
  return {
    chunks,
    statusCode: 0,
    headers: {},
    writableEnded: false,
    destroyed: false,
    writeHead(status, headers = {}) { this.statusCode = status; this.headers = headers; },
    setHeader(name, value) { this.headers[name] = value; },
    write(chunk) { chunks.push(Buffer.from(chunk)); return true; },
    end(chunk = "") { if (chunk) this.write(chunk); this.writableEnded = true; listeners.get("close")?.(); },
    once(name, listener) { listeners.set(name, listener); },
    body() { return Buffer.concat(chunks).toString("utf8"); },
  };
}

function fixtureProvider() {
  return {
    health() {
      return {
        provider: "fixture",
        configured: false,
        available: false,
        capabilities: { chat: true, stream: true },
      };
    },
  };
}

function fixtureAuth() {
  return {
    principal(request) {
      const user = String(request.headers["x-phase17-user"] || "alice");
      const role = String(request.headers["x-phase17-role"] || "user");
      return { id: user, email: `${user}@example.test`, role, tenant_id: String(request.headers["x-phase17-tenant"] || "tenant-a") };
    },
    ensureOrigin() {},
  };
}

async function listen(server) {
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const address = server.address();
  return `http://127.0.0.1:${address.port}`;
}

async function jsonRequest(base, path, options = {}) {
  const headers = { ...(options.body === undefined ? {} : { "content-type": "application/json" }), ...(options.headers || {}) };
  const response = await fetch(`${base}${path}`, {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const body = await response.json();
  return { response, body };
}

async function runtimeServer(directory, jobOptions = {}) {
  const authService = fixtureAuth();
  const runtime = new RuntimeService({
    dataDir: directory,
    authService,
    provider: fixtureProvider(),
    jobOptions: { autoStart: true, tickMs: 10, ...jobOptions },
  });
  const server = createHttpServer(async (request, response) => {
    const pathname = new URL(request.url || "/", "http://phase17.local").pathname;
    try {
      if (!(await runtime.handle(request, response, pathname))) {
        response.writeHead(404);
        response.end();
      }
    } catch (error) {
      if (!response.headersSent) {
        response.writeHead(error.status || 500, { "content-type": "application/json" });
        response.end(JSON.stringify({ error: error.code || "test_runtime_error", detail: error.detail || error.message }));
      } else response.destroy(error);
    }
  });
  const base = await listen(server);
  return { runtime, server, base };
}

afterEach(async () => {
  for (const directory of directories.splice(0)) await rm(directory, { recursive: true, force: true });
});

test("persists runs, replays idempotency, enforces leases and recovers stale workers", async () => {
  const directory = await dataDir();
  let now = 1_700_000_000_000;
  const first = new BackgroundJobStore({ dataDir: directory, clock: () => now });
  const definition = first.createDefinition({
    owner: "alice@example.test",
    tenantId: "tenant-a",
    kind: "fixture.echo",
    trigger: { type: "manual" },
    maxAttempts: 2,
    retriable: true,
  });
  const created = first.createRun({
    definitionId: definition.id,
    owner: "alice@example.test",
    tenantId: "tenant-a",
    kind: "fixture.echo",
    payload: { value: "durable" },
    idempotencyKey: "phase17-idempotent",
    maxAttempts: 2,
    retriable: true,
  });
  const replay = first.createRun({
    definitionId: definition.id,
    owner: "alice@example.test",
    tenantId: "tenant-a",
    kind: "fixture.echo",
    payload: { value: "durable" },
    idempotencyKey: "phase17-idempotent",
    maxAttempts: 2,
    retriable: true,
  });
  assert.equal(replay.replayed, true);
  assert.equal(replay.run.id, created.run.id);
  assert.throws(() => first.createRun({
    owner: "alice@example.test", tenantId: "tenant-a", kind: "fixture.echo", payload: { value: "different" }, idempotencyKey: "phase17-idempotent",
  }), (error) => error.code === "idempotency_conflict");

  const claimed = first.claimRun(created.run.id, { workerId: "worker-one", leaseMs: 1_000 });
  assert.equal(claimed.state, "claimed");
  assert.equal(first.claimRun(created.run.id, { workerId: "worker-two" }).state, "not_ready");
  first.close();

  now += 2_000;
  const reopened = new BackgroundJobStore({ dataDir: directory, clock: () => now });
  const recovered = reopened.recoverStaleRuns({ now });
  assert.equal(recovered.length, 1);
  assert.equal(recovered[0].status, "queued");
  assert.equal(reopened.getRun(created.run.id).attempt, 1);
  assert.ok(reopened.listEvents(created.run.id).some((event) => event.event === "recovered"));
  reopened.close();
});

test("handles retry, timeout, cancellation, progress SSE replay, redaction and delegation", async () => {
  const directory = await dataDir();
  const service = new BackgroundJobService({ dataDir: directory, tickMs: 10, maxConcurrent: 2 });
  try {
    const progress = service.createRun({ kind: "fixture.progress", payload: { steps: 3, delay_ms: 2 } });
    const done = await waitFor(() => service.getRun(progress.run.id), (run) => run && TERMINAL_JOB_STATUSES.has(run.status));
    assert.equal(done.status, "succeeded");
    assert.equal(done.progress, 100);
    assert.ok(service.listEvents(done.id).some((event) => event.event === "progress"));

    const response = responseHarness();
    assert.equal(service.subscribe(done.id, response), true);
    assert.equal(response.statusCode, 200);
    assert.match(response.body(), /event: queued/);
    assert.match(response.body(), /event: progress/);
    assert.match(response.body(), /event: final/);
    assert.equal(response.writableEnded, true);

    const redacted = service.createRun({ kind: "fixture.redact" });
    const redactedRun = await waitFor(() => service.getRun(redacted.run.id), (run) => run && TERMINAL_JOB_STATUSES.has(run.status));
    assert.equal(redactedRun.status, "succeeded");
    assert.doesNotMatch(JSON.stringify(redactedRun), /fixture-secret|fixture-password|Bearer/);

    const delegated = service.createRun({ kind: "amazon.orders", payload: { asin: "B000FIXTURE" } });
    const delegatedRun = await waitFor(() => service.getRun(delegated.run.id), (run) => run && TERMINAL_JOB_STATUSES.has(run.status));
    assert.equal(delegatedRun.status, "delegated");
    assert.equal(delegatedRun.result.error, "sidecar_required");
    assert.equal(delegatedRun.result.provenance.sidecar_required, true);

    const seller = service.createRun({ kind: "sellersprite.evidence.query" });
    const sellerRun = await waitFor(() => service.getRun(seller.run.id), (run) => run && TERMINAL_JOB_STATUSES.has(run.status));
    assert.equal(sellerRun.status, "delegated");
    assert.equal(sellerRun.result.sellersprite_browser_enabled, false);
    assert.equal(sellerRun.result.credential_access, false);
    assert.equal(sellerRun.result.api_proxy, false);

    const publish = service.createRun({ kind: "listing.publish", payload: { product: "fixture" } });
    const publishRun = await waitFor(() => service.getRun(publish.run.id), (run) => run && TERMINAL_JOB_STATUSES.has(run.status));
    assert.equal(publishRun.status, "delegated");
    assert.equal(publishRun.result.execution_enabled, false);
    assert.equal(publishRun.result.candidate_only_preview, true);

    let attempts = 0;
    service.registerAdapter("fixture.counted-fail", async () => {
      attempts += 1;
      const error = new Error("transient fixture failure");
      error.retriable = true;
      throw error;
    }, { fixture: true });
    const retried = service.createRun({ kind: "fixture.counted-fail", retriable: true, maxAttempts: 2, retryBackoffMs: 10 });
    const retriedRun = await waitFor(() => service.getRun(retried.run.id), (run) => run && run.status === "failed", 3_000);
    assert.equal(retriedRun.attempt, 2);
    assert.equal(attempts, 2);

    const timedOut = service.createRun({ kind: "fixture.sleep", payload: { ms: 300 }, timeoutMs: 50 });
    const timedOutRun = await waitFor(() => service.getRun(timedOut.run.id), (run) => run && TERMINAL_JOB_STATUSES.has(run.status));
    assert.equal(timedOutRun.status, "timed_out");

    const cancelled = service.createRun({ kind: "fixture.sleep", payload: { ms: 300 } });
    await waitFor(() => service.getRun(cancelled.run.id), (run) => run?.status === "running");
    service.cancelRun(cancelled.run.id, "test_cancel");
    const cancelledRun = await waitFor(() => service.getRun(cancelled.run.id), (run) => run && run.status === "cancelled");
    assert.equal(cancelledRun.status, "cancelled");
    assert.ok(service.listEvents(cancelledRun.id).some((event) => event.event === "cancelled"));
  } finally {
    await service.stop();
    service.close();
  }
});

test("supports interval and cron automation lifecycle, pause/resume, misfire and concurrency policy", async () => {
  const directory = await dataDir();
  let now = 1_700_000_000_000;
  const service = new BackgroundJobService({ dataDir: directory, clock: () => now, autoStart: false, tickMs: 10, maxConcurrent: 1 });
  try {
    assert.equal(parseCron("*/5 * * * *").length, 5);
    assert.ok(nextCronFire("*/5 * * * *", now) > now);
    const definition = service.createDefinition({ owner: "alice", kind: "fixture.echo", payload: { source: "interval" }, trigger: { type: "interval", every_ms: 100 }, concurrencyPolicy: "queue", maxConcurrent: 1 });
    assert.equal(definition.next_run_at, now + 100);
    assert.equal(service.pauseAutomation(definition.id).status, "paused");
    now += 100;
    await service._tick();
    assert.equal(service.listRuns({ definitionId: definition.id }).length, 0);
    assert.equal(service.resumeAutomation(definition.id).status, "enabled");
    now += 100;
    await service._tick();
    assert.equal(service.listRuns({ definitionId: definition.id }).length, 1);
    await waitFor(() => service.getRun(service.listRuns({ definitionId: definition.id })[0]?.id), (run) => run && run.status === "succeeded");

    const skip = service.createDefinition({ owner: "alice", kind: "fixture.echo", trigger: { type: "cron", cron: "* * * * *", misfire_policy: "skip" } });
    now = skip.next_run_at;
    await service._tick();
    const skipped = service.listRuns({ definitionId: skip.id });
    assert.equal(skipped.length, 1);
    assert.equal(skipped[0].status, "skipped");
    assert.ok(service.listEvents(skipped[0].id).some((event) => event.data.reason === "misfire_skip"));

    const concurrent = service.createDefinition({ owner: "alice", kind: "fixture.echo", trigger: { type: "manual" }, concurrencyPolicy: "queue", maxConcurrent: 1 });
    const first = service.createRun({ definitionId: concurrent.id, payload: { n: 1 } });
    const second = service.createRun({ definitionId: concurrent.id, payload: { n: 2 } });
    const firstClaim = service.store.claimRun(first.run.id, { workerId: "manual-worker" });
    assert.equal(firstClaim.state, "claimed");
    assert.equal(service.store.claimRun(second.run.id, { workerId: "other-worker" }).state, "definition_busy");
  } finally {
    service.close();
  }
});

test("exposes HTTP jobs and automation routes with owner isolation and report delegation", async () => {
  const directory = await dataDir();
  const { runtime, server, base } = await runtimeServer(directory);
  try {
    const created = await jsonRequest(base, "/v1/jobs", {
      method: "POST",
      headers: { "x-phase17-user": "alice", "x-phase17-tenant": "tenant-a", "idempotency-key": "http-idempotent" },
      body: { kind: "fixture.echo", payload: { value: "http" } },
    });
    assert.equal(created.response.status, 202);
    assert.equal(created.body.run.owner, "alice@example.test");
    const replay = await jsonRequest(base, "/v1/jobs", {
      method: "POST",
      headers: { "x-phase17-user": "alice", "x-phase17-tenant": "tenant-a", "idempotency-key": "http-idempotent" },
      body: { kind: "fixture.echo", payload: { value: "http" } },
    });
    assert.equal(replay.body.replayed, true);
    assert.equal(replay.body.run.id, created.body.run.id);

    const foreign = await jsonRequest(base, `/v1/jobs/${created.body.run.id}`, { headers: { "x-phase17-user": "bob", "x-phase17-tenant": "tenant-a" } });
    assert.equal(foreign.response.status, 404);
    assert.equal(foreign.body.error, "job_not_found");
    const own = await waitFor(async () => (await jsonRequest(base, `/v1/jobs/${created.body.run.id}`, { headers: { "x-phase17-user": "alice", "x-phase17-tenant": "tenant-a" } })).body, (body) => body?.run?.status === "succeeded");
    assert.equal(own.run.result.echo.value, "http");

    const automation = await jsonRequest(base, "/v1/automations", {
      method: "POST",
      headers: { "x-phase17-user": "alice", "x-phase17-tenant": "tenant-a" },
      body: { name: "fixture schedule", kind: "fixture.echo", trigger: { type: "interval", every_ms: 60_000 }, payload: { from: "automation" } },
    });
    assert.equal(automation.response.status, 201);
    const triggered = await jsonRequest(base, `/v1/automations/${automation.body.automation.id}/run`, {
      method: "POST",
      headers: { "x-phase17-user": "alice", "x-phase17-tenant": "tenant-a" },
      body: {},
    });
    assert.equal(triggered.response.status, 202);
    assert.equal(triggered.body.run.definition_id, automation.body.automation.id);
    const paused = await jsonRequest(base, `/v1/automations/${automation.body.automation.id}/pause`, {
      method: "POST", headers: { "x-phase17-user": "alice", "x-phase17-tenant": "tenant-a" }, body: {},
    });
    assert.equal(paused.body.automation.status, "paused");
    const foreignAutomation = await jsonRequest(base, `/v1/automations/${automation.body.automation.id}`, { headers: { "x-phase17-user": "bob", "x-phase17-tenant": "tenant-a" } });
    assert.equal(foreignAutomation.response.status, 404);

    const report = await jsonRequest(base, "/v1/reports", {
      method: "POST",
      headers: { "x-phase17-user": "alice", "x-phase17-tenant": "tenant-a" },
      body: { kind: "weekly", params: { asin: "B000FIXTURE" } },
    });
    assert.equal(report.response.status, 202);
    assert.equal(report.body.delegation.status, "sidecar_required");
    const delegated = await waitFor(() => runtime.jobs.getRun(report.body.run.id), (run) => run && run.status === "delegated");
    assert.equal(delegated.result.error, "sidecar_required");
  } finally {
    await new Promise((resolve) => server.close(resolve));
    runtime.close();
  }
});
