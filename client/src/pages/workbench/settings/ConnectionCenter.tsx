import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { lazyRetry } from "../../../lib/lazyRetry";
import type { HubSettings } from "../../../api/settings";
import {
  checkConnection, checkSourceHealth, fixSourceProblem, getConnections, getSourceHealth, recheckSourceProblem,
  type ConnItem, type SourceHealth,
} from "../../../api/connections";
import { errText } from "../../../lib/errText";
import { followAutofixJob } from "../../../api/autofix";
import { SecretInput } from "./fields";
import { loadCustomDataSources } from "../../../lib/dataSource";
import Fold from "./Fold";
import { ConnStatusBar, StatusPill, checkedLabel } from "./ConnStatus";
import GlobalAgentPanel from "./GlobalAgentPanel";
import { HS_FOLD_OPEN_EVENT } from "../../../lib/settingsNav";
import AmazonSection from "./AmazonSection";
import FeishuSection from "./FeishuSection";
import LingxingPanel from "./LingxingPanel";
import MailPanel from "./MailPanel";

const CustomDataSources = lazyRetry(() => import("./CustomDataSources"));
const DataGateway = lazyRetry(() => import("./DataGateway"));
const DataWarehouse = lazyRetry(() => import("./DataWarehouse"));

type Setter = <K extends keyof HubSettings>(k: K, v: HubSettings[K]) => void;
type Saver = (keys: (keyof HubSettings)[], vals: Partial<HubSettings>) => Promise<void>;

/**
 * 连接中心：系统配置的首屏（全局智能体 / 领星 / 亚马逊 / 市场数据 / 邮箱 / 飞书）。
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
  /** 只显示这几张（首启向导只放全局智能体、领星、市场数据）。 */
  only?: string[];
}) {
  const [items, setItems] = useState<ConnItem[] | null>(null);
  const [err, setErr] = useState("");
  // 「agents」是老深链（全局智能体以前是单独一个折叠项），现在就是 ai 这张卡
  const [open, setOpen] = useState(() => (focus === "agents" ? "ai" : focus?.startsWith("conn:") ? focus.slice(5) : ""));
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

  const checkAi = useCallback((deep: boolean) => check("ai", deep), [check]);

  const checkAll = () => {
    for (const it of items || []) if (it.state !== "off") void check(it.id);
  };

  // 目录 / 深链点「全局智能体」（老 id agents）：展开这张卡
  useEffect(() => {
    const onOpen = (e: Event) => {
      const id = (e as CustomEvent<string>).detail;
      if (id === "agents" || id === "conn:ai") setOpen("ai");
    };
    window.addEventListener(HS_FOLD_OPEN_EVENT, onOpen);
    return () => window.removeEventListener(HS_FOLD_OPEN_EVENT, onOpen);
  }, []);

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
            {sel.id === "ai" && <GlobalAgentPanel vals={vals} set={set} save={save} isAdmin={isAdmin}
              inWizard={!!only} onCheck={checkAi} />}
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
      <Fold id="market-gateway" title="按需查询与会员通道" summary="查单个商品或关键词，管理授权、上限和有效期" nav={false} sub>
        <Suspense fallback={<div className="skeleton line lg" />}><DataGateway /></Suspense>
      </Fold>
      <Fold id="market-warehouse" title="数据仓" summary="取过的数据存下来，重复查询不再扣点" nav={false} sub>
        <Suspense fallback={<div className="skeleton line lg" />}>
          <DataWarehouse />
        </Suspense>
      </Fold>
      <Fold id="market-custom" title="其他数据源" summary="接任意 MCP 或 REST 接口" nav={false} sub>
        <Suspense fallback={<div className="skeleton line lg" />}>
          <CustomDataSources />
        </Suspense>
      </Fold>
    </div>
  );
}

// ── 数据源健康 ────────────────────────────────────────────────────────────────

const HEALTH_KIND: Record<string, string> = { contract: "接口清单比对", canary: "每周实测", drift: "使用中发现" };

function ago(ts: number | null | undefined): string {
  if (!ts) return "还没查过";
  return checkedLabel(ts);
}

/**
 * Sorftime 改接口时第一时间知道：接口清单每天自动比一次（不花点），实测每周真调一遍（约 30 点，可关），
 * 各板块用的时候解析出空也会记一笔。有问题时这里列出来，收件箱和通知也会提醒。
 */
function SourceHealthBlock({ vals, set, save }: { vals: HubSettings; set: Setter; save: Saver }) {
  const [h, setH] = useState<SourceHealth | null>(null);
  const [busy, setBusy] = useState<"" | "contract" | "canary">("");
  const [msg, setMsg] = useState("");
  // 单条问题的动作：key → 进行中的动作 / 结果提示
  const [rowBusy, setRowBusy] = useState<Record<string, "fix" | "recheck">>({});
  const [rowMsg, setRowMsg] = useState<Record<string, { text: string; ok: boolean }>>({});

  useEffect(() => { getSourceHealth().then(setH).catch(() => setH(null)); }, []);

  const run = async (canary: boolean) => {
    setBusy(canary ? "canary" : "contract"); setMsg("");
    try { setH(await checkSourceHealth(canary)); }
    catch (e: any) { setMsg(errText(e, "检查失败")); }
    finally { setBusy(""); }
  };

  const rowRun = async (key: string, act: "fix" | "recheck") => {
    setRowBusy((b) => ({ ...b, [key]: act }));
    setRowMsg((m) => { const n = { ...m }; delete n[key]; return n; });
    try {
      if (act === "recheck") {
        const r = await recheckSourceProblem(key);
        setH(r);
        if (!r.result.ok) setRowMsg((m) => ({ ...m, [key]: { text: "还是有问题", ok: false } }));
      } else {
        const job = await fixSourceProblem(key);
        const shown = followAutofixJob(job);
        setRowMsg((m) => ({ ...m, [key]: { text: shown ? "智能体在修，进度在弹窗里" : "智能体在修，完成后到这里重新检查", ok: true } }));
      }
    } catch (e: any) {
      setRowMsg((m) => ({ ...m, [key]: { text: errText(e, act === "fix" ? "没能启动修复" : "检查失败"), ok: false } }));
    } finally {
      setRowBusy((b) => { const n = { ...b }; delete n[key]; return n; });
    }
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
          {probs.slice(0, 8).map((p) => {
            const rb = rowBusy[p.key];
            const rm = rowMsg[p.key];
            return (
              <li key={p.key}>
                <b>{p.tool}</b><span>{p.what}</span>
                <em>{HEALTH_KIND[p.kind] || p.kind}{p.where ? ` · 影响：${p.where}` : ""}</em>
                <div className="cnx-health-acts">
                  <button className="dsx-btn sm" type="button" disabled={!!rb}
                    title="把这个接口现在的真实返回和我们调用它的代码交给全局智能体，在隔离副本里改解析；改完你看过再合并"
                    onClick={() => void rowRun(p.key, "fix")}>
                    {rb === "fix" ? "取接口样本…" : "让智能体修"}
                  </button>
                  {p.recheck && (
                    <button className="dsx-btn sm ghost" type="button" disabled={!!rb}
                      title={p.kind === "contract" ? "重新比一次接口清单，不花点" : "只真调这一个接口，花它一次的点数"}
                      onClick={() => void rowRun(p.key, "recheck")}>
                      {rb === "recheck" ? "检查中…" : "重新检查"}
                    </button>
                  )}
                  {rm && <span className={"cnx-health-note" + (rm.ok ? "" : " err")}>{rm.text}</span>}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <div className="cnx-health-meta">
        <span>接口清单：{ago(h?.contract.checked_at)}{h?.contract.error ? `（${h.contract.error}）` : ""}，每天自动比一次，不花点</span>
        <span>实测：{canaryOn ? (h?.canary.checked_at
          ? `${ago(h.canary.checked_at)}${h.canary.cost != null ? `，花了 ${h.canary.cost} 点` : ""}` : "还没跑过")
          : "已关"}，每周用你监控的词和 ASIN 真调一遍，看我们还读不读得出数据</span>
      </div>
      <div className="cnx-actions">
        <button className="dsx-btn sm" type="button" disabled={!!busy} onClick={() => void run(false)}>
          {busy === "contract" ? "比对中…" : "现在比对接口"}
        </button>
        <button className="dsx-btn sm ghost" type="button" disabled={!!busy} onClick={() => void run(true)}
          title="真调十几个接口并用我们的解析检查返回，约 30 点">
          {busy === "canary" ? "实测中…（约 1 分钟）" : "现在实测一遍（约 30 点）"}
        </button>
        <label className="hs-toggle-line">
          <input type="checkbox" checked={canaryOn} onChange={(e) => void toggle(e.target.checked)} />
          <span>每周自动实测</span>
        </label>
        {msg && <span className="hs-test-result err">{msg}</span>}
      </div>
    </div>
  );
}
