/**
 * Bot 页面底部的额度条：每家一段「标志 · 5 小时 93% · 本周 64%」，盯着干活的时候顺便看还剩多少。
 * 数据、排序、显示哪几个窗口都复用额度面板那一份（useQuota / rankProviders / accountWindows），这里只管排版。
 * 按量计费的（DeepSeek）显示余额。点一下去服务器监控看详情。
 */
import { useNavigate } from "react-router-dom";
import ProviderMark from "../../components/quota/ProviderMark";
import { useQuota } from "../../components/quota/useQuota";
import { accountWindows, levelOf, money, windowShort } from "../../components/quota/format";

export default function QuotaStrip() {
  const { ranked, thresholds } = useQuota();
  const nav = useNavigate();
  const shown = ranked.filter((p) => p.status === "ok" || (p.status === "no_quota" && p.balance?.length)).slice(0, 6);
  if (!shown.length) return null;
  return (
    <footer className="bw-quota" data-fab-avoid aria-label="各家额度">
      {shown.map((p) => (
        <button key={p.id} type="button" className={"bw-q" + (p.in_use ? " in-use" : "")} onClick={() => nav("/servmon")}
          title={`${p.label}${p.in_use ? "（全局智能体在用）" : ""}：点开看详情`}>
          <ProviderMark id={p.id} label={p.label} size={16} />
          {p.status === "ok" ? accountWindows(p.windows).slice(0, 2).map((w) => {
            const lv = levelOf(w.left_pct, thresholds);
            return (
              <span key={w.key} className={"bw-q-win " + lv}>
                <em>{windowShort(w)}</em>
                <span className="bw-q-bar"><i style={{ width: `${Math.min(100, Math.max(0, w.used_pct))}%` }} /></span>
                <b>{Math.round(w.used_pct)}%</b>
              </span>
            );
          }) : <span className="bw-q-win"><em>余额</em><b>{p.balance!.map(money).join(" · ")}</b></span>}
        </button>
      ))}
    </footer>
  );
}
