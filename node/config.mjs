import { readFileSync } from "node:fs";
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
  "lingxing_mcp_key",
  "lingxing_openapi_secret",
  "vision_api_key",
  "mail_password",
]);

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
  ivyea_agent_base_url: "",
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
  ivyea_agent_base_url: "IVYEA_AGENT_BASE_URL",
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
export const SECRET_PREFIX = "enc:v1:";

export function isEncrypted(value) {
  return typeof value === "string" && value.startsWith(SECRET_PREFIX);
}

export function readSettingsFile(dataDir = resolveDataDir()) {
  try {
    const value = JSON.parse(readFileSync(join(resolveDataDir(dataDir), SETTINGS_PATH), "utf8"));
    return value && typeof value === "object" && !Array.isArray(value) ? value : {};
  } catch {
    return {};
  }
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
  const stored = readSettingsFile(dataDir);
  const value = stored[key];
  if (value !== undefined && value !== null && value !== "") return value;
  const fromEnv = envValue(key, env, DEFAULT_SETTINGS);
  if (fromEnv !== undefined) return fromEnv;
  return Object.hasOwn(DEFAULT_SETTINGS, key) ? DEFAULT_SETTINGS[key] : defaultValue;
}

export function loadSettings({ dataDir = resolveDataDir() } = {}) {
  const stored = readSettingsFile(dataDir);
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
  const stored = readSettingsFile(dataDir);
  const settings = loadSettings({ dataDir });
  // The Python endpoint decrypts values before returning them. Node deliberately
  // does not implement AES-GCM in this read slice: an enc:v1 value becomes an
  // empty input instead of leaking ciphertext. Legacy plaintext remains readable
  // for compatibility, except password_hash which is never a UI setting.
  for (const key of Object.keys(settings)) {
    if (key === "password_hash" || isEncrypted(stored[key])) settings[key] = "";
  }
  if (Object.hasOwn(stored, "custom_data_sources")) {
    settings.custom_data_sources = redactCustomDataSources(stored.custom_data_sources);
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
