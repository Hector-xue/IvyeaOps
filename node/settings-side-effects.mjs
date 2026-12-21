import { createHash, randomUUID } from "node:crypto";
import {
  chmodSync,
  closeSync,
  existsSync,
  mkdirSync,
  openSync,
  unlinkSync,
} from "node:fs";
import { join } from "node:path";
import { loadSettings, saveSettings } from "./config.mjs";
import { openDatabase } from "./sqlite.mjs";
import { redactValue } from "./business-store.mjs";

export const SETTINGS_EFFECTS_DB_FILENAME = "ivyea_settings_effects.sqlite3";
export const SETTINGS_EFFECTS_SCHEMA_VERSION = 2;
export const SETTINGS_EFFECTS_LOCK_FILENAME = ".ivyea-settings-effects.lock";

const SECRET_KEYS = new Set([
  "sorftime_key", "sif_key", "sellersprite_key", "ivyea_agent_api_key",
  "ivyea_agent_api_key_ref", "ivyea_agent_headers",
  "ivyea_agent_token", "alert_app_secret", "alert_webhook", "lingxing_mcp_key",
  "lingxing_openapi_secret",
]);
const SECRET_KEY_RE = /(authorization|bearer|cookie|password|passwd|secret|token|api[_-]?key|credential|private|webhook)/i;

const ACTION_REGISTRY = Object.freeze({
  "hermes.sync_config": Object.freeze({
    domain: "hermes",
    dependencies: ["sorftime_key", "sif_key", "sellersprite_key"],
    sidecar: "Hermes config and MCP registration remain sidecar-owned",
  }),
  "ivyea_agent.sync_model": Object.freeze({
    domain: "ivyea_agent",
    dependencies: ["ivyea_agent_provider", "ivyea_agent_model", "ivyea_agent_api_key", "ivyea_agent_api_key_ref", "ivyea_agent_base_url", "ivyea_agent_headers", "ivyea_agent_external_enabled", "ivyea_agent_timeout_ms", "ivyea_agent_retry_max", "ivyea_agent_retry_base_ms"],
    sidecar: "IvyeaAgent model/vision configuration remains sidecar-owned",
  }),
  "sif.schedule_sync": Object.freeze({
    domain: "sif",
    dependencies: ["sif_key"],
    sidecar: "SIF source scheduling remains sidecar-owned",
  }),
  "feishu.sync_settings": Object.freeze({
    domain: "feishu",
    dependencies: ["alert_app_id", "alert_app_secret", "alert_chat_id", "alert_feishu_domain", "alert_webhook"],
    sidecar: "Feishu configuration remains sidecar-owned",
  }),
  "data_sources.sync_relay": Object.freeze({
    domain: "data_sources",
    dependencies: ["custom_data_sources", "sorftime_key", "sif_key", "sellersprite_key"],
    sidecar: "IvyeaAgent relay and external MCP config remain sidecar-owned",
  }),
  "amazon.sync_config": Object.freeze({
    domain: "amazon",
    dependencies: ["amazon_config", "amazon_credentials", "amazon_action"],
    sidecar: "Amazon SP-API and Ads credentials remain IvyeaAgent sidecar-owned",
  }),
  "lingxing.sync_config": Object.freeze({
    domain: "lingxing",
    dependencies: [
      "lingxing_openapi_host", "lingxing_openapi_appid", "lingxing_openapi_secret", "lingxing_accounts",
      "lingxing_mcp_key", "lingxing_mcp_url", "lingxing_enabled", "lingxing_operate_enabled",
    ],
    sidecar: "LingXing OpenAPI/MCP transport and writes remain FastAPI sidecar-owned",
  }),
});

const ACTION_NAMES = Object.freeze(Object.keys(ACTION_REGISTRY));
const ACTION_BY_KEY = new Map(ACTION_NAMES.flatMap((name) => ACTION_REGISTRY[name].dependencies.map((key) => [key, name])));

function text(value, max = 240) {
  return String(value ?? "").replace(/[\u0000-\u001f\u007f]/g, "").slice(0, max);
}

function json(value, fallback = {}) {
  try {
    const output = JSON.stringify(redactValue(value));
    return output || JSON.stringify(fallback);
  } catch {
    return JSON.stringify(fallback);
  }
}

function parseJson(value, fallback = {}) {
  try {
    const parsed = JSON.parse(String(value || ""));
    return parsed === null || typeof parsed !== "object" ? fallback : parsed;
  } catch {
    return fallback;
  }
}

function hash(value) {
  return createHash("sha256").update(JSON.stringify(value), "utf8").digest("hex");
}

function publicError(error, fallback = "effect_failed") {
  const code = /^[a-z0-9_.-]{1,80}$/i.test(String(error?.code || "")) ? String(error.code) : fallback;
  return { code, status: Number.isInteger(error?.status) ? error.status : 502 };
}

function actionView(action) {
  const registry = ACTION_REGISTRY[action.name] || {};
  return {
    action: action.name,
    domain: registry.domain || "unknown",
    dependencies: [...(registry.dependencies || [])],
    status: String(action.status || "planned"),
    error: action.error ? publicError(action.error) : null,
    boundary: action.boundary || (registry.sidecar ? "fastapi_sidecar" : "node_fixture"),
    attempt: Number(action.attempt || 0),
    capability: action.boundary === "node_fixture" ? "fixture_only" : "delegated",
  };
}

function planView(row) {
  if (!row) return null;
  const actions = parseJson(row.actions_json, []);
  const events = parseJson(row.events_json, []);
  const statuses = actions.map((action) => String(action.status || "planned"));
  const completed = statuses.filter((status) => status === "completed").length;
  const blocked = statuses.filter((status) => status === "sidecar_required").length;
  const failed = statuses.filter((status) => status === "failed").length;
  const status = String(row.status || "planned");
  return {
    plan_id: String(row.id),
    idempotency_key: row.idempotency_key ? String(row.idempotency_key) : "",
    owner: String(row.owner || ""),
    base_version: Number(row.base_version || 0),
    target_version: Number(row.target_version || 0),
    source: String(row.source || "settings_patch"),
    status,
    ok: ["completed", "noop", "rolled_back"].includes(status),
    partial: status === "partial" || (status === "partial_failed"),
    completed_actions: completed,
    blocked_actions: blocked,
    failed_actions: failed,
    settings_keys: parseJson(row.settings_json, {}) && Object.keys(parseJson(row.settings_json, {})).sort(),
    actions: actions.map(actionView),
    events: events.map((event) => ({
      at: Number(event.at || 0),
      action: text(event.action, 120),
      status: text(event.status, 80),
      code: event.code ? text(event.code, 80) : "",
    })),
    created_at: Number(row.created_at || 0),
    updated_at: Number(row.updated_at || 0),
  };
}

export class SettingsEffectError extends Error {
  constructor(message, code = "settings_effect_error", status = 503, options = {}) {
    super(message, options);
    this.name = "SettingsEffectError";
    this.code = code;
    this.status = status;
  }
}

export class SettingsEffectConflictError extends SettingsEffectError {
  constructor(message, code = "settings_effect_conflict") {
    super(message, code, 409);
    this.name = "SettingsEffectConflictError";
  }
}

function acquireLock(dataDir) {
  mkdirSync(dataDir, { recursive: true });
  const path = join(dataDir, SETTINGS_EFFECTS_LOCK_FILENAME);
  let fd;
  try {
    fd = openSync(path, "wx", 0o600);
    chmodSync(path, 0o600);
    return () => {
      try { closeSync(fd); } catch {}
      try { unlinkSync(path); } catch {}
    };
  } catch (error) {
    if (error?.code === "EEXIST") throw new SettingsEffectConflictError("settings side effects are busy", "settings_effects_busy");
    throw error;
  }
}

function normalizeKey(value) {
  const key = text(value, 220).trim();
  if (!key || !/^[A-Za-z0-9_.:-]{1,220}$/.test(key)) throw new SettingsEffectError("invalid idempotency key", "invalid_idempotency_key", 422);
  return key;
}

function normalizeActions(actions) {
  if (actions === undefined || actions === null) return [];
  if (!Array.isArray(actions) || actions.length > ACTION_NAMES.length) {
    throw new SettingsEffectError("actions must be a bounded array", "invalid_actions", 422);
  }
  const unique = [];
  for (const raw of actions) {
    const name = text(raw, 120).trim();
    if (!ACTION_REGISTRY[name]) throw new SettingsEffectError("unknown settings side effect action", "unknown_action", 422);
    if (!unique.includes(name)) unique.push(name);
  }
  return unique;
}

function actionsForSettings(settings, explicitActions) {
  const explicit = normalizeActions(explicitActions);
  if (explicit.length) return explicit;
  const changed = new Set(Object.keys(settings || {}));
  return ACTION_NAMES.filter((name) => ACTION_REGISTRY[name].dependencies.some((key) => changed.has(key)));
}

function sanitizedSettingsKeys(settings) {
  return Object.keys(settings || {}).filter((key) => !SECRET_KEYS.has(key)).sort();
}

function redactedSettingsContext(settings = {}) {
  const output = {};
  for (const [key, value] of Object.entries(settings || {})) {
    if (SECRET_KEYS.has(key) || SECRET_KEY_RE.test(key)) {
      output[key] = "[redacted]";
      continue;
    }
    if (key === "custom_data_sources" && typeof value === "string") {
      try {
        const parsed = JSON.parse(value);
        output[key] = JSON.stringify(Array.isArray(parsed) ? parsed.map((item) => {
          if (!item || typeof item !== "object" || Array.isArray(item)) return redactValue(item);
          const auth = item.auth && typeof item.auth === "object" ? item.auth : {};
          const headers = item.headers && typeof item.headers === "object" ? item.headers : {};
          return {
            ...redactValue(item),
            auth: { ...redactValue(auth), value: "", value_set: Boolean(String(auth.value || "").trim()) },
            headers: Object.fromEntries(Object.keys(headers).map((header) => [header, ""])),
            headers_set: Object.keys(headers).filter((header) => Boolean(String(headers[header] || "").trim())).sort(),
          };
        }) : "[redacted]");
      } catch {
        output[key] = "[redacted]";
      }
      continue;
    }
    output[key] = redactValue(value, key);
  }
  return output;
}

function actionHash(actions, settings) {
  const values = Object.fromEntries(Object.entries(settings || {}).sort(([left], [right]) => left.localeCompare(right)));
  return hash({ actions, values });
}

function normalizeAdapter(adapter) {
  if (typeof adapter === "function") return { apply: adapter };
  if (!adapter || typeof adapter !== "object") return null;
  return {
    apply: typeof adapter.apply === "function" ? adapter.apply : null,
    rollback: typeof adapter.rollback === "function" ? adapter.rollback : null,
    status: typeof adapter.status === "function" ? adapter.status : null,
  };
}

export function settingsEffectRegistry() {
  return ACTION_NAMES.map((name) => ({
    action: name,
    domain: ACTION_REGISTRY[name].domain,
    dependencies: [...ACTION_REGISTRY[name].dependencies],
    default_status: "sidecar_required",
    boundary: "fastapi_sidecar",
  }));
}

export function settingsEffectCapabilities({ publicView = false } = {}) {
  const actions = settingsEffectRegistry().map((action) => publicView
    ? Object.fromEntries(Object.entries(action).filter(([key]) => key !== "dependencies"))
    : action);
  return {
    schema_version: SETTINGS_EFFECTS_SCHEMA_VERSION,
    store: SETTINGS_EFFECTS_DB_FILENAME,
    lock: SETTINGS_EFFECTS_LOCK_FILENAME,
    default_boundary: "fastapi_sidecar",
    fixture_adapter_injection: true,
    real_side_effects: false,
    statuses: ["planned", "completed", "noop", "sidecar_required", "failed", "partial", "partial_failed", "rolled_back", "rollback_failed"],
    actions,
  };
}

export class SettingsEffectService {
  constructor({ dataDir, adapters = {}, fixtureOnly = true, clock = Date.now } = {}) {
    this.dataDir = dataDir;
    this.adapters = new Map(Object.entries(adapters || {}).map(([name, adapter]) => [name, normalizeAdapter(adapter)]).filter(([, adapter]) => adapter));
    this.fixtureOnly = fixtureOnly !== false;
    this.clock = clock;
    this.db = null;
  }

  _database() {
    if (this.db) return this.db;
    let db;
    try {
      db = openDatabase({ dataDir: this.dataDir, filename: SETTINGS_EFFECTS_DB_FILENAME });
      const integrity = db.prepare("PRAGMA integrity_check").get();
      if (String(integrity?.integrity_check || "").toLowerCase() !== "ok") throw new SettingsEffectError("settings effect database integrity check failed", "settings_effects_corrupt");
      const version = Number(db.prepare("PRAGMA user_version").get()?.user_version || 0);
      if (version > SETTINGS_EFFECTS_SCHEMA_VERSION) throw new SettingsEffectError("settings effect database schema is newer than this runtime", "settings_effects_schema_unsupported");
      db.exec(`
        CREATE TABLE IF NOT EXISTS settings_effect_meta (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings_effect_plans (
          id TEXT PRIMARY KEY,
          idempotency_key TEXT NOT NULL DEFAULT '',
          request_hash TEXT NOT NULL,
          owner TEXT NOT NULL DEFAULT '',
          base_version INTEGER NOT NULL,
          target_version INTEGER NOT NULL,
          source TEXT NOT NULL,
          status TEXT NOT NULL,
          actions_json TEXT NOT NULL,
          settings_json TEXT NOT NULL DEFAULT '{}',
          events_json TEXT NOT NULL DEFAULT '[]',
          created_at INTEGER NOT NULL,
          updated_at INTEGER NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS settings_effect_idem_idx
          ON settings_effect_plans(owner, idempotency_key)
          WHERE idempotency_key <> '';
        CREATE INDEX IF NOT EXISTS settings_effect_updated_idx
          ON settings_effect_plans(updated_at DESC);
      `);
      const columns = db.prepare("PRAGMA table_info(settings_effect_plans)").all();
      if (!columns.some((column) => String(column.name) === "settings_json")) {
        db.exec("ALTER TABLE settings_effect_plans ADD COLUMN settings_json TEXT NOT NULL DEFAULT '{}'");
      }
      db.prepare("INSERT OR REPLACE INTO settings_effect_meta (key,value) VALUES ('schema_version',?)").run(String(SETTINGS_EFFECTS_SCHEMA_VERSION));
      db.prepare("INSERT OR IGNORE INTO settings_effect_meta (key,value) VALUES ('settings_version','0')").run();
      db.exec(`PRAGMA user_version = ${SETTINGS_EFFECTS_SCHEMA_VERSION}`);
      this.db = db;
      return db;
    } catch (error) {
      try { db?.close(); } catch {}
      if (error instanceof SettingsEffectError) throw error;
      throw new SettingsEffectError("unable to open settings effect database", "settings_effects_unavailable", 503, { cause: error });
    }
  }

  close() {
    try { this.db?.close(); } catch {}
    this.db = null;
  }

  version() {
    return Number(this._database().prepare("SELECT value FROM settings_effect_meta WHERE key='settings_version'").get()?.value || 0);
  }

  _setVersion(value) {
    this._database().prepare("INSERT OR REPLACE INTO settings_effect_meta (key,value) VALUES ('settings_version',?)").run(String(value));
  }

  _findById(id) {
    return this._database().prepare("SELECT * FROM settings_effect_plans WHERE id=?").get(text(id, 180)) || null;
  }

  _findByIdempotency(owner, key) {
    if (!key) return null;
    return this._database().prepare("SELECT * FROM settings_effect_plans WHERE owner=? AND idempotency_key=?").get(text(owner, 240), key) || null;
  }

  _writePlan({ id, idempotencyKey, requestHash, owner, baseVersion, targetVersion, source, status, actions, settings = {}, events = [] }) {
    const db = this._database();
    let settingsJson = "{}";
    try { settingsJson = JSON.stringify(redactedSettingsContext(settings)) || "{}"; } catch {}
    db.prepare(`INSERT INTO settings_effect_plans
      (id,idempotency_key,request_hash,owner,base_version,target_version,source,status,actions_json,settings_json,events_json,created_at,updated_at)
      VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)`).run(
      id, idempotencyKey, requestHash, text(owner, 240), baseVersion, targetVersion, text(source || "settings_patch", 80), status,
      json(actions, []), settingsJson, json(events, []), this.clock(), this.clock(),
    );
    return this._findById(id);
  }

  _updatePlan(id, status, actions, events) {
    const now = this.clock();
    this._database().prepare("UPDATE settings_effect_plans SET status=?, actions_json=?, events_json=?, updated_at=? WHERE id=?")
      .run(status, json(actions, []), json(events, []), now, text(id, 180));
    return this._findById(id);
  }

  _planRecord({ settings = {}, actions, owner = "admin", idempotencyKey = "", expectedVersion, source = "settings_plan", targetVersion = null, baseVersion = null }) {
    const selected = actionsForSettings(settings, actions);
    const currentVersion = this.version();
    const planBaseVersion = baseVersion === null ? currentVersion : Number(baseVersion);
    if (expectedVersion !== undefined && expectedVersion !== null && Number(expectedVersion) !== currentVersion) {
      throw new SettingsEffectConflictError("settings version does not match", "settings_version_conflict");
    }
    const requestHash = actionHash(selected, settings);
    const existing = this._findByIdempotency(owner, idempotencyKey);
    if (existing) {
      if (String(existing.request_hash) !== requestHash) throw new SettingsEffectConflictError("idempotency key was already used for another settings effect", "idempotency_conflict");
      return { row: existing, replayed: true };
    }
    const context = redactedSettingsContext(settings);
    const normalized = selected.map((name) => ({ name, status: "planned", attempt: 0, error: null, boundary: this.adapters.has(name) ? "node_fixture" : "fastapi_sidecar" }));
    const version = targetVersion === null ? currentVersion : Number(targetVersion);
    const status = normalized.length ? "planned" : "noop";
    const row = this._writePlan({
      id: randomUUID(), idempotencyKey, requestHash, owner, baseVersion: planBaseVersion,
      targetVersion: version, source, status, actions: normalized, settings: context,
      events: [{ at: this.clock(), action: "plan", status, code: "" }],
    });
    return { row, replayed: false };
  }

  plan({ settings = {}, actions, owner = "admin", idempotencyKey = "", expectedVersion, source = "settings_plan" } = {}) {
    const release = acquireLock(this.dataDir);
    try {
      return { ...planView(this._planRecord({ settings, actions, owner, idempotencyKey, expectedVersion, source }).row), registry: settingsEffectRegistry() };
    } finally {
      release();
    }
  }

  async _applyUnlocked(row, { retry = false } = {}) {
    const plan = planView(row);
    if (!plan) throw new SettingsEffectError("settings effect plan not found", "plan_not_found", 404);
    if (plan.status === "completed" || plan.status === "noop" || plan.status === "rolled_back") return plan;
    const actions = parseJson(row.actions_json, []);
    const settings = parseJson(row.settings_json, {});
    const events = parseJson(row.events_json, []);
    let hasFailure = false;
    let hasSidecar = false;
    for (const action of actions) {
      if (action.status === "completed") continue;
      if (action.status === "failed" && !retry) {
        hasFailure = true;
        continue;
      }
      action.attempt = Number(action.attempt || 0) + 1;
      const adapter = this.adapters.get(action.name);
      if (!adapter?.apply || this.fixtureOnly && !this.adapters.has(action.name)) {
        action.status = "sidecar_required";
        action.boundary = "fastapi_sidecar";
        action.error = { code: "sidecar_required", status: 501 };
        hasSidecar = true;
        events.push({ at: this.clock(), action: action.name, status: action.status, code: "sidecar_required" });
        continue;
      }
      try {
        const result = await adapter.apply({
          action: action.name,
          dependencies: [...ACTION_REGISTRY[action.name].dependencies],
          settings,
          settings_keys: Object.keys(settings).sort(),
          plan_id: plan.plan_id,
          owner: plan.owner,
          source: plan.source,
        });
        if (result && result.ok === false) {
          const failure = publicError(result, "effect_failed");
          action.status = failure.code === "sidecar_required" ? "sidecar_required" : "failed";
          action.boundary = failure.code === "sidecar_required" ? "fastapi_sidecar" : "node_fixture";
          action.error = failure;
          if (action.status === "sidecar_required") hasSidecar = true;
          else hasFailure = true;
          events.push({ at: this.clock(), action: action.name, status: action.status, code: failure.code });
          continue;
        }
        action.status = "completed";
        action.boundary = "node_fixture";
        action.error = null;
        events.push({ at: this.clock(), action: action.name, status: "completed", code: "" });
      } catch (error) {
        const failure = publicError(error);
        action.status = failure.code === "sidecar_required" ? "sidecar_required" : "failed";
        action.boundary = failure.code === "sidecar_required" ? "fastapi_sidecar" : "node_fixture";
        action.error = failure;
        if (action.status === "sidecar_required") hasSidecar = true;
        else hasFailure = true;
        events.push({ at: this.clock(), action: action.name, status: action.status, code: failure.code });
      }
    }
    const completed = actions.filter((action) => action.status === "completed").length;
    const status = hasFailure
      ? (completed > 0 || hasSidecar ? "partial_failed" : "failed")
      : hasSidecar
        ? (completed > 0 ? "partial" : "sidecar_required")
        : completed === actions.length ? "completed" : "failed";
    return planView(this._updatePlan(row.id, status, actions, events));
  }

  async apply({ planId, owner = "admin", retry = false } = {}) {
    const release = acquireLock(this.dataDir);
    try {
      const row = this._findById(planId);
      if (!row || String(row.owner || "") !== String(owner)) throw new SettingsEffectError("settings effect plan not found", "plan_not_found", 404);
      return await this._applyUnlocked(row, { retry });
    } finally {
      release();
    }
  }

  async planAndApply({ settings = {}, actions, owner = "admin", idempotencyKey = "", expectedVersion, source = "settings_patch" } = {}) {
    const release = acquireLock(this.dataDir);
    try {
      const currentVersion = this.version();
      const planned = this._planRecord({ settings, actions, owner, idempotencyKey, expectedVersion, source, targetVersion: currentVersion, baseVersion: currentVersion });
      return await this._applyUnlocked(planned.row, { retry: false });
    } finally {
      release();
    }
  }

  async saveSettingsAndApply({ settings = {}, actions, owner = "admin", idempotencyKey = "", expectedVersion, source = "settings_patch" } = {}) {
    const release = acquireLock(this.dataDir);
    const previous = loadSettings({ dataDir: this.dataDir });
    const currentVersion = this.version();
    try {
      if (expectedVersion !== undefined && expectedVersion !== null && Number(expectedVersion) !== currentVersion) {
        throw new SettingsEffectConflictError("settings version does not match", "settings_version_conflict");
      }
      const selected = actionsForSettings(settings, actions);
      const existing = this._findByIdempotency(owner, idempotencyKey);
      if (existing) {
        const requestHash = actionHash(selected, settings);
        if (String(existing.request_hash) !== requestHash) throw new SettingsEffectConflictError("idempotency key was already used for another settings effect", "idempotency_conflict");
        return { settings: loadSettings({ dataDir: this.dataDir }), sideEffects: planView(existing), replayed: true, version: currentVersion };
      }
      const updated = saveSettings(settings, { dataDir: this.dataDir });
      const nextVersion = currentVersion + 1;
      let plan;
      try {
        this._setVersion(nextVersion);
        plan = this._planRecord({ settings, actions: selected, owner, idempotencyKey, expectedVersion: nextVersion, source, targetVersion: nextVersion, baseVersion: currentVersion });
        const applied = await this._applyUnlocked(plan.row, { retry: false });
        return { settings: updated, sideEffects: applied, replayed: false, version: nextVersion };
      } catch (error) {
        try {
          saveSettings(previous, { dataDir: this.dataDir });
          this._setVersion(currentVersion);
        } catch (rollbackError) {
          throw new SettingsEffectError("settings save failed and rollback failed", "settings_rollback_failed", 503, { cause: rollbackError });
        }
        throw error;
      }
    } finally {
      release();
    }
  }

  status({ planId = "", owner = "admin" } = {}) {
    const row = planId
      ? this._findById(planId)
      : this._database().prepare("SELECT * FROM settings_effect_plans WHERE owner=? ORDER BY updated_at DESC LIMIT 1").get(text(owner, 240));
    if (!row || String(row.owner || "") !== String(owner)) throw new SettingsEffectError("settings effect plan not found", "plan_not_found", 404);
    return planView(row);
  }

  async rollback({ planId, owner = "admin" } = {}) {
    const release = acquireLock(this.dataDir);
    try {
      const row = this._findById(planId);
      if (!row || String(row.owner || "") !== String(owner)) throw new SettingsEffectError("settings effect plan not found", "plan_not_found", 404);
      const actions = parseJson(row.actions_json, []);
      const events = parseJson(row.events_json, []);
      const failures = [];
      for (const action of [...actions].reverse()) {
        if (action.status !== "completed") continue;
        const adapter = this.adapters.get(action.name);
        if (!adapter?.rollback) {
          failures.push({ action: action.name, code: "rollback_unsupported" });
          continue;
        }
        try {
          const context = parseJson(row.settings_json, {});
          await adapter.rollback({
            action: action.name,
            dependencies: [...ACTION_REGISTRY[action.name].dependencies],
            settings: context,
            settings_keys: Object.keys(context).sort(),
            plan_id: String(row.id),
            owner: String(row.owner || ""),
            source: String(row.source || ""),
          });
          action.status = "rolled_back";
          events.push({ at: this.clock(), action: action.name, status: "rolled_back", code: "" });
        } catch (error) {
          const failure = publicError(error, "rollback_failed");
          failures.push({ action: action.name, code: failure.code });
          events.push({ at: this.clock(), action: action.name, status: "rollback_failed", code: failure.code });
        }
      }
      const status = failures.length ? "rollback_failed" : "rolled_back";
      return planView(this._updatePlan(row.id, status, actions, events));
    } finally {
      release();
    }
  }

  capabilities() {
    return {
      ...settingsEffectCapabilities(),
      adapters: ACTION_NAMES.map((action) => ({
        action,
        status: this.adapters.has(action) ? "fixture_only" : "sidecar_required",
        boundary: this.adapters.has(action) ? "node_fixture" : "fastapi_sidecar",
      })),
    };
  }
}

export function knownSettingsEffectAction(name) {
  return Boolean(ACTION_REGISTRY[name]);
}

export function affectedSettingsEffectActions(settings) {
  return actionsForSettings(settings, undefined);
}
