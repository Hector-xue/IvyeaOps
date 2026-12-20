import {
  closeSync,
  mkdirSync,
  openSync,
  readFileSync,
  renameSync,
  writeFileSync,
} from "node:fs";
import { createCipheriv, createDecipheriv, randomBytes } from "node:crypto";
import { join } from "node:path";
import { resolveDataDir } from "./sqlite.mjs";

export const SECRET_KEYS = Object.freeze([
  "sorftime_key",
  "sif_key",
  "sellersprite_key",
  "image_api_key",
  "alert_app_secret",
  "alert_webhook",
  "ivyea_agent_token",
  "ivyea_agent_api_key",
  "ivyea_agent_api_key_ref",
  "ivyea_agent_headers",
  "lingxing_mcp_key",
  "lingxing_openapi_secret",
  "vision_api_key",
  "mail_password",
]);

// These keys remain on disk for rollback compatibility, but are no longer part
// of the editable settings surface. The migration reads them before saving the
// new slots, matching server/app/core/hub_settings.py::RETIRED.
export const RETIRED_SETTINGS = Object.freeze({
  apimart_key: "",
  apimart_base: "",
  text_ai_providers: "",
  vision_ai_providers: "",
  deepseek_api_key: "",
  openai_api_key: "",
  dashboard_url: "",
  assistant_provider: "",
  assistant_model: "",
  assistant_vision_model: "",
  assistant_api_key: "",
  assistant_base_url: "",
  hermes_provider: "",
  hermes_model: "",
  hermes_api_key: "",
  hermes_base_url: "",
  hermes_fallback_provider: "",
  hermes_fallback_model: "",
  hermes_fallback_api_key: "",
  hermes_fallback_base_url: "",
  audit_default_runner: "",
});

// Keep this list aligned with server/app/core/hub_settings.py. The Node read
// path intentionally owns a copy so it can run without importing Python.
export const DEFAULT_SETTINGS = Object.freeze({
  vision_provider: "",
  vision_model: "",
  vision_api_key: "",
  vision_base_url: "",
  ivyea_agent_url: "http://127.0.0.1:8765",
  ivyea_agent_token: "",
  ivyea_agent_auto_start: true,
  ivyea_agent_provider: "",
  ivyea_agent_model: "",
  ivyea_agent_api_key: "",
  ivyea_agent_api_key_ref: "",
  ivyea_agent_base_url: "",
  ivyea_agent_headers: "{}",
  ivyea_agent_timeout_ms: 60000,
  ivyea_agent_retry_max: 2,
  ivyea_agent_retry_base_ms: 250,
  ivyea_agent_external_enabled: false,
  sellersprite_browser_enabled: false,
  listing_publish_execution_enabled: false,
  image_model: "",
  image_api_key: "",
  image_base_url: "",
  sorftime_key: "",
  sif_key: "",
  sellersprite_key: "",
  custom_data_sources: "",
  brain_root: "",
  notify_webhook: "",
  notify_events: "",
  ai_budget_monthly_usd: 0,
  ai_budget_alerted_month: "",
  alert_webhook: "",
  alert_app_id: "",
  alert_app_secret: "",
  alert_chat_id: "",
  alert_feishu_domain: "feishu",
  alert_threshold: 80,
  alert_sustain: 5,
  alert_cooldown: 30,
  terminal_url: "",
  password_hash: "",
  skill_market_enabled: false,
  skill_market_url: "",
  skill_market_pubkey: "R3li0pMksP_Ls5lmu5kH86L_PvhH6NMhParfS8lGCXE=",
  skill_market_allow_class_b: false,
  models_migrated: false,
  setup_done: false,
  autofix_enabled: false,
  lingxing_openapi_host: "https://openapi.lingxing.com",
  lingxing_openapi_appid: "",
  lingxing_openapi_secret: "",
  lingxing_accounts: "",
  lingxing_accounts_retired: "",
  lingxing_primary_name: "",
  lingxing_openapi_min_interval_ms: 340,
  lingxing_mcp_key: "",
  lingxing_mcp_url: "https://openmcp.lingxing.com/mcp-servers/lingxing-mcp",
  lingxing_enabled: false,
  lingxing_operate_enabled: false,
  lingxing_operate_expires_at: "",
  lingxing_operate_ttl_minutes: 120,
  lingxing_operate_require_human: true,
  lingxing_circuit_reason: "",
  lingxing_review_providers: "global,global,global",
  lingxing_analysis_provider: "global",
  lingxing_custom_models: "[]",
  lingxing_rules_doc: "# 亚马逊广告(SP)优化方法论\n## 数据充分性（底线：数据不足一律不动手）\n- 否词：搜索词 ≥15 点击且 0 单（或花费 ≥2×目标CPA 且 0 单）\n- 改 bid：≥15 点击才足以相信 ACOS\n- 放量(加bid)：≥3 单且 ACOS ≤ 0.8×目标\n- 收割：搜索词 ≥3 单\n- 窗口：bid/预算 14–30 天，否词/收割 30–90 天；剔除最近 1–2 天（归因延迟）\n## 目标\n- 盈亏平衡 ACOS = 毛利率；目标 ACOS = 系数×毛利率（默认 0.7）\n- 不同活动目标可不同（打榜可高于平衡换排名；利润收割低于平衡）\n## 各杠杆规则\n- 降bid(高ACOS)：新bid = RPC×目标ACOS，单步 ≤15%，不破下限\n- 加bid(放量)：ACOS≤0.8×目标且有单 → +≤15%，新bid ≤ RPC×目标\n- 高花费0单词：花费≥目标CPA → 重降或暂停；若是搜索词则否定\n- 预算：打满且ACOS≤目标 → +X%；超标且没打满 → 先修bid/否词，别加预算\n- 否词：达阈值 → negative exact；多周期一致才升 phrase\n- 收割：auto/broad ≥3单搜索词 → 加精准活动(bid≈RPC×目标) + 原活动否定它（毕业）\n## 顺序与护栏\n- 顺序：否词 → 收割 → 调bid → 预算；同一对象冷却 7 天内不重复动\n- 护栏：保护赢家(达标不准降/停)、放量bid不破平衡点、bid上下限、写白名单、单步幅度封顶\n",
  lingxing_scope_stores: "",
  lingxing_scope_asins: "",
  lingxing_max_ops_per_run: 10,
  lingxing_max_change_pct: 20,
  source_canary_enabled: false,
  quota_auto_refresh: true,
  quota_alert_pct: "20,10,5",
  cli_accounts_auto_switch: false,
  cli_accounts_switch_at: 5,
  cli_accounts_resume: true,
  lingxing_auto_enabled: false,
  lingxing_auto_weekday: 0,
  lingxing_auto_hour: 9,
  lingxing_auto_minute: 0,
  lingxing_auto_report_days: 7,
  lingxing_auto_stores: "",
  lingxing_auto_max_campaigns: 40,
  lingxing_target_acos_factor: 0.7,
  lingxing_margin_override: 0,
  lingxing_target_acos_override: 0,
  lingxing_opt_window_days: 30,
  lingxing_opt_exclude_recent_days: 2,
  lingxing_neg_min_clicks: 15,
  lingxing_bid_min_clicks: 15,
  lingxing_scale_min_orders: 3,
  lingxing_harvest_min_orders: 3,
  lingxing_bid_step_pct: 15,
  lingxing_cooldown_days: 7,
  lingxing_bid_floor: 0.02,
  lingxing_bid_ceiling: 0,
  lingxing_fast_lane_enabled: false,
  lingxing_fast_lane_max_pct: 15,
  cockpit_sync_enabled: false,
  cockpit_sync_minutes: 30,
  cockpit_sync_days: 7,
  bi_sync_enabled: false,
  bi_backfill_days: 90,
  bi_currency: "CNY",
  mail_address: "",
  mail_password: "",
  mail_imap_host: "",
  mail_imap_port: 0,
  mail_smtp_host: "",
  mail_smtp_port: 0,
  mail_enabled: false,
  mail_poll_minutes: 5,
  mail_auto_draft: false,
  hermes_bin: "",
  codex_bin: "",
  claude_bin: "",
  kiro_cli_bin: "",
  hermes_db: "",
  codex_db: "",
  feishu_codex_db: "",
  kiro_gateway_db: "",
  kiro_cli_db: "",
  kiro_cli_sessions_dir: "",
  claude_projects_dir: "",
  ivyea_sessions_dir: "",
  dsh_sessions_dir: "",
  hermes_node_bin: "",
  bun_bin: "",
  global_agent: "",
  custom_agents: [],
  agent_models: "",
  agent_cli_concurrency: 3,
  antigravity_bin: "",
  grok_bin: "",
});

export const ENV_MAP = Object.freeze({
  apimart_key: "APIMART_KEY",
  text_ai_providers: "IVYEA_OPS_TEXT_AI_PROVIDERS",
  ivyea_agent_url: "IVYEA_AGENT_URL",
  ivyea_agent_token: "IVYEA_AGENT_TOKEN",
  ivyea_agent_auto_start: "IVYEA_AGENT_AUTO_START",
  ivyea_agent_provider: "IVYEA_AGENT_PROVIDER",
  ivyea_agent_model: "IVYEA_AGENT_MODEL",
  ivyea_agent_api_key: "IVYEA_AGENT_API_KEY",
  ivyea_agent_api_key_ref: "IVYEA_AGENT_API_KEY_REF",
  ivyea_agent_base_url: "IVYEA_AGENT_BASE_URL",
  ivyea_agent_headers: "IVYEA_AGENT_HEADERS_JSON",
  ivyea_agent_timeout_ms: "IVYEA_AGENT_TIMEOUT_MS",
  ivyea_agent_retry_max: "IVYEA_AGENT_RETRY_MAX",
  ivyea_agent_retry_base_ms: "IVYEA_AGENT_RETRY_BASE_MS",
  ivyea_agent_external_enabled: "IVYEA_AGENT_EXTERNAL_ENABLED",
  sellersprite_browser_enabled: "SELLERSPRITE_BROWSER_ENABLED",
  listing_publish_execution_enabled: "LISTING_PUBLISH_EXECUTION_ENABLED",
  deepseek_api_key: "DEEPSEEK_API_KEY",
  sorftime_key: "SORFTIME_KEY",
  openai_api_key: "OPENAI_API_KEY",
  brain_root: "IVYEA_OPS_BRAIN_ROOT",
  alert_webhook: "IVYEA_OPS_ALERT_WEBHOOK",
  alert_app_id: "IVYEA_OPS_ALERT_APP_ID",
  alert_app_secret: "IVYEA_OPS_ALERT_APP_SECRET",
  alert_chat_id: "IVYEA_OPS_ALERT_CHAT_ID",
  alert_feishu_domain: "IVYEA_OPS_ALERT_FEISHU_DOMAIN",
  alert_threshold: "IVYEA_OPS_ALERT_THRESHOLD",
  alert_sustain: "IVYEA_OPS_ALERT_SUSTAIN",
  alert_cooldown: "IVYEA_OPS_ALERT_COOLDOWN",
  hermes_bin: "IVYEA_OPS_HERMES_BIN",
  codex_bin: "IVYEA_OPS_CODEX_BIN",
  claude_bin: "IVYEA_OPS_CLAUDE_BIN",
  kiro_cli_bin: "IVYEA_OPS_KIRO_CLI_BIN",
  hermes_db: "IVYEA_OPS_HERMES_DB",
  codex_db: "IVYEA_OPS_CODEX_DB",
  feishu_codex_db: "IVYEA_OPS_FEISHU_CODEX_DB",
  kiro_gateway_db: "IVYEA_OPS_KIRO_GATEWAY_DB",
  kiro_cli_db: "IVYEA_OPS_KIRO_CLI_DB",
  kiro_cli_sessions_dir: "IVYEA_OPS_KIRO_CLI_SESSIONS_DIR",
  claude_projects_dir: "IVYEA_OPS_CLAUDE_PROJECTS_DIR",
  ivyea_sessions_dir: "IVYEA_OPS_IVYEA_SESSIONS_DIR",
  dsh_sessions_dir: "IVYEA_OPS_DSH_SESSIONS_DIR",
  hermes_node_bin: "IVYEA_OPS_HERMES_NODE_BIN",
  bun_bin: "IVYEA_OPS_BUN_BIN",
});

export const SETTINGS_PATH = "hub_settings.json";
export const MASTER_KEY_PATH = ".master.key";
export const SECRET_PREFIX = "enc:v1:";
export const AES_KEY_BYTES = 32;
export const AES_NONCE_BYTES = 12;
export const AES_TAG_BYTES = 16;
export const FLAG = "models_migrated";

function dataDirFrom(options) {
  if (options && typeof options === "object" && !Buffer.isBuffer(options)) {
    return resolveDataDir(options.dataDir);
  }
  return resolveDataDir(options);
}

function base64UrlEncodePadded(value) {
  return Buffer.from(value)
    .toString("base64")
    .replaceAll("+", "-")
    .replaceAll("/", "_");
}

function base64UrlDecode(value) {
  if (typeof value !== "string" || !/^[A-Za-z0-9_-]*={0,2}$/.test(value)) return null;
  const unpadded = value.replace(/=+$/, "");
  if (unpadded.length % 4 === 1) return null;
  const padded = unpadded + "=".repeat((4 - (unpadded.length % 4)) % 4);
  try {
    return Buffer.from(padded.replaceAll("-", "+").replaceAll("_", "/"), "base64");
  } catch {
    return null;
  }
}

const SECRET_HINT = /(key|secret|token|password|passwd|credential|cookie)/i;
const NOT_SECRET_KEYS = new Set(["password_hash", "hermes_api_key_env", "skill_market_pubkey"]);

export function isSecretKey(name) {
  return !NOT_SECRET_KEYS.has(name) && SECRET_HINT.test(String(name || ""));
}

export function isEncrypted(value) {
  return typeof value === "string" && value.startsWith(SECRET_PREFIX);
}

function masterKeyPath(dataDir) {
  return join(dataDirFrom(dataDir), MASTER_KEY_PATH);
}

function readMasterKey(path) {
  const encoded = readFileSync(path, "utf8").trim();
  const key = base64UrlDecode(encoded);
  if (!key || key.length !== AES_KEY_BYTES) {
    throw new Error(`主密钥长度不对：${path}`);
  }
  return key;
}

/** Read the Python-compatible base64 master key, creating it on first use. */
export function masterKey(options = {}) {
  const dataDir = dataDirFrom(options);
  const path = masterKeyPath(dataDir);
  try {
    return readMasterKey(path);
  } catch (error) {
    if (error?.code !== "ENOENT") throw error;
  }

  mkdirSync(dataDir, { recursive: true });
  const key = randomBytes(AES_KEY_BYTES);
  let fd;
  try {
    // O_EXCL plus mode 0600 matches Python's os.open(..., O_CREAT|O_EXCL, 0o600).
    fd = openSync(path, "wx", 0o600);
    writeFileSync(fd, base64UrlEncodePadded(key), "ascii");
    closeSync(fd);
    return key;
  } catch (error) {
    if (fd !== undefined) {
      try { closeSync(fd); } catch {}
    }
    // Another process may have created the key between the read and create.
    if (error?.code === "EEXIST") return readMasterKey(path);
    throw error;
  }
}

export function encrypt(plaintext, options = {}) {
  if (typeof plaintext !== "string" || plaintext === "") return plaintext;
  if (isEncrypted(plaintext)) return plaintext;
  const nonce = randomBytes(AES_NONCE_BYTES);
  const cipher = createCipheriv("aes-256-gcm", masterKey(options), nonce);
  const ciphertext = Buffer.concat([cipher.update(plaintext, "utf8"), cipher.final()]);
  return SECRET_PREFIX + base64UrlEncodePadded(Buffer.concat([nonce, ciphertext, cipher.getAuthTag()]));
}

export function decrypt(value, options = {}) {
  if (!isEncrypted(value)) return value;
  try {
    const raw = base64UrlDecode(value.slice(SECRET_PREFIX.length));
    if (!raw || raw.length < AES_NONCE_BYTES + AES_TAG_BYTES) throw new Error("密文格式不正确");
    const nonce = raw.subarray(0, AES_NONCE_BYTES);
    const tag = raw.subarray(raw.length - AES_TAG_BYTES);
    const ciphertext = raw.subarray(AES_NONCE_BYTES, raw.length - AES_TAG_BYTES);
    const decipher = createDecipheriv("aes-256-gcm", masterKey(options), nonce);
    decipher.setAuthTag(tag);
    return Buffer.concat([decipher.update(ciphertext), decipher.final()]).toString("utf8");
  } catch (error) {
    // Do not include the setting name or value in the warning: this is a
    // deliberate fail-closed path for a missing/corrupt key or tampering.
    console.warn(`[ivyea-ops-node] settings decrypt failed: ${error?.name || "Error"}`);
    return "";
  }
}

export function encryptMapping(data, options = {}) {
  if (!data || typeof data !== "object" || Array.isArray(data)) return {};
  return Object.fromEntries(Object.entries(data).map(([key, value]) => [
    key,
    isSecretKey(key) && typeof value === "string" ? encrypt(value, options) : value,
  ]));
}

export function decryptMapping(data, options = {}) {
  if (!data || typeof data !== "object" || Array.isArray(data)) return {};
  return Object.fromEntries(Object.entries(data).map(([key, value]) => [
    key,
    typeof value === "string" ? decrypt(value, options) : value,
  ]));
}

export function readSettingsFile(dataDir = resolveDataDir()) {
  try {
    const value = JSON.parse(readFileSync(join(dataDirFrom(dataDir), SETTINGS_PATH), "utf8"));
    return value && typeof value === "object" && !Array.isArray(value) ? value : {};
  } catch {
    return {};
  }
}

export function readDecryptedSettingsFile(dataDir = resolveDataDir()) {
  return decryptMapping(readSettingsFile(dataDir), { dataDir });
}

function envValue(key, env, defaults) {
  const envKey = ENV_MAP[key];
  const value = envKey ? String(env?.[envKey] ?? "") : "";
  if (!value) return undefined;
  const defaultValue = defaults[key];
  if (Number.isInteger(defaultValue)) {
    const parsed = Number.parseInt(value, 10);
    if (Number.isInteger(parsed)) return parsed;
  }
  return value;
}

export function getSetting(key, { dataDir = resolveDataDir(), env = process.env, defaultValue } = {}) {
  const stored = readDecryptedSettingsFile(dataDir);
  const value = stored[key];
  if (value !== undefined && value !== null && value !== "") return value;
  const fromEnv = envValue(key, env, DEFAULT_SETTINGS);
  if (fromEnv !== undefined) return fromEnv;
  return Object.hasOwn(DEFAULT_SETTINGS, key) ? DEFAULT_SETTINGS[key] : defaultValue;
}

export function loadSettings({ dataDir = resolveDataDir() } = {}) {
  const stored = readDecryptedSettingsFile(dataDir);
  const result = { ...DEFAULT_SETTINGS };
  for (const key of Object.keys(DEFAULT_SETTINGS)) {
    if (Object.hasOwn(stored, key)) result[key] = stored[key];
  }
  return result;
}

function redactCustomDataSources(value) {
  let parsed = value;
  if (typeof value === "string") {
    if (!value.trim()) return value;
    try { parsed = JSON.parse(value); } catch { return ""; }
  }
  if (!Array.isArray(parsed)) return "";
  const redacted = parsed.filter((item) => item && typeof item === "object").map((item) => {
    const result = { ...item };
    const auth = item.auth && typeof item.auth === "object" ? { ...item.auth } : {};
    result.auth = { ...auth, value: "", value_set: Boolean(String(auth.value || "").trim()) };
    const headers = item.headers && typeof item.headers === "object" && !Array.isArray(item.headers) ? item.headers : {};
    result.headers = Object.fromEntries(Object.keys(headers).map((key) => [key, ""]));
    result.headers_set = Object.keys(headers).filter((key) => Boolean(String(headers[key] || "").trim())).sort();
    return result;
  });
  return JSON.stringify(redacted);
}

export function visibleSettings({ dataDir = resolveDataDir() } = {}) {
  const settings = loadSettings({ dataDir });
  // Keep the existing Node safety boundary for the bcrypt administrator hash.
  // Other secret settings are intentionally decrypted here, matching Python's
  // authenticated /api/settings response and the frontend SecretInput contract.
  settings.password_hash = "";
  if (Object.hasOwn(settings, "custom_data_sources")) {
    settings.custom_data_sources = redactCustomDataSources(settings.custom_data_sources);
  }
  delete settings.models_migrated;
  delete settings.lingxing_accounts;
  return settings;
}

export function settingsResponse(options = {}) {
  return { settings: visibleSettings(options), secret_keys: [...SECRET_KEYS] };
}

export function configuredValue(key, options = {}) {
  const value = getSetting(key, options);
  return typeof value === "string" ? value.trim() : Boolean(value);
}

function settingsPath(dataDir) {
  return join(dataDirFrom(dataDir), SETTINGS_PATH);
}

function atomicWriteJson(path, value) {
  const tmp = `${path}.tmp`;
  writeFileSync(tmp, JSON.stringify(value, null, 2), "utf8");
  renameSync(tmp, path);
}

export function saveSettings(updates, options = {}) {
  if (!updates || typeof updates !== "object" || Array.isArray(updates)) {
    throw new TypeError("settings must be an object");
  }
  const dataDir = dataDirFrom(options);
  mkdirSync(dataDir, { recursive: true });
  const current = loadSettings({ dataDir });
  for (const [key, value] of Object.entries(updates)) {
    if (Object.hasOwn(DEFAULT_SETTINGS, key)) current[key] = value;
  }
  const raw = readSettingsFile(dataDir);
  const kept = Object.fromEntries(Object.entries(raw).filter(([key]) => Object.hasOwn(RETIRED_SETTINGS, key)));
  atomicWriteJson(settingsPath(dataDir), encryptMapping({ ...kept, ...current }, { dataDir }));
  return current;
}

export function decryptSettingsFileInPlace(options = {}) {
  const dataDir = dataDirFrom(options);
  const path = settingsPath(dataDir);
  const raw = readSettingsFile(dataDir);
  let changed = 0;
  const decrypted = Object.fromEntries(Object.entries(raw).map(([key, value]) => {
    if (!isEncrypted(value)) return [key, value];
    changed += 1;
    return [key, decrypt(value, { dataDir })];
  }));
  if (changed) atomicWriteJson(path, decrypted);
  return changed;
}

function settingString(config, key) {
  return String(config?.[key] ?? "").trim();
}

export function planSettingsMigration(config) {
  const out = {};
  if (!settingString(config, "image_base_url")) {
    if (settingString(config, "image_api_key") || settingString(config, "apimart_key")) {
      out.image_base_url = settingString(config, "apimart_base") || "https://api.apimart.ai/v1";
      out.image_api_key = settingString(config, "image_api_key") || settingString(config, "apimart_key");
      out.image_model = settingString(config, "image_model") || "gpt-image-2";
    }
  } else if (!settingString(config, "image_api_key") && settingString(config, "apimart_key")) {
    out.image_api_key = settingString(config, "apimart_key");
  }

  if (!(settingString(config, "vision_api_key") && settingString(config, "vision_model"))) {
    if (settingString(config, "assistant_api_key") && settingString(config, "assistant_vision_model")) {
      Object.assign(out, {
        vision_provider: settingString(config, "assistant_provider"),
        vision_api_key: settingString(config, "assistant_api_key"),
        vision_base_url: settingString(config, "assistant_base_url"),
        vision_model: settingString(config, "assistant_vision_model"),
      });
    } else if (settingString(config, "openai_api_key")) {
      Object.assign(out, {
        vision_provider: "openai",
        vision_api_key: settingString(config, "openai_api_key"),
        vision_base_url: "",
        vision_model: "gpt-4o",
      });
    } else if (
      settingString(config, "assistant_api_key") &&
      settingString(config, "assistant_model") &&
      settingString(config, "assistant_provider") !== "deepseek" &&
      (settingString(config, "assistant_provider") !== settingString(config, "ivyea_agent_provider") ||
        settingString(config, "assistant_model") !== settingString(config, "ivyea_agent_model"))
    ) {
      Object.assign(out, {
        vision_provider: settingString(config, "assistant_provider"),
        vision_api_key: settingString(config, "assistant_api_key"),
        vision_base_url: settingString(config, "assistant_base_url"),
        vision_model: settingString(config, "assistant_model"),
      });
    }
  }
  return out;
}

export function brainCandidate(config) {
  if (settingString(config, "ivyea_agent_provider") || settingString(config, "ivyea_agent_api_key")) return {};
  if (settingString(config, "assistant_provider") && settingString(config, "assistant_api_key")) {
    return {
      ivyea_agent_provider: settingString(config, "assistant_provider"),
      ivyea_agent_api_key: settingString(config, "assistant_api_key"),
      ivyea_agent_model: settingString(config, "assistant_model"),
      ivyea_agent_base_url: settingString(config, "assistant_base_url"),
    };
  }
  if (settingString(config, "deepseek_api_key")) {
    return {
      ivyea_agent_provider: "deepseek",
      ivyea_agent_api_key: settingString(config, "deepseek_api_key"),
      ivyea_agent_model: "deepseek-flash",
      ivyea_agent_base_url: "",
    };
  }
  return {};
}

function legacySettings({ dataDir, env }) {
  return Object.fromEntries(Object.entries(RETIRED_SETTINGS).map(([key, fallback]) => {
    const value = getSetting(key, { dataDir, env, defaultValue: fallback });
    return [key, value || fallback];
  }));
}

/** Run the startup migration once; a failed write is warning-only and retries next boot. */
export function runSettingsMigration(options = {}) {
  const dataDir = dataDirFrom(options);
  const env = options && typeof options === "object" ? (options.env || process.env) : process.env;
  try {
    if (loadSettings({ dataDir })[FLAG]) return false;
    const config = { ...legacySettings({ dataDir, env }), ...loadSettings({ dataDir }) };
    const migrated = planSettingsMigration(config);
    saveSettings({ ...migrated, [FLAG]: true }, { dataDir });
    return true;
  } catch (error) {
    console.warn(`[ivyea-ops-node] settings migration deferred: ${error?.name || "Error"}`);
    return false;
  }
}

export function adoptBrain(agentReady, options = {}) {
  if (agentReady) return false;
  const dataDir = dataDirFrom(options);
  const env = options && typeof options === "object" ? (options.env || process.env) : process.env;
  const config = { ...legacySettings({ dataDir, env }), ...loadSettings({ dataDir }) };
  const candidate = brainCandidate(config);
  if (!Object.keys(candidate).length) return false;
  saveSettings(candidate, { dataDir });
  return true;
}
