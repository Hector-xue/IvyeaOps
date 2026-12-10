/** 一家命令行的额度卡：每个窗口一条（斜纹槽 + 实心条），读不到就照实写原因和下一步。 */
import { useState } from "react";
import type { QuotaProvider } from "../../api/quota";
import { ago, clock, levelOf, resetIn } from "./format";

export default function ProviderCard({ p, thresholds, selected, onSelect }: {
  p: QuotaProvider; thresholds: number[]; selected: boolean; onSelect: () => void;
}) {
  const [raw, setRaw] = useState(false);
  const lv = levelOf(p.left_pct, thresholds);
  return (
    <div className={"qp-card" + (selected ? " on" : "") + (p.status === "error" ? " is-err" : "")}
         role="button" tabIndex={0} onClick={onSelect} onKeyDown={(e) => e.key === "Enter" && onSelect()}>
      <div className="qp-head">
        <span className="qp-mono" aria-hidden>{p.label.slice(0, 1)}</span>
        <span className="qp-name">
          <b>{p.label}</b>
          <small>{[p.plan, p.account].filter(Boolean).join(" · ") || (p.status === "pending" ? "还没读过" : "")}</small>
        </span>
        {p.status === "ok" && p.left_pct != null && <span className={"qp-left lv-" + lv}>剩 {Math.round(p.left_pct)}%</span>}
        {p.status === "no_quota" && <span className="qp-tag">无订阅窗口</span>}
        {p.status === "error" && <span className="qp-tag bad">{p.error_kind === "not_installed" ? "没装" : "读不到"}</span>}
      </div>

      {p.status === "ok" && p.windows.map((w) => {
        const wl = levelOf(w.left_pct, thresholds);
        return (
          <div className="qp-win" key={w.key}>
            <div className="qp-win-top">
              <span>{w.label}</span>
              <b className={"lv-" + wl}>{w.left_pct.toFixed(w.left_pct % 1 ? 1 : 0)}%</b>
            </div>
            <span className={"qp-bar lv-" + wl}><i style={{ width: `${Math.max(0, Math.min(100, w.left_pct))}%` }} /></span>
            <div className="qp-win-foot">
              <span>已用 {Math.round(w.used_pct)}%{w.scope && w.scope !== "全部模型" ? ` · ${w.scope}` : ""}</span>
              <span title={clock(w.resets_at)}>{resetIn(w.resets_at)}</span>
            </div>
          </div>
        );
      })}

      {p.status === "no_quota" && <p className="qp-note">{p.next_step}</p>}
      {p.status === "error" && (
        <div className="qp-err">
          <p><b>{p.error}</b></p>
          {p.next_step && <p className="qp-next">{p.next_step}</p>}
          {p.raw && (
            <button type="button" className="qp-raw-btn" onClick={(e) => { e.stopPropagation(); setRaw((v) => !v); }}>
              {raw ? "收起原文" : "看原文"}
            </button>
          )}
          {raw && p.raw && <pre className="qp-raw">{p.raw}</pre>}
        </div>
      )}
      {p.fetched_at ? <span className="qp-time">{ago(p.fetched_at)}读取{p.took_ms ? ` · ${(p.took_ms / 1000).toFixed(1)} 秒` : ""}</span> : null}
    </div>
  );
}
