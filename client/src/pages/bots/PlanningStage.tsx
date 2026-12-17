/**
 * 拆任务期间的画面：谁在拆、拆了多久、目标原话、真实动态，下面一块白板的轮廓（拆好的卡会落在这里）。
 *
 * 只放真发生的事：动态取工作单自己的流水，不编「第几步完成了」的假进度；白板轮廓是占位，标明是占位。
 */
import { useEffect, useState } from "react";
import type { Bot, Mission, MissionEvent } from "../../api/bots";
import BotMark from "./BotMark";

const COLS = ["待执行", "执行中", "待验收", "完成"];
/** 拆任务一般多久（超过就补一句「比平时久」） */
const USUAL_S = 90;

function clockOf(ts: number) {
  const d = new Date(ts * 1000);
  return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, "0")).join(":");
}

function mmss(s: number) {
  const m = Math.floor(s / 60);
  return m ? `${m} 分 ${String(s % 60).padStart(2, "0")} 秒` : `${s} 秒`;
}

export default function PlanningStage({ mission, events, roster }: { mission: Mission; events: MissionEvent[]; roster: Bot[] }) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => window.clearInterval(t);
  }, []);
  const log = events.filter((e) => e.kind === "plan" || e.kind === "error" || e.kind === "note").slice(-6);
  const who = [...log].reverse().map((e) => /^(.+?) 正在拆任务/.exec(e.text)?.[1]).find(Boolean) || "";
  const planner = roster.find((b) => b.label === who);
  const since = log[0]?.ts || mission.created_at;
  const took = Math.max(0, Math.round(now - since));

  return (
    <section className="bx-plan dsx-card" aria-live="polite">
      <div className="bx-plan-hd">
        <span className="bx-plan-orb" aria-hidden>
          {planner ? <BotMark bot={planner} id={planner.id} size={26} /> : <i className="bxs-dot info pulse" />}
        </span>
        <div className="bx-plan-title">
          <b>{who ? `${who} 正在拆任务` : "正在拆任务"}<span className="bx-plan-dots" aria-hidden><i /><i /><i /></span></b>
          <span>已经 {mmss(took)}{took > USUAL_S ? " · 比平时久，还在等它回答（最多 5 分钟）" : " · 一般 20～60 秒"}</span>
        </div>
      </div>

      <blockquote className="bx-plan-goal">{mission.goal}</blockquote>

      {log.length > 0 && (
        <ol className="bx-plan-log">
          {log.map((e) => (
            <li key={e.seq} className={e.kind === "error" ? "bad" : ""}>
              <time>{clockOf(e.ts)}</time><span>{e.text}</span>
            </li>
          ))}
        </ol>
      )}

      <div className="bx-plan-board" aria-hidden>
        {COLS.map((c, i) => (
          <div key={c} className="bx-plan-col">
            <span>{c}</span>
            {Array.from({ length: i === 0 ? 3 : 1 }, (_, k) => (
              <i key={k} className={"bx-plan-ghost" + (i ? " faint" : "")} style={{ animationDelay: `${(i * 3 + k) * 0.18}s` }} />
            ))}
          </div>
        ))}
      </div>
      <p className="bx-plan-foot">
        {mission.auto_start ? "拆好就直接开始做，不停下等你。" : "拆好的卡会落在这块白板上，先停下给你看，你确认了才开始。"}
      </p>
    </section>
  );
}
