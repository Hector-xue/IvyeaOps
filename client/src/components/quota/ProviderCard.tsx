/** 一家命令行的额度卡：每个窗口一条（斜纹槽 + 实心条），读不到就照实写原因和下一步。 */
import { useState } from "react";
import type { QuotaProvider } from "../../api/quota";
import { ago, clock, forecastText, hitText, levelOf, money, resetIn, shortWhy, tariffText, usedText } from "./format";
import ProviderMark from "./ProviderMark";

export default function ProviderCard({ p, thresholds, selected, onSelect }: {
  p: QuotaProvider; thresholds: number[]; selected: boolean; onSelect: () => void;
}) {
  const [raw, setRaw] = useState(false);
  const lv = levelOf(p.left_pct, thresholds);
  return (
    <div className={"qp-card" + (selected ? " on" : "") + (p.status === "error" ? " is-err" : "")}
         role="button" tabIndex={0} onClick={onSelect} onKeyDown={(e) => e.key === "Enter" && onSelect()}>
      <div className="qp-head">
        <ProviderMark id={p.id} label={p.label} />
        <span className="qp-name">
          <b>{p.label}</b>
          <small>{[p.plan, p.account].filter(Boolean).join(" · ") || (p.status === "pending" ? "还没读过" : "")}</small>
        </span>
        {p.status === "ok" && p.left_pct != null && <span className={"qp-left lv-" + lv}>已用 {Math.round(100 - p.left_pct)}%</span>}
        {p.in_use && <span className="qp-tag">在用</span>}
        {p.status === "no_quota" && !p.balance?.length && <span className="qp-tag">无订阅窗口</span>}
        {p.status === "no_quota" && !!p.balance?.length && (
          <span className={"qp-left lv-" + (p.balance_ok === false ? "bad" : "ok")}>余额 {p.balance.map(money).join(" · ")}</span>
        )}
        {p.status === "error" && <span className="qp-tag bad">{p.error_kind === "not_installed" ? "没装" : shortWhy(p)}</span>}
      </div>

      {p.status === "ok" && p.windows.map((w) => {
        const wl = levelOf(w.left_pct, thresholds);
        return (
          <div className="qp-win" key={w.key}>
            <div className="qp-win-top">
              <span>{w.label}</span>
              <b className={"lv-" + wl}>{usedText(w)}</b>
            </div>
            <span className={"qp-bar lv-" + wl}><i style={{ width: `${Math.max(0, Math.min(100, w.used_pct))}%` }} /></span>
            <div className="qp-win-foot">
              <span>剩 {Math.round(w.left_pct)}%{w.scope && w.scope !== "全部模型" ? ` · ${w.scope}` : ""}</span>
              <span title={clock(w.resets_at)}>{resetIn(w.resets_at)}</span>
            </div>
            {forecastText(w) && <div className={"qp-forecast" + (w.forecast?.enough === false ? " warn" : "")}>{forecastText(w)}</div>}
          </div>
        );
      })}

      {hitText(p) && <p className="qp-hit">{hitText(p)}</p>}
      {p.note && <p className="qp-note muted">{p.note}</p>}
      {p.status === "no_quota" && !p.balance?.length && <p className="qp-note">{p.next_step}</p>}
      {p.status === "no_quota" && !!p.balance?.length && (
        <div className="qp-bal">
          {p.balance.map((b) => (
            <div className="qp-win-top" key={b.currency}>
              <span>{b.currency === "CNY" ? "人民币" : b.currency === "USD" ? "美元" : b.currency}</span>
              <b>{money(b)}</b>
            </div>
          ))}
          {p.balance.some((b) => b.granted > 0) && (
            <div className="qp-win-foot"><span>其中赠送 {p.balance.filter((b) => b.granted > 0).map((b) => money({ ...b, total: b.granted })).join(" · ")}（先扣）</span></div>
          )}
          {p.balance_ok === false && <p className="qp-note">余额不够调用了，先去充值。</p>}
          {p.tariff && (() => {
            const t = tariffText(p.tariff);
            return <p className={"qp-note qp-tariff" + (t.peak ? " is-peak" : "")} title={p.tariff.note || ""}>{t.text}</p>;
          })()}
          {p.tariff?.note && <p className="qp-note muted">{p.tariff.note}</p>}
        </div>
      )}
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
