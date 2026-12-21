import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createBackup, inspectBackup, restoreBackup } from "./backup.mjs";
import { saveSettings } from "./config.mjs";
import {
  SETTINGS_EFFECTS_LOCK_FILENAME,
  SettingsEffectService,
} from "./settings-side-effects.mjs";

const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase12-probe-"));
try {
  const dataDir = join(root, "data");
  const backupDir = join(root, "backups");
  let applied = 0;
  let rolledBack = 0;
  const service = new SettingsEffectService({
    dataDir,
    adapters: {
      "ivyea_agent.sync_model": {
        apply() { applied += 1; },
        rollback() { rolledBack += 1; },
      },
    },
  });
  const completed = await service.planAndApply({
    settings: { ivyea_agent_model: "probe" },
    actions: ["ivyea_agent.sync_model"],
    owner: "probe",
    idempotencyKey: "probe-1",
  });
  assert.equal(completed.status, "completed");
  assert.equal(applied, 1);
  const rolled = await service.rollback({ planId: completed.plan_id, owner: "probe" });
  assert.equal(rolled.status, "rolled_back");
  assert.equal(rolledBack, 1);
  service.close();

  const sidecar = new SettingsEffectService({ dataDir });
  const delegated = await sidecar.planAndApply({ settings: { sif_key: "probe-secret" }, owner: "probe", idempotencyKey: "probe-sidecar" });
  assert.equal(delegated.status, "sidecar_required");
  assert.equal(JSON.stringify(delegated).includes("probe-secret"), false);
  sidecar.close();

  saveSettings({ setup_done: true, alert_webhook: "probe-secret" }, { dataDir });
  const backup = createBackup({ dataDir, backupDir, passphrase: "probe-pass" });
  assert.equal(inspectBackup(backup.path).ok, true);
  assert.equal((await readFile(backup.path)).includes(Buffer.from("probe-secret")), false);
  const restored = restoreBackup({ path: backup.path, dataDir, backupDir, passphrase: "probe-pass", dryRun: false, confirm: true });
  assert.equal(restored.ok, true);

  await writeFile(join(dataDir, SETTINGS_EFFECTS_LOCK_FILENAME), "busy", { mode: 0o600 });
  const locked = new SettingsEffectService({ dataDir });
  assert.throws(() => locked.plan({ settings: { sif_key: "x" }, owner: "probe" }), (error) => error.code === "settings_effects_busy");
  locked.close();
  await rm(join(dataDir, SETTINGS_EFFECTS_LOCK_FILENAME), { force: true });
  console.log("phase12-process-probe: ok");
} finally {
  await rm(root, { recursive: true, force: true });
}
