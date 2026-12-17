/**
 * 并排看：两张以上在跑时，每张一栏（横向可滚），各自的步骤清单和逐字输出同时往下长 —— 盯几家一起干活用。
 * 点栏头进详情（插话、批准都在详情和流程视图里）。
 */
import type { Bot, Mission } from "../../../api/bots";
import BotMark from "../BotMark";
import StepList from "../StepList";
import CardTurn from "./CardTurn";
import { cardLine, cardTrace, isRunning, timeLine } from "./model";

type Act = (fn: () => Promise<Mission>) => Promise<void>;

export default function Lanes({ mission, roster, bot, label, act, onOpen }: {
  mission: Mission; roster: Bot[]; bot: (id: string) => Bot | undefined; label: (id: string) => string;
  act: Act; onOpen: (cid: string) => void;
}) {
  const cards = mission.cards.filter(isRunning);
  if (cards.length < 2) {
    // 只剩一张在跑（或没有）：并排没意义，退回一张完整的卡
    return cards[0]
      ? <CardTurn mission={mission} card={cards[0]} roster={roster} bot={bot} label={label} act={act} onOpen={() => onOpen(cards[0].id)} active={false} />
      : <p className="bw-empty">现在没有在跑的卡。</p>;
  }
  return (
    <div className="bw-lanes scroll-thin" role="list">
      {cards.map((c) => {
        const live = mission.live[c.id];
        const who = (c.race?.length || 0) >= 2 ? c.race! : [c.assignee];
        const trace = cardTrace(mission, c);
        return (
          <section key={c.id} className="bw-lane" role="listitem">
            <button type="button" className="bw-lane-hd" onClick={() => onOpen(c.id)}>
              {who.map((b) => <BotMark key={b} bot={bot(b)} id={b} size={22} />)}
              <span><b>{c.title}</b><em>{who.map(label).join(" vs ")} · {timeLine(c)}</em></span>
            </button>
            <div className="bw-lane-bd scroll-thin">
              <StepList steps={trace} live keep={12} label={who.length > 1 ? label : undefined} />
              {live?.text
                ? <pre className="bw-turn-live">{live.text.slice(-2400)}<span className="bw-caret" aria-hidden /></pre>
                : !trace.length && <p className="bw-turn-now"><span className="bw-spin" />{cardLine(mission, c).text}</p>}
            </div>
          </section>
        );
      })}
    </div>
  );
}
