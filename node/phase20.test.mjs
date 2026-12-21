import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";
import bcrypt from "bcryptjs";

import { AuthService } from "./auth.mjs";
import { createBackup } from "./backup.mjs";
import { createServer } from "./server.mjs";
import { SettingsEffectService, SETTINGS_EFFECTS_DB_FILENAME, SETTINGS_EFFECTS_SCHEMA_VERSION } from "./settings-side-effects.mjs";

const servers = [];
const temporaryDirectories = [];

async function listen(server) {
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  servers.push(server);
  return `http://127.0.0.1:${server.address().port}`;
}

async function fixtureServer(options = {}) {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase20-data-"));
  const distDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase20-dist-"));
  temporaryDirectories.push(dataDir, distDir);
  await writeFile(join(distDir, "index.html"), "<!doctype html><title>phase20</title>");
  const { auth: authOptions = {}, ...serverOptions } = options;
  const auth = new AuthService({
    dataDir,
    secret: "phase20-secret",
    adminUser: "admin",
    adminPasswordHash: bcrypt.hashSync("admin-password", 4),
    ...authOptions,
  });
  const server = createServer({ dataDir, distDir, auth, ...serverOptions });
  return { base: await listen(server), dataDir, server };
}

async function login(base, extraHeaders = {}) {
  const response = await fetch(`${base}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json", ...extraHeaders },
    body: JSON.stringify({ username: "admin", password: "admin-password" }),
  });
  assert.equal(response.status, 200);
  return response.headers.get("set-cookie").split(";", 1)[0];
}

async function jsonRequest(base, path, body, options = {}) {
  return fetch(`${base}${path}`, {
    method: options.method || "POST",
    headers: { "content-type": "application/json", ...(options.headers || {}) },
    body: JSON.stringify(body),
  });
}

function source(url = "http://fixture.local/mcp") {
  return {
    id: "phase20-source",
    name: "Phase 20 fixture",
    transport: "http",
    url,
    auth: { mode: "header", name: "X-Fixture-Key", value: "fixture-secret" },
    headers: { "X-Trace": "fixture-trace" },
    capabilities: { home_asin_pulse: { tool: "pulse", fields: { title: "title" } } },
  };
}

afterEach(async () => {
  while (servers.length) {
    const server = servers.pop();
    await new Promise((resolve) => server.close(resolve));
  }
  while (temporaryDirectories.length) await rm(temporaryDirectories.pop(), { recursive: true, force: true });
});

test("migrates a v1 settings-effect ledger and persists only redacted adapter context", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase20-migration-"));
  temporaryDirectories.push(dataDir);
  const db = new DatabaseSync(join(dataDir, SETTINGS_EFFECTS_DB_FILENAME));
  db.exec(`
    CREATE TABLE settings_effect_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE settings_effect_plans (
      id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL DEFAULT '', request_hash TEXT NOT NULL,
      owner TEXT NOT NULL DEFAULT '', base_version INTEGER NOT NULL, target_version INTEGER NOT NULL,
      source TEXT NOT NULL, status TEXT NOT NULL, actions_json TEXT NOT NULL,
      events_json TEXT NOT NULL DEFAULT '[]', created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
    );
    INSERT INTO settings_effect_meta VALUES ('schema_version', '1');
    INSERT INTO settings_effect_meta VALUES ('settings_version', '4');
    INSERT INTO settings_effect_plans VALUES ('legacy-plan', '', 'hash', 'admin', 3, 4, 'legacy', 'completed', '[]', '[]', 1, 1);
    PRAGMA user_version = 1;
  `);
  db.close();

  let received;
  const service = new SettingsEffectService({
    dataDir,
    adapters: {
      "ivyea_agent.sync_model": {
        apply(context) { received = context; },
        rollback() {},
      },
    },
  });
  assert.equal(service.status({ planId: "legacy-plan", owner: "admin" }).settings_keys.length, 0);
  const planned = service.plan({
    settings: {
      ivyea_agent_model: "fixture-model",
      ivyea_agent_api_key: "phase20-secret-key",
      custom_data_sources: JSON.stringify([source()]),
    },
    actions: ["ivyea_agent.sync_model"],
    owner: "admin",
    idempotencyKey: "phase20-migration",
  });
  const rowDb = new DatabaseSync(join(dataDir, SETTINGS_EFFECTS_DB_FILENAME));
  const row = rowDb.prepare("SELECT settings_json FROM settings_effect_plans WHERE id=?").get(planned.plan_id);
  const persisted = String(row.settings_json);
  assert.doesNotMatch(persisted, /phase20-secret-key|fixture-secret|fixture-trace/);
  assert.match(persisted, /\[redacted\]/);
  rowDb.close();

  const completed = await service.apply({ planId: planned.plan_id, owner: "admin" });
  assert.equal(completed.status, "completed");
  assert.equal(received.settings.ivyea_agent_api_key, "[redacted]");
  assert.equal(received.settings_keys.includes("ivyea_agent_model"), true);
  const schema = new DatabaseSync(join(dataDir, SETTINGS_EFFECTS_DB_FILENAME));
  assert.equal(Number(schema.prepare("PRAGMA user_version").get().user_version), SETTINGS_EFFECTS_SCHEMA_VERSION);
  assert.ok(schema.prepare("PRAGMA table_info(settings_effect_plans)").all().some((column) => column.name === "settings_json"));
  schema.close();
  service.close();
});

test("reports partial fixture/sidecar state and rolls back completed actions without claiming production success", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase20-partial-"));
  temporaryDirectories.push(dataDir);
  let rollbackCount = 0;
  const service = new SettingsEffectService({
    dataDir,
    adapters: {
      "ivyea_agent.sync_model": {
        apply() { return { ok: true }; },
        rollback() { rollbackCount += 1; },
      },
    },
  });
  const plan = service.plan({
    settings: { ivyea_agent_model: "fixture", amazon_action: "profiles" },
    actions: ["ivyea_agent.sync_model", "amazon.sync_config"],
    owner: "admin",
    idempotencyKey: "phase20-partial",
  });
  const applied = await service.apply({ planId: plan.plan_id, owner: "admin" });
  assert.equal(applied.status, "partial");
  assert.equal(applied.partial, true);
  assert.equal(applied.completed_actions, 1);
  assert.equal(applied.blocked_actions, 1);
  assert.equal(applied.actions.find((item) => item.action === "amazon.sync_config").capability, "delegated");
  const rolledBack = await service.rollback({ planId: plan.plan_id, owner: "admin" });
  assert.equal(rolledBack.status, "rolled_back");
  assert.equal(rollbackCount, 1);
  assert.equal(rolledBack.actions.find((item) => item.action === "ivyea_agent.sync_model").status, "rolled_back");
  service.close();
});

test("exposes settings capabilities, Amazon/LingXing delegation and compatibility safety metadata", async () => {
  const { base } = await fixtureServer();
  const cookie = await login(base);
  const capabilities = await fetch(`${base}/api/settings/effects/capabilities`, { headers: { cookie } });
  assert.equal(capabilities.status, 200);
  const capabilityBody = await capabilities.json();
  assert.equal(capabilityBody.schema_version, 2);
  assert.equal(capabilityBody.real_side_effects, false);
  assert.equal(capabilityBody.actions.find((item) => item.action === "amazon.sync_config").default_status, "sidecar_required");
  assert.equal(capabilityBody.actions.find((item) => item.action === "lingxing.sync_config").boundary, "fastapi_sidecar");

  const patched = await jsonRequest(base, "/api/settings", {
    settings: { lingxing_enabled: true },
    actions: ["amazon.sync_config", "lingxing.sync_config"],
    idempotency_key: "phase20-sidecar-actions",
  }, { method: "PATCH", headers: { cookie } });
  assert.equal(patched.status, 200);
  const patchBody = await patched.json();
  assert.equal(patchBody.side_effects.status, "sidecar_required");
  assert.equal(patchBody.side_effects.actions.some((item) => item.action === "amazon.sync_config" && item.boundary === "fastapi_sidecar"), true);
  assert.equal(patchBody.side_effects.actions.some((item) => item.action === "lingxing.sync_config" && item.boundary === "fastapi_sidecar"), true);

  const manifest = await fetch(`${base}/v1/manifest`, { headers: { cookie } });
  const manifestBody = await manifest.json();
  assert.equal(manifestBody.complete, false);
  assert.equal(manifestBody.settings_effects.schema_version, 2);
  assert.equal(manifestBody.capabilities.child_process, false);
  const serviceStatus = await fetch(`${base}/v1/system/service/status`, { headers: { cookie } });
  assert.equal((await serviceStatus.json()).sidecar_required, true);
});

test("keeps autoconfig/remap offline by default and allows only explicit fixture adapters", async () => {
  const defaultServer = await fixtureServer();
  const defaultCookie = await login(defaultServer.base);
  for (const [path, body] of [
    ["/api/data-sources/autoconfig", { source: source() }],
    ["/api/data-sources/remap", { source: source(), capability: "home_asin_pulse", tool: "pulse" }],
  ]) {
    const response = await jsonRequest(defaultServer.base, path, body, { headers: { cookie: defaultCookie } });
    assert.equal(response.status, 503);
    const payload = await response.json();
    assert.equal(payload.error, "sidecar_required");
    assert.equal(payload.external_network, false);
    assert.match(payload.hint, /IVYEA_OPS_BACKEND_URL/);
  }

  const fixtureServerInstance = await fixtureServer({
    dataSourceAdapters: {
      autoconfig({ source: redacted }) {
        assert.equal(redacted.auth.value, "");
        return {
          source: { ...redacted, capabilities: { home_asin_pulse: { tool: "pulse" } } },
          report: { ok: true, tool_count: 1, secret: "must-not-return" },
        };
      },
      remap({ source: redacted, capability, tool }) {
        assert.equal(redacted.headers["X-Trace"], "");
        return { ok: true, spec: { capability, tool, secret: "must-not-return" }, matched: 1, missing: [] };
      },
    },
  });
  const fixtureCookie = await login(fixtureServerInstance.base);
  const auto = await jsonRequest(fixtureServerInstance.base, "/api/data-sources/autoconfig", { source: source(), sample_keyword: "fixture" }, { headers: { cookie: fixtureCookie } });
  assert.equal(auto.status, 200);
  const autoBody = await auto.json();
  assert.equal(autoBody.source.auth.value, "");
  assert.equal(autoBody.source.auth.value_set, true);
  assert.doesNotMatch(JSON.stringify(autoBody), /must-not-return|fixture-secret|fixture-trace/);
  assert.equal(autoBody.boundary, "node_fixture");
  const remap = await jsonRequest(fixtureServerInstance.base, "/api/data-sources/remap", { source: source(), capability: "home_asin_pulse", tool: "pulse" }, { headers: { cookie: fixtureCookie } });
  assert.equal(remap.status, 200);
  const remapBody = await remap.json();
  assert.equal(remapBody.ok, true);
  assert.equal(remapBody.spec.capability, "home_asin_pulse");
  assert.doesNotMatch(JSON.stringify(remapBody), /must-not-return/);
});

test("enforces Origin/admin boundaries for fixture diagnostics and keeps backup schema current", async () => {
  const { base, dataDir } = await fixtureServer({
    auth: { allowedOrigins: ["https://allowed.example"] },
    dataSourceAdapters: { autoconfig: () => ({ source: source(), report: { ok: true } }) },
  });
  const cookie = await login(base, { origin: "https://allowed.example" });
  const blocked = await jsonRequest(base, "/api/data-sources/autoconfig", { source: source() }, { headers: { cookie } });
  assert.equal(blocked.status, 403);
  const allowed = await jsonRequest(base, "/api/data-sources/autoconfig", { source: source() }, { headers: { cookie, origin: "https://allowed.example" } });
  assert.equal(allowed.status, 200);

  const service = new SettingsEffectService({ dataDir });
  service.plan({ settings: { lingxing_enabled: true }, actions: ["lingxing.sync_config"], owner: "admin", idempotencyKey: "phase20-backup" });
  service.close();
  const backup = createBackup({ dataDir, backupDir: join(dataDir, "..", "phase20-backups"), passphrase: "phase20-backup-pass" });
  const entry = backup.manifest.entries.find((item) => item.path === `db/${SETTINGS_EFFECTS_DB_FILENAME}`);
  assert.equal(entry.schema_version, SETTINGS_EFFECTS_SCHEMA_VERSION);
});

test("preserves SellerSprite and Listing fail-closed markers in runtime health", async () => {
  const { base } = await fixtureServer();
  const cookie = await login(base);
  const response = await fetch(`${base}/v1/health`, { headers: { cookie } });
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.boundaries.listing_sellersprite.sellersprite_browser_enabled, false);
  assert.equal(body.boundaries.listing_sellersprite.listing_publish_execution_enabled, false);
  assert.equal(body.boundaries.business_integrations.listing.candidate_only_preview, true);
  assert.equal(body.boundaries.business_integrations.sellersprite.api_proxy, false);
});
