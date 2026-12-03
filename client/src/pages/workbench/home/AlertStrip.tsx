import { useEffect, useState } from "react";
import { fetchAlerts, type AlertItem } from "../../../api/home";
import type { DataSourceId } from "../../../lib/dataSource";
import { symOfMarketplace } from "../lingxingCurrency";
import { useNavigate } from "react-router-dom";
import Icon from "../../../components/Icon";
import Flag from "../../../components/Flag";

const METRIC_LABEL: Record<string, string> = {
  price: "价格", bsr: "BSR", est_sales: "月销", rating: "评分",
  review_count: "评论", inventory: "库存", coupon: "Coupon", deal: "活动",
};

function fmtNum(v: number | boolean | null, metric: string, full = false, mkt = "US"): string {
  if (typeof v === "boolean") return v ? "有" : "无";
  if (v == null) return "—";
  if (metric === "price") return v <= 0 ? "无价" : symOfMarketplace(mkt) + v.toFixed(2);
  if (metric === "bsr") return "#" + Math.round(v).toLocaleString("en-US");
  if (v >= 1000 && !full) return (v / 1000).toFixed(1) + "K";
  return Math.round(v).toLocaleString("en-US");
}

/** 前后两个值。K 缩写会把 4,988→5,012 显示成「5.0K→5.0K」—— 看着像没变却被列为异动，
 *  这种情况改用完整数字。 */
function fmtPair(from: AlertItem["from"], to: AlertItem["to"], metric: string, mkt: string): string {
  let a = fmtNum(from, metric, false, mkt), b = fmtNum(to, metric, false, mkt);
  if (a === b) { a = fmtNum(from, metric, true, mkt); b = fmtNum(to, metric, true, mkt); }
  return `${a} → ${b}`;
}

function describe(a: AlertItem): { text: string; up: boolean } {
  const label = METRIC_LABEL[a.metric] ?? a.metric;
  if (a.metric === "coupon" || a.metric === "deal") {
    const on = a.to === true;
    return { text: `${label}${on ? "上线" : "下线"}`, up: on };
  }
  const up = typeof a.diff === "number" ? a.diff > 0 : false;
  return {
    text: `${label} ${fmtPair(a.from, a.to, a.metric, a.marketplace)}`,
    up,
  };
}

export default function AlertStrip({ reloadKey, dataSource, marketplace, onJump }: {
  reloadKey: number;
  dataSource: DataSourceId;
  marketplace: string;
  onJump?: (kind: "competitor" | "own", marketplace: string) => void;
}) {
  const navigate = useNavigate();
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    fetchAlerts(dataSource)
      .then(setAlerts)
      .catch(() => setAlerts([]))
      .finally(() => setLoaded(true));
  }, [reloadKey, dataSource]);

  if (!loaded) return null;

  if (alerts.length === 0) {
    return (
      <div className="mt-alerts empty">
        <span className="mt-alerts-label"><Icon name="bell" size={14} />异动</span>
        <span className="mt-alerts-none">暂无。监控的 ASIN 有两次以上快照后，价格、排名、活动的变化会出现在这里。</span>
      </div>
    );
  }

  return (
    <div className="mt-alerts">
      <span className="mt-alerts-label"><Icon name="bell" size={14} />异动<b className="dsx-num">{alerts.length}</b></span>
      <div className="mt-alerts-track">
        {alerts.map((a, i) => {
          const { text, up } = describe(a);
          return (
            <button
              key={i}
              className="mt-alert"
              title={`${a.label || a.asin} · ${a.marketplace}`}
              // 异动点进去看的是「这个 ASIN 怎么了」：走势和变化记录都在 ASIN 详情页。
              // onJump 仍保留给调用方（老的切 tab 行为），没传就去详情页。
              onClick={() => (onJump && !a.asin ? onJump(a.kind, a.marketplace)
                : navigate(`/asin/${encodeURIComponent(a.asin)}?marketplace=${encodeURIComponent(a.marketplace)}`))}
            >
              <span className="mt-alert-name">
                {a.label || a.asin}
                {a.kind === "own" && <span className="dsx-pill brand">自有</span>}
                {a.marketplace !== marketplace && <Flag code={a.marketplace} />}
              </span>
              <span className="mt-alert-text"><span className={"mt-alert-dir " + (up ? "up" : "down")}><Icon name={up ? "trend-up" : "trend-down"} size={13} strokeWidth={2} /></span>{text}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
