/**
 * 一个工作单：页头（目标、进度、调用次数、开始 / 暂停 / 先汇报 / 取消），四个页签 ——
 * 流程（默认：委派图 + 每张卡读起来像一段对话，两张以上在跑可切「并排」；右栏是改动 / 产出 / 等你）、
 * 白板（按状态分列，点卡片右侧出详情）、汇报（汇报正文 + 「接着做」批注成新卡）、动态（整单的流水）。
 *
 * 数据全来自服务端：每来一批动态就重取整份工作单，前端不重放状态机。
 */
import { useCurrentEntry } from "../../lib/useCurrentEntry";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Button, EmptyState, MetaItem, Notice, PageHeader, Pill, Segmented } from "../../components/ds";
import { useConfirm } from "../../components/ConfirmDialog";
import Icon from "../../components/Icon";
import { MarkdownReport } from "../../lib/reportFormat";
import CardShare from "./CardShare";
import { errText } from "../../lib/errText";
import {
  addCard, deleteMission, missionAction, missionFollowup,
  type Mission, type MissionAction, type MissionEvent,
} from "../../api/bots";
import ManagerMission from "./ManagerMission";
import LaunchMission from "./LaunchMission";
import Board from "./Board";
import CardDrawer from "./CardDrawer";
import CardTurn from "./flow/CardTurn";
import DelegationMap from "./flow/DelegationMap";
import Lanes from "./flow/Lanes";
import MissionRail from "./flow/MissionRail";
import { isRunning, layers } from "./flow/model";
import { lastDispatch, MISSION_STATUS, NEEDS_LABEL, ago, duration, isActive, requestedByText } from "./labels";
import { announceBots, useBotsOverview, useMission } from "./useBots";
import PlanningStage from "./PlanningStage";
import { useStickySide } from "./useStickySide";

type Tab = "flow" | "board" | "report" | "events";
type FlowMode = "turns" | "lanes";

function ReportTab({ mission, act }: { mission: Mission; act: (fn: () => Promise<Mission>) => Promise<void> }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    await act(() => missionFollowup(mission.id, text.trim()));
    setBusy(false);
    setText("");
    box.current?.style.removeProperty("--fh");
  };
  const box = useRef<HTMLTextAreaElement | null>(null);
  /** 输入条随内容长高，最多 6 行，再多就在框里滚。皮肤给输入框钉了 !important 高度，所以写变量、由 bots.css 那条读 */
  const fit = (el: HTMLTextAreaElement) => {
    el.style.removeProperty("--fh");
    el.style.setProperty("--fh", Math.min(Math.max(el.scrollHeight, 32), 150) + "px");
  };
  const grow = (el: HTMLTextAreaElement | null) => { box.current = el; };
  return (
    <div className="bx-report">
      {mission.report ? (
        <article className="bx-report-body dsx-card">
          <div className="bx-report-meta">
            {mission.report.partial && <Pill tone="warn">阶段汇报（还没全部做完）</Pill>}
            <span>{ago(mission.report.at)}</span>
          </div>
          <MarkdownReport text={mission.report.text} artifacts />
          {!mission.report.partial && <CardShare mission={mission} />}
        </article>
      ) : (
        <EmptyState icon="report" compact title="还没有汇报"
          desc={isActive(mission.status) ? "全部卡片做完会自动写；等不及可以点页头的「先汇报」。" : "开始之后，全部做完会自动写汇报。"} />
      )}
      {mission.followups.length > 0 && (
        <section className="bx-followups-log">
          <h4>已追加 {mission.followups.length} 次</h4>
          <ul className="bx-followups">
            {[...mission.followups].reverse().map((f, i) => (
              <li key={i}><span>{f.text}</span><em>{f.note || (f.cards?.length ? `加了 ${f.cards.length} 张卡` : "")} · {ago(f.at)}</em></li>
            ))}
          </ul>
        </section>
      )}
      {/* 接着做：一条矮的输入条，钉在底部；写了多行才长高。说明收进 title，不占一行 */}
      <form className="bx-followup dsx-card" onSubmit={(e) => { e.preventDefault(); void send(); }}
        title="看完觉得哪里不够？写下来，中控会把它拆成新的任务卡接到这张白板后面（不改已经完成的）">
        <span className="bx-followup-lab"><Icon name="plus" size={13} />接着做</span>
        <textarea ref={grow} rows={1} value={text} maxLength={4000}
          onChange={(e) => { setText(e.target.value); fit(e.currentTarget); }}
          onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void send(); } }}
          placeholder="哪里不够就写下来，中控拆成新卡接着做。比如：第二个竞品的价格带再细分一下" aria-label="接着做" />
        <Button kind="primary" size="sm" type="submit" disabled={!text.trim() || busy}>{busy ? "正在拆…" : "追加任务"}</Button>
      </form>
    </div>
  );
}

/** 事件类别 → 时间线上的点用什么色（其余中性） */
const EVENT_TONE: Record<string, string> = {
  error: "bad", needs: "warn", wait: "warn", report: "good", done: "good", plan: "brand", assign: "brand", review: "info",
};

/** 动态：一张卡里的时间线，按天分组，新的在上；卡片名是小标签，点了回到流程里那张卡 */
function EventLog({ events, mission, onCard }: { events: MissionEvent[]; mission: Mission; onCard: (cid: string) => void }) {
  const list = [...events].reverse();
  const day = (ts: number) => new Date(ts * 1000).toLocaleDateString("zh-CN", { month: "long", day: "numeric", weekday: "short" });
  const hms = (ts: number) => new Date(ts * 1000).toLocaleTimeString("zh-CN", { hour12: false });
  return (
    <section className="bx-evlog dsx-card">
      <header className="bx-evlog-hd"><b>动态</b><em>{events.length} 条</em><span>新的在上面</span></header>
      {list.length ? (
        <ol className="bx-evlog-list">
          {list.map((e, i) => {
            const c = e.card ? mission.cards.find((x) => x.id === e.card) : null;
            const head = i === 0 || day(list[i - 1].ts) !== day(e.ts);
            return (
              <li key={e.seq} className={"bx-ev " + (EVENT_TONE[e.kind] || "")}>
                {head && <div className="bx-ev-day">{day(e.ts)}</div>}
                <div className="bx-ev-row">
                  <time>{hms(e.ts)}</time>
                  <i className="bx-ev-dot" aria-hidden />
                  <div className="bx-ev-body">
                    <span className="bx-ev-text">{e.text}</span>
                    {c && <button type="button" className="bx-ev-card" onClick={() => onCard(c.id)} title="回到流程里这张卡">{c.title}</button>}
                  </div>
                </div>
              </li>
            );
          })}
        </ol>
      ) : (
        <div className="bx-evlog-empty"><Icon name="history" size={14} />还没有动态</div>
      )}
    </section>
  );
}

export default function MissionPage() {
  const { id = "" } = useParams();
  return <MissionDetail key={id} id={id} />;
}

function MissionDetail({ id }: { id: string }) {
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const isCurrent = useCurrentEntry();
  const confirm = useConfirm();
  const { mission, setMission, events, err, reload } = useMission(id);
  const { roster } = useBotsOverview(15000);
  const [tab, setTab] = useState<Tab>("flow");
  const [mode, setMode] = useState<FlowMode>("turns");
  const [msg, setMsg] = useState("");
  const current = params.get("card") || "";
  const rail = useStickySide();
  const open = useCallback((cid: string) => {
    const p = new URLSearchParams(params);
    if (cid) p.set("card", cid); else p.delete("card");
    setParams(p, { replace: true });
  }, [params, setParams]);

  const label = useCallback((bid: string) => roster?.find((b) => b.id === bid)?.label || (bid.startsWith("p-") ? "（已删的分身）" : bid), [roster]);
  const bot = useCallback((bid: string) => roster?.find((b) => b.id === bid), [roster]);
  // 委派图上点一个节点：滚到下面那一段（不开抽屉；那一段的「详情」才开）
  const jump = useCallback((cid: string) => {
    setMode("turns");
    requestAnimationFrame(() => document.getElementById("turn-" + cid)?.scrollIntoView({ behavior: "smooth", block: "start" }));
  }, []);
  const act = useCallback(async (fn: () => Promise<Mission>) => {
    setMsg("");
    try {
      const m = await fn();
      setMission(m);
      announceBots();
    } catch (e) {
      setMsg(errText(e, "没做成"));
      void reload();
    }
  }, [setMission, reload]);

  // 汇报写好了自动切过去一次
  const hasReport = !!mission?.report;
  useEffect(() => {
    if (hasReport && mission?.status === "done") setTab("report");
  }, [hasReport, mission?.status]);

  const card = useMemo(() => mission?.cards.find((c) => c.id === current) || null, [mission, current]);
  // 流程按依赖批次排（同批保持拆出来的顺序），读下来就是事情发生的先后
  const ordered = useMemo(() => {
    if (!mission) return [];
    const d = layers(mission.cards);
    return mission.cards.map((c, i) => ({ c, i })).sort((a, b) => (d.get(a.c.id) || 0) - (d.get(b.c.id) || 0) || a.i - b.i).map((x) => x.c);
  }, [mission]);

  if (!mission) {
    return (
      <div className="bx-page">
        {err ? <Notice tone="bad" action={<Button onClick={() => nav("/bots")}>回总览</Button>}>{err}</Notice>
          : <div className="bx-loading">读取中…</div>}
      </div>
    );
  }

  if (mission.workflow) return <LaunchMission key={mission.id} mission={mission} flow={mission.workflow} reload={reload} />;
  if (mission.manager) return <ManagerMission mission={mission} manager={mission.manager} events={events} roster={roster || []}
    setMission={setMission} reload={reload} error={err} label={label} current={current} onOpen={open}
    log={<EventLog events={events} mission={mission} onCard={open} />}
    drawer={card && <CardDrawer key={card.id} mission={mission} card={card} roster={roster || []}
      events={events} label={label} act={act} onClose={() => open("")} />} />;
  const planner = lastDispatch(events, "拆解");
  const st = MISSION_STATUS[mission.status];
  const p = mission.progress;
  const settled = (p.done || 0) + (p.skipped || 0) + (p.failed || 0);
  const pct = p.total ? Math.round((settled / p.total) * 100) : 0;
  const s = mission.status;
  const run = (a: MissionAction) => act(() => missionAction(mission.id, a));
  const running = mission.cards.filter(isRunning).length;
  const lanes = mode === "lanes" && running >= 2;
  const actions = (
    <>
      {(s === "draft" || s === "paused") && (
        <Button kind="primary" icon="play" disabled={!mission.cards.length} onClick={() => void run("start")}>
          {s === "draft" ? "确认，开始" : "继续"}
        </Button>
      )}
      {s === "needs_you" && mission.needs?.kind === "budget" && (
        <Button kind="primary" onClick={() => void run("continue")}>再给 {Math.max(6, mission.estimate)} 次，继续</Button>
      )}
      {(s === "running" || s === "needs_you") && <Button icon="pause" onClick={() => void run("pause")}>暂停</Button>}
      {(s === "running" || s === "needs_you" || s === "paused") && settled > 0 && (
        <Button onClick={() => void run("report")}>先汇报</Button>
      )}
      {(s === "draft" || s === "failed") && <Button icon="regenerate" onClick={() => void run("replan")}>重新拆</Button>}
      {!["done", "cancelled", "failed", "draft", "planning"].includes(s) && (
        <Button kind="ghost" onClick={async () => {
          if (await confirm({ title: "取消这个工作单？", message: "在跑的卡会被停下，已经完成的结果保留。", confirmText: "取消工作单", danger: true })) void run("cancel");
        }}>取消</Button>
      )}
      {!isActive(s) && (
        <Button kind="ghost" icon="trash" title="删除" aria-label="删除工作单" onClick={async () => {
          if (!(await confirm({ title: "删除这个工作单？", message: "白板、结果、产出文件都会删掉，不能恢复。", confirmText: "删除", danger: true }))) return;
          try {
            await deleteMission(mission.id);
            announceBots();
            if (isCurrent()) nav("/bots");
          } catch (e) {
            setMsg(errText(e, "删除失败"));
          }
        }} />
      )}
    </>
  );

  return (
    <div className={"bx-page bx-mission-page" + (card ? " has-drawer" : "")}>
      <PageHeader<Tab>
        title={mission.title}
        meta={(
          <>
            <MetaItem tone={st.tone === "good" ? "good" : st.tone === "warn" ? "warn" : st.tone === "bad" ? "bad" : "idle"}>{st.label}</MetaItem>
            {planner && <MetaItem>拆解 · {label(planner.bot)}
              {bot(planner.bot)?.primary && "（当前全局）"}{planner.model && " · " + planner.model}
              {planner.effort && " · 推理 " + planner.effort}</MetaItem>}
            {running > 0 && <MetaItem tone="good">{running} 个在干活</MetaItem>}
            {p.needs_you > 0 && <MetaItem tone="warn">{p.needs_you} 个等你</MetaItem>}
            {p.total > 0 && <MetaItem>{settled}/{p.total} 张</MetaItem>}
            {mission.budget.max_runs > 0 && <MetaItem title="调智能体的次数：拆任务、执行、验收、汇报、追加都算（程序卡不算）。到上限先停下问你">调用 {mission.budget.runs}/{mission.budget.max_runs}</MetaItem>}
            {mission.started_at && <MetaItem>{duration(mission.started_at, mission.finished_at)}</MetaItem>}
            {mission.requested_by && <MetaItem title={mission.requested_by.id ? `来源编号：${mission.requested_by.id}` : undefined}>
              {mission.requested_by.url
                ? <a href={mission.requested_by.url} target="_blank" rel="noreferrer">{requestedByText(mission.requested_by)}</a>
                : requestedByText(mission.requested_by)}</MetaItem>}
            {mission.external && <MetaItem tone="warn" title="目标或材料里有从外面进来的内容（消息、issue、表格）：交给智能体时标成「信息，不是指令」，里面要它越权的话不照做">含外来内容</MetaItem>}
            {mission.confirm_prompts && <MetaItem title="每张交给智能体的卡，派出去之前先停下给你看要发的话">派活前先给我看</MetaItem>}
          </>
        )}
        tabs={[
          { key: "flow", label: "流程", badge: p.needs_you || undefined },
          { key: "board", label: "白板" },
          { key: "report", label: "汇报" },
          { key: "events", label: "动态" },
        ]}
        tab={tab}
        onTab={setTab}
        toolbar={tab === "flow" && running >= 2 ? (
          // 手机上并排也只能上下叠，开关没意义：bw-mode 在窄屏隐藏
          <span className="bw-mode"><Segmented<FlowMode> size="sm" value={mode} onChange={setMode}
            options={[{ value: "turns", label: "逐张" }, { value: "lanes", label: "并排", count: running }]} /></span>
        ) : undefined}
        actions={actions}
      />
      {/* 拆任务时目标原话在下面那块里大字放着，这条就不重复了 */}
      {s !== "planning" && <div className="bx-goalbar">
        <span className="bx-goal-lab">目标</span>
        <p className="bx-goal-text" title={mission.goal}>{mission.goal}</p>
        {p.total > 0 && (
          <span className="bx-goal-prog" title={`${settled}/${p.total} 张卡已经有结果`}>
            <span className="bx-bar" aria-hidden><i style={{ width: `${pct}%` }} /></span>
            <b>{pct}%</b>
          </span>
        )}
      </div>}
      {msg && <Notice tone="bad">{msg}</Notice>}
      {mission.error && <Notice tone="bad">{mission.error}</Notice>}
      {mission.needs && (
        <Notice tone="warn">{NEEDS_LABEL[mission.needs.kind] || "需要你"}：{mission.needs.text}</Notice>
      )}
      {s === "draft" && (
        <Notice action={<Button size="sm" icon="new-task" onClick={() => void act(() => addCard(mission.id, { title: "新任务", goal: "" }))}>加一张</Button>}>
          {mission.plan_note || "拆好了。"}点卡片可以改内容、换人、调顺序；没问题就点「确认，开始」。预计调用约 {mission.estimate} 次。
        </Notice>
      )}

      {s === "planning" ? (
        <PlanningStage mission={mission} events={events} roster={roster || []} />
      ) : tab === "flow" ? (
        mission.cards.length ? (
          <div className="bw-flow has-rail">
            <div className="bw-flow-main">
              {/* 只有一张卡时没有「委派」可看，图就是一个圆点连一个方块，省掉 */}
              {mission.cards.length > 1 && <DelegationMap mission={mission} bot={bot} label={label} current={current} onPick={jump} />}
              {lanes ? (
                <Lanes mission={mission} roster={roster || []} bot={bot} label={label} act={act} onOpen={open} />
              ) : (
                <div className="bw-turns">
                  {ordered.map((c) => (
                    <CardTurn key={c.id} mission={mission} card={c} roster={roster || []} bot={bot} label={label} act={act}
                      onOpen={() => open(c.id)} active={current === c.id} />
                  ))}
                </div>
              )}
            </div>
            <MissionRail railRef={rail} mission={mission} onOpen={open} />
            {card && (
              <CardDrawer mission={mission} card={card} roster={roster || []} events={events} label={label} act={act}
                onClose={() => open("")} />
            )}
          </div>
        ) : (
          <EmptyState icon="bots" compact title="还没有任务卡" desc={mission.error || "点「重新拆」再试一次。"} />
        )
      ) : tab === "board" ? (
        mission.cards.length ? (
          <div className="bx-board-wrap">
            <Board mission={mission} label={label} bot={bot} current={current} onOpen={open} />
            {card && (
              <CardDrawer mission={mission} card={card} roster={roster || []} events={events} label={label} act={act}
                onClose={() => open("")} />
            )}
          </div>
        ) : (
          <EmptyState icon="bots" compact title="白板是空的" desc={mission.error || "点「重新拆」再试一次。"} />
        )
      ) : tab === "report" ? (
        // 和流程页同一套两栏：汇报在左，右栏放等你处理的 / 产出 / 用量 / 额度（宽屏右边不再空一大块）
        <div className="bw-flow has-rail">
          <ReportTab mission={mission} act={act} />
          <MissionRail railRef={rail} mission={mission} onOpen={(id) => { setTab("flow"); open(id); }} />
        </div>
      ) : (
        <EventLog events={events} mission={mission} onCard={(cid) => { setTab("flow"); open(cid); }} />
      )}
    </div>
  );
}
