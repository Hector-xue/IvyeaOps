import { useCallback, useEffect, useRef, useState } from "react";
import {
  connectShared, disconnectShared, getGlobalAgent, getSharedState, probeAgent, selectGlobalAgent, setAgentModel,
  type AgentId, type AgentRow, type GlobalAgentOverview, type ProbeResult, type SharedState,
} from "../../../api/globalAgent";
import ProviderMark, { hasProviderLogo } from "../../../components/quota/ProviderMark";
import { errText } from "../../../lib/errText";
import { HS_FOLD_OPEN_EVENT } from "../../../lib/settingsNav";
import CustomCliAgents from "./CustomCliAgents";
import Fold from "./Fold";

/**
 * 系统配置 → 全局智能体（连接卡里）。
 *
 * 本机装了哪几家（自动探测，不用填）、谁是全局（各板块的 AI 都跟它走）、接没接 ops 共享层
 * （知识库 / 共享记忆 / 技能 / 数据源，换智能体不丢记忆）、真能不能用（「实测」真让它答一句、看一张图）。
 */
export default function AgentsSection({ onOverview, refresh = 0 }: {
  /** 概览每次变了（读到 / 切换全局 / 改模型）都报给外面：卡片标题行的摘要要写「现在用的是谁」 */
  onOverview?: (d: GlobalAgentOverview) => void;
  /** 外面改了会影响探测结果的设置（某一家的模型 / Key）后加一：重新探测 */
  refresh?: number;
} = {}) {
  const [data, setDataState] = useState<GlobalAgentOverview | null>(null);
  // 回调放 ref：外面传个内联函数也不会让 load 变身、反复重新拉取
  const report = useRef(onOverview);
  report.current = onOverview;
  const setData = useCallback((d: GlobalAgentOverview) => { setDataState(d); report.current?.(d); }, []);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState<Record<string, string>>({});
  const [shared, setShared] = useState<Record<string, SharedState | "checking">>({});
  const [probes, setProbes] = useState<Record<string, ProbeResult | string>>({});
  const [notice, setNotice] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const requestId = useRef(0);

  const loadShared = useCallback((rows: AgentRow[]) => {
    for (const r of rows) {
      if (!r.installed || r.capabilities.builtin_shared || r.capabilities.transient_shared || r.shared_layer !== null) continue;
      setShared((s) => ({ ...s, [r.id]: "checking" }));
      getSharedState(r.id)
        .then((st) => setShared((s) => ({ ...s, [r.id]: st })))
        .catch((e) => setShared((s) => ({ ...s, [r.id]: { connected: false, error: errText(e, "查不到") } })));
    }
  }, []);

  const load = useCallback(async (fresh = false) => {
    const id = ++requestId.current;
    if (fresh) setRefreshing(true);
    try {
      const d = await getGlobalAgent(fresh);
      if (id !== requestId.current) return;
      setData(d);
      setErr("");
      loadShared(d.items);
    } catch (e) {
      if (id === requestId.current) setErr(errText(e, "读取智能体失败"));
    } finally {
      if (id === requestId.current) setRefreshing(false);
    }
  }, [loadShared, setData]);
  useEffect(() => { void load(); }, [load]);
  const firstRefresh = useRef(refresh);
  useEffect(() => { if (refresh !== firstRefresh.current) void load(true); }, [refresh, load]);

  const run = async (id: string, what: string, fn: () => Promise<void>) => {
    setBusy((b) => ({ ...b, [id]: what }));
    try { await fn(); } catch (e) { setNotice(errText(e, "操作失败")); }
    finally { setBusy((b) => ({ ...b, [id]: "" })); }
  };

  const select = (r: AgentRow) => run(r.id, "select", async () => {
    const res = await selectGlobalAgent(r.id);
    setData(res.overview);
    if (res.shared_layer) setShared((s) => ({ ...s, [r.id]: res.shared_layer as SharedState }));
    const selected = res.overview.items.find((item) => item.selected) || r;
    const sharedFailed = res.shared_layer && !res.shared_layer.connected &&
      !res.shared_layer.transient && !selected.capabilities.transient_shared;
    const note = !selected.ready ? (selected.problem || "暂未就绪")
      : sharedFailed ? `共享层未接入，${res.shared_layer?.error || "请重新检测"}`
      : "已有对话仍由原智能体继续";
    setNotice(`全局智能体已切到 ${selected.label}。${note}。`);
  });

  const toggleShared = (r: AgentRow, connect: boolean) => run(r.id, "shared", async () => {
    const st = connect ? await connectShared(r.id) : await disconnectShared(r.id);
    setShared((s) => ({ ...s, [r.id]: st }));
  });

  const probe = (r: AgentRow) => run(r.id, "probe", async () => {
    setProbes((p) => ({ ...p, [r.id]: "running" }));
    try {
      const res = await probeAgent(r.id, r.capabilities.vision);
      setProbes((p) => ({ ...p, [r.id]: res }));
    } catch (e) {
      setProbes((p) => ({ ...p, [r.id]: errText(e, "实测失败") }));
    }
  });

  if (err) return <div className="agx-err">{err} <button className="dsx-btn sm" onClick={() => void load()}>重试</button></div>;
  if (!data) return <div className="agx-loading" aria-busy="true">正在查本机装了哪些智能体…</div>;

  const current = data.items.find((r) => r.selected);
  const selecting = Object.values(busy).includes("select");
  return (
    <div className="agx">
      <div className="agx-head">
        <div className="agx-now">
          <span className="agx-kv"><span className="agx-now-k">全局</span><b>{current?.label || "IvyeaAgent"}</b></span>
          <span className="agx-kv">
            <span className="agx-now-k">看图</span>
            <span className={data.vision.kind === "none" ? "agx-bad" : ""}>{data.vision.label}</span>
            {data.vision.kind === "none" && (
              <button type="button" className="agx-link"
                onClick={() => window.dispatchEvent(new CustomEvent(HS_FOLD_OPEN_EVENT, { detail: "vision" }))}>
                去配看图模型
              </button>
            )}
          </span>
        </div>
        <button type="button" className="agx-link" disabled={refreshing || selecting}
          onClick={() => { setProbes({}); setNotice(""); void load(true); }}>
          {refreshing ? "正在探测…" : "重新探测"}
        </button>
      </div>
      {notice && <div className="agx-notice" role="status">{notice}</div>}

      <ul className="agx-list">
        {data.items.map((r) => (
          <AgentItem key={r.id} r={r} busy={busy[r.id] || ""} locked={refreshing || selecting} probe={probes[r.id]}
            shared={r.capabilities.builtin_shared ? { connected: true, builtin: true } : (shared[r.id] ?? (r.shared_layer === null ? undefined : { connected: !!r.shared_layer }))}
            onSelect={() => void select(r)} onProbe={() => void probe(r)}
            onShared={(on) => void toggleShared(r, on)} />
        ))}
      </ul>

      <Fold id="agent-models" title="各家用哪个模型" nav={false} sub
        summary={data.items.filter((r) => r.model_override).map((r) => `${r.label} ${r.model_override}`).join(" · ") || "都用它们自己的默认"}>
        <ModelOverrides rows={data.items.filter((r) => r.installed && r.capabilities.model_override)} onSaved={() => void load(true)} />
      </Fold>
      <Fold id="agent-cli-more" title="更多命令行智能体" nav={false} sub
        summary="Gemini CLI、Qwen Code、opencode、Cursor Agent 等：本机装了的一键接入">
        <CustomCliAgents onChanged={() => void load(true)} />
      </Fold>
    </div>
  );
}

function AgentItem({ r, busy, locked, shared, probe, onSelect, onProbe, onShared }: {
  locked: boolean;
  r: AgentRow; busy: string; shared: SharedState | "checking" | undefined; probe: ProbeResult | string | undefined;
  onSelect: () => void; onProbe: () => void; onShared: (on: boolean) => void;
}) {
  const meta = [r.version && (/^\d/.test(r.version) ? `v${r.version}` : r.version), r.model_override || r.model || r.account].filter(Boolean).join(" · ");
  return (
    <li className={"agx-row" + (r.selected ? " is-on" : "") + (r.installed ? "" : " is-missing")} data-agent={r.id}>
      <div className="agx-main">
        <div className="agx-name">
          {hasProviderLogo(r.id) && <ProviderMark id={r.id} label={r.label} />}
          <b>{r.label}</b>
          {r.selected && <span className="agx-badge">全局</span>}
          {meta && <span className="agx-meta">{meta}</span>}
        </div>
        <div className="agx-state">
          {!r.installed ? <span className="agx-muted">{r.problem && r.problem !== "没安装" ? r.problem : "没装"}{r.fix ? ` · ${r.fix}` : ""}</span>
            : r.ready ? <span className="agx-ok">{r.logged_in === null && r.notice ? "已检测到" : "就绪"}{r.capabilities.vision ? " · 能看图" : " · 不直接看图"}</span>
              : <span className="agx-bad">{r.problem}{r.fix ? ` · ${r.fix}` : ""}</span>}
          {r.installed && (r.capabilities.transient_shared
            ? <span className="agx-chip" title="启用工具时，按本轮权限临时接入，不改写本机智能体配置">共享工具 · 按轮接入</span>
            : <SharedChip state={shared} builtin={r.capabilities.builtin_shared} busy={busy === "shared"} onToggle={onShared} />)}
        </div>
        {r.ready && r.notice && <span className="agx-session">{r.notice}</span>}
        {r.ready && r.session_hint && <span className="agx-session">{r.session_hint}</span>}
        {probe && <ProbeLine p={probe} />}
      </div>
      {r.installed && (
        <div className="agx-acts">
          <button type="button" className="dsx-btn sm" data-act="probe" onClick={onProbe} disabled={!!busy}>
            {busy === "probe" ? "实测中…" : "实测"}
          </button>
          {!r.selected && (
            <button type="button" className="dsx-btn sm primary" data-act="select" onClick={onSelect} disabled={!!busy || locked}>
              {busy === "select" ? "切换中…" : "设为全局"}
            </button>
          )}
        </div>
      )}
    </li>
  );
}

function SharedChip({ state, builtin, busy, onToggle }: {
  state: SharedState | "checking" | undefined; builtin: boolean; busy: boolean; onToggle: (on: boolean) => void;
}) {
  if (builtin) return <span className="agx-chip is-on" title="数据源、知识库、技能和记忆是它自带的，不用接">共享层 · 内置</span>;
  if (state === undefined || state === "checking" || busy) return <span className="agx-chip">共享层 · 查询中</span>;
  return state.connected ? (
    <span className="agx-chip is-on">共享层 · 已接入
      <button type="button" className="agx-link" data-act="disconnect" onClick={() => onToggle(false)}>断开</button>
    </span>
  ) : (
    <span className="agx-chip" title={state.error || ""}>共享层 · 未接入
      <button type="button" className="agx-link" data-act="connect" onClick={() => onToggle(true)}>接入</button>
    </span>
  );
}

function ProbeLine({ p }: { p: ProbeResult | string }) {
  if (p === "running") return <div className="agx-probe agx-muted">正在让它答一句…</div>;
  if (typeof p === "string") return <div className="agx-probe agx-bad">{p}</div>;
  const part = (name: string, x?: { ok: boolean; reply?: string; error?: string; seconds?: number; skipped?: boolean }) => {
    if (!x) return null;
    if (x.skipped) return <span className="agx-muted">{name}：{x.error}</span>;
    return x.ok
      ? <span className="agx-ok">{name}：通过（{x.seconds}s，回答「{x.reply}」）</span>
      : <span className="agx-bad">{name}：{x.error || `回答不对「${x.reply}」`}</span>;
  };
  return <div className="agx-probe">{part("文本", p.text)}{part("看图", p.vision)}</div>;
}

function ModelOverrides({ rows, onSaved }: { rows: AgentRow[]; onSaved: () => void }) {
  const [vals, setVals] = useState<Record<string, string>>(() =>
    Object.fromEntries(rows.map((r) => [r.id, r.model_override])));
  const [saving, setSaving] = useState("");
  const save = async (id: AgentId) => {
    setSaving(id);
    try { await setAgentModel(id, vals[id] || ""); onSaved(); } finally { setSaving(""); }
  };
  if (!rows.length) return <div className="agx-muted">本机没有能在这里单独指定模型的智能体。</div>;
  return (
    <div className="agx-models">
      {rows.map((r) => (
        <label key={r.id} className="agx-model">
          <span>{r.label}</span>
          <input className="hs-input" value={vals[r.id] || ""} spellCheck={false}
            // 指定过的话 r.model 就是指定的那个，不是它自己的默认 —— 那时别把它写成「默认」
            placeholder={r.model && !r.model_override ? `默认：${r.model}` : "留空 = 用它自己的默认"}
            onChange={(e) => setVals((v) => ({ ...v, [r.id]: e.target.value }))} />
          <button type="button" className="dsx-btn sm" disabled={saving === r.id || (vals[r.id] || "") === r.model_override}
            onClick={() => void save(r.id)}>{saving === r.id ? "保存中…" : "保存"}</button>
        </label>
      ))}
    </div>
  );
}
