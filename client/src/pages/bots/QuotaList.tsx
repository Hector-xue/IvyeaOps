/**
 * 各家额度，竖排一家一行：标志 · 名字 · 「5 小时 ▬ 62%」「本周 ▬ 62%」；按量计费的写余额。
 * 放在总览「此刻」卡片底部和工作单右栏里 —— 跟着内容走，不贴底浮着（浮着会压住正文、和右下角额度悬浮球重复）。
 * 数据、排序、显示哪几个窗口都复用额度面板那一份（useQuota / accountWindows），这里只管排版。
 */
import { Link } from "react-router-dom";
import ProviderMark from "../../components/quota/ProviderMark";
import { useQuota } from "../../components/quota/useQuota";
import { accountWindows, forecastText, levelOf, money, windowShort } from "../../components/quota/format";
import type { QuotaWindow } from "../../api/quota";

/** 窗口名压短：「本周 · Gemini Models」→「本周」（全名放悬停提示里） */
const short = (w: QuotaWindow) => windowShort(w).split(" · ")[0];

export default function QuotaList({ max = 6 }: { max?: number }) {
  const { ranked, thresholds } = useQuota();
  const shown = ranked.filter((p) => p.status === "ok" || (p.status === "no_quota" && p.balance?.length)).slice(0, max);
  if (!shown.length) return null;
  return (
    <section className="bw-ql" aria-label="各家额度">
      <h4>额度<Link to="/servmon" className="bw-ql-more">详情</Link></h4>
      <ul>
        {shown.map((p) => (
          <li key={p.id} className={p.in_use ? "in-use" : ""} title={p.in_use ? `${p.label}（全局智能体在用）` : p.label}>
            <ProviderMark id={p.id} label={p.label} size={16} />
            <span className="bw-ql-name">{p.label}</span>
            <span className="bw-ql-wins">
              {p.status === "ok" ? accountWindows(p.windows).slice(0, 2).map((w) => (
                <span key={w.key} className={"bw-ql-win " + levelOf(w.left_pct, thresholds) + (w.forecast?.enough === false ? " short" : "")}
                  title={`${windowShort(w)} 已用 ${Math.round(w.used_pct)}%` + (forecastText(w) ? `\n${forecastText(w)}` : "")}>
                  <em>{short(w)}</em>
                  <span className="bw-ql-bar"><i style={{ width: `${Math.min(100, Math.max(0, w.used_pct))}%` }} /></span>
                  <b>{Math.round(w.used_pct)}%</b>
                </span>
              )) : <span className="bw-ql-win"><em>余额</em><b>{p.balance!.map(money).join(" · ")}</b></span>}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
