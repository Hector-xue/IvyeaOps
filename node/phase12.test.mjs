import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { deflateRawSync } from "node:zlib";
import { afterEach, test } from "node:test";
import bcrypt from "bcryptjs";

import { AuthService } from "./auth.mjs";
import { BACKUP_LOCK_FILENAME, createBackup, inspectBackup, restoreBackup } from "./backup.mjs";
import { createServer } from "./server.mjs";
import { saveSettings } from "./config.mjs";
import {
  SETTINGS_EFFECTS_LOCK_FILENAME,
  SettingsEffectService,
} from "./settings-side-effects.mjs";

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
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase12-data-"));
  const distDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase12-dist-"));
  temporaryDirectories.push(dataDir, distDir);
  await writeFile(join(distDir, "index.html"), "<!doctype html><title>phase12</title>");
  const auth = new AuthService({
    dataDir,
    secret: "phase12-secret",
    adminUser: "admin",
    adminPasswordHash: bcrypt.hashSync("admin-password", 4),
  });
  const server = createServer({ dataDir, distDir, auth, ...options });
  return { base: await listen(server), dataDir, server };
}

async function login(base) {
  const response = await fetch(`${base}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password: "admin-password" }),
  });
  assert.equal(response.status, 200);
  return response.headers.get("set-cookie").split(";", 1)[0];
}

async function requestJson(base, path, body, options = {}) {
  return fetch(`${base}${path}`, {
    method: options.method || "POST",
    headers: { "content-type": "application/json", ...(options.headers || {}) },
    body: JSON.stringify(body),
  });
}

function crc32(value) {
  let crc = 0xffffffff;
  for (const byte of value) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit += 1) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function zipFixture(entries) {
  const locals = [];
  const centrals = [];
  let offset = 0;
  for (const [name, value] of entries) {
    const nameBytes = Buffer.from(name, "utf8");
    const raw = Buffer.isBuffer(value) ? value : Buffer.from(value);
    const compressed = deflateRawSync(raw);
    const crc = crc32(raw);
    const local = Buffer.alloc(30 + nameBytes.length + compressed.length);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(8, 8);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(compressed.length, 18);
    local.writeUInt32LE(raw.length, 22);
    local.writeUInt16LE(nameBytes.length, 26);
    nameBytes.copy(local, 30);
    compressed.copy(local, 30 + nameBytes.length);
    locals.push(local);
    const central = Buffer.alloc(46 + nameBytes.length);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(8, 10);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(compressed.length, 20);
    central.writeUInt32LE(raw.length, 24);
    central.writeUInt16LE(nameBytes.length, 28);
    central.writeUInt32LE(offset, 42);
    nameBytes.copy(central, 46);
    centrals.push(central);
    offset += local.length;
  }
  const directory = Buffer.concat(centrals);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(directory.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, directory, end]);
}

function manifestEntry(path, payload, kind = "file") {
  const value = Buffer.from(payload);
  return {
    path,
    bytes: value.length,
    sha256: createHash("sha256").update(value).digest("hex"),
    mode: kind === "sqlite" ? 0o600 : 0o644,
    sensitive: /settings|secret|token/i.test(path),
    kind,
    schema_version: kind === "sqlite" ? 0 : null,
  };
}

function archiveWithManifest(directory, entries, manifestOverrides = {}) {
  const manifest = {
    format: 1,
    source: "fixture",
    created_at: new Date().toISOString(),
    master_key_included: false,
    entries: entries.map(([path, payload, kind]) => manifestEntry(path, payload, kind)),
    ...manifestOverrides,
  };
  const archiveEntries = entries.map(([path, payload]) => [path, payload]);
  archiveEntries.push(["manifest.json", JSON.stringify(manifest)]);
  return join(directory, `fixture-${Math.random().toString(16).slice(2)}.zip`);
}

async function writeArchive(directory, entries, manifestOverrides = {}) {
  const archive = archiveWithManifest(directory, entries, manifestOverrides);
  const manifest = {
    format: 1,
    source: "fixture",
    created_at: new Date().toISOString(),
    master_key_included: false,
    entries: entries.map(([path, payload, kind]) => manifestEntry(path, payload, kind)),
    ...manifestOverrides,
  };
  const archiveEntries = entries.map(([path, payload]) => [path, payload]);
  archiveEntries.push(["manifest.json", JSON.stringify(manifest)]);
  await writeFile(archive, zipFixture(archiveEntries));
  return archive;
}

afterEach(async () => {
  while (servers.length) {
    const server = servers.pop();
    await new Promise((resolve) => server.close(resolve));
  }
  while (temporaryDirectories.length) await rm(temporaryDirectories.pop(), { recursive: true, force: true });
});

test("settings PATCH reports sidecar-owned effects without invoking relay or leaking values", async () => {
  const home = await mkdtemp(join(tmpdir(), "ivyea-ops-phase12-home-"));
  temporaryDirectories.push(home);
  const previousHome = process.env.IVYEA_HOME;
  process.env.IVYEA_HOME = home;
  try {
    const { base, dataDir } = await fixtureServer();
    const cookie = await login(base);
    const response = await requestJson(base, "/api/settings", {
      settings: { ivyea_agent_model: "fixture-model", ivyea_agent_api_key: "do-not-return" },
      idempotency_key: "phase12-settings-1",
    }, { method: "PATCH", headers: { cookie } });
    assert.equal(response.status, 200);
    const body = await response.json();
    assert.equal(body.settings_saved, true);
    assert.equal(body.side_effects.status, "sidecar_required");
    assert.equal(body.side_effects.actions[0].boundary, "fastapi_sidecar");
    assert.doesNotMatch(JSON.stringify(body.side_effects), /do-not-return/);
    assert.equal(JSON.parse(await readFile(join(dataDir, "hub_settings.json"), "utf8")).ivyea_agent_model, "fixture-model");
    await assert.rejects(() => readFile(join(home, "mcp.json")), (error) => error?.code === "ENOENT");

    const unknown = await requestJson(base, "/api/settings/effects/plan", { settings: {}, actions: ["unknown.action"] }, { headers: { cookie } });
    assert.equal(unknown.status, 422);
    assert.equal((await unknown.json()).code, "unknown_action");
  } finally {
    if (previousHome === undefined) delete process.env.IVYEA_HOME;
    else process.env.IVYEA_HOME = previousHome;
  }
});

test("fixture effects support failure, retry, rollback, idempotency and concurrency boundaries", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase12-effects-"));
  temporaryDirectories.push(dataDir);
  let attempts = 0;
  let rollbacks = 0;
  const service = new SettingsEffectService({
    dataDir,
    adapters: {
      "ivyea_agent.sync_model": {
        apply() {
          attempts += 1;
          if (attempts === 1) {
            const error = new Error("fixture effect failed with secret=hidden");
            error.code = "fixture_failed";
            error.status = 503;
            throw error;
          }
          return { ok: true };
        },
        rollback() { rollbacks += 1; },
      },
    },
  });
  const planned = service.plan({ settings: { ivyea_agent_model: "one" }, actions: ["ivyea_agent.sync_model"], owner: "admin", idempotencyKey: "fixture-1" });
  const failed = await service.apply({ planId: planned.plan_id, owner: "admin" });
  assert.equal(failed.status, "failed");
  assert.doesNotMatch(JSON.stringify(failed), /hidden/);
  const completed = await service.apply({ planId: planned.plan_id, owner: "admin", retry: true });
  assert.equal(completed.status, "completed");
  const replay = service.plan({ settings: { ivyea_agent_model: "one" }, actions: ["ivyea_agent.sync_model"], owner: "admin", idempotencyKey: "fixture-1" });
  assert.equal(replay.plan_id, planned.plan_id);
  assert.throws(() => service.plan({ settings: { ivyea_agent_model: "two" }, actions: ["ivyea_agent.sync_model"], owner: "admin", idempotencyKey: "fixture-1" }), (error) => error.code === "idempotency_conflict" && error.status === 409);
  const rolled = await service.rollback({ planId: planned.plan_id, owner: "admin" });
  assert.equal(rolled.status, "rolled_back");
  assert.equal(rollbacks, 1);

  await writeFile(join(dataDir, SETTINGS_EFFECTS_LOCK_FILENAME), "busy", { mode: 0o600 });
  assert.throws(() => service.plan({ settings: { ivyea_agent_model: "three" }, owner: "admin" }), (error) => error.code === "settings_effects_busy");
  await rm(join(dataDir, SETTINGS_EFFECTS_LOCK_FILENAME), { force: true });
  service.close();
});

test("settings save failure leaves no effect plan", async () => {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase12-save-failure-"));
  temporaryDirectories.push(dataDir);
  saveSettings({ setup_done: false }, { dataDir });
  await mkdir(join(dataDir, "hub_settings.json.tmp"));
  const service = new SettingsEffectService({ dataDir, adapters: { "ivyea_agent.sync_model": () => ({ ok: true }) } });
  await assert.rejects(() => service.saveSettingsAndApply({ settings: { ivyea_agent_model: "never-applied" }, actions: ["ivyea_agent.sync_model"], owner: "admin" }));
  assert.throws(() => service.status({ owner: "admin" }), (error) => error.code === "plan_not_found");
  service.close();
});

test("fixture adapter can be used through the HTTP plan and rollback facade", async () => {
  let calls = 0;
  let rollbackCalls = 0;
  const { base } = await fixtureServer({
    settingsEffectAdapters: {
      "ivyea_agent.sync_model": {
        apply() { calls += 1; },
        rollback() { rollbackCalls += 1; },
      },
    },
  });
  const cookie = await login(base);
  const patched = await requestJson(base, "/api/settings", { settings: { ivyea_agent_model: "fixture" }, actions: ["ivyea_agent.sync_model"] }, { method: "PATCH", headers: { cookie } });
  const patchBody = await patched.json();
  assert.equal(patched.status, 200);
  assert.equal(patchBody.side_effects.status, "completed");
  assert.equal(calls, 1);
  const rollback = await requestJson(base, "/api/settings/effects/rollback", { plan_id: patchBody.side_effects.plan_id }, { headers: { cookie } });
  assert.equal(rollback.status, 200);
  assert.equal((await rollback.json()).status, "rolled_back");
  assert.equal(rollbackCalls, 1);
});

test("backup manifest is external, encrypted, WAL-safe, and restore is atomic", async () => {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase12-backup-"));
  temporaryDirectories.push(root);
  const dataDir = join(root, "data");
  const backupDir = join(root, "data-backups");
  saveSettings({ setup_done: true, alert_webhook: "backup-secret" }, { dataDir });
  const database = new DatabaseSync(join(dataDir, "wal-fixture.sqlite3"));
  database.exec("PRAGMA journal_mode=WAL; CREATE TABLE values_table(value TEXT); INSERT INTO values_table VALUES ('wal-value');");
  database.close();
  await writeFile(join(dataDir, "connections_state.json"), JSON.stringify({ checked: true }));
  const result = createBackup({ dataDir, backupDir, passphrase: "backup-pass" });
  assert.equal(result.path.startsWith(backupDir), true);
  assert.equal(result.path.startsWith(`${dataDir}/`), false);
  assert.equal(inspectBackup(result.path).ok, true);
  assert.ok(result.manifest.entries.some((entry) => entry.path === "files/hub_settings.json" && entry.sensitive));
  assert.ok(result.manifest.entries.some((entry) => entry.path === "db/wal-fixture.sqlite3" && entry.kind === "sqlite"));
  assert.equal((await readFile(result.path)).includes(Buffer.from("backup-secret")), false);
  assert.equal(result.manifest.entries.some((entry) => entry.path.includes("-wal") || entry.path.includes("-shm")), false);

  saveSettings({ setup_done: false }, { dataDir });
  const restored = restoreBackup({ path: result.path, dataDir, backupDir, passphrase: "backup-pass", dryRun: false, confirm: true });
  assert.equal(restored.ok, true);
  assert.equal(restored.health.ok, true);
  assert.ok(restored.pre_restore_snapshot);
  const check = new DatabaseSync(join(dataDir, "wal-fixture.sqlite3"));
  assert.deepEqual(check.prepare("SELECT value FROM values_table").all().map((row) => row.value), ["wal-value"]);
  check.close();
});

test("backup inspection rejects corrupt, missing, extra, future-version and traversal packages", async () => {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase12-archives-"));
  temporaryDirectories.push(root);
  const valid = Buffer.from("valid");
  const missing = await writeArchive(root, [["files/present.txt", valid]]);
  const corruptPath = join(root, "corrupt.zip");
  const bytes = await readFile(missing);
  bytes[Math.max(0, bytes.length - 30)] ^= 0xff;
  await writeFile(corruptPath, bytes);
  assert.equal(inspectBackup(corruptPath).ok, false);

  const absent = await writeArchive(root, [], { entries: [manifestEntry("files/absent.txt", "x")] });
  assert.equal(inspectBackup(absent).problems.some((item) => item.startsWith("missing:")), true);
  const extra = await writeArchive(root, [["files/extra.txt", valid]], { entries: [] });
  assert.equal(inspectBackup(extra).problems.some((item) => item.startsWith("extra:")), true);
  const future = await writeArchive(root, [], { format: 99 });
  assert.equal(inspectBackup(future).problems.includes("unsupported_format_version"), true);
  const traversal = await writeArchive(root, [["files/../escape.txt", valid]], { entries: [manifestEntry("files/../escape.txt", valid)] });
  assert.equal(inspectBackup(traversal).ok, false);
});

test("restore rejects concurrent locks, invalid targets, and rolls back failed health checks", async () => {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase12-restore-"));
  temporaryDirectories.push(root);
  const dataDir = join(root, "data");
  const backupDir = join(root, "backups");
  await mkdir(dataDir, { recursive: true });
  await mkdir(backupDir, { recursive: true });
  await writeFile(join(dataDir, "sentinel.txt"), "keep-me");
  const invalid = await writeArchive(backupDir, [["files/hub_settings.json", "{}"], ["db/users.sqlite3", "not sqlite", "sqlite"]]);
  const lockPath = join(backupDir, BACKUP_LOCK_FILENAME);
  await writeFile(lockPath, "busy", { mode: 0o600 });
  assert.throws(() => restoreBackup({ path: invalid, dataDir, backupDir, dryRun: false, confirm: true }), (error) => error.code === "backup_in_progress");
  await rm(lockPath, { force: true });
  const rolled = restoreBackup({ path: invalid, dataDir, backupDir, dryRun: false, confirm: true });
  assert.equal(rolled.ok, false);
  assert.equal(rolled.problems.includes("restore_health_failed"), true);
  assert.equal(await readFile(join(dataDir, "sentinel.txt"), "utf8"), "keep-me");

  const targetFile = join(root, "target-file");
  await writeFile(targetFile, "not a directory");
  const valid = await writeArchive(backupDir, [["files/hub_settings.json", "{}"]]);
  const invalidTarget = restoreBackup({ path: valid, dataDir: targetFile, backupDir, dryRun: false, confirm: true });
  assert.equal(invalidTarget.ok, false);
  assert.equal(invalidTarget.problems.includes("invalid_restore_target"), true);
});
