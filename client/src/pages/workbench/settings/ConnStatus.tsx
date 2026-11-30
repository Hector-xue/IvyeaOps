import type { ConnItem, ConnState } from "../../../api/connections";

const WORD: Record<ConnState, string> = {
  ok: "已连接", error: "出错", off: "未连接", unchecked: "检查中",
};

/** 「更新于 14:20」；超过一天写日期。 */
export function checkedLabel(ts: number): string {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const now = new Date();
  const hm = d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
  const sameDay = d.toDateString() === now.toDateString();
  return "更新于 " + (sameDay ? hm : `${d.getMonth() + 1}/${d.getDate()} ${hm}`);
}

export function StatusPill({ state, busy }: { state: ConnState; busy?: boolean }) {
  const s: ConnState = busy ? "unchecked" : state;
  return (
    <span className={"cnx-pill is-" + s}>
      <i className="cnx-dot" aria-hidden="true" />{WORD[s]}
    </span>
  );
}

/** 面板顶上那一条：状态 · 摘要 · 更新时间 ·「重新检查」；出错时下面跟一块「是哪类错 + 下一步」。 */
export function ConnStatusBar({ item, busy, onCheck }: {
  item: ConnItem; busy?: boolean; onCheck?: () => void;
}) {
  const canCheck = item.state !== "off";
  return (
    <div className="cnx-bar">
      <div className="cnx-bar-row">
        <StatusPill state={item.state} busy={busy} />
        {item.state === "ok" && item.summary && <span className="cnx-bar-sum">{item.summary}</span>}
        {item.state === "ok" && item.detail && <span className="cnx-bar-detail">{item.detail}</span>}
        <span className="cnx-bar-time">{busy ? "正在检查…" : checkedLabel(item.checked_at)}</span>
        {canCheck && onCheck && (
          <button type="button" className="dsx-btn sm ghost cnx-bar-btn" onClick={onCheck} disabled={busy}>
            重新检查
          </button>
        )}
      </div>
      {item.state === "error" && !busy && (
        <div className="cnx-err">
          <b>{item.kind_label || "出错"}</b>
          <span>{item.next}</span>
          {item.detail && <code className="cnx-err-raw">{item.detail}</code>}
        </div>
      )}
      {item.steps && item.steps.length > 0 && (
        <div className="cnx-steps">
          {item.steps.map((s) => (
            <span key={s.step} className={"cnx-step" + (s.ok ? " ok" : " bad")}
              title={[s.detail, s.hint].filter(Boolean).join(" —— ")}>
              {s.ok ? "✓" : "✗"} {s.step}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
