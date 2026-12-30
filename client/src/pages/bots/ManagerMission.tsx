import { useCurrentEntry } from "../../lib/useCurrentEntry";
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ArrowUp, ChevronRight, ClipboardList, GitBranch, ListChecks } from "lucide-react";
import { deleteMission, managerAction, type Bot, type ManagerAction, type ManagerState, type Mission, type MissionEvent } from "../../api/bots";
import { useConfirm } from "../../components/ConfirmDialog";
import { Button, EmptyState, MetaItem, Notice, PageHeader, Pill } from "../../components/ds";
import { errText } from "../../lib/errText";
import { MarkdownReport } from "../../lib/reportFormat";
import Board from "./Board";
import ManagerThread from "./ManagerThread";
import MissionRail from "./flow/MissionRail";
import { cardLine, isRunning } from "./flow/model";
import { CARD_STATUS, MISSION_STATUS } from "./labels";
import { announceBots } from "./useBots";
import { useStickySide } from "./useStickySide";
import { useManagerDraft } from "./managerDraft";
import "./manager.css";
import "./thread-navigation.css";

type Props = {
  mission: Mission; manager: ManagerState; roster: Bot[]; events: MissionEvent[];
  label: (id: string) => string; current: string; onOpen: (id: string) => void;
  setMission: (next: Mission) => void; reload: () => Promise<Mission | null>;
  error: string; log: ReactNode; drawer: ReactNode;
};
type Tab = "chat" | "board" | "evidence" | "events";
type Action = ManagerAction | "delete";
function Plan({ mission, manager: m, label, onOpen, confirm }: Pick<Props, "mission" | "manager" | "label" | "onOpen"> & {
  confirm: ReactNode;
}) {
  const p = m.proposal;
  const draft = mission.status === "draft";
  const writes = mission.cards.some(c => c.write);
  return <aside className="dsx-card bmg-plan" aria-label={p ? "当前方案" : "本单资料"}>
    <div className="bmg-line">
      <ClipboardList size={17}/><h2>{p ? "当前方案" : "本单资料"}</h2>
      {p && <Pill tone={m.confirmed === m.revision && m.confirmed ? "good" : "neutral"}>
        第 {m.revision} 版{m.confirmed === m.revision && !!m.confirmed && " · 已确认"}
      </Pill>}
    </div>
    {mission.workspace && <div className="bmg-repo">
      <GitBranch size={14}/><span>{mission.workspace}</span>{m.base && <code title={m.base}>{m.base.slice(0, 9)}</code>}
    </div>}
    {m.review_pair && <small>同一引擎分开会话，{m.review_pair.worker} 执行，{m.review_pair.reviewer} 只读复核。</small>}
    {m.executor && <small>指定执行者 · {label(m.executor)}</small>}
    {m.public_query && <small>公开检索词 · {m.public_query}</small>}
    {m.business && <small>已授权读取本机经营汇总</small>}
    {mission.attachments?.length ? <small>材料 · {mission.attachments.map(a => a.name).join("、")}</small> : null}
    {p ? <>
      <h3>{p.goal}</h3>
      {p.scope && <p>{p.scope}</p>}
      <h4>验收条件</h4>
      <ol>{p.checks.map((check, i) => <li key={i}>{check}</li>)}</ol>
    </> : null}
    {mission.cards.length > 0 && <>
      <h4>{draft ? "拟派任务" : "任务进度"}</h4>
      {mission.cards.map(c => <button type="button" key={c.id} className="bmg-task" onClick={() => onOpen(c.id)}>
        <span>
          <b>{c.title}</b>
          <small>{c.assignee ? label(c.assignee) : "待分派"} · {c.write ? "修改副本" : "只读"}
            {!draft && " · " + CARD_STATUS[c.status].label}</small>
          {!draft && (isRunning(c) || c.needs) && <small>{c.needs?.text || cardLine(mission, c).text}</small>}
        </span>
        <ChevronRight size={16}/>
      </button>)}
    </>}
    {confirm && <div className="bmg-authorize">
      <small>{writes
        ? "确认后可修改上方仓库的独立副本并有限次返工。不会合并或推送。"
        : "确认后自动派发本版任务并按验收结果有限次返工。不会修改经营数据。"}</small>
      {confirm}
    </div>}
  </aside>;
}

function Rounds({ mission, manager: m, label, onOpen }: Pick<Props, "mission" | "manager" | "label" | "onOpen">) {
  return <>
    {m.rounds.slice().reverse().map((round, i) => {
      const card = mission.cards.find(c => c.id === round.card);
      return <article className="dsx-card bmg-round" key={m.rounds.length - i}>
        <div className="bmg-line">
          <Pill tone={round.passed ? "good" : "warn"}>{round.passed ? "已通过" : "未通过"}</Pill>
          <b>第 {round.revision} 版 · {card?.title || round.card} · 第 {round.attempt} 次</b>
          {card && <Button size="sm" onClick={() => onOpen(card.id)}>查看任务</Button>}
        </div>
        <small>执行 · {round.executor_model || label(round.by) || "未记录"}　验收 · {round.reviewer_model || (round.reviewer ? label(round.reviewer) : "系统检查")}
          {round.commit && <code title={round.commit}>　{round.commit.slice(0, 10)}</code>}</small>
        {round.reason && <p>{round.reason}</p>}
        {!!round.checks?.length && <ul>{round.checks.map((check, j) => <li key={j}>{check}</li>)}</ul>}
        {round.fix && <div className="bmg-fix"><b>下一轮指令</b><p>{round.fix}</p></div>}
        <details><summary>本轮指令</summary><p>{round.instruction}</p></details>
        {!!round.commands?.length && <details><summary>命令回执 · {round.commands.length} 条</summary>
          {round.commands.map((r, n) => <div key={n}>
            <small>退出码 {r.exit_code}{r.before_edit && " · 修改前"}</small>
            <pre>{r.command}{"\n"}{r.output}</pre>
          </div>)}
        </details>}
        {round.summary && <details>
          <summary>执行回执</summary><div className="bmg-text"><MarkdownReport text={round.summary}/></div>
        </details>}
      </article>;
    })}
  </>;
}

export default function ManagerMission(props: Props) {
  const { mission, manager: m, label, roster, onOpen, current, error } = props;
  const [tab, setTab] = useState<Tab>("chat");
  const [params] = useSearchParams();
  const turn = params.get("turn");
  useLayoutEffect(() => {
    if (turn !== null && /^\d+$/.test(turn)) setTab("chat");
  }, [turn]);
  // 总管会把目标的前 60 字存成标题。只补全同一段文字，保留自定义标题。
  const goal = m.proposal?.goal;
  const title = goal && Array.from(goal).slice(0, 60).join("") === mission.title ? goal : mission.title;
  const [expanded, setExpanded] = useState(false);
  useLayoutEffect(() => setExpanded(false), [mission.id, title]);
  const [canExpand, setCanExpand] = useState(false);
  const heading = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const el = heading.current;
    if (!el) return;
    const measure = () => {
      const style = getComputedStyle(el);
      const lines = Number(style.getPropertyValue("--title-lines")) || 2;
      setCanExpand(el.scrollHeight > parseFloat(style.lineHeight) * lines + 1);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [title]);
  const [pending, setPending] = useState<Action>();
  const composer = useManagerDraft(mission.id);
  const { text } = composer;
  const [message, setMessage] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const nav = useNavigate();
  const isCurrent = useCurrentEntry();
  const confirm = useConfirm();
  const rail = useStickySide();
  const saved = useRef<number | undefined>(undefined);
  const [wide, setWide] = useState(false);
  useLayoutEffect(() => setWide(false), [m.revision]);
  const hasPlan = !!(m.proposal || mission.cards.length);
  const hasContext = !!(mission.workspace || m.executor || m.public_query || m.business || mission.attachments?.length);
  const s = mission.status;
  const draft = s === "draft";
  const done = s === "done";
  const terminal = done || s === "cancelled";
  const needsRetry = s === "needs_you" || s === "failed" || !!mission.error;
  const locked = !!pending || !!m.busy;
  const canQueue = !!m.leader_source && !!m.busy && draft && !mission.error;
  const canSend = !!text.trim() && !pending && !m.queue && (!m.busy || canQueue);
  const queueFits = !text || !m.queue || text.length + m.queue.length + 2 <= 6000;
  const send = () => { if (canSend) void run(canQueue ? "enqueue" : "say"); };
  const bot = (id: string) => roster.find(b => b.id === id);
  const status = draft && needsRetry ? "讨论中断" : draft && !m.proposal
    ? m.busy ? "总管处理中" : "对话" : s === "failed" ? "未完成" : MISSION_STATUS[s].label;
  const latest = m.rounds.filter(r => r.revision === m.revision).at(-1);
  const changeTab = (key: Tab) => {
    setTab(key);
    input.current?.closest(".content")?.scrollTo({ top: 0 });
  };

  async function run(action: Action) {
    if (pending) return;
    const body = action === "say" || action === "revise" || action === "enqueue" ? text.trim() : undefined;
    if (body === "") return;
    if (action === "cancel" && !await confirm({ title: "取消这个工作单？", message: "停止执行，保留已有结果。",
      confirmText: "取消工作单", danger: true })) return;
    if (action === "delete" && !await confirm({ title: "删除工作单？", message: "对话、结果和产出文件都会删除，无法恢复。",
      confirmText: "删除", danger: true })) return;
    if (action === "retry" && !draft && !await confirm({ title: "重试未完成的步骤？",
      message: "请先核对执行回执和已有改动。上次结果不明时，重试可能重复执行并消耗额度。", confirmText: "重试" })) return;
    if (action === "revise" && !await confirm({ title: "按这条补充调整方案？",
      message: "停止原方案，保留已记录的结果。总管提出新版后，等你确认才会继续。", confirmText: "调整方案" })) return;
    setPending(action);
    setMessage("");
    try {
      if (action === "delete") {
        await deleteMission(mission.id);
        composer.write("");
        if (isCurrent()) nav("/bots");
      } else {
        const next = await managerAction(mission.id, m.revision, action, body, m.decision);
        if (action === "say") saved.current = undefined;
        props.setMission(next);
        if (action === "dequeue" && m.queue) {
          if (!composer.append(m.queue)) setMessage("草稿空间不足。已撤回的问题为“" + m.queue + "”");
          if (isCurrent()) input.current?.focus({ preventScroll: true });
        }
        if (body) {
          composer.sent();
          if (isCurrent()) input.current?.focus({ preventScroll: true });
        }
      }
      announceBots();
    } catch (e) {
      setMessage(errText(e, "没收到操作结果，请核对最新记录后再试。"));
      void props.reload();
    } finally {
      setPending(undefined);
    }
  }
  return <div className={"bx-page bx-mission-page bmg-page" + (props.drawer ? " has-drawer" : "")}>
    <PageHeader<Tab> title={<span ref={heading} title={title} className={"bmg-title" + (expanded ? " expanded" : "")}>{title}</span>}
      meta={<>
        <MetaItem tone={done ? "good" : needsRetry ? "warn" : "idle"}>{status}</MetaItem>
        {hasPlan && <MetaItem>第 {m.revision} 版</MetaItem>}
        {!draft && mission.cards.length > 0 && <MetaItem>任务 {mission.progress.done}/{mission.cards.length}</MetaItem>}
        {canExpand && <button type="button" className="bmg-expand" aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}>{expanded ? "收起" : "展开标题"}<ChevronRight size={13} aria-hidden="true"/></button>}
      </>}
      tabs={[
        { key: "chat", label: "对话" },
        { key: "board", label: "白板" },
        { key: "evidence", label: "验收与交付", badge: m.rounds.length || undefined },
        { key: "events", label: "动态" },
      ]} tab={tab} onTab={changeTab}
      actions={<>
        {s === "running" && <Button className="bmg-pause" icon="pause" disabled={!!pending}
          onClick={() => void run("pause")}>暂停</Button>}
        {s === "paused" && <Button className="bmg-resume" kind="primary" icon="play" disabled={locked}
          onClick={() => void run("resume")}>继续</Button>}
        {!terminal ? <Button className="bmg-cancel" kind="ghost" disabled={!!pending}
          onClick={() => void run("cancel")}>取消</Button> :
          <Button kind="ghost" icon="trash" title="删除工作单" aria-label="删除工作单" disabled={locked}
            onClick={() => void run("delete")}/>}
      </>}/>
    {error && <Notice tone="warn">{error}</Notice>}
    {message && <Notice tone="bad">{message}</Notice>}
    {needsRetry && !terminal && <Notice tone="warn" action={mission.needs?.kind !== "decision" && <Button className="bmg-retry" size="sm" disabled={locked}
      onClick={() => void run("retry")}>重试</Button>}>
      {mission.error || mission.needs?.text || mission.cards.find(c => c.needs)?.needs?.text || "尚未通过，请核对任务和回执。"}
    </Notice>}
    {tab === "chat" ? <div className={"bmg-grid" + (!hasPlan || wide ? " reading" : "")}>
      <section className="dsx-card bmg-conversation">
        <ManagerThread {...props} bot={bot(m.leader)} saved={saved}
          onQuote={s === "cancelled" || pending === "dequeue" ? undefined : quote => {
            if (!composer.append(quote)) return false;
            input.current?.focus();
            requestAnimationFrame(() => {
              const el = input.current;
              if (el) el.setSelectionRange(el.value.length, el.value.length);
            });
            return true;
          }} widthControl={hasPlan &&
          <button className="bmg-width" type="button" aria-expanded={!wide} onClick={() => setWide(!wide)}>
            {wide ? "查看方案" : "专注阅读"}
          </button>}/>
        {hasPlan && <button type="button" className="bmg-plan-jump" onClick={e => {
          e.currentTarget.closest(".bmg-grid")?.querySelector(".bmg-plan")?.scrollIntoView({ block: "start" });
        }}>
          <ClipboardList size={15}/>{draft ? "查看方案" : "任务进度"} · {mission.cards.length} 项<ChevronRight size={15}/>
        </button>}
        {latest && <button type="button" className="bmg-result" onClick={() => changeTab("evidence")}>
          <ListChecks size={17}/><span>{done ? "查看交付结果" : "最近一次验收" + (latest.passed ? "通过" : "未通过")}
            {latest.reason && <small>{latest.reason}</small>}</span><ChevronRight size={16}/>
        </button>}
        {s !== "cancelled" && <div className="bmg-chatbox" data-fab-avoid>
          {m.queue && <div className="bmg-queue">
            <div><b>下一条 · 本轮结束后发送</b><p>{m.queue}</p></div>
            {!queueFits && <small>请先缩短草稿再撤回。</small>}
            {canQueue && <Button size="sm" kind="ghost" disabled={!!pending || !queueFits} onClick={() => void run("dequeue")}>
              撤回
            </Button>}
          </div>}
          <textarea ref={input} rows={2} maxLength={6000} value={text} aria-label="给总管发消息" readOnly={pending === "dequeue"}
            placeholder={canQueue ? m.queue ? "已有一条消息在排队" : "可以先写下一个问题…" : draft ? "继续提问或补充要求…" : "询问进度，或写下希望调整的内容…"}
            onChange={e => composer.write(e.target.value)}
            onKeyDown={e => {
              if (!e.nativeEvent.isComposing && e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                e.preventDefault();
                send();
              }
            }}/>
          <div className="bmg-actions">
            <small>{canQueue ? "本轮后继续讨论。" : draft ? m.proposal ? "确认后才会执行。" : "当前只讨论，不派发任务。" : "发送只讨论。要变更目标，请选「调整方案」。"}</small>
            {!draft && <Button className="bmg-revise" disabled={locked || !text.trim()} onClick={() => void run("revise")}>调整方案</Button>}
            <Button className="bmg-send" kind="primary" disabled={!canSend} onClick={send}
              title="发送（Ctrl / ⌘ + Enter）"><ArrowUp size={15}/>{pending === "say" ? "发送中…" : canQueue ? "追加问题" : "发送"}</Button>
          </div>
        </div>}
      </section>
      {(hasPlan || hasContext) && <Plan {...props} confirm={draft && !!m.proposal && !m.busy && <Button className="bmg-confirm" kind="primary"
        disabled={locked || !!text.trim() || !!error}
        title={text.trim() ? "请先发送或清空尚未提交的补充内容" : undefined}
        onClick={() => void run("confirm")}>
        {pending === "confirm" ? "正在确认…" : "确认第 " + m.revision + " 版并执行"}
      </Button>}/>}
    </div> : tab === "board" ? (mission.cards.length ?
      <div className="bx-board-wrap"><Board mission={mission} label={label} bot={bot} current={current} onOpen={onOpen}/></div>
      : <EmptyState icon="bots" title="还没有任务卡" desc="总管整理出方案后，拟派任务会显示在这里。"/>)
      : tab === "evidence" ? <div className="bw-flow has-rail">
        <div className="bw-flow-main">
          {mission.report?.text && <article className="bx-report-body dsx-card">
            <h3>{mission.report.partial || !done ? "阶段汇报" : "交付汇报"}</h3>
            <MarkdownReport text={mission.report.text} artifacts/>
          </article>}
          {m.rounds.length ? <Rounds {...props}/> :
            <EmptyState icon="report" title="还没有验收记录" desc="收到执行结果后，这里会显示回执、验收意见和下一轮指令。"/>}
        </div>
        <MissionRail railRef={rail} mission={mission} onOpen={onOpen}/>
      </div> : props.log}
    {props.drawer}
  </div>;
}
