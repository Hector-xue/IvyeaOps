import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { access, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase17-process-"));
const jobsPath = fileURLToPath(new URL("./runtime-jobs.mjs", import.meta.url));
const now = 1_700_000_000_000;

function run(source, probeNow) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ["--input-type=module", "-e", source], {
      cwd: process.cwd(),
      env: { ...process.env, IVYEA_OPS_DATA_DIR: root, IVYEA_PHASE17_NOW: String(probeNow) },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("exit", (code, signal) => {
      if (code !== 0) {
        reject(new Error(`phase17 child failed code=${code} signal=${signal}: ${stderr}`));
        return;
      }
      try { resolve(JSON.parse(stdout)); } catch (error) { reject(new Error(`phase17 child returned invalid JSON: ${stdout} ${error.message}`)); }
    });
  });
}

try {
  const first = await run(`
    import { BackgroundJobStore } from ${JSON.stringify(jobsPath)};
    const now = Number(process.env.IVYEA_PHASE17_NOW);
    const store = new BackgroundJobStore({ dataDir: process.env.IVYEA_OPS_DATA_DIR, clock: () => now });
    const stale = store.createRun({ id: "phase17-stale", owner: "probe@example.test", tenantId: "tenant-a", kind: "fixture.echo", payload: { value: "stale" }, maxAttempts: 2, retriable: true });
    const claim = store.claimRun(stale.run.id, { workerId: "worker-one", leaseMs: 1_000 });
    const replay = store.createRun({ id: "phase17-replay", owner: "probe@example.test", tenantId: "tenant-a", kind: "fixture.echo", payload: { value: "replay" } });
    store.claimRun(replay.run.id, { workerId: "worker-one", leaseMs: 1_000 });
    store.progressRun(replay.run.id, 55, "persisted progress");
    store.finishRun(replay.run.id, { result: { value: "persisted" } });
    console.log(JSON.stringify({ stale: stale.run.id, claim: claim.state, replay: replay.run.id, events: store.listEvents(replay.run.id).length }));
    store.close();
  `, now);
  assert.equal(first.claim, "claimed");
  assert.equal(first.events, 4);

  const second = await run(`
    import { BackgroundJobService, BackgroundJobStore } from ${JSON.stringify(jobsPath)};
    const now = Number(process.env.IVYEA_PHASE17_NOW);
    const store = new BackgroundJobStore({ dataDir: process.env.IVYEA_OPS_DATA_DIR, clock: () => now });
    const beforeExpiry = store.claimRun("phase17-stale", { workerId: "worker-two", leaseMs: 1_000 });
    const recovered = store.recoverStaleRuns({ now: now + 2_000 });
    const stale = store.getRun("phase17-stale");
    const replay = store.getRun("phase17-replay");
    const replayEvents = store.listEvents("phase17-replay");
    store.close();
    const maliciousStore = new BackgroundJobStore({ dataDir: process.env.IVYEA_OPS_DATA_DIR, filename: "phase17-malicious.sqlite3", clock: () => now + 3_000 });
    const service = new BackgroundJobService({ store: maliciousStore, clock: () => now + 3_000, autoStart: true, tickMs: 10 });
    const malicious = service.createRun({ kind: "node.child_process", payload: { marker: process.env.IVYEA_OPS_DATA_DIR + "/must-not-exist" } });
    let maliciousRun = service.getRun(malicious.run.id);
    const started = Date.now();
    while (Date.now() - started < 2_000 && !["failed", "succeeded", "delegated", "cancelled", "timed_out"].includes(maliciousRun.status)) {
      await new Promise((resolve) => setTimeout(resolve, 10));
      maliciousRun = service.getRun(malicious.run.id);
    }
    const markerMissing = await import("node:fs/promises").then(({ access }) => access(process.env.IVYEA_OPS_DATA_DIR + "/must-not-exist").then(() => false).catch(() => true));
    service.close();
    console.log(JSON.stringify({ beforeExpiry: beforeExpiry.state, recovered: recovered.map((item) => item.status), stale: stale.status, replay: replay.status, replayEvents: replayEvents.map((event) => event.event), malicious: maliciousRun.status, markerMissing }));
  `, now + 1);
  assert.equal(second.beforeExpiry, "not_ready");
  assert.deepEqual(second.recovered, ["queued"]);
  assert.equal(second.stale, "queued");
  assert.equal(second.replay, "succeeded");
  assert.deepEqual(second.replayEvents, ["queued", "started", "progress", "final"]);
  assert.equal(second.malicious, "failed");
  assert.equal(second.markerMissing, true);

  const third = await run(`
    import { BackgroundJobStore } from ${JSON.stringify(jobsPath)};
    const store = new BackgroundJobStore({ dataDir: process.env.IVYEA_OPS_DATA_DIR, clock: () => Number(process.env.IVYEA_PHASE17_NOW) });
    const stale = store.getRun("phase17-stale");
    const replay = store.getRun("phase17-replay");
    console.log(JSON.stringify({ stale: stale.status, replay: replay.status, durableEvents: store.listEvents("phase17-replay").length, schema: store._database().prepare("PRAGMA user_version").get().user_version }));
    store.close();
  `, now + 3_100);
  assert.equal(third.stale, "queued");
  assert.equal(third.replay, "succeeded");
  assert.equal(third.durableEvents, 4);
  assert.equal(third.schema, 1);
  console.log(JSON.stringify({ probe: "phase17-process-probe", passed: true, recovery: second.recovered, replayEvents: second.replayEvents, malicious: second.malicious, child_process: "disabled" }));
} finally {
  await rm(root, { recursive: true, force: true });
}
