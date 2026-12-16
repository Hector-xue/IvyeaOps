/**
 * 任务白板：按状态分列（「需要你」在最前）。手机上不横排，按列分组竖着排。
 * 卡片上只放决定「要不要点开」的信息：谁在做、第几次、此刻在干什么 / 卡在哪、产出几个文件、在等谁。
 */
import Icon from "../../components/Icon";
import type { Mission, MissionCard } from "../../api/bots";
import { COLUMNS, NEEDS_LABEL } from "./labels";

function CardTile({ card, mission, label, onOpen, active }: {
  card: MissionCard; mission: Mission; label: (id: string) => string; onOpen: () => void; active: boolean;
}) {
  const live = mission.live[card.id];
  const byId = (id: string) => mission.cards.find((c) => c.id === id);
  const waiting = card.status === "ready"
    ? card.deps.map(byId).filter((d) => d && d.status !== "done" && d.status !== "skipped") as MissionCard[]
    : [];
  const lastReview = card.reviews[card.reviews.length - 1];
  let line = "";
  let tone = "";
  const asks = live?.asks?.length || 0;
  if (card.status === "running" && asks) {
    line = `等你批准：${live!.asks![0].title}`;
    tone = "warn";
  } else if (card.status === "running") line = live?.step || card.last_step || "开始了…";
  else if (card.status === "review") line = live?.step || "等验收";
  else if (card.status === "needs_you") {
    line = NEEDS_LABEL[card.needs?.kind || ""] || card.needs?.text || "等你处理";
    tone = "warn";
  } else if (card.status === "done") line = lastReview ? (lastReview.by === "you" ? "你判定通过" : `验收通过：${lastReview.reason}`) : "完成";
  else if (card.status === "failed") {
    line = card.needs?.text || card.last_step || "失败";
    tone = "bad";
  } else if (waiting.length) line = `等「${waiting.map((w) => w.title).join("」「")}」`;
  else if (card.write && !card.write_ok) line = "要写文件，开始前会问你";
  else if (lastReview && !lastReview.pass) {
    line = `返工：${lastReview.reason}`;
    tone = "warn";
  }
  return (
    <button type="button" className={"bx-tile st-" + card.status + (active ? " on" : "")} onClick={onOpen}>
      <div className="bx-tile-title">
        {card.parent && <span className="bx-tile-sub" title={`「${byId(card.parent)?.title || ""}」拆出来的子卡`}>↳</span>}
        {card.title}
      </div>
      <div className="bx-tile-meta">
        <span className={"bx-who" + (card.program ? " prog" : "")}>
          <Icon name={card.program ? "all-tools" : "agents"} size={12} />
          {(card.race?.length || 0) >= 2 ? card.race!.map(label).join(" vs ") : card.assignee ? label(card.assignee) : "未分派"}
        </span>
        {card.integrator && <span className="bx-tag">汇总</span>}
        {card.git?.changed && <span className="bx-tag">改了 {card.git.files.length} 个文件</span>}
        {card.attempts > 1 && <span className="bx-tag">第 {card.attempts} 次</span>}
        {card.write && !card.git && <span className="bx-tag">写文件</span>}
        {card.outputs.length > 1 && <span className="bx-tag">{card.outputs.length} 个文件</span>}
      </div>
      {line && <div className={"bx-tile-line " + tone}>{card.status === "running" && <i className="bxs-dot info pulse" />}{line}</div>}
    </button>
  );
}

export default function Board({ mission, label, current, onOpen }: {
  mission: Mission; label: (id: string) => string; current: string; onOpen: (cid: string) => void;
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
              <CardTile key={c.id} card={c} mission={mission} label={label} active={current === c.id} onOpen={() => onOpen(c.id)} />
            ))}
            {!col.cards.length && <div className="bx-col-empty">—</div>}
          </div>
        </section>
      ))}
    </div>
  );
}
