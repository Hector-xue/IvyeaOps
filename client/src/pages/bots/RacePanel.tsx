/** 几家同时做：各家交回的结果并排看，评委选的那份标出来；你也可以改选（改选 = 人工判定通过）。 */
import { useState } from "react";
import { Button, Pill } from "../../components/ds";
import { MarkdownReport } from "../../lib/reportFormat";
import { replyCard, type Mission, type MissionCard } from "../../api/bots";

type Act = (fn: () => Promise<Mission>) => Promise<void>;

export default function RacePanel({ mission, card, label, act }: {
  mission: Mission; card: MissionCard; label: (id: string) => string; act: Act;
}) {
  const entries = card.race_entries || [];
  const [open, setOpen] = useState<string>(card.race_winner || entries.find((e) => e.ok)?.bot || "");
  if (!entries.length) return null;
  const canPick = !["running", "review"].includes(card.status);
  const ranking = card.reviews.at(-1) as { ranking?: string[] } | undefined;
  const cur = entries.find((e) => e.bot === open);
  return (
    <section className="bx-sec">
      <h3>几家的结果</h3>
      <div className="bx-race-tabs" role="tablist">
        {entries.map((e) => (
          <button key={e.bot} type="button" role="tab" aria-selected={open === e.bot}
            className={"bx-race-tab" + (open === e.bot ? " on" : "") + (e.ok ? "" : " bad")} onClick={() => setOpen(e.bot)}>
            {label(e.bot)}
            {card.race_winner === e.bot && <Pill tone="good">选中</Pill>}
            {!e.ok && <Pill tone="bad">没做成</Pill>}
            {ranking?.ranking && ranking.ranking.indexOf(e.bot) >= 0 && card.race_winner !== e.bot && (
              <em className="bx-muted">第 {ranking.ranking.indexOf(e.bot) + 1}</em>
            )}
          </button>
        ))}
      </div>
      {cur && (
        <div className="bx-race-body">
          {cur.ok ? <div className="bx-result"><MarkdownReport text={cur.text} artifacts /></div> : <p className="bx-err">{cur.error}</p>}
          {cur.ok && canPick && card.race_winner !== cur.bot && (
            <Button size="sm" onClick={() => void act(() => replyCard(mission.id, card.id, "pick", "", cur.bot))}>用这一份</Button>
          )}
        </div>
      )}
    </section>
  );
}
