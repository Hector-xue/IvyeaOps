import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { RuntimeService } from "./runtime.mjs";
import { RuntimeStore } from "./runtime-store.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const SESSION_ID = "process-probe-session";
const PARENT_TASK_ID = "process-probe-parent";
const CHECKPOINT_TASK_ID = "process-probe-expired";

function fixtureProvider() {
  return {
    health: () => ({
      provider: "fixture",
      configured: true,
      available: true,
      model: "fixture-chat",
      capabilities: { chat: true, stream: true },
    }),
    async complete({ messages }) {
      assert.equal(messages.at(-1)?.role, "user");
      return { text: "recovered by fixture" };
    },
  };
}

function child(mode, dataDir) {
  return new Promise((resolve, reject) => {
    const childProcess = spawn(processExec(), [SCRIPT, mode, dataDir], {
      cwd: process.cwd(),
      env: { ...process.env, IVYEA_OPS_DATA_DIR: dataDir, IVYEA_AGENT_EXTERNAL_ENABLED: "0" },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    childProcess.stdout.on("data", (chunk) => { stdout += chunk; });
    childProcess.stderr.on("data", (chunk) => { stderr += chunk; });
    childProcess.once("error", reject);
    childProcess.once("exit", (code, signal) => {
      if (code !== 0) {
        reject(new Error(`${mode} child failed (${code ?? signal}): ${stderr || stdout}`));
        return;
      }
      resolve({ stdout, stderr });
    });
  });
}

function processExec() {
  return process.execPath;
}

async function seed(dataDir) {
  const store = new RuntimeStore({ dataDir });
  const session = store.createSession({
    id: SESSION_ID,
    owner: "admin",
    provider: "fixture",
    model: "fixture-chat",
  });
  const user = store.addMessage(session.id, {
    role: "user",
    content: "recover after an abnormal exit",
    metadata: { task_id: PARENT_TASK_ID, turn_id: "probe-turn" },
  });
  const checkpoint = store.createCheckpoint(session.id, {
    seq: user.seq,
    version: 2,
    expiresAt: Date.now() + 60_000,
    state: { source: "seed-process" },
  });
  const task = store.createTask({
    id: PARENT_TASK_ID,
    sessionId: session.id,
    owner: "admin",
    request: { session_id: session.id, message: "recover after an abnormal exit", persist: true },
    turnId: "probe-turn",
    checkpointId: checkpoint.id,
  });
  assert.equal(store.claimTask(task.id, { processId: "seed-process", leaseMs: 60_000 }).state, "claimed");
  store.appendEvent({ sessionId: session.id, taskId: task.id, event: "start", data: { process: "seed" } });
  store.appendEvent({ sessionId: session.id, taskId: task.id, event: "token", data: { text: "partial" } });
  store.updateTask(task.id, { lease_expires_at: Date.now() - 1 });
  process.stdout.write(`${JSON.stringify({ session_id: session.id, task_id: task.id, checkpoint_id: checkpoint.id })}\n`);
  // Deliberately skip close: the parent treats this as an abnormal process exit.
  process.exit(0);
}

async function recover(dataDir) {
  const store = new RuntimeStore({ dataDir });
  const before = store.getTask(PARENT_TASK_ID);
  assert.equal(before.status, "running");
  assert.equal(before.lease_expired, true);
  assert.equal(store.listEvents(SESSION_ID, { taskId: PARENT_TASK_ID }).some((event) => event.event === "final"), false);

  const runtime = new RuntimeService({ dataDir, store, provider: fixtureProvider(), leaseMs: 10_000 });
  const principal = { id: "admin", email: "admin", role: "admin", permissions: [] };
  let recoveredTaskId = "";
  try {
    const recovery = store.recoverTask(PARENT_TASK_ID, {
      processId: runtime.processId,
      owner: "admin",
      leaseMs: 10_000,
    });
    assert.equal(recovery.state, "recovered");
    recoveredTaskId = recovery.task.id;
    assert.equal(recovery.task.parent_task_id, PARENT_TASK_ID);
    assert.equal(store.recoverTask(PARENT_TASK_ID, { processId: "duplicate-process", owner: "admin" }).state, "duplicate");

    const started = runtime._startRecoveredTurn({
      task: recovery.task,
      session: store.getSession(SESSION_ID),
      principal,
      stream: false,
    });
    const result = await started.promise;
    assert.equal(result.ok, true);
    assert.equal(store.getTask(recovery.task.id).status, "completed");
    assert.deepEqual(store.listMessages(SESSION_ID).map((message) => message.role), ["user", "assistant"]);
    const recoveredEvents = store.listEvents(SESSION_ID, { taskId: recovery.task.id });
    assert.ok(recoveredEvents.some((event) => event.event === "final"));
    assert.equal(recoveredEvents.some((event) => event.event === "error" || event.event === "cancelled"), false);
    assert.equal(store.listEvents(SESSION_ID, { taskId: PARENT_TASK_ID }).some((event) => event.event === "final"), false);

    const expiredCheckpoint = store.createCheckpoint(SESSION_ID, {
      seq: 1,
      expiresAt: Date.now() - 1,
      state: { source: "expired" },
    });
    const expiredTask = store.createTask({
      id: CHECKPOINT_TASK_ID,
      sessionId: SESSION_ID,
      owner: "admin",
      request: { session_id: SESSION_ID, message: "expired checkpoint", persist: true },
      turnId: "expired-turn",
      checkpointId: expiredCheckpoint.id,
    });
    store.updateTask(expiredTask.id, {
      status: "running",
      process_id: "dead-process",
      lease_expires_at: Date.now() - 1,
      recovery_state: "claimed",
    });
    assert.equal(store.recoverTask(expiredTask.id, { processId: runtime.processId, owner: "admin" }).state, "checkpoint_expired");
    assert.equal(store.getTask(expiredTask.id).status, "restart_failed");
  } finally {
    runtime.close();
  }

  const storeA = new RuntimeStore({ dataDir });
  const storeB = new RuntimeStore({ dataDir });
  try {
    assert.equal(storeA.getTask(recoveredTaskId).status, "completed");
    const concurrentA = storeA.createTask({
      id: "process-probe-concurrent-a",
      sessionId: SESSION_ID,
      owner: "admin",
      request: { session_id: SESSION_ID, message: "concurrent a", persist: true },
    });
    const concurrentB = storeA.createTask({
      id: "process-probe-concurrent-b",
      sessionId: SESSION_ID,
      owner: "admin",
      request: { session_id: SESSION_ID, message: "concurrent b", persist: true },
    });
    storeA.updateTask(concurrentA.id, { status: "running", process_id: "dead-a", lease_expires_at: Date.now() - 1, recovery_state: "claimed" });
    storeA.updateTask(concurrentB.id, { status: "running", process_id: "dead-b", lease_expires_at: Date.now() - 1, recovery_state: "claimed" });
    const first = storeA.recoverTask(concurrentA.id, { processId: "recover-a", owner: "admin" });
    const second = storeB.recoverTask(concurrentB.id, { processId: "recover-b", owner: "admin" });
    assert.equal(first.state, "recovered");
    assert.equal(second.state, "session_busy");
  } finally {
    storeA.close();
    storeB.close();
  }
  process.stdout.write(`${JSON.stringify({ ok: true, session_id: SESSION_ID, recovery: "completed", expired_checkpoint: "rejected", concurrent_recovery: "serialized" })}\n`);
}

async function main() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-runtime-process-probe-"));
  try {
    const seeded = await child("seed", dataDir);
    assert.match(seeded.stdout, /process-probe-parent/);
    const recovered = await child("recover", dataDir);
    assert.match(recovered.stdout, /\"ok\":true/);
    process.stdout.write(`runtime-process-probe: passed\n${recovered.stdout}`);
  } finally {
    await rm(dataDir, { recursive: true, force: true });
  }
}

const mode = process.argv[2] || "";
if (mode === "seed") await seed(process.argv[3]);
else if (mode === "recover") await recover(process.argv[3]);
else await main();
