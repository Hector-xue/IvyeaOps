import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { access, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase18-process-"));
const terminalPath = fileURLToPath(new URL("./runtime-terminal.mjs", import.meta.url));

function run(source) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ["--input-type=module", "-e", source], {
      cwd: process.cwd(),
      env: { ...process.env, IVYEA_OPS_DATA_DIR: root },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("exit", (code, signal) => {
      if (code !== 0) {
        reject(new Error(`phase18 child failed code=${code} signal=${signal}: ${stderr}`));
        return;
      }
      try { resolve(JSON.parse(stdout)); } catch (error) {
        reject(new Error(`phase18 child returned invalid JSON: ${stdout} ${error.message}`));
      }
    });
  });
}

try {
  const first = await run(`
    import { TerminalService, TerminalStore } from ${JSON.stringify(terminalPath)};
    const root = process.env.IVYEA_OPS_DATA_DIR;
    const service = new TerminalService({ dataDir: root, tickMs: 10 });
    const replay = service.createSession({ id: "phase18-replay", owner: "alice@example.test", tenantId: "tenant-a", command: "fixture.progress", payload: { steps: 2, delay_ms: 2, token: "fixture-secret" } });
    const privateSession = service.createSession({ id: "phase18-private", owner: "bob@example.test", tenantId: "tenant-a", command: "fixture.echo", autoStart: false });
    const deadline = Date.now() + 2_000;
    let currentProcess = service.getProcess(replay.process.id);
    while (Date.now() < deadline && !["succeeded", "failed", "cancelled", "timed_out", "killed", "orphaned"].includes(currentProcess.status)) {
      await new Promise((resolve) => setTimeout(resolve, 10));
      currentProcess = service.getProcess(replay.process.id);
    }
    const events = service.listEvents(replay.session.id);
    assert.equal(currentProcess.status, "succeeded");
    assert.ok(events.some((event) => event.event === "progress"));
    assert.doesNotMatch(JSON.stringify(events), /fixture-secret/);
    const orphanStore = new TerminalStore({ dataDir: root });
    const orphan = orphanStore.createSession({ id: "phase18-orphan", owner: "alice@example.test", tenantId: "tenant-a", command: "fixture.sleep", payload: { ms: 1_000 }, autoStart: false });
    orphanStore.startProcess(orphan.process.id);
    orphanStore.close();
    service.close();
    console.log(JSON.stringify({ replay: replay.session.id, replay_process: replay.process.id, private: privateSession.session.id, replay_status: currentProcess.status, replay_events: events.length, orphan: orphan.process.id }));
  `);
  assert.equal(first.replay_status, "succeeded");
  assert.ok(first.replay_events >= 6);

  const second = await run(`
    import { access } from "node:fs/promises";
    import { TerminalError, TerminalService, TerminalStore, parseCliEvents } from ${JSON.stringify(terminalPath)};
    const root = process.env.IVYEA_OPS_DATA_DIR;
    const store = new TerminalStore({ dataDir: root });
    const service = new TerminalService({ store, autoStart: false, tickMs: 10 });
    const orphan = service.getProcess(${JSON.stringify(first.orphan)});
    const alice = service.listSessions({ owner: "alice@example.test", tenantId: "tenant-a" });
    const bob = service.listSessions({ owner: "bob@example.test", tenantId: "tenant-a" });
    const responseChunks = [];
    const listeners = new Map();
    const response = {
      writableEnded: false,
      writeHead() {},
      write(chunk) { responseChunks.push(Buffer.from(chunk)); return true; },
      end(chunk = "") { if (chunk) this.write(chunk); this.writableEnded = true; listeners.get("close")?.(); },
      once(name, listener) { listeners.set(name, listener); },
    };
    service.subscribe("phase18-replay", response, { from: 2 });
    const sse = Buffer.concat(responseChunks).toString("utf8");
    const cli = parseCliEvents([{ type: "tool", content: { token: "fixture-secret" } }, { type: "permission", content: "Bearer fixture-secret" }]);
    let denied = "";
    try {
      store.createSession({ id: "phase18-denied", owner: "alice@example.test", tenantId: "tenant-a", command: "node -e process.exit(1)" });
    } catch (error) {
      denied = error instanceof TerminalError ? error.code : String(error.code || error.message);
    }
    const marker = root + "/child-process-must-not-exist";
    let markerMissing = true;
    try { await access(marker); markerMissing = false; } catch {}
    service.close();
    store.close();
    console.log(JSON.stringify({
      orphan: orphan?.status,
      orphan_signal: orphan?.signal,
      alice_ids: alice.map((session) => session.id),
      bob_ids: bob.map((session) => session.id),
      sse_connected: sse.includes(": connected"),
      sse_progress: sse.includes("event: progress"),
      sse_exit: sse.includes("event: exit"),
      cli_redacted: !/fixture-secret/.test(JSON.stringify(cli)) && JSON.stringify(cli).includes("Bearer [redacted]"),
      denied,
      markerMissing,
    }));
  `);
  assert.equal(second.orphan, "orphaned");
  assert.equal(second.orphan_signal, "SIGKILL");
  assert.ok(second.alice_ids.includes("phase18-replay"));
  assert.ok(!second.alice_ids.includes("phase18-private"));
  assert.deepEqual(second.bob_ids, ["phase18-private"]);
  assert.equal(second.sse_connected, true);
  assert.equal(second.sse_progress, true);
  assert.equal(second.sse_exit, true);
  assert.equal(second.cli_redacted, true);
  assert.equal(second.denied, "command_not_allowed");
  assert.equal(second.markerMissing, true);
  console.log(JSON.stringify({
    probe: "phase18-process-probe",
    passed: true,
    orphan: second.orphan,
    sse: { connected: second.sse_connected, progress: second.sse_progress, exit: second.sse_exit },
    owner_isolation: true,
    cli_redaction: second.cli_redacted,
    child_process: "disabled",
  }));
} finally {
  await rm(root, { recursive: true, force: true });
}
