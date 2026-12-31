import Icon from "../../components/Icon";
import { MetaItem, PageHeader, Switch } from "../../components/ds";
import { Suspense, useCallback, useEffect, useState } from "react";
import { lazyRetry } from "../../lib/lazyRetry";
import { Link, useLocation } from "react-router-dom";
import SheetSelect from "../../components/SheetSelect";
import {
  getSettings, patchSettings, getHealth, changePassword,
  autodetectSettings, selfCheckSettings,
  type HubSettings, type HealthResp, type SelfCheckResp,
} from "../../api/settings";
import { installAgentStreamUrl } from "../../api/setup";
import {
  listMcpTokens, issueMcpToken, revokeMcpToken, getMcpClientConfig,
  type McpToken, type IssuedToken,
} from "../../api/mcp";
import {
  getNotifyConfig, testNotify, getBudget,
  type NotifyConfig, type BudgetStatus,
} from "../../api/notify";
import {
  FONT_OPTIONS, ZOOM_OPTIONS, WEIGHT_OPTIONS, LOGO_OPTIONS,
  getFontId, getZoom, getWeight, getLogoPref, applyFont, applyZoom, applyWeight, applyLogo,
  type LogoPref,
} from "../../lib/appearance";
import BrandLogo from "../../components/BrandLogo";
import { ImageChoices } from "../../components/ImageSource";
import { useAuth } from "../../App";
import { errText } from "../../lib/errText";
import {
  Dot, Field, LLMModelBlock, ModelNameInput, SecretInput, Section, Tag, TestButton, TxtInput,
  type SaveStatus,
} from "./settings/fields";
import Fold, { FoldGroup } from "./settings/Fold";
import DeskSection from "./settings/DeskSection";
import ProjectLinks from "./settings/ProjectLinks";
import SearchSection from "./settings/SearchSection";
import ConnectionCenter from "./settings/ConnectionCenter";
import AgentSettingsGroup from "./settings/AgentSettingsGroup";
import { onAgentChanged } from "../../lib/agentEvents";
import { showSettingsSection } from "../../lib/settingsNav";
import { getGlobalAgent, type GlobalAgentOverview } from "../../api/globalAgent";
const UsersPanel = lazyRetry(() => import("./Users"));
const ShoppingSettings = lazyRetry(() => import("./shopping/Settings"));
const DataGateway = lazyRetry(() => import("./settings/DataGateway"));

function AutodetectPanel({ onApply }: {
  onApply: (suggestions: Partial<Record<keyof HubSettings, string>>) => void;
}) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [suggestions, setSuggestions] = useState<Partial<Record<keyof HubSettings, string>>>({});
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [err, setErr] = useState("");

  const scan = async () => {
    setLoading(true); setErr("");
    try {
      const r = await autodetectSettings();
      if (!r?.suggestions || typeof r.suggestions !== "object" || Array.isArray(r.suggestions)
          || Object.values(r.suggestions).some((value) => typeof value !== "string")) {
        throw new Error("未返回有效路径，请重新检测");
      }
      setSuggestions(r.suggestions);
      setSelected(new Set(Object.keys(r.suggestions)));
      setOpen(true);
    } catch (e: any) { setErr(errText(e, "检测失败")); }
    finally { setLoading(false); }
  };

  const apply = () => {
    const filtered: Partial<Record<keyof HubSettings, string>> = {};
    for (const k of Object.keys(suggestions)) {
      if (selected.has(k)) (filtered as any)[k] = (suggestions as any)[k];
    }
    onApply(filtered); setOpen(false);
  };

  const toggle = (k: string) => setSelected(prev => {
    const next = new Set(prev);
    if (next.has(k)) next.delete(k); else next.add(k);
    return next;
  });

  const entries = Object.entries(suggestions);

  return (
    <div className="hs-autodetect">
      <button className="hs-autodetect-btn" onClick={scan} disabled={loading} type="button">
        {loading ? "扫描中…" : "自动检测路径"}
      </button>
      {err && <div className="hs-autodetect-err">{err}</div>}
      {open && (
        <div className="hs-autodetect-modal-backdrop" onClick={() => setOpen(false)}>
          <div className="hs-autodetect-modal" onClick={(e) => e.stopPropagation()}>
            <div className="hs-autodetect-modal-hd">
              <div>
                <div className="hs-section-title">扫描到 {entries.length} 项</div>
                <div className="hs-section-desc">勾选项点「应用」后写入对应字段（只填当前为空的字段）。</div>
              </div>
              <button className="hs-test-btn" onClick={() => setOpen(false)} type="button">取消</button>
            </div>
            {entries.length === 0 ? (
              <div className="terminal-empty" style={{ padding: 20 }}>没有可建议的项。</div>
            ) : (
              <>
                <div className="hs-autodetect-list">
                  {entries.map(([k, v]) => (
                    <label key={k} className="hs-autodetect-item">
                      <input type="checkbox" checked={selected.has(k)} onChange={() => toggle(k)} />
                      <span className="hs-autodetect-key">{k}</span>
                      <span className="hs-autodetect-val">{v}</span>
                    </label>
                  ))}
                </div>
                <div className="hs-autodetect-modal-ft">
                  <button className="hs-test-btn" onClick={() => setSelected(new Set(entries.map(([k]) => k)))} type="button">全选</button>
                  <button className="hs-test-btn" onClick={() => setSelected(new Set())} type="button">清空</button>
                  <button className="hs-save-btn" onClick={apply} disabled={selected.size === 0} type="button" style={{ marginLeft: "auto" }}>
                    应用 {selected.size} 项 →
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}


// ── Health panel (simplified) ─────────────────────────────────────────────────

/**
 * 系统状态 + 一键自检，合成一块。
 *
 * 以前是固定三列网格，每格要塞「状态 · 名称 · 说明 · 按钮」，宽度不够，按钮被切成
 * 「重装/修」、说明被截成「已配…」；自检又是上面单独一张卡。现在一行一项：名称、状态、
 * 完整说明（长了换行）、按钮各占一列，分「核心服务 / 外部 Agent」两组。
 *
 * 状态分三种颜色：没就绪且影响使用的红 / 橙，**可选项没装没配是灰色**（外部 Agent、
 * 第二家市场数据源）——以前一律红叉，看着像系统坏了一半。
 */
type InstallableComponent = "ivyea-agent" | "legacy" | "hermes" | "codex" | "claude" | "all";
type Need = "must" | "should" | "optional";

function HealthPanel() {
  const [health, setHealth] = useState<HealthResp | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const [installing, setInstalling] = useState<string | null>(null);
  const [installLog, setInstallLog] = useState<string[]>([]);
  const [selfBusy, setSelfBusy] = useState(false);
  const [selfRes, setSelfRes] = useState<SelfCheckResp | null>(null);
  const [selfErr, setSelfErr] = useState("");

  const check = useCallback(async () => {
    setLoading(true); setErr("");
    try { setHealth(await getHealth()); }
    catch (e: any) { setErr(e?.message || "检测失败"); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { check(); }, [check]);

  const runSelfCheck = async () => {
    setSelfBusy(true); setSelfErr(""); setSelfRes(null);
    try { setSelfRes(await selfCheckSettings()); }
    catch (e: any) { setSelfErr(errText(e, "自检失败")); }
    finally { setSelfBusy(false); }
  };

  const installComponent = useCallback((component: InstallableComponent) => {
    if (installing) return;
    setInstalling(component);
    setInstallLog([]);
    const es = new EventSource(installAgentStreamUrl(component));
    es.onmessage = (ev) => {
      const line = ev.data as string;
      if (line === "__DONE__") {
        es.close();
        setInstalling(null);
        setInstallLog(prev => [...prev, "✓ 安装/修复完成，正在重新检测…"]);
        check();
      } else if (line === "__ERROR__") {
        es.close();
        setInstalling(null);
        setInstallLog(prev => [...prev, "✗ 安装失败，可查看上方日志后重试"]);
      } else {
        setInstallLog(prev => [...prev, line]);
      }
    };
    es.onerror = () => {
      es.close();
      setInstalling(null);
      setInstallLog(prev => [...prev, "连接中断，请稍后重试"]);
    };
  }, [check, installing]);

  // 市场数据有一家就够：都没配才算「该配」，配了一家时另一家是可选
  const anyMarket = !!(health?.sorftime?.ok || health?.sellersprite?.ok);
  const groups: { title: string; rows: { label: string; key: string; nested?: string; install?: InstallableComponent; need: Need }[] }[] = [
    { title: "核心服务", rows: [
      { label: "IvyeaAgent 内置服务", key: "ivyea_agent", install: "ivyea-agent", need: "must" },
      { label: "主脑", key: "ai_chain", nested: "text", need: "must" },
      { label: "看图", key: "ai_chain", nested: "vision", need: "should" },
      { label: "生图", key: "image", need: "should" },
      { label: "Sorftime", key: "sorftime", need: anyMarket ? "optional" : "should" },
      { label: "卖家精灵", key: "sellersprite", need: anyMarket ? "optional" : "should" },
    ] },
    { title: "外部 Agent（可选）", rows: [
      { label: "Hermes", key: "runners", nested: "hermes", install: "hermes", need: "optional" },
      { label: "Codex", key: "runners", nested: "codex", install: "codex", need: "optional" },
      { label: "Claude", key: "runners", nested: "claude", install: "claude", need: "optional" },
      { label: "DeepSeek Harness（dsh）", key: "runners", nested: "dsh", need: "optional" },
      { label: "Kiro", key: "runners", nested: "kiro", need: "optional" },
    ] },
  ];

  const get = (row: { key: string; nested?: string }) => {
    if (!health) return undefined;
    const top = (health as any)[row.key];
    return row.nested ? top?.[row.nested] : top;
  };

  const shortDetail = (detail: string): string => {
    if (!detail) return "";
    if (detail.startsWith("/") && detail.length > 64) {
      const last = detail.split("/").filter(Boolean).pop() ?? detail;
      return "…/" + last;
    }
    return detail;
  };

  const isInstallErrorLine = (line: string): boolean => {
    return /(^|\s)(ERROR|Error|error|失败|中断|exited with code|Traceback)/.test(line);
  };

  const all = groups.flatMap((g) => g.rows).filter((r) => get(r) !== undefined);
  const ready = all.filter((r) => get(r)?.ok).length;
  // 市场数据是「任意一家就行」：两家都没配只算一项要处理，不是两项
  const isMarket = (r: { key: string }) => r.key === "sorftime" || r.key === "sellersprite";
  const problems = all.filter((r) => !get(r)?.ok && r.need !== "optional" && !isMarket(r)).length
    + (health && !anyMarket ? 1 : 0);
  const pending = loading || (!health && !err);

  return (
    <div className="hsx" data-tour="settings-health">
      <div className="hsx-hd">
        <div className="hsx-sum">
          {pending ? <span className="hsx-muted">检测中…</span> : !health ? (
            // 检测请求本身失败：别显示「0/0 项就绪 · 必需的都好了」，那等于说一切正常
            <span className="hsx-bad">没检测成功，状态未知</span>
          ) : (
            <>
              <b className="dsx-num">{ready}/{all.length}</b> 项就绪
              {problems > 0 ? <span className="hsx-bad">{problems} 项要处理</span> : <span className="hsx-good">必需的都好了</span>}
            </>
          )}
        </div>
        <div className="hsx-acts">
          <button type="button" className="hs-test-btn" onClick={check} disabled={loading}>{loading ? "检测中…" : "重新检测"}</button>
          <button type="button" className="hs-test-btn" onClick={runSelfCheck} disabled={selfBusy}
                  title="对每个已配置的项真实调用一次，查出「配了但用不了」的">
            {selfBusy ? "测试中…（每项真实调用一次）" : "全部真实测一遍"}
          </button>
        </div>
      </div>
      {err && <div className="hsx-err">{err}</div>}

      {groups.map((g) => (
        <section key={g.title} className="hsx-group">
          <h4>{g.title}</h4>
          <ul>
            {g.rows.map((row) => {
              const item = get(row);
              if (health && item === undefined) return null;   // 后端没有这一项（老版本）就不画
              const ok = !!item?.ok;
              const tone = pending ? "wait" : ok ? "ok" : row.need === "must" ? "bad" : row.need === "should" ? "warn" : "off";
              const word = pending ? "…" : ok ? "就绪"
                : row.need === "optional" ? (row.install || row.key === "runners" ? "未安装" : "未配置")
                : "没就绪";
              const full = item?.detail || "";
              return (
                <li key={row.label} className={"hsx-row is-" + tone}>
                  <span className="hsx-name">
                    {row.label}
                    {/* 视觉是三档链：光一个「就绪」说不清能到什么程度，档位徽标补上 */}
                    {typeof item?.tier === "number" && item.tier > 0 && (
                      <span className="hs-tier-chip" data-tier={item.tier} title={item.tier_label || ""}>T{item.tier}</span>
                    )}
                  </span>
                  <span className="hsx-state">{word}</span>
                  {/* 说明和状态一个意思（「未安装」写两遍）时不重复 */}
                  <span className="hsx-detail" title={full}>{full.trim() === word ? "" : shortDetail(full)}</span>
                  <span className="hsx-act">
                    {row.install && (
                      <button type="button" className="hs-test-btn" disabled={!!installing}
                        // 检测为已安装也给：版本坏了 / 不兼容时也报「就绪」，藏掉按钮就没处修了
                        onClick={() => installComponent(row.install!)}
                        title={ok ? "已安装，可重装/修复以替换损坏或不兼容的版本" : undefined}>
                        {installing === row.install ? "安装中…" : ok ? "重装" : "安装"}
                      </button>
                    )}
                  </span>
                </li>
              );
            })}
          </ul>
        </section>
      ))}

      {(selfRes || selfErr) && (
        <section className="hsx-group hsx-self">
          <h4>真实测试结果
            {selfRes && <small>通过 {selfRes.ok} · 失败 {selfRes.err} · 未配置 {selfRes.skip}</small>}
          </h4>
          {selfErr && <div className="hsx-err">{selfErr}</div>}
          {selfRes && (
            <ul>
              {/* 接口返回的格式不对时别把整个设置页带崩 */}
              {(Array.isArray(selfRes.results) ? selfRes.results : []).map((r) => (
                <li key={r.key} className={"hsx-row is-" + (r.status === "ok" ? "ok" : r.status === "err" ? "bad" : "off")}>
                  <span className="hsx-name">{r.label}</span>
                  <span className="hsx-state">{r.status === "ok" ? "通过" : r.status === "err" ? "失败" : "未配置"}</span>
                  <span className="hsx-detail" title={r.detail}>{r.detail}</span>
                  <span className="hsx-act" />
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {installLog.length > 0 && (
        <div className="hs-install-log" role="log" aria-live="polite">
          {installLog.slice(-80).map((line, i) => (
            <div key={`${i}-${line}`} className={isInstallErrorLine(line) ? "err" : undefined}>
              {line || " "}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ── Change password ───────────────────────────────────────────────────────────

function ChangePassword() {
  const [old, setOld] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [status, setStatus] = useState<SaveStatus>("idle");
  const [msg, setMsg] = useState("");

  const save = async () => {
    if (next !== confirm) { setMsg("两次输入的新密码不一致"); return; }
    if (next.length < 8) { setMsg("新密码至少 8 位"); return; }
    setMsg(""); setStatus("saving");
    try {
      await changePassword(old, next);
      setStatus("ok"); setMsg("密码已更新");
      setOld(""); setNext(""); setConfirm("");
      setTimeout(() => { setStatus("idle"); setMsg(""); }, 3000);
    } catch (e: any) {
      setStatus("error"); setMsg(errText(e, "修改失败"));
      setTimeout(() => setStatus("idle"), 3000);
    }
  };

  return (
    <div className="hs-section">
      <div className="hs-section-hd">
        <div>
          <div className="hs-section-title">账号安全</div>
          <div className="hs-section-desc">
            新密码至少 8 位。请保存到密码管理器，下次登录使用新密码。
          </div>
        </div>
      </div>
      <div className="hs-fields">
        <div className="hs-row3">
          <Field label="当前密码">
            <SecretInput value={old} onChange={setOld} placeholder="当前密码" />
          </Field>
          <Field label="新密码">
            <SecretInput value={next} onChange={setNext} placeholder="至少 8 位" />
          </Field>
          <Field label="确认新密码">
            <SecretInput value={confirm} onChange={setConfirm} placeholder="再次输入" />
          </Field>
        </div>
        {msg && <div className={"hs-pw-msg" + (status === "ok" ? " ok" : " err")}>{msg}</div>}
      </div>
      <div className="hs-section-ft">
        <button type="button" className={"hs-save-btn" + (status !== "idle" ? " hs-save-" + status : "")}
          onClick={save} disabled={status === "saving"}>
          {status === "saving" ? "保存中…" : status === "ok" ? "✓ 已更新" : status === "error" ? "× 失败" : "修改密码"}
        </button>
      </div>
    </div>
  );
}

// ── Main page ─────────────────────────────────────────────────────────────────

const EMPTY: HubSettings = {
  vision_provider: "", vision_model: "", vision_api_key: "", vision_base_url: "",
  ivyea_agent_url: "http://127.0.0.1:8765", ivyea_agent_token: "", ivyea_agent_auto_start: true,
  ivyea_agent_provider: "", ivyea_agent_model: "", ivyea_agent_api_key: "", ivyea_agent_base_url: "",
  image_source: "agent", image_model: "", image_api_key: "", image_base_url: "",
  sorftime_key: "", sif_key: "", sellersprite_key: "", source_canary_enabled: false,
  brain_root: "",
  alert_webhook: "", alert_app_id: "", alert_app_secret: "", alert_chat_id: "",
  alert_feishu_domain: "feishu",
  alert_threshold: 80, alert_sustain: 5, alert_cooldown: 30,
  terminal_url: "",
  hermes_bin: "", codex_bin: "", claude_bin: "", kiro_cli_bin: "",
  dsh_bin: "", dsh_sessions_dir: "",
  hermes_db: "", codex_db: "", feishu_codex_db: "",
  kiro_gateway_db: "", kiro_cli_db: "", kiro_cli_sessions_dir: "",
  claude_projects_dir: "", hermes_node_bin: "", bun_bin: "",
  autofix_enabled: false,
  skill_market_enabled: false,
  skill_market_url: "",
  skill_market_pubkey: "",
  skill_market_allow_class_b: false,
  notify_webhook: "",
  notify_events: "",
  ai_budget_monthly_usd: 0,
};

// ── 外观 / 显示：字体族 + 全局字号（即时生效 + localStorage，无后端）───────────────
/** 通知渠道与 AI 预算。管理员专属；非管理员拿到 403 就整块不渲染。 */

function NotifySection({
  vals, set, save,
}: {
  vals: Partial<HubSettings>;
  set: <K extends keyof HubSettings>(k: K, v: HubSettings[K]) => void;
  save: (keys: (keyof HubSettings)[], vals: Partial<HubSettings>) => Promise<void>;
}) {
  const [cfg, setCfg] = useState<NotifyConfig | null>(null);
  const [budget, setBudget] = useState<BudgetStatus | null>(null);
  const [denied, setDenied] = useState(false);
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; detail: string } | null>(null);

  const reload = useCallback(async () => {
    try {
      const [c, b] = await Promise.all([getNotifyConfig(), getBudget()]);
      setCfg(c);
      setBudget(b);
    } catch {
      setDenied(true);
    }
  }, []);
  useEffect(() => { void reload(); }, [reload]);

  if (denied) return null;

  const picked: string[] = (() => {
    const raw = (vals.notify_events || "").trim();
    if (!raw) return cfg?.enabled_events || [];
    try {
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed.map(String) : [];
    } catch { return []; }
  })();

  const toggle = (key: string) => {
    const next = picked.includes(key) ? picked.filter((k) => k !== key) : [...picked, key];
    set("notify_events", JSON.stringify(next));
  };

  const runTest = async () => {
    setTesting(true);
    setResult(null);
    try {
      // 先把地址存下来再测 —— 否则用户改了输入框直接点测试，测的还是旧地址，
      // 结果对不上会让人以为是通知功能坏了。
      await save(["notify_webhook"], vals);
      setResult(await testNotify());
      await reload();
    } catch {
      setResult({ ok: false, detail: "保存或发送失败" });
    } finally { setTesting(false); }
  };

  const CHANNEL_LABEL: Record<string, string> = {
    feishu: "飞书", dingtalk: "钉钉", wecom: "企业微信",
    slack: "Slack", generic: "自定义接收端",
  };

  return (
    <Section
      title="通知与 AI 预算"
      desc="机器在那头跑，人在别处。任务挂了、这个月花超了，直接推到你手机上。"
      keys={["notify_webhook", "notify_events", "ai_budget_monthly_usd"]}
      vals={vals} onSave={save}
    >
      <Field
        label="通知地址（Webhook）"
        hint={<>
          支持飞书、钉钉、企业微信、Slack 和自建接收端 —— <b>粘进来就行，是哪一家我们自己认</b>。
          {cfg?.webhook_set && cfg.channel && <>当前识别为「{CHANNEL_LABEL[cfg.channel] || cfg.channel}」。</>}
          {" "}报文里只有事件类型、任务名和时间，<b>不含任何店铺数据或密钥</b>。
        </>}
      >
        <div className="hs-key-inline">
          <TxtInput value={vals.notify_webhook || ""} onChange={(v) => set("notify_webhook", v)}
            placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/…" />
          <button className="hs-test-btn" onClick={runTest} disabled={testing || !vals.notify_webhook}>
            {testing ? "发送中…" : "发条测试消息"}
          </button>
        </div>
        {result && (
          <div className="ms" style={{ marginTop: 6, color: result.ok ? "var(--acc)" : "var(--red)" }}>
            {result.ok ? "✓ " : "× "}{result.detail}
          </div>
        )}
      </Field>

      {cfg && (
        <Field label="发哪些事" hint="默认只发需要你动手的三类。每跑完一个任务都响一次的机器人，三天就会被静音。">
          <div style={{ display: "flex", flexWrap: "wrap", gap: 12 }}>
            {Object.entries(cfg.events).map(([key, label]) => (
              <label key={key} className="hs-toggle-line" style={{ margin: 0 }}>
                <input type="checkbox" checked={picked.includes(key)} onChange={() => toggle(key)} />
                <span>{label}</span>
              </label>
            ))}
          </div>
        </Field>
      )}

      <Field
        label="每月 AI 预算（美元）"
        hint={<>
          填 0 表示不设预算。超了会推一条通知，<b>每月只提醒一次</b>，
          且<b>不会掐掉正在跑的任务</b> —— 这是按公开价目表对 token 的本地估算，不是账单，
          拿估算值去停用户的活儿，错一次就是事故。
        </>}
      >
        <TxtInput value={String(vals.ai_budget_monthly_usd ?? 0)}
          onChange={(v) => set("ai_budget_monthly_usd", Number(v) || 0)} placeholder="0" />
        {budget?.enabled && (
          <div className="ms" style={{ marginTop: 6 }}>
            {budget.month} {budget.known ? <>已用 <b>${budget.spend_usd.toFixed(2)}</b> / ${budget.limit_usd.toFixed(2)}
              （{Math.round(budget.ratio * 100)}%）{budget.exceeded && <span style={{ color: "var(--red)" }}> · 已超</span>}</>
              : <>用量未取得 · 预算 ${budget.limit_usd.toFixed(2)}</>}
          </div>
        )}
      </Field>
    </Section>
  );
}

/** 对外 MCP：把这台机器的亚马逊能力开放给 Claude Desktop / Cursor 等客户端。
 *
 *  管理员专属。非管理员拿到 403，这一整块就不渲染 —— 与其给他一个点了报错的
 *  面板，不如干脆不出现。 */
function McpSection() {
  const [tokens, setTokens] = useState<McpToken[] | null>(null);
  const [denied, setDenied] = useState(false);
  const [endpoint, setEndpoint] = useState("");
  const [name, setName] = useState("");
  const [allowWrite, setAllowWrite] = useState(false);
  const [ttl, setTtl] = useState(0);
  const [fresh, setFresh] = useState<IssuedToken | null>(null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState("");

  const reload = useCallback(async () => {
    try {
      const [list, cfg] = await Promise.all([listMcpTokens(), getMcpClientConfig()]);
      setTokens(list.tokens);
      setEndpoint(cfg.endpoint);
    } catch {
      setDenied(true);
    }
  }, []);
  useEffect(() => { void reload(); }, [reload]);

  if (denied) return null;

  const issue = async () => {
    setBusy(true);
    try {
      setFresh(await issueMcpToken(name || "未命名", allowWrite ? ["read", "write"] : ["read"], ttl));
      setName("");
      await reload();
    } finally { setBusy(false); }
  };

  const revoke = async (t: McpToken) => {
    if (!window.confirm(`撤销「${t.name}」？用它连着的客户端会立刻断开，且无法恢复。`)) return;
    await revokeMcpToken(t.id);
    if (fresh?.id === t.id) setFresh(null);
    await reload();
  };

  const snippet = JSON.stringify({
    mcpServers: {
      "ivyea-ops": {
        type: "http",
        url: endpoint || "http://<你的 IvyeaOps 地址>/api/mcp",
        headers: { Authorization: `Bearer ${fresh?.token || "<粘贴你的令牌>"}` },
      },
    },
  }, null, 2);

  const copy = async (text: string, what: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(what);
      setTimeout(() => setCopied(""), 2000);
    } catch { /* 剪贴板在非 HTTPS 下不可用，用户可以手动选中复制 */ }
  };

  const when = (ts: number | null) =>
    ts ? new Date(ts * 1000).toLocaleString("zh-CN", { hour12: false }) : "—";

  return (
    <div className="hs-section">
      <div className="hs-section-hd">
        <div>
          <div className="hs-section-title">对外 MCP（让别的 AI 用上你的数据）</div>
          <div className="hs-section-desc">
            生成一个令牌，Claude Desktop、Cursor 或任何支持 MCP 的客户端就能调用这台机器上的广告结论、
            知识库和关键词调研。<b>令牌指向的是你自己的服务器</b> —— 数据不经过我们，也不经过任何第三方云。
          </div>
        </div>
      </div>
      <div className="hs-fields">
        <div className="hs-agent-card hs-agent-card-wide">
          <div className="hs-agent-card-title">新建令牌</div>
          <div className="hs-agent-card-desc">
            明文<b>只显示这一次</b>，关掉就再也拿不到（服务端只存哈希）。丢了就撤销重发。
          </div>
          <div className="hs-test-row" style={{ marginTop: 8, gap: 8, flexWrap: "wrap" }}>
            <TxtInput value={name} onChange={setName} placeholder="用途备注，如「我的 MacBook 上的 Claude」" />
            <SheetSelect className="hs-input" value={String(ttl)} onChange={(v) => setTtl(Number(v))}
              title="有效期" options={[
                { value: "0", label: "永久有效" },
                { value: "30", label: "30 天后过期" },
                { value: "90", label: "90 天后过期" },
                { value: "365", label: "一年后过期" },
              ]} />
            <button className="hs-save-btn" onClick={issue} disabled={busy}>
              {busy ? "生成中…" : "生成令牌"}
            </button>
          </div>
          <label className="hs-toggle-line">
            <input type="checkbox" checked={allowWrite} onChange={(e) => setAllowWrite(e.target.checked)} />
            <span>
              允许写操作（改广告投放）——
              <b>默认不给</b>。做分析的令牌不该顺带具备改你真实投放的能力。
            </span>
          </label>
          {fresh && (
            <div className="hs-agent-card" style={{ marginTop: 10, borderColor: "var(--acc)" }}>
              <div className="hs-agent-card-title">令牌已生成 —— 现在复制，之后看不到了</div>
              <code style={{ display: "block", wordBreak: "break-all", padding: "8px 0" }}>{fresh.token}</code>
              <button className="hs-test-btn" onClick={() => copy(fresh.token, "token")}>
                {copied === "token" ? "✓ 已复制" : "复制令牌"}
              </button>
            </div>
          )}
        </div>

        <div className="hs-agent-card hs-agent-card-wide">
          <div className="hs-agent-card-title">客户端配置</div>
          <div className="hs-agent-card-desc">
            粘进 Claude Desktop 的 <code>claude_desktop_config.json</code> 或 Cursor 的 <code>mcp.json</code>，重启客户端即可。
            对方机器要能访问到这个地址；<b>暴露到公网时务必套 HTTPS</b> —— 令牌是明文放在请求头里的。
          </div>
          <pre style={{ overflowX: "auto", fontSize: "var(--fs-12)", margin: "8px 0" }}>{snippet}</pre>
          <button className="hs-test-btn" onClick={() => copy(snippet, "cfg")}>
            {copied === "cfg" ? "✓ 已复制" : "复制配置"}
          </button>
        </div>

        <div className="hs-agent-card hs-agent-card-wide">
          <div className="hs-agent-card-title">已发出的令牌</div>
          {tokens === null ? (
            <div className="hs-agent-card-desc">加载中…</div>
          ) : tokens.length === 0 ? (
            <div className="hs-agent-card-desc">还没有发过令牌。</div>
          ) : (
            <table className="hs-table" style={{ width: "100%", fontSize: "var(--fs-13)" }}>
              <thead>
                <tr>
                  <th style={{ textAlign: "left" }}>备注</th>
                  <th style={{ textAlign: "left" }}>权限</th>
                  <th style={{ textAlign: "left" }}>最后使用</th>
                  <th style={{ textAlign: "left" }}>过期</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {tokens.map((t) => (
                  <tr key={t.id} style={t.revoked ? { opacity: 0.45 } : undefined}>
                    <td>{t.name}</td>
                    <td>{t.scopes.includes("write") ? "读 + 写" : "只读"}</td>
                    {/* 显示最后使用时间，用户才判断得出哪个令牌早就该撤销了 */}
                    <td>{t.revoked ? "已撤销" : when(t.last_used_at)}</td>
                    <td>{t.expires_at ? when(t.expires_at) : "永久"}</td>
                    <td>
                      {!t.revoked && (
                        <button className="hs-test-btn" onClick={() => revoke(t)}>撤销</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
}

export function AppearanceSection() {
  // 用 router 的 hash 而不是 window.location.hash + hashchange：应用内 navigate 走的是
  // history.pushState，**pushState 不派发 hashchange**，只听那个事件在站内点根本不响。
  const { hash } = useLocation();
  const [fontId, setFontId] = useState(getFontId());
  const [zoom, setZoom] = useState(getZoom());
  const [weight, setWeight] = useState(getWeight());
  const [logo, setLogo] = useState<LogoPref>(getLogoPref());

  // 账户菜单里的「字体与字号」深链到这里（/hub-settings#appearance）。
  //
  // 这里踩过两次，两次的表现都是"点了没反应，停在设置首页"：
  //
  // 1. **滚一次是不够的。** 这一页的内容是异步来的（设置值、健康检查、MCP 列表…），
  //    挂载那一帧页面还很短，滚过去之后上面的内容陆续到达、把目标一路往下推，
  //    最终停在的位置和目标毫无关系。所以要**滚到位置稳定为止**。
  // 2. **已经在这一页时不会重新挂载。** 用户在设置页里点账户菜单的「字体与字号」，
  //    路由只是加了个 hash，组件不重挂，useEffect 不再跑 —— 所以依赖里要有 hash。
  //    **别用 window 的 hashchange**：应用内 navigate 走 pushState，不派发那个事件。
  useEffect(() => {
    let raf = 0;
    let timer = 0;
    const scrollToSelf = () => {
      window.clearTimeout(timer);
      cancelAnimationFrame(raf);
      let lastTop = Number.NaN;
      let stableFor = 0;
      const deadline = Date.now() + 3000;   // 兜底：再长也不能一直滚下去
      const step = () => {
        const el = document.getElementById("appearance");
        if (!el) return;
        const top = el.getBoundingClientRect().top;
        el.scrollIntoView({ block: "start", behavior: "smooth" });
        // 连续两次量到的位置一致（±2px）才算稳了 —— 说明上面的内容不再增高。
        stableFor = Math.abs(top - lastTop) < 2 ? stableFor + 1 : 0;
        lastTop = top;
        if (stableFor >= 2 || Date.now() > deadline) {
          el.classList.add("hs-section-hit");         // 到了要能看出来
          window.setTimeout(() => el.classList.remove("hs-section-hit"), 1600);
          return;
        }
        timer = window.setTimeout(() => { raf = requestAnimationFrame(step); }, 160);
      };
      raf = requestAnimationFrame(step);
    };

    if (hash === "#appearance") scrollToSelf();
    return () => {
      window.clearTimeout(timer);
      cancelAnimationFrame(raf);
    };
    // hash 进依赖：从别的页面跳进来、以及已经在这一页时再点一次，都要滚。
  }, [hash]);

  const onFont = (id: string) => { setFontId(id); applyFont(id); };
  const onZoom = (v: number) => { setZoom(v); applyZoom(v); };
  const onWeight = (v: number) => { setWeight(v); applyWeight(v); };
  const onLogo = (v: LogoPref) => { setLogo(v); applyLogo(v); };
  return (
    <div className="hs-section">
      <div className="hs-section-hd">
        <div>
          <div className="hs-section-title">外观 / 显示</div>
          <div className="hs-section-desc">
            调整全局字体和字号，让界面更清晰。改动即时生效，仅影响当前设备（不上传、不影响他人）。
          </div>
        </div>
      </div>
      <div className="hs-fields">
        <div className="hs-agent-grid">
          <div className="hs-agent-card">
            <div className="hs-agent-card-title">字体</div>
            <div className="hs-agent-card-desc">
              默认「跟随主题」。想更好看就选「Inter + 系统中文 · 推荐」——
              数字和英文换成 Inter，汉字仍用系统里最好的那支（苹方 / 雅黑），只多下 48KB。
              想让每台机器长得一模一样，选「思源黑体 · 内置字库」（自带字库，首次约 2MB）。
            </div>
            <div style={{ marginTop: 8 }}>
              <SheetSelect className="hs-input" value={fontId} onChange={onFont} title="选择字体"
                options={FONT_OPTIONS.map((o) => ({ value: o.id, label: o.label }))} />
            </div>
          </div>

          <div className="hs-agent-card">
            <div className="hs-agent-card-title">字号</div>
            <div className="hs-agent-card-desc">整体缩放界面（含图标与间距），等同浏览器的放大/缩小。</div>
            <div className="hs-test-row" style={{ marginTop: 8, gap: 6, flexWrap: "wrap" }}>
              {ZOOM_OPTIONS.map((o) => {
                const active = Math.abs(zoom - o.value) < 1e-6;
                return (
                  <button key={o.id} type="button" className="hs-test-btn" aria-pressed={active} onClick={() => onZoom(o.value)}
                    style={active ? { borderColor: "var(--acc)", color: "var(--acc)" } : undefined}>
                    {o.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="hs-agent-card">
            <div className="hs-agent-card-title">字重（加粗）</div>
            <div className="hs-agent-card-desc">觉得字太细可调粗。只加粗正文，标题不受影响；手机、桌面都生效。</div>
            <div className="hs-test-row" style={{ marginTop: 8, gap: 6, flexWrap: "wrap" }}>
              {WEIGHT_OPTIONS.map((o) => {
                const active = weight === o.value;
                return (
                  <button key={o.id} type="button" className="hs-test-btn" aria-pressed={active} onClick={() => onWeight(o.value)}
                    style={active ? { borderColor: "var(--acc)", color: "var(--acc)" } : undefined}>
                    {o.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="hs-agent-card">
            <div className="hs-agent-card-title">Logo 颜色</div>
            <div className="hs-agent-card-desc">
              默认跟随主题：绿色系主题用品牌原色，蓝 / 紫 / 橙 / 红这些主题换成主题色，朱墨用墨色。想一直看原色就选「始终品牌原色」。
            </div>
            <div className="hs-test-row" style={{ marginTop: 8, gap: 6, flexWrap: "wrap", alignItems: "center" }}>
              <BrandLogo className="hs-logo-preview" />
              {LOGO_OPTIONS.map((o) => (
                <button key={o.id} type="button" className="hs-test-btn" aria-pressed={logo === o.id} onClick={() => onLogo(o.id)}
                  style={logo === o.id ? { borderColor: "var(--acc)", color: "var(--acc)" } : undefined}>
                  {o.label}
                </button>
              ))}
            </div>
          </div>

          <div className="hs-agent-card" style={{ gridColumn: "1 / -1" }}>
            <div className="hs-agent-card-title">预览</div>
            <div style={{ marginTop: 6, fontSize: "var(--fs-14)", lineHeight: 1.8, color: "var(--t)" }}>
              IvyeaOps 广告优化 · Listing 诊断 · 知识库检索 — The quick brown fox 0123456789
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}


/** 说明文字的显隐开关。
 *
 *  **默认必须是"显示"。** 这些说明装的不是废话，是操作指引 ——「登录 sorftime.com
 *  → 账户设置 → API」「留空 = 不带 Token」「保存后自动注册为 MCP 数据源」。默认藏
 *  起来，第一次配置的人打开就是一排空输入框，不知道 key 从哪儿来。所以只记住
 *  "用户主动关过"这件事：嫌烦的人点一次永久清爽，新用户第一次进来照样有指引。 */
const HS_HELP_KEY = "ivyea-ops.hs.help";

function useHelpVisible(): [boolean, (v: boolean) => void] {
  const [on, setOn] = useState<boolean>(() => {
    try { return localStorage.getItem(HS_HELP_KEY) !== "off"; } catch { return true; }
  });
  const set = (v: boolean) => {
    setOn(v);
    try { localStorage.setItem(HS_HELP_KEY, v ? "on" : "off"); } catch { /* 隐私模式下存不了，不影响本次会话 */ }
  };
  return [on, set];
}

/**
 * 系统配置。
 *
 * 首屏是连接中心（settings/ConnectionCenter）：全局智能体、领星、亚马逊、市场数据、飞书，
 * 每张卡只问连上必需的那两三项。其余区块收成一行一行的折叠项，点开才渲染 ——
 * 原来是一整页 11 个区块、57 个输入项的长滚动，常用的和几乎用不到的挤在一起。
 *
 * 存储键、默认值一个没改：这是纯界面的重排，老用户已有的配置原样显示在新位置。
 *
 * @param focusSection 深链要落到的分区 id（对话框传进来）。折叠项的 id 就是它，
 *   命中的那一项以展开态渲染 —— 目标在折叠里没渲染出来，滚动就无从谈起
 *   （「字体与字号」点了没反应，当年就是这个原因）。`conn:<id>` 直接展开那张连接卡。
 *   直接打开 /hub-settings#appearance 这种带 hash 的地址也一样。
 */
export default function HubSettings({ focusSection = "" }: { focusSection?: string } = {}) {
  const [helpOn, setHelpOn] = useHelpVisible();
  // 「智能体」一组里每家自己的设置卡（有 settings_panel 的那几家）：要知道本机有谁、谁是全局
  const [agents, setAgents] = useState<GlobalAgentOverview | null>(null);
  // 订阅登录、通知、对外 MCP、用户管理只给管理员看：后端那几个端点也是 require_admin，
  // 这里只是别把一个按下去必然 403 的按钮摆在普通用户面前。
  const { role } = useAuth();
  const isAdmin = role === "admin";
  const { hash } = useLocation();
  const target = focusSection || (hash ? decodeURIComponent(hash.slice(1)) : "");
  const [vals, setVals] = useState<HubSettings>(EMPTY);
  const [loading, setLoading] = useState(true);
  const [loadErr, setLoadErr] = useState("");

  useEffect(() => {
    if (!isAdmin) return undefined;
    const load = () => { getGlobalAgent().then(setAgents).catch(() => undefined); };  // 读不到就不显示这一组
    load();
    return onAgentChanged(load);
  }, [isAdmin]);

  useEffect(() => {
    getSettings()
      .then(r => { setVals({ ...EMPTY, ...r.settings }); setLoading(false); })
      .catch(e => { setLoadErr(String(errText(e, "加载失败"))); setLoading(false); });
  }, []);

  const set = useCallback(<K extends keyof HubSettings>(k: K, v: HubSettings[K]) => {
    setVals(prev => ({ ...prev, [k]: v }));
  }, []);

  const save = useCallback(async (keys: (keyof HubSettings)[], current: Partial<HubSettings>) => {
    const patch: Partial<HubSettings> = {};
    for (const k of keys) (patch as Record<string, unknown>)[k] = current[k];
    await patchSettings(patch);
  }, []);

  const applySuggestions = useCallback(async (sug: Partial<Record<keyof HubSettings, string>>) => {
    const patch: Partial<HubSettings> = {};
    for (const [k, v] of Object.entries(sug)) {
      if (v) (patch as Record<string, unknown>)[k] = v;
    }
    if (Object.keys(patch).length === 0) return;
    const r = await patchSettings(patch);
    setVals({ ...EMPTY, ...r.settings });
  }, []);

  const at = (id: string) => target === id;
  useEffect(() => {
    if (!loading && isAdmin && !focusSection && ["market-gateway","market-warehouse","desk","pangolinfo"].includes(target)) {
      showSettingsSection(target === "market-warehouse" ? "market-gateway" : target);
    }
  }, [loading, isAdmin, target, focusSection]);

  if (loading) return (
    <div aria-busy="true" aria-live="polite" style={{ display: "grid", gap: 12, maxWidth: 720 }}>
      {Array.from({ length: 5 }).map((_, i) => (
        <div key={i} className="card" style={{ padding: 14 }}>
          <div className="skeleton line sm" />
          <div className="skeleton" style={{ height: 30, marginTop: 8, borderRadius: 4 }} />
        </div>
      ))}
    </div>
  );
  if (loadErr) return <div className="hs-error">加载失败：{loadErr}</div>;

  const budget = Number(vals.ai_budget_monthly_usd) || 0;
  return (
    <div className={"hs-page" + (helpOn ? "" : " hs-quiet")}>
      <PageHeader title="系统配置"
        meta={<MetaItem>先把下面几张卡连上，其余按需再开</MetaItem>}
        actions={
          <label className="hsx-help" title={helpOn ? "隐藏每一项的说明文字，只留标签和输入框" : "显示每一项的说明文字（含取 key 的步骤）"}>
            <Switch checked={helpOn} onChange={setHelpOn} />显示说明
          </label>
        } />

      <ConnectionCenter vals={vals} set={set} save={save} isAdmin={isAdmin} focus={target} />
      {isAdmin && <div className="hsf-list"><Fold id="market-gateway" title="本机数据仓" defaultOpen={at("market-gateway") || at("market-warehouse")}
        summary="查销量、关键词和店铺库存 · 管理账号授权">
        <Suspense fallback={<div className="skeleton line lg" />}><DataGateway initialRecords={at("market-warehouse")} /></Suspense>
      </Fold></div>}

      {isAdmin && <div className="hsf-list"><Fold id="pangolinfo" title="AI 购物推荐监测" defaultOpen={at("pangolinfo")}
        summary="Pangolinfo · Amazon Alexa 接口、积分与每日预算">
        <Suspense fallback={<div className="skeleton line lg" />}><ShoppingSettings /></Suspense>
      </Fold></div>}

      {/* 各家智能体自己的设置（IvyeaAgent 的模型 / 服务 / 订阅登录…）：一家一张卡，卡头写它在不在用。
          以前 IvyeaAgent 的这些挂在「AI 模型」连接卡下面，和全局智能体的状态挤在一起（2026-12-15 维护者点名）。
          选谁当全局在上面「全局智能体」连接卡里。 */}
      {isAdmin && agents && <AgentSettingsGroup ov={agents} vals={vals} set={set} save={save} isAdmin={isAdmin} at={at} />}

      <FoldGroup id="more" title="更多设置">
        <Fold id="vision" title="看图模型" defaultOpen={at("vision")}
          summary={vals.vision_model || "主脑能看图就不用配"}>
        <Section
          title="看图模型"
          desc={<>Listing 成图质检、竞品套图分析、聊天里发的图用它。主脑自己能看图时<b>不用配</b>；
            主脑是纯文字模型（比如 DeepSeek）时在这里补一个能看图的，硅基流动的 Qwen3-VL 有免费档。</>}
          keys={["vision_provider", "vision_model", "vision_api_key", "vision_base_url"]}
          vals={vals} onSave={save}
          actions={vals.vision_provider && vals.vision_api_key
            ? <TestButton settingKey="vision_api_key" value={vals.vision_api_key} label="测试连通" /> : undefined}
        >
          <LLMModelBlock
            providerKey="vision_provider" modelKey="vision_model"
            apiKeyKey="vision_api_key" baseUrlKey="vision_base_url"
            slot="vision" hintKind="vision"
            inherit={vals.ivyea_agent_provider ? [{
              label: "沿用主脑账号",
              title: "抄主脑那套厂商、密钥和地址，只需再挑一个能看图的模型",
              run: () => {
                set("vision_provider", vals.ivyea_agent_provider);
                set("vision_api_key", vals.ivyea_agent_api_key);
                set("vision_base_url", vals.ivyea_agent_base_url);
              },
            }] : undefined}
            vals={vals} set={set}
          />
        </Section>
        </Fold>

        <Fold id="image" title="生图模型" defaultOpen={at("image")}
          summary={vals.image_source==="agent" ? "跟随全局智能体" : "独立图片 API · "+(vals.image_model||"默认模型")}>
        <Section
          title="作图来源"
          desc="Listing、Bot、任务台和图片翻译共用。保存后生效，切换来源会保留已有的接口配置。"
          keys={vals.image_source==="api"?["image_source", "image_base_url", "image_api_key", "image_model"]:["image_source"]}
          vals={vals} onSave={save}
          actions={vals.image_source==="api"&&<TestButton settingKey="image_base_url" value={vals.image_base_url} label="测试接口（先保存）" />}
        >
          <ImageChoices value={vals.image_source} onChange={v=>set("image_source",v)}/>
          {vals.image_source==="api"&&<div className="hs-row2">
            <Field label="接口地址" hint="兼容 /images/generations 的接口，填到 /v1。">
              <TxtInput value={vals.image_base_url} onChange={v => set("image_base_url", v)} placeholder="https://api.example.com/v1" />
            </Field>
            <Field label="API Key">
              <SecretInput value={vals.image_api_key} onChange={v => set("image_api_key", v)} placeholder="sk-..." />
            </Field>
            <Field label="模型名称" hint="点右边从平台的清单里挑；拉不到清单就照平台文档手填。">
              <ModelNameInput
                slot="image"
                provider="" baseUrl={vals.image_base_url} apiKey={vals.image_api_key}
                value={vals.image_model} onChange={v => set("image_model", v)}
                placeholder="gpt-image-2" hintKind="image"
                fallbackModels={["gpt-image-2", "gpt-image-1", "dall-e-3", "flux-1.1-pro",
                                 "flux-kontext-pro", "seedream-4.0", "Tongyi-MAI/Z-Image-Turbo"]}
              />
            </Field>
          </div>}
        </Section>
        </Fold>

        {isAdmin && (
          <Fold id="search" title="网页搜索" defaultOpen={at("search")}
            summary="Agent 联网查资料用；不配也能用内置的">
            <SearchSection />
          </Fold>
        )}

        {isAdmin && (
          <Fold id="notify" title="通知与 AI 预算" defaultOpen={at("notify")}
            summary={[vals.notify_webhook ? "已设通知地址" : "没设通知地址", budget > 0 ? `每月 ${budget} 美元` : "不限预算"].join(" · ")}>
            <NotifySection vals={vals} set={set} save={save} />
          </Fold>
        )}

        <Fold id="ai-optional" title="功能开关" defaultOpen={at("ai-optional")}
          summary={`能力市场 ${vals.skill_market_enabled ? "开" : "关"} · 自动修复 ${vals.autofix_enabled ? "开" : "关"}`}>
        <Section
          title="功能开关"
          keys={["autofix_enabled", "skill_market_enabled", "skill_market_url", "skill_market_pubkey",
            "skill_market_allow_class_b"]}
          vals={vals} onSave={save}
        >
          <div className="hs-agent-card hs-agent-card-wide">
            <div className="hs-agent-card-title"><Tag kind="opt">功能</Tag>能力市场（门道社区）</div>
            <div className="hs-agent-card-desc">
              从门道社区浏览并安装 Skill。<b>默认关闭</b>：它会向社区发起请求，而 IvyeaOps 的默认立场是数据不出你的机器。
              开启后也只在你主动浏览或安装时联网 —— 请求匿名、不带机器标识、不回传任何使用统计；装过的 Skill 落在本地，断网照常用。
              安装前会先给你看这个 Skill 的能力清单，确认后才落盘。
            </div>
            <label className="hs-toggle-line">
              <input type="checkbox" checked={vals.skill_market_enabled}
                onChange={e => set("skill_market_enabled", e.target.checked)} />
              <span>{vals.skill_market_enabled ? "能力市场已开启（Skill 中心 → 社区市场）" : "能力市场已关闭"}</span>
            </label>
            {vals.skill_market_enabled && (
              <>
                <label className="hs-toggle-line">
                  <input type="checkbox" checked={!!vals.skill_market_allow_class_b}
                    onChange={e => set("skill_market_allow_class_b", e.target.checked)} />
                  <span>
                    允许一键安装<b>含可执行脚本</b>的技能（B 类）——
                    {vals.skill_market_allow_class_b ? "已开启" : "默认关闭"}
                  </span>
                </label>
                <div className="hs-hint" style={{ marginTop: -4, marginBottom: 10 }}>
                  关着的时候<b>不是不能用</b>：安装包随时可以下载下来自己审、自己放进技能库。
                  打开只是省掉手动那步 —— 每次安装仍会把脚本清单逐条列出来让你确认。
                  这类技能里的代码会在 Agent 用到它时在你机器上运行，
                  而社区内容<b>未经官方审计</b>。
                </div>
                <Fold id="market-source" title="换市场源" summary="自建镜像的地址和公钥" nav={false} sub>
                <Field label="市场地址" hint={<>留空用默认的门道社区。可换成自建镜像 —— 换源之后仍会校验安装包的校验和与签名。</>}>
                  <TxtInput value={vals.skill_market_url} onChange={v => set("skill_market_url", v)}
                    placeholder="https://mendao.ivyea.com/api/market" />
                </Field>
                <Field label={<><Tag kind="opt">可选</Tag>市场公钥</>}
                  hint={<>用于校验安装包签名。留空则只校验 sha256（能证明"没传坏"，但证明不了"是那边发布的那份"）。</>}>
                  <TxtInput value={vals.skill_market_pubkey} onChange={v => set("skill_market_pubkey", v)}
                    placeholder="base64 编码的 Ed25519 公钥" />
                </Field>
                </Fold>
              </>
            )}
          </div>

          <div className="hs-agent-card hs-agent-card-wide">
            <div className="hs-agent-card-title"><Tag kind="opt">功能</Tag>自动修复 Bug</div>
            <div className="hs-agent-card-desc">开启后，功能报错时弹窗询问是否 AI 修复；在隔离副本中排查，你审核 diff 后应用。默认关闭。</div>
            <label className="hs-toggle-line">
              <input type="checkbox" checked={vals.autofix_enabled}
                onChange={e => set("autofix_enabled", e.target.checked)} />
              <span>{vals.autofix_enabled ? "自动修复已开启" : "自动修复已关闭"}</span>
            </label>
          </div>
        </Section>
        </Fold>

        {isAdmin && (
          <Fold id="mcp" title="对外 MCP" defaultOpen={at("mcp")} summary="让 Claude Desktop / Cursor 用上这台机器的数据">
            <McpSection />
          </Fold>
        )}

        {isAdmin && (
          <Fold id="desk" title="电脑节点" defaultOpen={at("desk")} summary="连接 Windows 电脑，派桌面任务、确认关键操作和查看回放">
            <DeskSection />
          </Fold>
        )}

        <Fold id="appearance" title="外观" defaultOpen={at("appearance")} summary="字体 · 字号 · 字重">
          <AppearanceSection />
        </Fold>

        {isAdmin && (
          <Fold id="users" title="用户与权限" defaultOpen={at("users")} summary="审批注册 · 停用 · 板块授权">
            <Suspense fallback={<div className="skeleton line lg" />}>
              <UsersPanel embedded />
            </Suspense>
          </Fold>
        )}

        <Fold id="password" title="账号安全" defaultOpen={at("password")} summary="修改登录密码">
          <ChangePassword />
        </Fold>

        <Link to="/capabilities?tab=skills&seg=manage&sub=settings" className="hsf hsf-link">
          <span className="hsf-hd">
            <span className="hsf-title">Skill Studio 配置</span>
            <span className="hsf-sum">快照保留 · 编辑器主题 · Git 导入</span>
            <span className="hsf-go">前往<Icon name="arrow-right" size={14} /></span>
          </span>
        </Link>
      </FoldGroup>

      <FoldGroup id="legacy" title="运维" nav>
        <Fold id="health" title="系统状态" nav={false} defaultOpen={at("health")}
          summary="各服务就绪情况 · 外部 Agent 安装与修复">
          <HealthPanel />
        </Fold>
        <Fold id="ops-paths" title="路径" nav={false} defaultOpen={at("ops-paths") || at("hermes")}
          summary="外部 CLI · 用量监控数据库 · 外部终端，都能自动找到">
          <AutodetectPanel onApply={applySuggestions} />
        <Section
          title="路径"
          desc="全部留空就是自动查找。只有自动查不到时才需要填。"
          keys={["hermes_bin", "codex_bin", "claude_bin", "dsh_bin", "dsh_sessions_dir", "kiro_cli_bin", "hermes_node_bin", "bun_bin", "brain_root",
            "terminal_url", "hermes_db", "codex_db", "claude_projects_dir", "kiro_gateway_db", "kiro_cli_db",
            "kiro_cli_sessions_dir", "feishu_codex_db"]}
          vals={vals} onSave={save}
        >
          {([
            ["外部 CLI", [["claude_bin", "Claude", "PATH 自动查找"], ["codex_bin", "Codex", "PATH 自动查找"],
              ["dsh_bin", "DeepSeek Harness（dsh）", "自动查找 dsh"],
              ["hermes_bin", "Hermes", "PATH 自动查找"], ["kiro_cli_bin", "Kiro", "PATH 自动查找"],
              ["hermes_node_bin", "Hermes 的 Node 目录", "~/.hermes/node/bin"], ["bun_bin", "Bun 目录", "~/.bun/bin"]]],
            ["用量监控读哪些库", [["claude_projects_dir", "Claude 会话目录", "~/.claude/projects"],
              ["dsh_sessions_dir", "dsh 会话目录（用量统计）", "~/.dsh/sessions"],
              ["codex_db", "Codex 数据库", "~/.codex/state_5.sqlite"], ["hermes_db", "Hermes 数据库", "~/.hermes/state.db"],
              ["kiro_cli_db", "Kiro CLI 数据库", "~/.local/share/kiro-cli/data.sqlite3"],
              ["kiro_gateway_db", "Kiro Gateway 数据库", "~/kiro-gateway/usage.db"],
              ["kiro_cli_sessions_dir", "Kiro 会话目录", "~/.kiro/sessions/cli"],
              ["feishu_codex_db", "飞书 Codex 中继数据库", "自动查找"]]],
            ["其他", [["terminal_url", "外部终端地址", "https://..."], ["brain_root", "旧笔记目录", "~/brain"]]],
          ] as [string, [keyof HubSettings, string, string][]][]).map(([group, rows]) => (
            <div key={group}>
              <div className="hs-field-group-title" style={{ marginTop: 14 }}>{group}</div>
              <div className="hs-row3">
                {rows.map(([k, label, ph]) => (
                  <Field key={k} label={label}>
                    <div className="hs-key-inline">
                      <TxtInput value={String(vals[k] ?? "")} onChange={v => set(k, v as never)} placeholder={ph} />
                      {k.endsWith("_bin") && k !== "bun_bin" && k !== "hermes_node_bin" && <TestButton settingKey={k} value={String(vals[k] ?? "")} label="检测" />}
                    </div>
                  </Field>
                ))}
              </div>
            </div>
          ))}
        </Section>
        </Fold>
      </FoldGroup>

      <ProjectLinks />
    </div>
  );
}
