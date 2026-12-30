import { useCallback, useLayoutEffect, useMemo, useRef, useState, type MutableRefObject, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { ArrowDown, ChevronRight, GitFork, MessagesSquare, Pencil } from "lucide-react";
import type { Bot, ManagerState, Mission, MissionEvent } from "../../api/bots";
import { effortLabel } from "../../components/console/EffortPicker";
import { MarkdownReport } from "../../lib/reportFormat";
import BotMark from "./BotMark";
import { cardLine, isRunning } from "./flow/model";
import { clockText, lastDispatch } from "./labels";
import { useStartBranch } from "./handoff";
import { branchFrom, SelectionQuote, TurnFinder, turnsOf, visibleText } from "./ManagerTurns";

type Props = {
  mission: Mission; manager: ManagerState; events: MissionEvent[]; bot?: Bot;
  label: (id: string) => string; onOpen: (id: string) => void;
  saved: MutableRefObject<number | undefined>; widthControl: ReactNode;
  onQuote?: (text: string) => boolean;
};
const origin = { manual: "手选", global: "全局", workspace: "按仓库匹配", fallback: "自动匹配" };
const roles = { user: "你", manager: "总管", research: "调研", decision: "执行决策" };

function Research({ entry }: { entry: ManagerState["messages"][number] }) {
  const failed = entry.by === "研究未取得资料";
  const text = visibleText(entry);
  return <details className={"bmg-source" + (failed ? " bmg-research-failed" : "")}>
    <summary><ChevronRight size={14}/><span>{entry.by || "调研依据"}</span>
      {failed && <span>{text.length > 100 ? text.slice(0, 100) + "…" : text}</span>}
    </summary>
    <pre data-turn-body>{text}</pre>
  </details>;
}

// 不改写 Markdown 生成的 DOM。长答复直接定位到命中的段落。
function locateText(row: HTMLElement, query: string) {
  const body = row.querySelector<HTMLElement>("[data-turn-body]");
  if (!query || !body) return;
  const start = body.textContent?.toLowerCase().indexOf(query.toLowerCase()) ?? -1;
  if (start < 0) return;
  const nodes = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
  const range = new Range();
  let pos = 0;
  for (let node = nodes.nextNode(); node; node = nodes.nextNode()) {
    const next = pos + (node.textContent?.length ?? 0);
    if (pos <= start && next > start) range.setStart(node, start - pos);
    if (next < start + query.length) { pos = next; continue; }
    range.setEnd(node, start + query.length - pos);
    if (typeof Highlight === "function" && CSS.highlights) CSS.highlights.set("bmg-hit", new Highlight(range));
    return range.getBoundingClientRect().top;
  }
}

export default function ManagerThread({ mission, manager: m, label, onOpen, events, bot, saved, widthControl, onQuote }: Props) {
  const thread = useRef<HTMLDivElement>(null);
  const turns = useMemo(() => turnsOf(m.messages), [m.messages]);
  const startBranch = useStartBranch();
  const [params] = useSearchParams();
  const turn = params.get("turn");
  const [focused, setFocused] = useState<number>();
  const [above, setAbove] = useState(false);
  const last = m.messages.at(-1);
  const questions = turns.filter(t => t.entry.role === "user");
  const selected = lastDispatch(events, "讨论", m.leader);
  const sources = m.messages.flatMap((entry, index) => entry.role === "research" &&
    index > (questions.at(-1)?.index ?? -1) ? [{ entry, index }] : []);
  const failed = sources.filter(s => s.entry.by === "研究未取得资料");
  const source = m.leader_source ? origin[m.leader_source] : bot?.primary ? "当前全局" : "";
  const running = mission.cards.filter(isRunning);
  const target = mission.cards.find(c => c.status === "needs_you" || c.needs) || running[0]
    || mission.cards.find(c => c.status === "ready" && mission.queued?.[c.id]);
  const recent = events.at(-1);
  const activity = recent?.stage && !recent.card && recent.ts >= (questions.at(-1)?.entry.at ?? 0)
    ? recent.stage === "讨论" ? "总管正在回复…" : recent.stage === "公开检索" ? "正在检索公开资料…"
      : recent.stage === "请教" && recent.bot ? "正在征求 " + label(recent.bot) + " 的意见…" : m.busy
    : m.busy;
  const jump = useCallback((index: number, query = "") => {
    const el = thread.current;
    const row = el?.querySelector<HTMLElement>('[data-entry="' + index + '"]');
    if (row && el) {
      const details = row.querySelector<HTMLDetailsElement>(".bmg-source");
      if (details) details.open = true;
      CSS.highlights?.delete("bmg-hit");
      setFocused(index);
      const top = locateText(row, query);
      const scale = el.getBoundingClientRect().width / el.offsetWidth || 1;
      el.scrollTop = top === undefined ? row.offsetTop - 8 :
        el.scrollTop + (top - el.getBoundingClientRect().top) / scale - el.clientHeight * 0.25;
      saved.current = el.scrollTop;
      el.focus({ preventScroll: true });
    }
  }, [saved]);
  // 大段回答从第一行读起。离开对话查看白板再回来，保留用户正在看的位置。
  useLayoutEffect(() => {
    const el = thread.current;
    if (!el) return;
    const row = el.querySelector<HTMLElement>(".bmg-message:last-of-type");
    if (saved.current !== undefined) el.scrollTop = saved.current;
    else if (row && !m.busy && (last?.role === "manager" || last?.role === "decision")) {
      el.scrollTop = row.offsetTop - 8;
    } else el.scrollTop = el.scrollHeight;
    setAbove(el.scrollTop + el.clientHeight < el.scrollHeight - 48);
  }, [last?.at, last?.role, m.messages.length, m.busy, saved]);
  useLayoutEffect(() => {
    if (turn !== null && /^\d+$/.test(turn)) jump(Number(turn));
    return () => { CSS.highlights?.delete("bmg-hit"); };
  }, [turn, jump]);

  return <>
    <div className="bmg-line bmg-route">
      {m.leader ? <BotMark id={m.leader} bot={bot}/> : <MessagesSquare size={17}/>}
      <h2>总管 · {label(m.leader)}</h2>
      {source && <span className="bmg-origin">{source}</span>}
      {turns.length > 0 && <TurnFinder thread={thread} turns={turns} jump={jump}/>}
      {widthControl}
      {selected && <small>最近讨论 · {selected.model || "引擎默认模型"}
        {selected.effort && " · 推理 " + effortLabel(selected.effort)}</small>}
      {sources.length > 0 && <button type="button" className={"bmg-receipts" + (failed.length ? " warn" : "")}
        onClick={() => jump((failed[0] || sources[0]).index)}>
        本轮调研 {sources.length} 次{failed.length > 0 && " · 未取得资料 " + failed.length + " 次"}<ChevronRight size={14}/>
      </button>}
    </div>
    <div className="bmg-thread-wrap">
      <div className="bmg-thread scroll-thin" ref={thread} role="log" aria-label="和总管的对话" tabIndex={0}
        onScroll={e => {
          const el = e.currentTarget;
          const reading = el.scrollTop + el.clientHeight < el.scrollHeight - 48;
          saved.current = reading ? el.scrollTop : undefined;
          setAbove(reading);
        }}>
        {turns.map(({entry, index, turn: number}) => <article key={index} data-entry={index}
          aria-current={focused === index ? "true" : undefined} className={"bmg-message " + entry.role}>
          {entry.role === "research" ? <Research entry={entry}/> : <>
            <div className="bmg-by">
              <b>{roles[entry.role]}{entry.by && entry.role === "decision" && " · " + label(entry.by)}</b>
              <time>{clockText(entry.at)}</time>
              {(entry.role === "user" || entry.role === "manager") && <button type="button"
                className="bmg-branch" title={"从第 " + (number || 1) + " 轮另开讨论，保留原对话和草稿"}
                onClick={() => {
                  const {goal, source} = branchFrom(mission.id, thread, turns, turns[index]);
                  startBranch(goal, [source]);
                }}>
                {entry.role === "user" ? <><Pencil size={13}/>编辑另开</> : <><GitFork size={14}/>从这里另开</>}
              </button>}
            </div>
            {entry.role === "user" ? <p data-turn-body>{entry.text}</p> :
              <div className="bmg-text" data-turn-body><MarkdownReport text={entry.text}/></div>}
          </>}
        </article>)}
        {m.busy && <p className="bmg-thinking" role="status"><span className="spin"/>{activity}</p>}
      </div>
      {onQuote && <SelectionQuote thread={thread} turns={turns} onQuote={onQuote}/>}
      {above && <button className="bmg-latest" type="button" title="回到最新消息" onClick={() => {
        setFocused(undefined);
        CSS.highlights?.delete("bmg-hit");
        if (thread.current) thread.current.scrollTop = thread.current.scrollHeight;
      }}><ArrowDown size={14}/>最新</button>}
    </div>
    {target && (mission.status === "running" || mission.status === "needs_you") &&
      <button className="bmg-running" type="button" onClick={() => onOpen(target.id)}>
        <span>
          <b>{target.needs ? "待处理" : target.status === "ready" ? "排队中" : running.length > 1 ? running.length + " 项进行中" : "进行中"} · {label(target.assignee)}</b>
          <small>{target.title} · {target.needs?.text || cardLine(mission, target).text}</small>
        </span>
        <ChevronRight size={16}/>
      </button>}
  </>;
}
