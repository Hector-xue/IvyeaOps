/**
 * 能力市场 → 智能体 →「IvyeaAgent 的主脑可以换成谁」。
 *
 * 这 26 家（数随 IvyeaAgent 版本变）**不是**独立的智能体，是 IvyeaAgent 换「大脑」时能选的模型来源：
 * 全局智能体是 IvyeaAgent 时，任务台、市场调研、写文案、自动化、Bot 里派给 IvyeaAgent 的卡都用这个大脑；
 * 全局智能体是 Claude Code / Codex 这类命令行时，这里不起作用。
 *
 * 以前这里只是一墙一样的卡片（同一个图标、只写了 id 和三个模型名），看不出哪家能用、现在用的是哪家，
 * 也做不了任何事（2026-12-16 维护者：「仅仅展示吗？也没有改成各家的 logo」）。现在：
 * - 顶上一行写清现在的主脑；按分组列，每组里能用的排前面；每家用自己的标志；
 * - 状态说人话：正在用 / 已配好 / 已登录 / 本地免密钥 / 没配；
 * - 管理员能直接「设为主脑」（两下确认：对所有人和定时任务生效），没配好的给「去配置」直达系统配置那一块；
 * - 当前主脑从 agent 的 /health 读（ops 在 /ivyea-agent/model/providers 里补的 active），不靠系统配置里写了什么。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Icon from "../../../components/Icon";
import { Button, Pill, Segmented } from "../../../components/ds";
import ProviderMark from "../../../components/quota/ProviderMark";
import { ivyeaModelProviders, providerKeyReady, providerModelId, type IvyeaProvider } from "../../../api/ivyeaAgentAdmin";
import { setBrainDefault } from "../../../lib/brainDefault";
import { openSettings } from "../../../lib/settingsNav";
import { onAgentChanged } from "../../../lib/agentEvents";
import { errText } from "../../../lib/errText";
import { agentPanelId } from "../settings/agents/registry";

type Active = { provider: string; label?: string; model?: string } | null;
type Filter = "all" | "ready" | "oauth" | "local";
type State = "current" | "ready" | "login" | "local" | "setup";

/** IvyeaAgent 自己的设置卡（模型 / 密钥 / 订阅登录都在里面）。 */
const SETTINGS_SECTION = agentPanelId("ivyea-agent");

const STATE: Record<State, { label: string; tone: "brand" | "good" | "neutral" }> = {
  current: { label: "正在用", tone: "brand" },
  ready: { label: "已配好", tone: "good" },
  login: { label: "已登录", tone: "good" },
  local: { label: "本地 · 免密钥", tone: "good" },
  setup: { label: "没配", tone: "neutral" },
};

const caps = (p: IvyeaProvider): Record<string, boolean> => (p.capabilities && typeof p.capabilities === "object" ? p.capabilities : {});
const isOauth = (p: IvyeaProvider) => !!caps(p).oauth;
const isLocal = (p: IvyeaProvider) => !!caps(p).local || String(p.key_status || "") === "none";

function stateOf(p: IvyeaProvider, active: Active): State {
  if (active?.provider === p.id) return "current";
  if (!providerKeyReady(String(p.key_status || ""))) return "setup";
  if (isLocal(p)) return "local";
  return isOauth(p) ? "login" : "ready";
}

/** 这家「设为主脑」时用哪个模型：它的默认模型，没有就清单第一个；都没有（自定义接口 / Azure）要去系统配置自己填。 */
function modelFor(p: IvyeaProvider): string {
  return String(p.default_model || "") || (p.models || []).map(providerModelId).find(Boolean) || "";
}

/** 切换后等 agent 报出新主脑的最长时间；过了还是旧的，说明没换成，照实显示。 */
const PENDING_MS = 12_000;

const RANK: Record<State, number> = { current: 0, ready: 1, login: 1, local: 1, setup: 2 };

function ProviderCard({ p, active, isAdmin, busy, confirming, onPick, onCancel }: {
  p: IvyeaProvider; active: Active; isAdmin: boolean; busy: boolean; confirming: boolean;
  onPick: () => void; onCancel: () => void;
}) {
  const st = stateOf(p, active);
  const models = (p.models || []).map(providerModelId).filter(Boolean);
  const model = st === "current" ? active?.model || modelFor(p) : modelFor(p);
  const c = caps(p);
  const feats = [c.vision && "能看图", c.tools && "能调工具", isOauth(p) && "订阅登录", c.custom_endpoint && "自填地址"].filter(Boolean) as string[];
  const label = String(p.label || p.id);
  return (
    <article className={"bp-card st-" + st}>
      <header>
        <ProviderMark id={p.id} label={label} size={30} />
        <div className="bp-name">
          <b title={label}>{label}</b>
          <span>{model ? <code>{model}</code> : "模型自己填"}{models.length > 1 && <em>等 {models.length} 个模型</em>}</span>
        </div>
        <Pill tone={STATE[st].tone}>{STATE[st].label}</Pill>
      </header>
      {(feats.length > 0 || p.note) && (
        <p className="bp-feats" title={p.note || undefined}>{feats.join(" · ")}</p>
      )}
      {isAdmin && st !== "current" && (
        <footer>
          {st === "setup" ? (
            <Button size="sm" icon="settings" onClick={() => openSettings(SETTINGS_SECTION)}>
              {isOauth(p) ? "去登录" : "去填密钥"}
            </Button>
          ) : !model ? (
            <Button size="sm" icon="settings" onClick={() => openSettings(SETTINGS_SECTION)}>去填模型</Button>
          ) : confirming ? (
            <>
              <span className="bp-confirm">对所有人和定时任务生效</span>
              <Button size="sm" kind="primary" disabled={busy} onClick={onPick}>{busy ? "切换中…" : "确定切换"}</Button>
              <Button size="sm" kind="ghost" disabled={busy} onClick={onCancel}>取消</Button>
            </>
          ) : (
            <Button size="sm" onClick={onPick}>设为主脑</Button>
          )}
        </footer>
      )}
    </article>
  );
}

export default function BrainProviders({ isAdmin }: { isAdmin: boolean }) {
  const [providers, setProviders] = useState<IvyeaProvider[]>([]);
  const [active, setActive] = useState<Active>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState<Filter>("all");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  /** 刚切过去的那家。保存设置会立刻广播「智能体变了」，这时 agent 往往还没重读完配置、报的还是旧的；
   *  不压住的话，「正在用」会先跳回旧的那家。agent 报出新的、或者等够 PENDING_MS 之后，以它报的为准。 */
  const pending = useRef<{ active: Active; until: number } | null>(null);

  const load = useCallback(async () => {
    try {
      const d = await ivyeaModelProviders();
      setProviders(d?.providers || []);
      const reported: Active = d?.active?.provider ? d.active : null;
      const p = pending.current;
      if (p && Date.now() < p.until && reported?.provider !== p.active?.provider) {
        setActive(p.active);
        window.setTimeout(() => void load(), 2000);
      } else {
        if (p && reported?.provider !== p.active?.provider) {
          setMsg({ ok: false, text: `配置已经存了，但 IvyeaAgent 现在报的主脑还是 ${reported?.label || reported?.provider || "空的"}。`
            + "到系统配置的 IvyeaAgent 设置里点一次「测试」看看是哪一步没接上" });
        }
        pending.current = null;
        setActive(reported);
      }
      setErr("");
    } catch (e) {
      setErr(errText(e, "读不到 IvyeaAgent 的服务商清单"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  // 系统配置 / 任务台换了主脑：这里跟着变
  useEffect(() => onAgentChanged(() => void load()), [load]);

  const counts = useMemo(() => ({
    all: providers.length,
    ready: providers.filter((p) => stateOf(p, active) !== "setup").length,
    oauth: providers.filter(isOauth).length,
    local: providers.filter(isLocal).length,
  }), [providers, active]);

  const groups = useMemo(() => {
    const keep = providers.filter((p) => filter === "all"
      || (filter === "ready" && stateOf(p, active) !== "setup")
      || (filter === "oauth" && isOauth(p))
      || (filter === "local" && isLocal(p)));
    const order: string[] = [];
    const by = new Map<string, IvyeaProvider[]>();
    for (const p of keep) {
      const g = String(p.group || "其他");
      if (!by.has(g)) { by.set(g, []); order.push(g); }
      by.get(g)!.push(p);
    }
    return order.map((g) => ({
      name: g,
      items: by.get(g)!.map((p, i) => ({ p, i })).sort((a, b) => RANK[stateOf(a.p, active)] - RANK[stateOf(b.p, active)] || a.i - b.i).map((x) => x.p),
    }));
  }, [providers, active, filter]);

  const pick = async (p: IvyeaProvider) => {
    if (confirm !== p.id) { setConfirm(p.id); setMsg(null); return; }
    const model = modelFor(p);
    setBusy(p.id);
    try {
      const next: Active = { provider: p.id, label: String(p.label || p.id), model };
      pending.current = { active: next, until: Date.now() + PENDING_MS };
      await setBrainDefault(p.id, model);
      setActive(next);
      setConfirm("");
      setMsg({ ok: true, text: `主脑换成了 ${p.label || p.id} · ${model}。全局智能体是 IvyeaAgent 时，下一句话就用它` });
    } catch (e) {
      pending.current = null;
      setMsg({ ok: false, text: errText(e, "切换失败") });
    } finally {
      setBusy("");
    }
  };

  const cur = active ? providers.find((p) => p.id === active.provider) : undefined;
  const curLabel = active ? (active.label || cur?.label || active.provider) : "";

  return (
    <section className="capx-section bp">
      <button type="button" className="capx-fold bp-fold" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name={open ? "chev-down" : "chev-right"} size={14} />
        <span>IvyeaAgent 的主脑</span>
        {active ? (
          <span className="bp-now">
            <ProviderMark id={active.provider} label={curLabel} size={18} />
            {curLabel}{active.model && <code>{active.model}</code>}
          </span>
        ) : !loading && <em>{err || "还没配主脑"}</em>}
        {!loading && !err && <em>{counts.all} 家可选 · 配好 {counts.ready} 家</em>}
      </button>
      {open && (
        <div className="bp-body">
          <p className="bp-lead">
            IvyeaAgent 的「大脑」可以换成下面任意一家的模型。全局智能体是 IvyeaAgent 时，任务台、市场调研、写文案、
            自动化和 Bot 都用它；全局智能体是 Claude Code、Codex 这类命令行时，这里不起作用。
            {!isAdmin && " 切换要管理员来做。"}
          </p>
          {msg && <div className={"bp-msg " + (msg.ok ? "ok" : "err")} role="status">{msg.text}</div>}
          {loading ? <div className="skeleton line lg" /> : err ? (
            <div className="bp-msg err">{err}</div>
          ) : (
            <>
              <Segmented<Filter> size="sm" value={filter} onChange={setFilter} options={[
                { value: "all", label: "全部", count: counts.all },
                { value: "ready", label: "能用的", count: counts.ready },
                { value: "oauth", label: "订阅登录", count: counts.oauth },
                { value: "local", label: "本地", count: counts.local },
              ]} />
              {groups.map((g) => (
                <div className="bp-group" key={g.name}>
                  <h4>{g.name}<em>{g.items.length}</em></h4>
                  <div className="bp-grid">
                    {g.items.map((p) => (
                      <ProviderCard key={p.id} p={p} active={active} isAdmin={isAdmin} busy={busy === p.id}
                        confirming={confirm === p.id} onPick={() => void pick(p)} onCancel={() => setConfirm("")} />
                    ))}
                  </div>
                </div>
              ))}
              {!groups.length && <p className="bp-lead">这一类没有。</p>}
            </>
          )}
        </div>
      )}
    </section>
  );
}
