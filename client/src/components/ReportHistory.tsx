/**
 * 报告页（市场调研 / 打法推荐 / 关键词策略）的历史记录：一份外框，两种摆法。
 *
 *   · 页面空着（没打开报告、没在生成）→ 直接摆在表单下面，一格一份报告。以前一律藏在右侧抽屉里，
 *     下半屏整片空白（2026-12-10 用户：「下半部空间留白太大，把历史记录从右边的侧栏挪到这里」）。
 *   · 正在看某一份 → 收回右侧抽屉，页头「历史」按钮打开，用来切换。
 *
 * 只管外框：每一条长什么样（模式、站点、状态、花费）是各页自己的事，作为 children 传进来，
 * 条目沿用 .market-history-item 那一套类名，两种摆法共用同一份 JSX。
 */
import { Children, useState, type ReactNode } from "react";
import Icon from "./Icon";
import "../styles/report-history.css";

/** 内嵌时先露几条（两三行格子），多的点「显示全部」。 */
const INLINE_FIRST = 9;

export interface ReportHistoryProps {
  /** true = 摆在页面里；false = 右侧抽屉 */
  inline: boolean;
  /** 抽屉开没开（inline 时不用） */
  open: boolean;
  onClose: () => void;
  /** 给了才显示「清空」 */
  onClear?: () => void;
  children: ReactNode;
}

export default function ReportHistory({ inline, open, onClose, onClear, children }: ReportHistoryProps) {
  const [all, setAll] = useState(false);
  const items = Children.toArray(children);
  if (inline) {
    if (!items.length) return null;                      // 一份都没有就不占地方，页面上已经有「试试」引导
    const shown = all ? items : items.slice(0, INLINE_FIRST);
    return (
      <section className="dsx-card rh-inline" id="report-history" aria-label="历史记录">
        <header className="rh-hd">
          <b>历史记录</b><span className="dsx-num">{items.length}</span>
          {onClear && <button type="button" className="rh-clear" onClick={onClear}>清空</button>}
        </header>
        <div className="rh-grid">{shown}</div>
        {items.length > INLINE_FIRST && (
          <button type="button" className="rh-more" onClick={() => setAll((v) => !v)}>
            <Icon name={all ? "chev-up" : "chev-down"} size={14} />
            {all ? "收起" : `显示全部 ${items.length} 份`}
          </button>
        )}
      </section>
    );
  }
  return (
    <>
      {open && <div className="market-history-backdrop" onClick={onClose} />}
      <div className={"market-history-drawer" + (open ? " open" : "")}>
        <div className="market-history-hd">
          <span className="market-history-hd-title">历史记录</span>
          {onClear && items.length > 0 && <button className="market-history-hd-clear" onClick={onClear}>清空</button>}
          <button className="market-history-hd-close" onClick={onClose} aria-label="关闭"><Icon name="x" size={15} /></button>
        </div>
        <div className="market-history-list">
          {items.length ? items : <div className="market-history-empty">暂无历史记录</div>}
        </div>
      </div>
    </>
  );
}

/**
 * 页头「历史」按钮按下：内嵌时滚到那块（抽屉不存在），否则开关抽屉。
 */
export function toggleHistory(inline: boolean, setOpen: (f: (o: boolean) => boolean) => void): void {
  if (inline) {
    document.getElementById("report-history")?.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  setOpen((o) => !o);
}
