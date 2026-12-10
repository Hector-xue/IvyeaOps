/* 统一报告的页面渲染：把后端的文档结构（server/app/services/insight/doc.py）摆成卡片。
   这里只排版，不算任何数 —— HTML / Markdown / Excel 下载和页面是同一份结构渲染的，数字天然一致。 */
import { useState } from "react";
import { Card, Notice } from "../../../components/ds";
import { MarkdownReport } from "../../../lib/reportFormat";
import type { Block, Cell, InsightDoc, Section, Stat, Tone } from "../../../api/insight";
import TrendChart from "../../../components/TrendChart";
import { HBars, TrendLine, fmtNum } from "../selection/ui";
import { visibleTable, type TableBlock as TableB } from "./tableView";

/** 表格超过这么多行先收起，点开看全部（流量词一张表 60 行，全摊开整页太长）。 */
const FOLD_ROWS = 20;

export default function DocView({ doc }: { doc: InsightDoc }) {
  return (
    <>
      {doc.sections.map((s, i) => <SectionCard key={(s.key || s.title) + i} s={s} />)}
    </>
  );
}

function SectionCard({ s }: { s: Section }) {
  return (
    <Card title={s.n ? <span className="sel-sec-title"><b>{s.n}</b>{s.title}</span> : s.title} desc={s.desc}
          className={"ins-sec" + (s.key ? " ins-sec-" + s.key : "")}>
      {s.blocks.map((b, i) => <BlockView key={i} b={b} first={i === 0} />)}
    </Card>
  );
}

function BlockView({ b, first }: { b: Block; first?: boolean }) {
  switch (b.t) {
    case "stats":
      return <Stats items={b.items} cols={b.cols} first={first} />;
    case "table":
      return <TableBlock b={b} first={first} />;
    case "bars":
      return (
        <Titled title={b.title} muted={b.muted} first={first}>
          <HBars max={b.max} rows={b.rows.map((r, i) => ({
            key: r.label + i, label: r.label, value: r.value, text: r.text, sub: r.sub, on: r.on, tone: r.tone,
          }))} />
        </Titled>
      );
    case "columns":
      return (
        <Titled title={b.title} muted={b.muted} first={first}>
          {b.line ? (
            b.points.length < 2 ? <div className="sel-chart-empty">数据点不够，画不出走势</div> : (
              <TrendChart height={180} legend={false} series={[{
                name: b.title || "数值", color: "var(--viz-traffic)",
                fmt: (n) => `${fmtNum(n, n >= 100 ? 0 : 2)}${b.unit}`,
                points: b.points.map(([day, value]) => ({ day, value })),
              }]} />
            )
          ) : (
            <TrendLine points={b.points.map(([label, value]) => ({ label, value }))} unit={b.unit} highlight={b.highlight} />
          )}
        </Titled>
      );
    case "note":
      return b.tone === "warn" || b.tone === "bad" || b.tone === "good"
        ? <div className={"ins-gap" + (first ? " is-first" : "")}><Notice tone={b.tone}>{b.text}</Notice></div>
        : <div className={"sel-note ins-note" + (b.tone ? " is-" + b.tone : "") + (first ? " is-first" : "")}>{b.text}</div>;
    case "md":
      return <div className="ins-md"><MarkdownReport text={b.text} /></div>;
    case "list":
      return <ul className={"sel-decl ins-gap" + (first ? " is-first" : "")}>{b.items.map((x, i) => <li key={i}>{x}</li>)}</ul>;
    case "two":
      return (
        <div className="sel-two">
          {[b.left, b.right].filter((side) => side.length > 0).map((side, i) => (
            <div key={i} className="ins-col">{side.map((x, j) => <BlockView key={j} b={x} first={j === 0} />)}</div>
          ))}
        </div>
      );
    default:
      return null;
  }
}

function Titled({ title, muted, first, children }: { title?: string; muted?: string; first?: boolean; children: React.ReactNode }) {
  return (
    <div className={"sel-block" + (first ? " is-first" : "")}>
      {(title || muted) && (
        <div className="sel-block-hd">{title}{muted && <span className="ins-muted">{muted}</span>}</div>
      )}
      {children}
    </div>
  );
}

/** 统计格：说明文字直接显示在数字下面（不是只在悬停时出现 —— 手机上没有悬停，而说明里常有对照数）。
 *  值是一句话（「Top3 商品 28%、自营 51%…」）时整组降一档字号：20px 粗体在窄格里会挤成四五行；
 *  按整组判断，同一行的格子字号一致。格子越多越窄，门槛越低。 */
function Stats({ items, cols, first }: { items: Stat[]; cols: number; first?: boolean }) {
  const n = Math.min(cols || 4, items.length || 1);
  const long = items.some((m) => [...m.value].length > (n >= 5 ? 9 : 14));
  return (
    <div className={"ins-stats" + (first ? " is-first" : "") + (long ? " is-long" : "")} style={{ ["--ins-cols" as string]: String(n) }}>
      {items.map((m, i) => (
        <div key={m.label + i} className={"ins-stat" + (m.tone ? " is-" + m.tone : "")}>
          <span className="ins-stat-label">{m.label}</span>
          <span className="ins-stat-value dsx-num">{m.value}</span>
          {m.hint && <span className="ins-stat-hint">{m.hint}</span>}
        </div>
      ))}
    </div>
  );
}

function cellOf(c: Cell): { v: string; tone?: Tone; strong?: boolean; href?: string; sub?: string; bar?: number; tip?: string } {
  if (c == null) return { v: "—" };
  if (typeof c === "string" || typeof c === "number") return { v: String(c) };
  return c;
}

function TableBlock({ b: full, first }: { b: TableB; first?: boolean }) {
  const [open, setOpen] = useState(false);
  const b = visibleTable(full);
  const num = new Set(b.num);
  const nowrap = new Set(b.nowrap);
  const rows = open ? b.rows : b.rows.slice(0, FOLD_ROWS);
  return (
    <Titled title={b.title} muted={b.muted} first={first}>
      {b.rows.length === 0 ? (
        <div className="sel-muted">{b.empty || "没有数据"}</div>
      ) : (
        <div className="dsx-table-wrap">
          <table className="dsx-table ins-tbl">
            <thead>
              <tr>{b.head.map((h, i) => <th key={i} className={(num.has(i) ? "num" : "") + (nowrap.has(i) ? " ins-nowrap" : "")}>{h}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((r, ri) => (
                <tr key={ri}>
                  {r.map((raw, ci) => {
                    const c = cellOf(raw);
                    // 长文本格（评论原文、五点）给个最小宽度：手机上宁可表格横滑，也别把一段话挤成一词一行
                    const cls = [num.has(ci) ? "num" : "", nowrap.has(ci) ? "ins-nowrap" : "", c.tone ? "ins-t-" + c.tone : "",
                                 c.v.length > 40 ? "ins-long" : c.v.length > 10 ? "ins-mid" : ""]
                      .filter(Boolean).join(" ");
                    const body = c.href
                      ? <a href={c.href} target="_blank" rel="noreferrer noopener">{c.v}</a>
                      : c.v;
                    return (
                      <td key={ci} className={cls || undefined} title={c.tip}>
                        {c.strong ? <b>{body}</b> : body}
                        {c.sub && <span className="ins-sub">{c.sub}</span>}
                        {c.bar != null && <span className="ins-bar" aria-hidden><i style={{ width: `${Math.round(c.bar * 1000) / 10}%` }} /></span>}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {b.rows.length > FOLD_ROWS && (
        <button type="button" className="ins-more" onClick={() => setOpen((o) => !o)}>
          {open ? "收起" : `展开全部 ${b.rows.length} 行`}
        </button>
      )}
    </Titled>
  );
}
