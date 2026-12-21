import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { access, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase19-process-"));
const mediaPath = fileURLToPath(new URL("./media-exports.mjs", import.meta.url));
const desktopPath = fileURLToPath(new URL("./desktop-compat.mjs", import.meta.url));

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
        reject(new Error(`phase19 child failed code=${code} signal=${signal}: ${stderr}`));
        return;
      }
      try { resolve(JSON.parse(stdout)); } catch (error) {
        reject(new Error(`phase19 child returned invalid JSON: ${stdout} ${error.message}`));
      }
    });
  });
}

try {
  const first = await run(`
    import assert from "node:assert/strict";
    import { MediaExportService } from ${JSON.stringify(mediaPath)};
    const root = process.env.IVYEA_OPS_DATA_DIR;
    const service = new MediaExportService({ dataDir: root });
    const created = service.upload({ owner: "alice@example.test", tenantId: "tenant-a", sessionId: "probe-session", filename: "persisted.json", mimeType: "application/json", bytes: Buffer.from(JSON.stringify({ ok: true, token: "fixture-secret" })) });
    assert.equal(created.file.parse_status, "ready");
    assert.equal(created.file.metadata.source, "upload");
    assert.match(created.file.id, /^[0-9a-f-]{36}$/i);
    service.close();
    console.log(JSON.stringify({ id: created.file.id, filename: created.file.filename, session: created.file.session_id }));
  `);
  assert.match(first.id, /^[0-9a-f-]{36}$/i);

  const second = await run(`
    import assert from "node:assert/strict";
    import { access } from "node:fs/promises";
    import { MediaExportService } from ${JSON.stringify(mediaPath)};
    import { DesktopCompatibilityService } from ${JSON.stringify(desktopPath)};
    const root = process.env.IVYEA_OPS_DATA_DIR;
    const service = new MediaExportService({ dataDir: root });
    const file = service.get(${JSON.stringify(first.id)}, { owner: "alice@example.test", tenantId: "tenant-a", sessionId: "probe-session" });
    assert.equal(file.filename, "persisted.json");
    assert.equal(file.parse_status, "ready");
    assert.throws(() => service.get(${JSON.stringify(first.id)}, { owner: "bob@example.test", tenantId: "tenant-a", sessionId: "probe-session" }), (error) => error.code === "file_not_found");
    const removed = service.cleanup({ owner: "alice@example.test", tenantId: "tenant-a", sessionId: "probe-session", before: Date.now() + 8 * 24 * 60 * 60 * 1000 });
    assert.equal(removed.removed, 1);
    assert.throws(() => service.get(${JSON.stringify(first.id)}, { owner: "alice@example.test", tenantId: "tenant-a", sessionId: "probe-session" }), (error) => error.code === "file_not_found");
    const desktop = new DesktopCompatibilityService();
    const caps = desktop.capabilities();
    const plan = desktop.plan("update", { token: "fixture-secret", path: "/tmp/should-not-run" });
    assert.equal(caps.child_process, false);
    assert.equal(caps.shell, false);
    assert.equal(caps.powershell, false);
    assert.equal(caps.browser, false);
    assert.equal(caps.executed, false);
    assert.equal(plan.requested.token, "[redacted]");
    assert.doesNotMatch(JSON.stringify(plan), /fixture-secret/);
    const marker = root + "/desktop-child-process-marker";
    let markerMissing = true;
    try { await access(marker); markerMissing = false; } catch {}
    assert.equal(markerMissing, true);
    desktop.close();
    service.close();
    console.log(JSON.stringify({ persisted: true, owner_isolation: true, cleanup: removed.removed, desktop_plan_only: plan.plan_only, child_process: caps.child_process, markerMissing }));
  `);
  assert.deepEqual(second, {
    persisted: true,
    owner_isolation: true,
    cleanup: 1,
    desktop_plan_only: true,
    child_process: false,
    markerMissing: true,
  });
  console.log(JSON.stringify({ probe: "phase19-process-probe", passed: true, persistence: true, owner_isolation: true, cleanup: true, desktop_fail_closed: true, child_process: "disabled" }));
} finally {
  await rm(root, { recursive: true, force: true });
}
