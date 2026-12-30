/** Bot 工作台。队列、对照与新讨论共享主区域，名册在「团队」与协作页提供。 */
import { useCurrentEntry } from "../../lib/useCurrentEntry";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { Card, MetaItem, Notice, PageHeader, Pill } from "../../components/ds";
import Icon from "../../components/Icon";
import type { Bot } from "../../api/bots";
import { botHomeUrl, openBotHome } from "../../api/botsExtras";
import { useAuth } from "../../App";
import { errText } from "../../lib/errText";
import "./manager.css";
import BotMark from "./BotMark";
import Employees from "./Employees";
import DiscussPanel from "./DiscussPanel";
import MemoryDialog from "./MemoryDialog";
import PatrolPanel from "./PatrolPanel";
import PersonaDialog from "./PersonaDialog";
import TriggersPanel from "./TriggersPanel";
import { duration, isActive } from "./labels";
import { botState, rosterTree } from "./rosterOrder";
import { useBotsOverview } from "./useBots";
import { useStickySide } from "./useStickySide";
import Composer from "./MissionComposer";
import Studio from "./Studio";
import { attention } from "./studioModel";
import { useHandoff } from "./handoff";

/** 「此刻」：每家 Bot 一行 —— 头像、名字、在做哪张卡的哪一步、做了多久；分身缩进挂在引擎下面 */
function BotWall({ roster, isAdmin, onPersona, onMemory }: {
  roster: Bot[]; isAdmin: boolean; onPersona: (b: Bot | null) => void; onMemory: (b: Bot) => void;
}) {
  const nav = useNavigate();
  const isCurrent = useCurrentEntry();
  const [homeErr, setHomeErr] = useState("");
  const chat = async (b: Bot) => {
    setHomeErr("");
    try {
      const h = await openBotHome(b.id);
      if (isCurrent()) nav(botHomeUrl(h.session_id));
    } catch (e) {
      setHomeErr(errText(e, "开不了对话"));
    }
  };
  const agents = roster.filter((b) => b.kind === "agent" && !b.persona && b.enabled && b.ready);
  return (
    <div className="bw-wall">
      {rosterTree(roster).map(({ bot: b, depth }) => {
        const state = botState(b);
        const d = b.doing[0];
        return (
          <article key={b.id} className={"bw-who-row " + state + (depth ? " sub" : "")}>
            <BotMark bot={b} id={b.id} size={depth ? 24 : 28} />
            <div className="bw-who-main">
              <div className="bw-who-hd">
                <b>{b.label}</b>
                {b.primary && <Pill tone="brand">全局</Pill>}
                {b.persona?.auto && <Pill title={`${b.persona.created_by === "you" ? "你" : "中控"}建的`}>自建</Pill>}
                {isAdmin && b.persona && (
                  <button type="button" className="bw-icon-btn" aria-label={`改分身 ${b.label}`} onClick={() => onPersona(b)}>
                    <Icon name="edit" size={12} />
                  </button>
                )}
                {b.kind === "agent" && (
                  <span className="bxe-who-acts">
                    <button type="button" className="bw-icon-btn" aria-label={`${b.label} 记下的`} title={`记下的（${b.memory || 0} 条）`}
                      onClick={() => onMemory(b)}><Icon name="brain" size={12} />{b.memory ? <em>{b.memory}</em> : null}</button>
                    {b.ready && b.enabled && (
                      <button type="button" className="bw-icon-btn" aria-label={`和 ${b.label} 对话`} title="和它对话（任务台里你和它的固定会话）"
                        onClick={() => void chat(b)}><Icon name="comment" size={12} /></button>
                    )}
                  </span>
                )}
                <span className={"bw-who-st " + state}>
                  {state === "busy" ? <i className="bxs-dot info pulse" /> : <i className={"bxs-dot " + (state === "idle" ? "good" : state === "bad" ? "bad" : "neutral")} />}
                  {state === "off" ? "停用" : state === "bad" ? "用不了" : state === "busy" ? (d?.since ? duration(d.since) : `${b.busy} 张`) : "空闲"}
                </span>
              </div>
              {d ? (
                <button type="button" className="bw-who-now" onClick={() => nav(`/bots/${d.mission}?card=${d.card}`)} title={`${d.mission_title} · ${d.card_title}`}>
                  <code>{d.step || (d.status === "review" ? "验收中" : "开始了…")}</code>
                  <span>{d.card_title}<em> · {d.mission_title}</em></span>
                  {b.doing.length > 1 && <em className="bw-who-more">另 {b.doing.length - 1} 张</em>}
                </button>
              ) : (() => {
                const sub = state === "bad" ? (b.problem || "现在用不了") : b.busy ? `在做 ${b.busy} 张（别人的工作单）`
                  : b.role || (b.persona ? b.persona.engine_note || `跑在 ${b.persona.engine_label}` : b.model || "");
                return sub ? <div className="bw-who-role">{sub}</div> : null;
              })()}
            </div>
          </article>
        );
      })}
      {homeErr && <Notice tone="bad">{homeErr}</Notice>}
      {agents.length < 2 && (
        <p className="bw-wall-note">
          {agents.length === 1 ? `只有 ${agents[0].label} 一家能用：拆任务时它会按需建分身分工，验收换个角色、新开上下文做，不算另一家独立验收。`
            : "现在没有能用的智能体，只有程序卡能跑。"}
        </p>
      )}
      {isAdmin && (
        <button type="button" className="bw-add-persona" onClick={() => onPersona(null)}>
          <Icon name="plus" size={14} />建分身
        </button>
      )}
    </div>
  );
}

type HomeTab = "team" | "employees" | "work" | "patrol" | "sources" | "discuss";
const TAB_OF: Record<string, HomeTab> = { team: "team", employees: "employees", patrol: "patrol", sources: "sources", discuss: "discuss", auto: "work", work: "work" };

export default function BotsHome() {
  const { missions, roster, err } = useBotsOverview(5000);
  const { role } = useAuth();
  const side = useStickySide();
  const packet = useHandoff();
  const [persona, setPersona] = useState<Bot | null | undefined>(undefined);
  const [memBot, setMemBot] = useState<Bot | null>(null);
  const [params, setParams] = useSearchParams();
  const key = params.get("tab") || "";
  const tab: HomeTab = key === "employees" && role !== "admin" ? "work" : TAB_OF[key] || "work";
  const [participants, setParticipants] = useState<string[]>([]);
  const home = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // 手机横向标签条里，从团队快捷入口跳转时，选中的「群聊讨论」可能在屏幕外。
    const current = home.current?.querySelector<HTMLElement>('.dsx-tabs [aria-selected="true"]');
    const tabs = current?.parentElement;
    if (tabs && current && tabs.scrollWidth > tabs.clientWidth) {
      const bounds = current.getBoundingClientRect();
      const view = tabs.getBoundingClientRect();
      if (bounds.left < view.left || bounds.right > view.right) {
        tabs.scrollLeft += bounds.left - view.left - (view.width - bounds.width) / 2;
      }
    }
  }, [tab]);
  const setTab = (t: HomeTab, team: string[] = []) => {
    home.current?.closest(".content")?.scrollTo({ top: 0, behavior: "instant" });
    setParticipants(team);
    setParams(t === "work" ? {} : { tab: t }, { replace: true });
  };
  useEffect(() => {
    if (params.get("tab") === "auto") document.getElementById("bot-triggers")?.scrollIntoView({ block: "start" });
  }, [params, missions]);
  useEffect(() => {
    if (params.has("new") && tab === "work") home.current?.closest(".content")?.scrollTo({ top: 0, behavior: "instant" });
  }, [params, packet, tab]);
  const stats = useMemo(() => {
    const ms = missions || [];
    return {
      // 「在跑」= 状态在跑，或者还有卡在干活（等你的单子往往别的卡还在跑）
      active: ms.filter((m) => m.manager_busy || isActive(m.status) || (m.running || 0) > 0).length,
      needs: ms.filter(attention).length,
      working: (roster || []).filter((b) => b.busy > 0).length,
      ready: (roster || []).filter((b) => b.kind === "agent" && !b.persona && b.ready && b.enabled).length,
    };
  }, [missions, roster]);

  if (tab === "sources") return <Navigate to="/automation?tab=rules" replace />;
  return (
    <div className="bx-page dsx-enter bw-home-page" ref={home}>
      <PageHeader
        title="Bot 工作台"
        meta={tab !== "work" && missions && roster && (
          <>
            <MetaItem tone={stats.active ? "good" : "idle"}>{stats.active} 个工作单在跑</MetaItem>
            {stats.working > 0 && <MetaItem tone="good">{stats.working} 个 Bot 在干活</MetaItem>}
            <MetaItem tone={stats.needs ? "warn" : "idle"}>{stats.needs} 个工作单待处理</MetaItem>
            <MetaItem tone={stats.ready ? "good" : "bad"}>{stats.ready} 家智能体可用</MetaItem>
          </>
        )}
        tabs={[
          { key: "work", label: "工作单", badge: stats.needs || undefined },
          ...(role === "admin" ? [{ key: "employees" as const, label: "数字员工" }] : []),
          { key: "team", label: "团队" },
          { key: "patrol", label: "巡视" },
          { key: "discuss", label: "群聊讨论" },
        ]}
        tab={tab}
        onTab={setTab}
      />
      {err && <Notice tone="bad">{err}</Notice>}
      <div className={tab === "work" || tab === "team" ? "bst-main" : "bx-home"}>
        <div className="bx-home-main">
          {tab === "work" && <>
            <Composer roster={roster || []} />
            {missions ? <Studio items={missions} roster={roster || []} /> : err ? null : <div className="bx-loading">读取中…</div>}
            <div id="bot-triggers">
              <Link className="bx-link" to="/automation?tab=rules">自动建单规则 ↗</Link>
              <TriggersPanel />
            </div>
          </>}
          {tab === "employees" && <Employees report={params.get("report") || ""} items={missions || []}
            roster={roster} onDiscuss={ids => setTab("discuss", ids)} onWork={() => setTab("work")} />}
          {tab === "patrol" && <PatrolPanel roster={roster || []} focus={params.get("s") || ""} />}
          {tab === "discuss" && <DiscussPanel roster={roster || []} participants={participants} />}
        </div>
        {tab !== "work" && <aside ref={tab === "team" ? undefined : side} className={tab === "team" ? "bst-team" : "bx-home-side"}>
          <Card title="此刻" desc="点正在进行的任务，查看进度">
            {roster ? <BotWall roster={roster} isAdmin={role === "admin"} onPersona={setPersona} onMemory={setMemBot} /> : err ? null : <div className="bx-loading">读取中…</div>}
          </Card>
        </aside>}
      </div>
      {persona !== undefined && roster && <PersonaDialog bot={persona} roster={roster} onClose={() => setPersona(undefined)} />}
      {memBot && <MemoryDialog bot={memBot} onClose={() => setMemBot(null)} />}
    </div>
  );
}
