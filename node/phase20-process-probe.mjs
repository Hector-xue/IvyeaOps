import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { DatabaseSync } from "node:sqlite";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { SETTINGS_EFFECTS_DB_FILENAME, SETTINGS_EFFECTS_SCHEMA_VERSION } from "./settings-side-effects.mjs";

const dataDir = mkdtempSync(join(tmpdir(), "ivyea-ops-phase20-process-"));
const moduleUrl = new URL("./settings-side-effects.mjs", import.meta.url).href;
const run = (script) => JSON.parse(execFileSync(process.execPath, ["--input-type=module", "-e", script], {
  env: { ...process.env, IVYEA_OPS_DATA_DIR: dataDir },
  encoding: "utf8",
}));

try {
  const legacy = new DatabaseSync(join(dataDir, SETTINGS_EFFECTS_DB_FILENAME));
  legacy.exec(`
    CREATE TABLE settings_effect_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE settings_effect_plans (
      id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL DEFAULT '', request_hash TEXT NOT NULL,
      owner TEXT NOT NULL DEFAULT '', base_version INTEGER NOT NULL, target_version INTEGER NOT NULL,
      source TEXT NOT NULL, status TEXT NOT NULL, actions_json TEXT NOT NULL,
      events_json TEXT NOT NULL DEFAULT '[]', created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
    );
    INSERT INTO settings_effect_meta VALUES ('schema_version', '1');
    INSERT INTO settings_effect_meta VALUES ('settings_version', '0');
    PRAGMA user_version = 1;
  `);
  legacy.close();

  const first = run(`
    import { SettingsEffectService } from ${JSON.stringify(moduleUrl)};
    const service = new SettingsEffectService({
      dataDir: process.env.IVYEA_OPS_DATA_DIR,
      adapters: {
        "data_sources.sync_relay": { apply() { return { ok: true }; }, rollback() {} },
        "ivyea_agent.sync_model": { apply() { return { ok: true }; }, rollback() {} },
      },
    });
    const plan = service.plan({
      settings: { ivyea_agent_model: "phase20", ivyea_agent_api_key: "process-secret", custom_data_sources: "[]" },
      actions: ["ivyea_agent.sync_model", "data_sources.sync_relay"],
      owner: "admin", idempotencyKey: "phase20-process-idem",
    });
    const applied = await service.apply({ planId: plan.plan_id, owner: "admin" });
    console.log(JSON.stringify({ plan_id: plan.plan_id, status: applied.status, relay: applied.actions.find((item) => item.action === "data_sources.sync_relay")?.status, capabilities: service.capabilities() }));
    service.close();
  `);
  assert.equal(first.status, "completed");
  assert.equal(first.relay, "completed");
  assert.equal(first.capabilities.real_side_effects, false);
  assert.equal(first.capabilities.default_boundary, "fastapi_sidecar");

  const second = run(`
    import { SettingsEffectService } from ${JSON.stringify(moduleUrl)};
    const service = new SettingsEffectService({ dataDir: process.env.IVYEA_OPS_DATA_DIR });
    const replay = service.plan({
      settings: { ivyea_agent_model: "phase20", ivyea_agent_api_key: "process-secret", custom_data_sources: "[]" },
      actions: ["ivyea_agent.sync_model", "data_sources.sync_relay"],
      owner: "admin", idempotencyKey: "phase20-process-idem",
    });
    const status = service.status({ planId: replay.plan_id, owner: "admin" });
    let owner_isolated = false;
    try { service.status({ planId: replay.plan_id, owner: "other@example.com" }); } catch (error) { owner_isolated = error.code === "plan_not_found"; }
    console.log(JSON.stringify({ same_plan: replay.plan_id === ${JSON.stringify(first.plan_id)}, replayed_status: status.status, owner_isolated, schema_version: service.capabilities().schema_version }));
    service.close();
  `);
  assert.equal(second.same_plan, true);
  assert.equal(second.replayed_status, "completed");
  assert.equal(second.owner_isolated, true);
  assert.equal(second.schema_version, SETTINGS_EFFECTS_SCHEMA_VERSION);

  const db = new DatabaseSync(join(dataDir, SETTINGS_EFFECTS_DB_FILENAME));
  assert.equal(Number(db.prepare("PRAGMA user_version").get().user_version), SETTINGS_EFFECTS_SCHEMA_VERSION);
  const context = String(db.prepare("SELECT settings_json FROM settings_effect_plans WHERE id=?").get(first.plan_id).settings_json);
  assert.doesNotMatch(context, /process-secret/);
  assert.match(context, /\[redacted\]/);
  db.close();
  const files = readFileSync(join(dataDir, SETTINGS_EFFECTS_DB_FILENAME));
  assert.ok(files.length > 0);
  console.log(JSON.stringify({ persistence: true, migration: true, owner_isolation: true, idempotency: true, relay_state: true, redaction: true, child_process: "probe_only", external_network: false }));
} finally {
  rmSync(dataDir, { recursive: true, force: true });
}
