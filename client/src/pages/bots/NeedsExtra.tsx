/**
 * 卡片上 ADR-0084 新增的几种「需要你」和状态条：
 * 派活前先给你看的那段话（可以改了再发）· 撞额度在等重置（几点自动接着做 / 别等了）·
 * PR 要处理（检查没过看失败日志 / 有评审意见逐条列出；让它修 / 别盯了）· PR 检查状态条。
 */
import { useEffect, useState } from "react";
import { Button, Pill } from "../../components/ds";
import Icon from "../../components/Icon";
import type { Mission, MissionCard } from "../../api/bots";
import { approvePrompt, ciFix, ciStop, stopWaiting } from "../../api/botsExtras";
import { NEEDS_LABEL, clockText } from "./labels";

type Act = (fn: () => Promise<Mission>) => Promise<void>;

/** 派活前先给你看：要发给智能体的那段话，原样放行或改了再发 */
export function PromptReview({ mission, card, act }: { mission: Mission; card: MissionCard; act: Act }) {
  const draft = card.needs?.draft || "";
  const [text, setText] = useState(draft);
  useEffect(() => setText(draft), [draft]);
  const edited = text.trim() !== draft.trim();
  return (
    <div className="bx-needs bxe-prompt">
      <div className="bx-needs-hd"><Icon name="flag" size={14} />{NEEDS_LABEL.prompt}</div>
      <p className="bx-needs-text">{card.needs?.text}</p>
      <textarea className="bx-reply bxe-prompt-text" rows={12} value={text} onChange={(e) => setText(e.target.value)}
        aria-label="要发给智能体的话" spellCheck={false} />
      <div className="bx-needs-acts">
        <Button kind="primary" icon="step-ok" onClick={() => void act(() => approvePrompt(mission.id, card.id, edited ? text : ""))}>
          {edited ? "按改过的发" : "照原样发"}</Button>
        {edited && <Button kind="ghost" onClick={() => setText(draft)}>改回原样</Button>}
      </div>
      <p className="bx-muted">只管这一次：没通过验收要返工时，会按新情况重新拼。</p>
    </div>
  );
}

/** 撞额度：知道重置时间的，到点自动接着做 */
export function LimitWait({ mission, card, act }: { mission: Mission; card: MissionCard; act: Act }) {
  const at = card.needs?.resume_at;
  if (!at || card.needs?.no_wait) return null;
  return (
    <div className="bxe-wait">
      <Icon name="timer" size={14} />
      <span><b>{clockText(at)}</b> 左右额度重置，到时自动接着做</span>
      <Button size="sm" kind="ghost" onClick={() => void act(() => stopWaiting(mission.id, card.id))}>别等了</Button>
    </div>
  );
}

/** PR 要处理：检查没过（失败日志）或有新的评审意见（逐条列出） */
export function CiFailed({ mission, card, act }: { mission: Mission; card: MissionCard; act: Act }) {
  const ci = card.git?.ci;
  const [open, setOpen] = useState(false);
  const review = ci?.state === "changes";
  return (
    <div className="bx-needs">
      <div className="bx-needs-hd"><Icon name="flag" size={14} />{review ? "PR 上有评审意见" : "PR 检查没过"}</div>
      <p className="bx-needs-text">{card.needs?.text}</p>
      {review && !!ci?.feedback?.length && (
        <ul className="bxe-fb">
          {ci.feedback.map((f, i) => (
            <li key={i}>
              <b>{f.who || "有人"}</b>{f.where && <code>{f.where}</code>}{f.kind === "changes" && <Pill tone="warn">要求修改</Pill>}
              {f.text && <p>{f.text}</p>}
            </li>
          ))}
        </ul>
      )}
      {ci?.log && (
        <>
          <button type="button" className="bx-link" onClick={() => setOpen(!open)}>{open ? "收起失败日志" : "看失败日志"}</button>
          {open && <pre className="bxe-log scroll-thin">{ci.log}</pre>}
        </>
      )}
      <div className="bx-needs-acts">
        <Button kind="primary" icon="regenerate" onClick={() => void act(() => ciFix(mission.id, card.id))}>
          {review ? "让它照意见改" : "让它照日志修"}</Button>
        {card.needs?.link && <a className="dsx-btn secondary" href={card.needs.link} target="_blank" rel="noreferrer">去 GitHub 看</a>}
        <Button kind="ghost" onClick={() => void act(() => ciStop(mission.id, card.id))}>别盯了</Button>
      </div>
    </div>
  );
}

const CI_TEXT: Record<string, [string, "info" | "good" | "warn" | "neutral" | "bad"]> = {
  pending: ["检查在跑", "info"],
  fixing: ["在照日志修", "info"],
  passed: ["检查全过 · 在看评审", "good"],
  failed: ["检查没过", "bad"],
  changes: ["有评审意见", "warn"],
  closed: ["PR 已合并或关掉", "neutral"],
  idle: ["检查全过", "good"],
  none: ["没有检查", "neutral"],
  timeout: ["等太久，不盯了", "neutral"],
  off: ["不盯了", "neutral"],
};

/** GitPanel 下面一行：PR 检查盯到哪了 */
export function CiLine({ card }: { card: MissionCard }) {
  const ci = card.git?.ci;
  if (!ci || !card.git?.pr) return null;
  const [txt, tone] = CI_TEXT[ci.state] || [ci.state, "neutral"];
  return (
    <div className="bxe-ci">
      <span>PR 检查</span>
      <Pill tone={tone} dot={ci.state === "pending" || ci.state === "fixing"}>{txt}</Pill>
      {ci.failed?.length > 0 && ci.state === "failed" && <em className="bx-muted">{ci.failed.join("、")}</em>}
      {ci.error && <em className="bx-muted" title={ci.error}>上次没查成</em>}
    </div>
  );
}
