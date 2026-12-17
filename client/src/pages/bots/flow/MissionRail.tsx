/**
 * 工作单右栏：等你处理的、改动（代码卡的真 diff 统计，点文件进那张卡看差异）、产出文件（点开预览）、用量。
 * 前三块都没有时只剩用量；页面据 railHasContent 决定给不给右栏。
 */
import Icon from "../../../components/Icon";
import { fmtSize } from "../../../components/preview/ArtifactDrawer";
import { openArtifact } from "../../../lib/artifactPreview";
import { cardFilePreview, cardFileRawUrl, type Mission } from "../../../api/bots";
import { NEEDS_LABEL, duration } from "../labels";
import { changes, outputs } from "./model";

export function railHasContent(m: Mission): boolean {
  return changes(m).files.length > 0 || outputs(m).length > 0 || m.cards.some((c) => c.status === "needs_you");
}

export default function MissionRail({ mission, onOpen }: { mission: Mission; onOpen: (cid: string) => void }) {
  const ch = changes(mission);
  const outs = outputs(mission);
  const needs = mission.cards.filter((c) => c.status === "needs_you");
  const usd = mission.cards.reduce((n, c) => n + (c.cost_usd || 0), 0);
  const cny = mission.cards.reduce((n, c) => n + (c.cost_cny || 0), 0);
  return (
    <aside className="bw-rail" aria-label="改动和产出">
      {needs.length > 0 && (
        <section className="bw-rail-sec warn">
          <h4>等你<em>{needs.length}</em></h4>
          <ul>
            {needs.map((c) => (
              <li key={c.id}>
                <button type="button" className="bw-rail-need" onClick={() => onOpen(c.id)}>
                  <b>{c.title}</b><span>{NEEDS_LABEL[c.needs?.kind || ""] || c.needs?.text}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {ch.files.length > 0 && (
        <section className="bw-rail-sec">
          <h4>改动<em>{ch.files.length} 个文件</em>
            <span className="bw-delta"><i className="add">+{ch.add}</i><i className="del">−{ch.del}</i></span></h4>
          <ul className="bw-files">
            {ch.files.map((f) => {
              const slash = f.path.lastIndexOf("/");
              return (
                <li key={f.card.id + f.path}>
                  <button type="button" onClick={() => onOpen(f.card.id)} title={`${f.path}（${f.card.title}）`}>
                    <Icon name="diff" size={13} />
                    <span className="bw-file-name"><b>{f.path.slice(slash + 1)}</b>{slash > 0 && <em>{f.path.slice(0, slash)}</em>}</span>
                    <span className="bw-delta">{f.add > 0 && <i className="add">+{f.add}</i>}{f.del > 0 && <i className="del">−{f.del}</i>}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      )}
      {outs.length > 0 && (
        <section className="bw-rail-sec">
          <h4>产出<em>{outs.length}</em></h4>
          <ul className="bw-files">
            {outs.map(({ card, out }) => (
              <li key={card.id + out.rel}>
                <button type="button" title={`${out.rel}（${card.title}）`} onClick={() => openArtifact({
                  key: `bot:${mission.id}:${card.id}:${out.rel}:${out.size}`, name: out.name, kind: out.kind, path: out.rel, size: out.size,
                  rawUrl: (dl) => cardFileRawUrl(mission.id, card.id, out.rel, dl),
                  load: () => cardFilePreview(mission.id, card.id, out.rel),
                })}>
                  <Icon name="file" size={13} />
                  <span className="bw-file-name"><b>{out.name}</b><em>{card.title}</em></span>
                  <span className="bw-file-size">{fmtSize(out.size)}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section className="bw-rail-sec quiet">
        <h4>用量</h4>
        <dl className="bw-usage">
          <div><dt>调用智能体</dt><dd>{mission.budget.runs}{mission.budget.max_runs ? ` / ${mission.budget.max_runs}` : ""} 次</dd></div>
          {mission.started_at && <div><dt>用时</dt><dd>{duration(mission.started_at, mission.finished_at)}</dd></div>}
          {(usd > 0 || cny > 0) && (
            <div><dt>各家报的花费</dt><dd>{[usd > 0 ? `$${usd.toFixed(2)}` : "", cny > 0 ? `¥${cny.toFixed(2)}` : ""].filter(Boolean).join(" · ")}</dd></div>
          )}
        </dl>
      </section>
    </aside>
  );
}
