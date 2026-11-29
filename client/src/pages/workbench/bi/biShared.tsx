// 经营分析各标签共用的件：指标定义、KPI 卡、趋势图、可排序表格。
import { useMemo } from "react";
import type { BiDay, BiMetrics, BiRow } from "../../../api/bi";
import TrendChart, { TrendPair, type TrendSeries } from "../home/TrendChart";
import { AsinLink, fmtMoney, fmtNum, fmtPct } from "../../../components/insights/ui";

export type MetricKey = keyof BiMetrics;

/** 指标的显示方式。good = 数值变大是好事还是坏事（决定环比箭头的颜色）。 */
export type MetricDef = { key: MetricKey; label: string; kind: "money" | "num" | "pct"; good: "up" | "down"; hint?: string };

export const M: Record<string, MetricDef> = {
  amount: { key: "amount", label: "销售额", kind: "money", good: "up" },
  order_items: { key: "order_items", label: "订单", kind: "num", good: "up" },
  volume: { key: "volume", label: "销量", kind: "num", good: "up" },
  aov: { key: "aov", label: "客单价", kind: "money", good: "up", hint: "销售额 ÷ 订单" },
  sessions_total: { key: "sessions_total", label: "Sessions", kind: "num", good: "up" },
  page_views_total: { key: "page_views_total", label: "PV", kind: "num", good: "up" },
  cvr: { key: "cvr", label: "转化率", kind: "pct", good: "up", hint: "订单 ÷ Sessions" },
  buy_box: { key: "buy_box", label: "Buybox", kind: "pct", good: "up", hint: "按 Sessions 加权" },
  spend: { key: "spend", label: "广告花费", kind: "money", good: "down" },
  ad_sales_amount: { key: "ad_sales_amount", label: "广告销售额", kind: "money", good: "up" },
  acos: { key: "acos", label: "ACOS", kind: "pct", good: "down", hint: "广告花费 ÷ 广告销售额" },
  tacos: { key: "tacos", label: "TACoS", kind: "pct", good: "down", hint: "广告花费 ÷ 销售额" },
  roas: { key: "roas", label: "ROAS", kind: "num", good: "up", hint: "广告销售额 ÷ 广告花费" },
  cpc: { key: "cpc", label: "CPC", kind: "money", good: "down" },
  ctr: { key: "ctr", label: "点击率", kind: "pct", good: "up" },
  ad_order_share: { key: "ad_order_share", label: "广告订单占比", kind: "pct", good: "down", hint: "越高越依赖广告" },
  predict_gross_profit: { key: "predict_gross_profit", label: "订单毛利", kind: "money", good: "up", hint: "按下单时估算，当天就有数" },
  margin: { key: "margin", label: "毛利率", kind: "pct", good: "up", hint: "订单毛利 ÷ 销售额" },
  gross_profit: { key: "gross_profit", label: "结算毛利", kind: "money", good: "up", hint: "按结算口径，最近几天会偏低" },
  settled_margin: { key: "settled_margin", label: "结算毛利率", kind: "pct", good: "up" },
  return_count: { key: "return_count", label: "退款量", kind: "num", good: "down" },
  refund_rate: { key: "refund_rate", label: "退款率", kind: "pct", good: "down", hint: "退款量 ÷ 销量" },
};

export function fmtMetric(def: MetricDef, v: number | null | undefined, currency: string): string {
  if (def.kind === "money") return fmtMoney(v ?? null, currency);
  if (def.kind === "pct") return fmtPct(v ?? null);
  return fmtNum(v ?? null, def.key === "roas" ? 2 : 0);
}

/** 环比：比率类给「百分点」差，其余给相对变化。 */
function delta(def: MetricDef, cur: number | null | undefined, prev: number | null | undefined) {
  if (cur == null || prev == null) return null;
  if (def.kind === "pct") {
    const d = (cur - prev) * 100;
    return { text: `${d >= 0 ? "+" : ""}${d.toFixed(1)} 个点`, up: d > 0, zero: Math.abs(d) < 0.05 };
  }
  if (!prev) return null;
  const d = (cur - prev) / Math.abs(prev);
  return { text: `${d >= 0 ? "+" : ""}${(d * 100).toFixed(1)}%`, up: d > 0, zero: Math.abs(d) < 0.0005 };
}

export function KpiGrid({ defs, cur, prev, currency }: {
  defs: MetricDef[]; cur: BiMetrics; prev?: BiMetrics; currency: string;
}) {
  return (
    // 列数按个数定：8 个排 4×2、9 个排 5+4、7 个排 4+3，避免孤零零剩一个在第二行
    <div className="bi-kpis" style={{ ["--bi-cols" as string]: String(defs.length <= 5 ? defs.length : Math.ceil(defs.length / 2)) }}>
      {defs.map((d) => {
        const v = cur[d.key] as number | null;
        const dl = prev ? delta(d, v, prev[d.key] as number | null) : null;
        const good = dl && !dl.zero ? (dl.up === (d.good === "up")) : null;
        return (
          <div className="bi-kpi" key={d.key} title={d.hint}>
            <div className="bi-kpi-l">{d.label}</div>
            <div className="bi-kpi-v">{fmtMetric(d, v, currency)}</div>
            {dl && <div className={"bi-kpi-d" + (good == null ? "" : good ? " good" : " bad")}>{dl.text}</div>}
          </div>
        );
      })}
    </div>
  );
}

/** 某个指标的按天点。没同步完的天不画 —— 画成 0 会让人以为那天没卖。 */
function pointsOf(series: BiDay[], key: MetricKey) {
  return series.filter((d) => d.complete || Number(d[key] ?? 0) > 0)
    .map((d) => ({ day: d.day, value: Number(d[key] ?? 0) }));
}

/**
 * 按天趋势。一个指标 → 一张图（可叠上一期灰色虚线）；两个指标 → 并排两张小图，
 * 各自一条 Y 轴（规范：不用双轴）。
 */
export function BiTrend({ series, metrics, currency, prev }: {
  series: BiDay[]; metrics: MetricDef[]; currency: string; prev?: BiDay[];
}) {
  const one = (m: MetricDef, withPrev: boolean): TrendSeries[] => {
    const out: TrendSeries[] = [{ name: m.label, fmt: (n: number) => fmtMetric(m, n, currency), points: pointsOf(series, m.key) }];
    // 上一期按「第几天」对齐到本期的日期上
    if (withPrev && prev && prev.length === series.length) {
      out.push({
        name: `上期${m.label}`, dashed: true, fmt: (n: number) => fmtMetric(m, n, currency),
        points: series.map((d, i) => ({ day: d.day, value: Number(prev[i]?.[m.key] ?? 0) })),
      });
    }
    return out;
  };
  const charts = useMemo(() => metrics.map((m) => one(m, metrics.length === 1)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [series, metrics, currency, prev]);
  if (!series.length) return null;
  if (metrics.length >= 2) {
    return <TrendPair left={{ title: metrics[0].label, series: charts[0] }} right={{ title: metrics[1].label, series: charts[1] }} />;
  }
  return <TrendChart series={charts[0]} height={240} />;
}

export type Col = { key: string; label: string; def?: MetricDef; render?: (r: BiRow) => React.ReactNode; sortable?: boolean };

export function rowLabel(r: BiRow, dim: "asin" | "parent" | "store") {
  if (dim === "store") return <span>{r.store}</span>;
  const code = dim === "parent" ? r.parent_asin || "" : r.asin || "";
  return (
    <div className="ov-prod">
      {r.image && <img src={r.image} alt="" loading="lazy" />}
      <div>
        <div className="ov-prod-name" title={r.item_name}>{r.item_name || code}</div>
        <div className="ov-prod-sub">{dim === "asin" ? <AsinLink asin={code} /> : code} · {r.store}</div>
      </div>
    </div>
  );
}

export function BiTableView({ rows, cols, dim, sort, desc, onSort, currency, compare }: {
  rows: BiRow[]; cols: Col[]; dim: "asin" | "parent" | "store"; sort: string; desc: boolean;
  onSort: (key: string) => void; currency: string; compare: boolean;
}) {
  return (
    <div className="ov-table-wrap">
      <table className="ov-table bi-table">
        <thead>
          <tr>
            <th>{dim === "store" ? "店铺" : dim === "parent" ? "父 ASIN" : "商品"}</th>
            {cols.map((c) => {
              const can = c.sortable !== false;
              return (
                <th key={c.key} className={"num" + (can ? " bi-sortable" : "") + (sort === c.key ? " on" : "")}
                    title={c.def?.hint} onClick={() => can && onSort(c.key)}>
                  {c.label}{sort === c.key ? (desc ? " ↓" : " ↑") : ""}
                </th>
              );
            })}
            {compare && <th className={"num bi-sortable" + (sort === "amount_delta" ? " on" : "")}
                            onClick={() => onSort("amount_delta")}>销售额环比{sort === "amount_delta" ? (desc ? " ↓" : " ↑") : ""}</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={`${r.sid}:${r.asin || r.parent_asin || i}`}>
              <td>{rowLabel(r, dim)}</td>
              {cols.map((c) => (
                <td key={c.key} className={"num" + ((c.key === "predict_gross_profit" || c.key === "margin") && (Number((r as any)[c.key]) < 0) ? " ov-neg" : "")}>
                  {c.render ? c.render(r) : c.def ? fmtMetric(c.def, (r as any)[c.key], currency) : String((r as any)[c.key] ?? "—")}
                </td>
              ))}
              {compare && (
                <td className={"num" + ((r.amount_delta || 0) < 0 ? " ov-neg" : "")}>
                  {r.amount_change == null ? (r.amount_prev ? "—" : "新") : fmtPct(r.amount_change)}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
