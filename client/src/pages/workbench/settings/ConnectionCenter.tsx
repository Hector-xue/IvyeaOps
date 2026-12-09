import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { lazyRetry } from "../../../lib/lazyRetry";
import type { HubSettings } from "../../../api/settings";
import {
  checkConnection, checkSourceHealth, getConnections, getSourceHealth, type ConnItem, type SourceHealth,
} from "../../../api/connections";
import SubscriptionLogin from "../../../components/settings/SubscriptionLogin";
import { errText } from "../../../lib/errText";
import {
  Field, ModelNameInput, PROVIDERS, ProviderPicker, SecretInput, Section, Tag,
  TestButton, TxtInput,
} from "./fields";
import { loadCustomDataSources } from "../../../lib/dataSource";
import Fold from "./Fold";
import { ConnStatusBar, StatusPill, checkedLabel } from "./ConnStatus";
import AgentUpdateRow from "./AgentUpdateRow";
import AmazonSection from "./AmazonSection";
import FeishuSection from "./FeishuSection";
import LingxingPanel from "./LingxingPanel";
import MailPanel from "./MailPanel";

const CustomDataSources = lazyRetry(() => import("./CustomDataSources"));

type Setter = <K extends keyof HubSettings>(k: K, v: HubSettings[K]) => void;
type Saver = (keys: (keyof HubSettings)[], vals: Partial<HubSettings>) => Promise<void>;

/**
 * 连接中心：系统配置的首屏（AI 模型 / 领星 / 亚马逊 / 市场数据 / 邮箱 / 飞书）。
 *
 * 一排卡片，每张只说三件事 —— 连没连上、连上了是什么（或者出了哪一类错）、什么时候查的。
 * 点卡片在下面展开它的表单：只问机器推断不出来的那两三项，点「连接」就保存并真查一次。
 * 原来分散在页面各处的高级项，收进每张卡里的「高级」折叠。
 *
 * 状态来自 /api/connections（services/connections.py）。打开页面只读缓存；
 * 超过一小时没查过的，后端在后台浅查，这里过几秒再拉一次。
 */
export default function ConnectionCenter({ vals, set, save, isAdmin, focus, only }: {
  vals: HubSettings; set: Setter; save: Saver; isAdmin: boolean;
  /** 深链：`conn:lingxing` 这种形式会直接展开那张卡。 */
  focus?: string;
  /** 只显示这几张（首启向导只放 AI 模型、领星、市场数据）。 */
  only?: string[];
}) {
  const [items, setItems] = useState<ConnItem[] | null>(null);
  const [err, setErr] = useState("");
  const [open, setOpen] = useState(() => (focus?.startsWith("conn:") ? focus.slice(5) : ""));
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const polls = useRef(0);
  const panelRef = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    try {
      const r = await getConnections();
      setItems(only ? r.items.filter((x) => only.includes(x.id)) : r.items);
      setErr("");
      // 后台正在浅查的那几张：过几秒再拉一次，最多拉几轮，别无限轮询。
      if (r.checking.length && polls.current < 6) {
        polls.current += 1;
        window.setTimeout(() => { void load(); }, 2500);
      }
    } catch (e: any) {
      setErr(errText(e, "读取连接状态失败"));
    }
    // only 是调用方写死的常量数组，不随渲染变化
  }, []);
  useEffect(() => { void load(); }, [load]);

  const upd = (it: ConnItem) => setItems((prev) => (prev || []).map((x) => (x.id === it.id ? it : x)));

  const check = useCallback(async (id: string, deep = true) => {
    setBusy((b) => ({ ...b, [id]: true }));
    try { upd(await checkConnection(id, deep)); }
    catch (e: any) {
      setItems((prev) => (prev || []).map((x) => (x.id === id
        ? { ...x, state: "error", kind_label: "检查失败", next: errText(e, "请求失败"), detail: "" } : x)));
    } finally { setBusy((b) => ({ ...b, [id]: false })); }
  }, []);

  const checkAll = () => {
    for (const it of items || []) if (it.state !== "off") void check(it.id);
  };

  useEffect(() => {
    if (open) panelRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [open]);

  const sel = items?.find((x) => x.id === open);
  const nOk = (items || []).filter((x) => x.state === "ok").length;
  const anyBusy = Object.values(busy).some(Boolean);

  return (
    <section className="cnx" id="connections" data-nav="连接">
      <div className="cnx-head">
        <h3 className="cnx-title">连接</h3>
        {items && <span className="cnx-head-sum">{nOk} / {items.length} 已连接</span>}
        <button type="button" className="dsx-btn sm cnx-head-btn" onClick={checkAll}
          disabled={!items || anyBusy}>{anyBusy ? "检查中…" : "检查全部"}</button>
      </div>
      {err && <div className="cnx-err"><b>读不到状态</b><span>{err}</span></div>}
      {!items && !err && <div className="cnx-grid">{(only || [0, 1, 2, 3, 4, 5]).map((_, i) => <div key={i} className="cnx-card cnx-skel" />)}</div>}
      {items && (
        <div className="cnx-grid">
          {items.map((it) => {
            const b = !!busy[it.id];
            const state = b ? "unchecked" : it.state;
            const drift = it.id === "market" && state === "ok" && (it.health_problems ?? 0) > 0;
            const line = drift ? `${it.summary} · 接口变了 ${it.health_problems} 处`
              : state === "ok" ? it.summary || "已连接"
              : state === "error" ? `${it.kind_label || "出错"}，点开看怎么修`
              : state === "unchecked" ? "正在检查…"
              : it.pitch;
            return (
              <button key={it.id} type="button"
                className={"cnx-card is-" + state + (drift ? " is-drift" : "") + (open === it.id ? " sel" : "")}
                aria-expanded={open === it.id}
                onClick={() => setOpen((o) => (o === it.id ? "" : it.id))}>
                <span className="cnx-card-top">
                  <span className="cnx-name">{it.name}</span>
                  <StatusPill state={it.state} busy={b} />
                </span>
                <span className="cnx-card-line">{line}</span>
                <span className="cnx-card-foot">
                  <span>{state === "ok" || state === "error" ? checkedLabel(it.checked_at) : ""}</span>
                  <span className="cnx-card-act">{it.state === "off" ? "连接" : "管理"}</span>
                </span>
              </button>
            );
          })}
        </div>
      )}

      {sel && (
        <div className="cnx-panel" ref={panelRef}>
          <div className="cnx-panel-hd">
            <h4>{sel.name}</h4>
            <button type="button" className="dsx-btn sm ghost" onClick={() => setOpen("")}>收起</button>
          </div>
          {sel.state !== "off" && <ConnStatusBar item={sel} busy={!!busy[sel.id]} onCheck={() => void check(sel.id)} />}
          <div className="cnx-panel-bd">
            {sel.id === "ai" && <AiPanel vals={vals} set={set} save={save} item={sel} isAdmin={isAdmin}
              onCheck={(deep) => check("ai", deep)} />}
            {sel.id === "lingxing" && <LingxingPanel item={sel} onItem={upd} />}
            {sel.id === "amazon" && <AmazonSection onSaved={() => check("amazon")} />}
            {sel.id === "market" && <MarketPanel vals={vals} set={set} save={save} item={sel}
              onCheck={() => check("market")} />}
            {sel.id === "mail" && <MailPanel item={sel} onItem={upd} />}
            {sel.id === "feishu" && <FeishuSection vals={vals} set={set} save={save}
              onSaved={() => check("feishu")} />}
          </div>
        </div>
      )}
    </section>
  );
}

// ── AI 模型 ──────────────────────────────────────────────────────────────────

/**
 * 主脑：全站 AI 唯一的出口。只问厂商、API Key、模型（按厂商给默认值）。
 *
 * 主脑也可能是在 IvyeaAgent 那边（命令行、订阅登录）配好的，这时 ops 这边的字段是空的：
 * 表单照样空着，上面写明已经连着什么，填了才会换掉它。
 */
function AiPanel({ vals, set, save, item, isAdmin, onCheck }: {
  vals: HubSettings; set: Setter; save: Saver; item: ConnItem; isAdmin: boolean;
  onCheck: (deep: boolean) => Promise<void>;
}) {
  const [provider, setProvider] = useState(vals.ivyea_agent_provider || "");
  const [apiKey, setApiKey] = useState(vals.ivyea_agent_api_key || "");
  const [model, setModel] = useState(vals.ivyea_agent_model || "");
  const [baseUrl, setBaseUrl] = useState(vals.ivyea_agent_base_url || "");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const info = PROVIDERS.find((p) => p.id === provider);

  const connect = async () => {
    if (!provider) { setMsg({ ok: false, text: "先选一家模型厂商" }); return; }
    if (!apiKey.trim()) { setMsg({ ok: false, text: "先填 API Key" }); return; }
    if (provider === "custom" && !baseUrl.trim()) { setMsg({ ok: false, text: "自定义接口要填地址" }); return; }
    setBusy(true); setMsg(null);
    const m = model.trim() || info?.defaultModel || "";
    const next: Partial<HubSettings> = {
      ivyea_agent_provider: provider, ivyea_agent_api_key: apiKey.trim(),
      ivyea_agent_model: m, ivyea_agent_base_url: baseUrl.trim(),
    };
    try {
      await save(Object.keys(next) as (keyof HubSettings)[], next);
      for (const [k, v] of Object.entries(next)) set(k as keyof HubSettings, v as never);
      setModel(m);
      await onCheck(true);
    } catch (e: any) {
      setMsg({ ok: false, text: errText(e, "保存失败") });
    } finally { setBusy(false); }
  };

  const recheckAfter = (fn: Saver): Saver => async (k, v) => { await fn(k, v); await onCheck(false); };

  return (
    <div className="cnx-form">
      {item.state === "ok" && !vals.ivyea_agent_provider && (
        <div className="hs-hint" style={{ marginBottom: 10 }}>
          主脑已经在 IvyeaAgent 里配好了{item.summary ? `（${item.summary}）` : ""}，不用再填。下面填了会换掉它。
        </div>
      )}
      <div className="hs-row2">
        <Field label={<><Tag kind="req">必填</Tag>模型厂商</>}>
          <ProviderPicker value={provider} onChange={(id, def) => { setProvider(id); setModel(def); if (id !== "custom") setBaseUrl(""); }} />
        </Field>
        <Field label={<><Tag kind="req">必填</Tag>API Key</>}>
          <SecretInput value={apiKey} onChange={setApiKey} placeholder={info?.envVar || "API Key"} />
        </Field>
        {provider && (
          <Field label="模型" hint={info?.defaultModel ? `不填就用 ${info.defaultModel}` : undefined}>
            <ModelNameInput slot="agent" provider={provider} baseUrl={baseUrl} apiKey={apiKey}
              value={model} onChange={setModel} placeholder={info?.defaultModel || "模型名"} />
          </Field>
        )}
        {(provider === "custom" || baseUrl) && (
          <Field label="接口地址" hint="OpenAI 兼容接口，到 /v1 为止">
            <TxtInput value={baseUrl} onChange={setBaseUrl} placeholder="https://api.example.com/v1" />
          </Field>
        )}
      </div>
      <div className="hs-hint">
        任务台、市场调研、写文案、自动化都用它。它连不上时会直接告诉你哪里坏了，不会悄悄换成别的模型。
        国内服务器推荐 DeepSeek 或硅基流动（直连、便宜）。
      </div>
      <div className="cnx-actions">
        <button className="dsx-btn sm primary" type="button" onClick={connect} disabled={busy}>
          {busy ? "连接中…（真让模型回一句话）" : "连接"}
        </button>
        {msg && <span className={"hs-test-result " + (msg.ok ? "ok" : "err")}>{msg.text}</span>}
      </div>

      <Fold id="ai-agent" title="IvyeaAgent 服务" summary="服务地址 · 版本更新 · 自动启动" nav={false} sub>
        <Section title="IvyeaAgent 服务" keys={["ivyea_agent_url", "ivyea_agent_token", "ivyea_agent_auto_start"]}
          vals={vals} onSave={recheckAfter(save)}>
          <div className="hs-agent-grid">
            <div className="hs-agent-card hs-agent-card-main">
              <div className="hs-agent-card-title">服务地址</div>
              <div className="hs-agent-card-desc">本机服务默认地址即可；远程部署时再修改。</div>
              <Field label="服务地址">
                <TxtInput value={vals.ivyea_agent_url} onChange={(v) => set("ivyea_agent_url", v)} placeholder="http://127.0.0.1:8765" />
                <TestButton settingKey="ivyea_agent_url" value={vals.ivyea_agent_url} label="测试" />
              </Field>
            </div>
            <AgentUpdateRow />
            <div className="hs-agent-card">
              <div className="hs-agent-card-title">运行方式</div>
              <div className="hs-agent-card-desc">服务未启动时，IvyeaOps 自动拉起本机 IvyeaAgent。</div>
              <label className="hs-toggle-line">
                <input type="checkbox" checked={!!vals.ivyea_agent_auto_start}
                  onChange={(e) => set("ivyea_agent_auto_start", e.target.checked)} />
                <span>{vals.ivyea_agent_auto_start ? "自动启动已开启" : "自动启动已关闭"}</span>
              </label>
            </div>
            <div className="hs-agent-card">
              <div className="hs-agent-card-title">访问认证</div>
              <div className="hs-agent-card-desc">本机 127.0.0.1 不需要；远程部署或开启认证时填写。</div>
              <Field label="IvyeaAgent Token">
                <SecretInput value={vals.ivyea_agent_token} onChange={(v) => set("ivyea_agent_token", v)} placeholder="留空 = 不带 Token" />
              </Field>
            </div>
          </div>
        </Section>
      </Fold>

      {isAdmin && (
        <Fold id="ai-oauth" title="订阅登录" summary="Claude 订阅 · Codex · Gemini · Qwen · Copilot" nav={false} sub>
          <div className="hs-hint" style={{ marginBottom: 10 }}>
            这几家不是填 API Key，而是走一次授权登录。登录后它们出现在任务台模型选择器的「已配置」分组里。
          </div>
          <SubscriptionLogin />
        </Fold>
      )}
    </div>
  );
}

// ── 市场数据 ──────────────────────────────────────────────────────────────────

const MARKET: { key: "sorftime_key" | "sif_key" | "sellersprite_key"; label: string; hint: string }[] = [
  { key: "sorftime_key", label: "Sorftime", hint: "sorftime.com → 账户设置 → API" },
  { key: "sif_key", label: "SIF", hint: "sif.com → 账户 → MCP 密钥。填了会在后台自动接成数据源（一两分钟）" },
  { key: "sellersprite_key", label: "卖家精灵", hint: "sellersprite.com → 账户 → API Key" },
];

/** 三家任填一个就能用；每一家旁边显示它自己的检查结果。 */
function MarketPanel({ vals, set, save, item, onCheck }: {
  vals: HubSettings; set: Setter; save: Saver; item: ConnItem; onCheck: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const src = (key: string) => item.sources?.find((s) => s.key === key);

  const connect = async () => {
    if (!MARKET.some((m) => (vals[m.key] || "").trim())) { setMsg("至少填一家的 Key"); return; }
    setBusy(true); setMsg("");
    try {
      await save(MARKET.map((m) => m.key), vals);
      // Key 填了 / 删了，各板块的数据源下拉（哪家可用）要立刻跟上，不用整页刷新
      void loadCustomDataSources(true);
      await onCheck();
    } catch (e: any) { setMsg(errText(e, "保存失败")); }
    finally { setBusy(false); }
  };

  return (
    <div className="cnx-form">
      <div className="cnx-src-list">
        {MARKET.map((m) => {
          const s = src(m.key);
          return (
            <div key={m.key} className="cnx-src">
              <div className="cnx-src-name">
                {m.label}
                {s && <span className={"cnx-src-st " + (s.ok ? "ok" : "bad")}>{s.ok ? "可用" : s.kind_label || "出错"}</span>}
              </div>
              <SecretInput value={vals[m.key] || ""} onChange={(v) => set(m.key, v)} placeholder={`${m.label} Key`} />
              <div className="hs-hint">{s && !s.ok ? s.detail : m.hint}</div>
            </div>
          );
        })}
      </div>
      <div className="hs-hint">任填一家就能做选品和调研；都填了按场景挑最合适的那家。卖家精灵保存后会自动接进 IvyeaAgent 的对话。</div>
      <div className="cnx-actions">
        <button className="dsx-btn sm primary" type="button" onClick={connect} disabled={busy}>
          {busy ? "连接中…" : "连接"}
        </button>
        {msg && <span className="hs-test-result err">{msg}</span>}
      </div>
      {(vals.sorftime_key || "").trim() && <SourceHealthBlock vals={vals} set={set} save={save} />}
      <Fold id="market-custom" title="其他数据源" summary="接任意 MCP 数据源" nav={false} sub>
        <Suspense fallback={<div className="skeleton line lg" />}>
          <CustomDataSources />
        </Suspense>
      </Fold>
    </div>
  );
}

// ── 数据源健康 ────────────────────────────────────────────────────────────────

const HEALTH_KIND: Record<string, string> = { contract: "接口清单", canary: "金丝雀", drift: "使用中发现" };

function ago(ts: number | null | undefined): string {
  if (!ts) return "还没查过";
  return checkedLabel(ts);
}

/**
 * Sorftime 改接口时第一时间知道：接口清单每天自动比一次（不花点），金丝雀每周真调一遍（约 30 点，可关），
 * 各板块用的时候解析出空也会记一笔。有问题时这里列出来，收件箱和通知也会提醒。
 */
function SourceHealthBlock({ vals, set, save }: { vals: HubSettings; set: Setter; save: Saver }) {
  const [h, setH] = useState<SourceHealth | null>(null);
  const [busy, setBusy] = useState<"" | "contract" | "canary">("");
  const [msg, setMsg] = useState("");

  useEffect(() => { getSourceHealth().then(setH).catch(() => setH(null)); }, []);

  const run = async (canary: boolean) => {
    setBusy(canary ? "canary" : "contract"); setMsg("");
    try { setH(await checkSourceHealth(canary)); }
    catch (e: any) { setMsg(errText(e, "检查失败")); }
    finally { setBusy(""); }
  };

  const toggle = async (on: boolean) => {
    set("source_canary_enabled", on);
    try { await save(["source_canary_enabled"], { source_canary_enabled: on }); }
    catch (e: any) { set("source_canary_enabled", !on); setMsg(errText(e, "保存失败")); }
  };

  const probs = h?.problems || [];
  const canaryOn = !!vals.source_canary_enabled;
  return (
    <div className="cnx-health">
      <div className="cnx-health-hd">
        <span className="cnx-health-title">Sorftime 接口健康</span>
        {h && <span className={"cnx-src-st " + (probs.length ? "warn" : "ok")}>
          {probs.length ? `接口变了 ${probs.length} 处` : h.contract.checked_at ? "没发现变化" : "还没查过"}
        </span>}
      </div>
      {probs.length > 0 && (
        <ul className="cnx-health-list">
          {probs.slice(0, 8).map((p) => (
            <li key={p.key}>
              <b>{p.tool}</b><span>{p.what}</span>
              <em>{HEALTH_KIND[p.kind] || p.kind}{p.where ? ` · 影响：${p.where}` : ""}</em>
            </li>
          ))}
        </ul>
      )}
      <div className="cnx-health-meta">
        <span>接口清单：{ago(h?.contract.checked_at)}{h?.contract.error ? `（${h.contract.error}）` : ""}，每天自动比一次，不花点</span>
        <span>金丝雀：{canaryOn ? (h?.canary.checked_at
          ? `${ago(h.canary.checked_at)}${h.canary.cost != null ? `，花了 ${h.canary.cost} 点` : ""}` : "还没跑过")
          : "已关"}，每周用你监控的词和 ASIN 真调一遍</span>
      </div>
      <div className="cnx-actions">
        <button className="dsx-btn sm" type="button" disabled={!!busy} onClick={() => void run(false)}>
          {busy === "contract" ? "比对中…" : "现在比对接口"}
        </button>
        <button className="dsx-btn sm ghost" type="button" disabled={!!busy} onClick={() => void run(true)}
          title="真调十几个接口并用我们的解析检查返回，约 30 点">
          {busy === "canary" ? "金丝雀跑着…（约 1 分钟）" : "跑一次金丝雀（约 30 点）"}
        </button>
        <label className="hs-toggle-line">
          <input type="checkbox" checked={canaryOn} onChange={(e) => void toggle(e.target.checked)} />
          <span>每周自动跑金丝雀</span>
        </label>
        {msg && <span className="hs-test-result err">{msg}</span>}
      </div>
    </div>
  );
}
