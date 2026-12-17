/**
 * 委派图：中控 ⟶ 第 1 批（并行）⟶ 第 2 批 ⟶ …（按依赖分层）。每个节点 = 一张卡：谁在做、状态、用时。
 * 中控是一个会动的彩色圆：外圈一直慢慢转（在跑时转得快、往外泛波纹），等你时转提醒色，做完停下变绿打勾。点节点滚到下面那段。
 *
 * 宽屏横着排（批次是列），手机竖着排。卡多的时候一列里竖着叠，整张图横向滚，不撑破页面。
 */
import type { Bot, Mission } from "../../../api/bots";
import CardMark from "../CardMark";
import Icon from "../../../components/Icon";
import { CARD_STATUS, MISSION_STATUS } from "../labels";
import { clock, isRunning, layers } from "./model";
import { duration } from "../labels";

export default function DelegationMap({ mission, bot, label, current, onPick }: {
  mission: Mission; bot: (id: string) => Bot | undefined; label: (id: string) => string;
  current: string; onPick: (cid: string) => void;
}) {
  const depth = layers(mission.cards);
  const cols: typeof mission.cards[] = [];
  for (const c of mission.cards) (cols[depth.get(c.id) || 0] ||= []).push(c);
  const s = mission.status;
  const hub = s === "done" ? "good" : s === "needs_you" || mission.cards.some((c) => c.status === "needs_you") ? "warn"
    : s === "running" || s === "reporting" || s === "planning" ? "live" : s === "failed" ? "bad" : "idle";
  const running = mission.cards.filter(isRunning).length;
  return (
    <section className="bw-map scroll-thin" aria-label="委派图">
      <div className={"bw-hub " + hub}>
        <span className="bw-orb" aria-hidden>
          <span className="bw-orb-ring" />
          <span className="bw-orb-core"><Icon name={hub === "good" ? "check" : hub === "bad" ? "x" : "bots"} size={17} strokeWidth={2} /></span>
        </span>
        <b>中控</b>
        <em>{mission.started_at ? `${clock(mission.started_at)} 派发` : MISSION_STATUS[s].label}</em>
        <em>{running ? `${running} 张在跑` : `${mission.cards.length} 张卡`}</em>
      </div>
      {cols.map((col, i) => (
        <div key={i} className="bw-map-col">
          <div className="bw-map-col-hd">{i === 0 ? (col.length > 1 ? "同时开工" : "先做") : `第 ${i + 1} 批 · 等上一批`}</div>
          {col.map((c) => {
            const st = CARD_STATUS[c.status];
            const who = (c.race?.length || 0) >= 2 ? c.race! : c.assignee ? [c.assignee] : [];
            const time = isRunning(c) ? duration(c.started_at) : c.finished_at && c.started_at ? duration(c.started_at, c.finished_at) : "";
            return (
              <button key={c.id} type="button" className={"bw-node st-" + c.status + (current === c.id ? " on" : "")}
                onClick={() => onPick(c.id)} title={`${c.title} · ${who.map(label).join("、") || "未分派"} · ${st.label}`}>
                <span className="bw-node-who"><CardMark card={c} who={who} bot={bot} size={22} /></span>
                <span className="bw-node-main">
                  <b>{c.title}</b>
                  <span>{who.map(label).join(" vs ") || "未分派"}{time && ` · ${time}`}</span>
                </span>
                <span className={"bw-node-st " + st.tone} aria-label={st.label}>{isRunning(c) ? <i className="bxs-dot info pulse" /> : <i className={"bw-node-dot " + st.tone} />}</span>
              </button>
            );
          })}
        </div>
      ))}
    </section>
  );
}
