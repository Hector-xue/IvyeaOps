/**
 * 流程视图里的一张卡，读起来像一段对话：
 *
 *   [头像] 谁 · 模型                                   状态
 *   卡片标题 —— 要做什么（两行）
 *     ✓ 读取 src/todos.mjs
 *     ✓ 编辑 src/reminders.mjs            +46 −3
 *     ◌ 运行 pnpm test                    8 passed
 *   （跑着时逐字输出，带光标）
 *   交回的结果（折起，展开看全文）
 *   ✓ Codex 验收通过：……                      15:43 · 完成 · 2 分 14 秒
 *
 * 要你处理的卡：常见的两种（批准写文件、它在问你）直接在这里点；其余点「处理」进详情。
 * 跑着的卡底下是插话框：开头 @ 另一个 Bot = 把这张转给它。
 */
import { useState } from "react";
import { Button } from "../../../components/ds";
import Icon from "../../../components/Icon";
import { MarkdownReport } from "../../../lib/reportFormat";
import { errText } from "../../../lib/errText";
import { approveCard, replyCard, steerCard, type Bot, type Mission, type MissionCard } from "../../../api/bots";
import CardMark from "../CardMark";
import MentionInput from "../MentionInput";
import StepList from "../StepList";
import { CARD_STATUS, NEEDS_LABEL, STEER_HOW } from "../labels";
import { cardLine, cardTrace, isRunning, timeLine, traceTotals } from "./model";

type Act = (fn: () => Promise<Mission>) => Promise<void>;


function Steer({ mission, card, roster, act }: { mission: Mission; card: MissionCard; roster: Bot[]; act: Act }) {
  const [text, setText] = useState("");
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const caps = mission.live_caps?.[card.assignee];
  const send = async () => {
    const t = text.trim();
    if (!t) return;
    setErr("");
    try {
      await act(async () => {
        const r = await steerCard(mission.id, card.id, t);
        setNote(STEER_HOW[r.how] || STEER_HOW.noted);
        return r.mission;
      });
      setText("");
    } catch (e) {
      setErr(errText(e, "没送出去"));
    }
  };
  return (
    <div className="bw-steer">
      <MentionInput value={text} onChange={setText} roster={roster} rows={1} maxLength={2000} includeProgram={false}
        placeholder={caps?.inject ? "插一句，或者 @ 另一个 Bot 把这张转给它" : "插一句（它会停下带着这句重做），或者 @ 另一个 Bot 转给它"}
        onSubmit={() => void send()} ariaLabel="插话" />
      <Button size="sm" kind="primary" icon="send" disabled={!text.trim()} onClick={() => void send()}>发送</Button>
      {(note || err) && <p className={"bw-steer-note" + (err ? " bad" : "")}>{err || note}</p>}
    </div>
  );
}

function NeedsInline({ mission, card, act, onOpen }: { mission: Mission; card: MissionCard; act: Act; onOpen: () => void }) {
  const kind = card.needs?.kind || "";
  return (
    <div className="bw-needs" role="alert">
      <div className="bw-needs-hd"><Icon name="flag" size={13} />{NEEDS_LABEL[kind] || "需要你"}</div>
      <p>{card.needs?.text}</p>
      <div className="bw-needs-acts">
        {kind === "approve_write" && (
          <Button size="sm" kind="primary" icon="step-ok" onClick={() => void act(() => approveCard(mission.id, card.id))}>批准写文件</Button>
        )}
        {kind === "question" && (card.needs?.options || []).map((o) => (
          <Button key={o} size="sm" onClick={() => void act(() => replyCard(mission.id, card.id, "answer", o))}>{o}</Button>
        ))}
        <Button size="sm" kind={kind === "approve_write" || kind === "question" ? "ghost" : "primary"} onClick={onOpen}>
          {kind === "question" ? "自己写回答" : "处理"}
        </Button>
      </div>
    </div>
  );
}

export default function CardTurn({ mission, card, roster, bot, label, act, onOpen, active }: {
  mission: Mission; card: MissionCard; roster: Bot[]; bot: (id: string) => Bot | undefined; label: (id: string) => string;
  act: Act; onOpen: () => void; active: boolean;
}) {
  const running = isRunning(card);
  const st = CARD_STATUS[card.status];
  const trace = cardTrace(mission, card);
  const live = mission.live[card.id];
  const [open, setOpen] = useState(false);
  const [showSteps, setShowSteps] = useState(false);
  const racers = (card.race?.length || 0) >= 2 ? card.race! : [];
  const who = racers.length ? racers : card.assignee ? [card.assignee] : [];
  const first = who[0] ? bot(who[0]) : undefined;
  const review = card.reviews[card.reviews.length - 1];
  const settled = card.status === "done" || card.status === "skipped";
  const tot = traceTotals(trace);
  const { text: line, tone } = cardLine(mission, card);
  // 做完的卡默认把步骤收起来（只留一行合计），跑着的、出问题的展开
  const stepsOpen = running || showSteps || card.status === "failed" || card.status === "needs_you";

  return (
    <article id={"turn-" + card.id} className={"bw-turn st-" + card.status + (active ? " on" : "") + (card.parent ? " child" : "")}>
      <header className="bw-turn-hd">
        <span className="bw-turn-who">
          {who.length || card.program ? <CardMark card={card} who={who} bot={bot} size={24} /> : <span className="bw-mark empty" />}
          <b>{who.length ? who.map(label).join(" vs ") : "未分派"}</b>
          {first?.persona && <em>分身 · {first.persona.engine_label}</em>}
          {who.length === 1 && !first?.persona && first?.model && <em>{first.model}</em>}
        </span>
        <span className={"bw-turn-st " + st.tone}>
          {running && <i className="bxs-dot info pulse" />}{st.label}
          {card.attempts > 1 && <em>第 {card.attempts} 次</em>}
        </span>
      </header>

      <button type="button" className="bw-turn-task" onClick={onOpen} title="看详情、改卡、看全部动态">
        <h3>{card.parent && <span className="bw-turn-sub">↳</span>}{card.title}</h3>
        {card.goal && card.goal !== card.title && <p>{card.goal}</p>}
      </button>

      {trace.length > 0 && (stepsOpen ? (
        <StepList steps={trace} live={running} keep={running ? 6 : 10} label={racers.length ? label : undefined} />
      ) : (
        <button type="button" className="bw-turn-steps-sum" onClick={() => setShowSteps(true)}>
          <Icon name="chev-right" size={12} />{trace.length} 步
          {tot.files > 0 && <> · 改了 {tot.files} 个文件 {tot.add > 0 && <i className="add">+{tot.add}</i>}{tot.del > 0 && <i className="del">−{tot.del}</i>}</>}
        </button>
      ))}
      {!trace.length && running && <p className="bw-turn-now"><span className="bw-spin" />{line}</p>}

      {running && live?.text && (
        <pre className="bw-turn-live scroll-thin">{live.text.slice(-1600)}<span className="bw-caret" aria-hidden /></pre>
      )}
      {running && (live?.asks?.length || 0) > 0 && (
        <button type="button" className="bw-ask-chip" onClick={onOpen}><Icon name="flag" size={12} />{line}</button>
      )}

      {card.status === "needs_you" && <NeedsInline mission={mission} card={card} act={act} onOpen={onOpen} />}

      {card.summary && !running && (
        <div className={"bw-turn-result" + (open ? " open" : "")}>
          <div className="bw-turn-result-bd"><MarkdownReport text={card.summary} artifacts /></div>
          <button type="button" className="bw-turn-more" onClick={() => setOpen(!open)}>
            <Icon name={open ? "chev-up" : "chev-down"} size={12} />{open ? "收起" : "展开全文"}
          </button>
        </div>
      )}

      <footer className="bw-turn-ft">
        {review ? (
          <span className={"bw-verdict " + (review.pass && !review.advisory ? "ok" : "no")} title={review.note || ""}>
            <Icon name={review.advisory ? "flag" : review.pass ? "check" : "x"} size={12} strokeWidth={2.2} />
            {review.advisory ? "同引擎复查 · 待验收" : review.by === "you" ? "你判定通过" : `${label(review.by)} ${review.pass ? "验收通过" : "没通过"}`}
            {review.note && <em className="bw-verdict-note">同一引擎换角色复查</em>}
            {!settled && !review.pass && review.reason && <span className="bw-verdict-why">：{review.reason}</span>}
          </span>
        ) : !running && card.status !== "needs_you" && line && (
          <span className={"bw-turn-line " + tone}>{line}</span>
        )}
        <span className="bw-grow" />
        {card.git?.changed && <span className="bw-chip"><Icon name="diff" size={12} />{card.git.files.length} 个文件</span>}
        {card.outputs.filter((o) => o.rel !== "结果.md").length > 0 && (
          <span className="bw-chip"><Icon name="file" size={12} />{card.outputs.filter((o) => o.rel !== "结果.md").length}</span>
        )}
        <time>{timeLine(card)}</time>
        <button type="button" className="bw-turn-open" onClick={onOpen} aria-label="打开详情">详情<Icon name="chev-right" size={12} /></button>
      </footer>

      {card.status === "running" && <Steer mission={mission} card={card} roster={roster} act={act} />}
    </article>
  );
}
