/**
 * 任务白板：按状态分列（「需要你」在最前）。手机上不横排，按列分组竖着排。
 * 卡片上只放决定「要不要点开」的信息：谁在做、第几次、此刻在干什么 / 卡在哪、产出几个文件、在等谁。
 */
import type { Bot, Mission, MissionCard } from "../../api/bots";
import BotMark from "./BotMark";
import { cardLine } from "./flow/model";
import { COLUMNS } from "./labels";

function CardTile({ card, mission, label, bot, onOpen, active }: {
  card: MissionCard; mission: Mission; label: (id: string) => string; bot: (id: string) => Bot | undefined;
  onOpen: () => void; active: boolean;
}) {
  const byId = (id: string) => mission.cards.find((c) => c.id === id);
  const { text: line, tone } = cardLine(mission, card);
  const racers = (card.race?.length || 0) >= 2 ? card.race! : [];
  const who = racers.length ? racers : card.assignee ? [card.assignee] : [];
  return (
    <button type="button" className={"bx-tile st-" + card.status + (active ? " on" : "")} onClick={onOpen}>
      <div className="bx-tile-title">
        {card.parent && <span className="bx-tile-sub" title={`「${byId(card.parent)?.title || ""}」拆出来的子卡`}>↳</span>}
        {card.title}
      </div>
      <div className="bx-tile-meta">
        <span className={"bx-who" + (card.program ? " prog" : "")}>
          {who.map((b) => <BotMark key={b} bot={bot(b)} id={b} size={16} />)}
          {who.length ? who.map(label).join(" vs ") : "未分派"}
        </span>
        {card.integrator && <span className="bx-tag">汇总</span>}
        {card.git?.changed && <span className="bx-tag">改了 {card.git.files.length} 个文件</span>}
        {card.attempts > 1 && <span className="bx-tag">第 {card.attempts} 次</span>}
        {card.write && !card.git && <span className="bx-tag">写文件</span>}
        {card.outputs.length > 1 && <span className="bx-tag">{card.outputs.length} 个文件</span>}
      </div>
      {line !== "排队中" && (
        <div className={"bx-tile-line " + (tone === "warn" || tone === "bad" ? tone : "")}>
          {card.status === "running" && <i className="bxs-dot info pulse" />}{line}
        </div>
      )}
    </button>
  );
}

export default function Board({ mission, label, bot, current, onOpen }: {
  mission: Mission; label: (id: string) => string; bot: (id: string) => Bot | undefined; current: string; onOpen: (cid: string) => void;
}) {
  // 空的「需要你」「失败 / 跳过」列收掉：没有的事不占一整列。
  // 工作单已经结束（完成 / 取消）时空列全收：只剩「完成」一列，不然卡片被挤到最右、压在详情底下。
  const over = mission.status === "done" || mission.status === "cancelled";
  const cols = COLUMNS.map((col) => ({ ...col, cards: mission.cards.filter((c) => col.statuses.includes(c.status)) }))
    .filter((col) => col.cards.length > 0 || (!over && !["needs", "off"].includes(col.key)));
  return (
    <div className="bx-board" style={{ ["--bx-cols" as string]: cols.length }}>
      {cols.map((col) => (
        <section key={col.key} className={"bx-col col-" + col.key}>
          <header className="bx-col-hd">
            <span>{col.label}</span>
            <em>{col.cards.length}</em>
          </header>
          <div className="bx-col-body">
            {col.cards.map((c) => (
              <CardTile key={c.id} card={c} mission={mission} label={label} bot={bot} active={current === c.id} onOpen={() => onOpen(c.id)} />
            ))}
            {!col.cards.length && <div className="bx-col-empty">暂无</div>}
          </div>
        </section>
      ))}
    </div>
  );
}
