import Icon from "../../../components/Icon";
// 经营分析各标签共用的件：指标定义、指标面板、可排序表格。
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import type { BiDay, BiMetrics, BiRow } from "../../../api/bi";
import TrendChart, { familyColor, prevColor, type TrendSeries, type VizFamily } from "../../../components/TrendChart";
import { fmtMoney, fmtNum, fmtPct } from "../../../components/insights/ui";
import { Legend, MetricBoard, ProductCell, type MetricItem, type DeltaTone } from "../../../components/ds";
import Flag from "../../../components/Flag";
import { resolveCountry } from "../../../lib/marketplaces";

export type MetricKey = keyof BiMetrics;

/** 指标的显示方式。good = 数值变大是好事还是坏事（决定环比的颜色）。 */
export type MetricDef = { key: MetricKey; label: string; kind: "money" | "num" | "pct"; good: "up" | "down"; hint?: string };

export const M: Record<string, MetricDef> = {
  amount: { key: "amount", label: "销售额", kind: "money", good: "up" },
  order_items: { key: "order_items", label: "订单项", kind: "num", good: "up", hint: "API 订单项，网页取来源订单量，未核实独立订单数" },
  volume: { key: "volume", label: "销量", kind: "num", good: "up" },
  aov: { key: "aov", label: "订单项均额", kind: "money", good: "up", hint: "销售额 ÷ 订单项，未按订单号去重" },
  sessions_total: { key: "sessions_total", label: "Sessions", kind: "num", good: "up" },
  page_views_total: { key: "page_views_total", label: "PV", kind: "num", good: "up" },
  cvr: { key: "cvr", label: "转化率", kind: "pct", good: "up", hint: "订单项 ÷ Sessions" },
  buy_box: { key: "buy_box", label: "Buybox", kind: "pct", good: "up", hint: "按 Sessions 加权" },
  spend: { key: "spend", label: "广告花费", kind: "money", good: "down" },
  ad_sales_amount: { key: "ad_sales_amount", label: "广告销售额", kind: "money", good: "up" },
  acos: { key: "acos", label: "ACOS", kind: "pct", good: "down", hint: "广告花费 ÷ 广告销售额" },
  tacos: { key: "tacos", label: "TACoS", kind: "pct", good: "down", hint: "广告花费 ÷ 销售额" },
  roas: { key: "roas", label: "ROAS", kind: "num", good: "up", hint: "广告销售额 ÷ 广告花费" },
  cpc: { key: "cpc", label: "CPC", kind: "money", good: "down" },
  ctr: { key: "ctr", label: "点击率", kind: "pct", good: "up" },
  ad_order_share: { key: "ad_order_share", label: "广告订单占比", kind: "pct", good: "down", hint: "广告订单量 ÷ 订单项，归因窗口和统计单位可能不同" },
  predict_gross_profit: { key: "predict_gross_profit", label: "订单毛利", kind: "money", good: "up", hint: "按下单口径估算，缺失时无法计算毛利率" },
  margin: { key: "margin", label: "毛利率", kind: "pct", good: "up", hint: "订单毛利 ÷ 销售额" },
  gross_profit: { key: "gross_profit", label: "结算毛利", kind: "money", good: "up", hint: "报表结算毛利，未结清时可能变化" },
  settled_margin: { key: "settled_margin", label: "结算毛利率", kind: "pct", good: "up" },
  return_count: { key: "return_count", label: "退款量", kind: "num", good: "down", hint: "来源字段 return_count，未按退货或订单数换算" },
  refund_rate: { key: "refund_rate", label: "退款率", kind: "pct", good: "down", hint: "退款量 ÷ 销量" },
};

/**
 * 指标家族（v4.1）：决定这个指标在图里用什么颜色。同一类指标在哪张图里都是同一个颜色，
 * 于是「销售与流量」页是绿 + 蓝、「广告」页是紫 —— 颜色跟着指标走，不跟着位置走。
 * 毛利归到销售（绿）；亏损的天由柱图自己换成珊瑚红。
 */
const FAMILY: Partial<Record<MetricKey, VizFamily>> = {
  sessions_total: "traffic", page_views_total: "traffic", cvr: "traffic", buy_box: "traffic",
  spend: "ads", ad_sales_amount: "ads", acos: "ads", tacos: "ads", roas: "ads", cpc: "ads", ctr: "ads", ad_order_share: "ads",
  return_count: "refund", refund_rate: "refund",
};
export const metricColor = (def: MetricDef) => familyColor(FAMILY[def.key] || "sales");
/** 累计类的量画柱（每天各是各的一份），比率 / 单价画线（连续变化的水平）。 */
const BAR_KEYS = new Set<MetricKey>(["amount", "order_items", "volume", "sessions_total", "page_views_total", "spend",
  "ad_sales_amount", "predict_gross_profit", "gross_profit", "return_count"]);
export const chartKind = (def: MetricDef): "bar" | "line" => (BAR_KEYS.has(def.key) ? "bar" : "line");

export function fmtMetric(def: MetricDef, v: number | null | undefined, currency: string): string {
  if (def.kind === "money") return currency ? fmtMoney(v, currency) : "—";
  if (def.kind === "pct") return fmtPct(v ?? null);
  if (def.key === "roas") return v == null || !Number.isFinite(v) ? "—" : v.toFixed(2);
  return fmtNum(v ?? null, 0);
}

/** 环比：比率类给「百分点」差，其余给相对变化。变化小到可以忽略的算持平。 */
export function deltaOf(def: MetricDef, cur: number | null | undefined, prev: number | null | undefined):
  { text: string; up: boolean; tone: DeltaTone } | null {
  if (cur == null || prev == null || !Number.isFinite(cur) || !Number.isFinite(prev)) return null;
  let text: string, up: boolean, zero: boolean;
  if (def.kind === "pct") {
    const d = (cur - prev) * 100;
    up = d > 0; zero = Math.abs(d) < 0.05;
    text = `${Math.abs(d).toFixed(1)} 个百分点`;
  } else {
    if (!prev) return null;
    const d = (cur - prev) / Math.abs(prev);
    up = d > 0; zero = Math.abs(d) < 0.0005;
    text = `${Math.abs(d * 100).toFixed(1)}%`;
  }
  const tone: DeltaTone = zero ? "flat" : (up === (def.good === "up") ? "good" : "bad");
  return { text: zero ? "持平" : text, up, tone };
}

// 标题、气泡、表格使用同一币种精度。
export const fmtHeadline = fmtMetric;

export type MetricGroup = { label?: string; defs: MetricDef[] };

export function metricItems(groups: MetricGroup[], cur: BiMetrics, prev: BiMetrics | undefined, currency: string, series?: BiDay[]): MetricItem[] {
  return groups.flatMap((g) => g.defs.map((d) => ({ d, group: g.label }))).map(({ d, group }) => ({
    key: d.key, label: d.label, hint: d.hint, group,
    value: fmtHeadline(d, cur[d.key] as number | null, currency),
    delta: prev ? deltaOf(d, cur[d.key] as number | null, prev[d.key] as number | null) : null,
    color: metricColor(d),
    spark: series && cur[d.key]!=null ? sparkOf(series, d.key) : undefined,
  }));
}

/** 小图只画连续的真实日值，长周期等距抽样，避免对比率做简单平均。 */
function sparkOf(series: BiDay[], key: MetricKey): number[] | undefined {
  const v = pointsOf(series, key).map((p) => p.value);
  if (v.length < 3 || v.length !== series.length) return undefined;
  return v.length <= 16 ? v : Array.from({length:16}, (_, i) => v[Math.round(i * (v.length - 1) / 15)]);
}

/** 某个指标的按天点。没同步完的天不画 —— 画成 0 会让人以为那天没卖。 */
function pointsOf(series: BiDay[], key: MetricKey) {
  return series.filter((d) => d.complete && Number.isFinite(d[key]))
    .map((d) => ({ day: d.day, value: Number(d[key]) }));
}

/**
 * 指标面板 + 按天走势：左列指标，选中哪个右边画哪个，叠上期灰色虚线。
 * 这是经营分析每个标签的「首屏」—— KPI 和图表是同一件东西。
 */
export function BiMetricBoard({ groups, cur, prev, series, prevSeries, currency, footnote }: {
  /** 指标按组排：每组一个小标题（只有一组时不写标题）。分组按这一页的阅读顺序人工编排。 */
  groups: MetricGroup[]; cur: BiMetrics; prev?: BiMetrics; series: BiDay[]; prevSeries?: BiDay[];
  currency: string; footnote?: React.ReactNode;
}) {
  const defs = useMemo(() => groups.flatMap((g) => g.defs), [groups]);
  const [sel, setSel] = useState<string>(defs[0].key);
  const def = defs.find((d) => d.key === sel) || defs[0];
  const items = useMemo(() => metricItems(groups.length > 1 ? groups : groups.map((g) => ({ defs: g.defs })), cur, prev, currency, series),
    [groups, cur, prev, currency, series]);
  const color = metricColor(def);
  const kind = chartKind(def);
  const chart: TrendSeries[] = useMemo(() => {
    const fmt = (n: number) => fmtMetric(def, n, currency);
    const out: TrendSeries[] = [{ name: def.label, fmt, points: pointsOf(series, def.key), color: metricColor(def) }];
    // 上一期按「第几天」对齐到本期的日期上
    if (prevSeries && prevSeries.length === series.length) {
      out.push({
        name: `上期`, dashed: true, fmt, color: prevColor(),
        points: series.flatMap((d, i) => {
          const v=prevSeries[i]?.[def.key];
          return !prevSeries[i]?.complete || !Number.isFinite(v) ? [] : [{day:d.day,value:Number(v)}];
        }),
      });
    }
    return out;
  }, [def, series, prevSeries, currency]);
  const hasPrev = chart.length > 1;
  return (
    <MetricBoard
      items={items} selected={def.key} onSelect={setSel}
      chartTitle={<>{def.label}<small>每日{def.kind === "money" && " · " + (currency || "币种待核实")}</small></>}
      chartAside={<Legend items={[
        { label: "本期", color, square: kind === "bar" },
        ...(hasPrev ? [{ label: "上一期", color: prevColor(), dashed: true }] : []),
      ]} />}
      footnote={footnote}
    >
      {series.length ? <TrendChart series={chart} observedDays={series.map(d => d.day)} height={260} legend={false} fill kind={kind} /> : null}
    </MetricBoard>
  );
}

export type Col = { key: string; label: string; def?: MetricDef; render?: (r: BiRow) => React.ReactNode; sortable?: boolean };

export function rowLabel(r: BiRow, dim: "asin" | "parent" | "store", web = false, offline = false) {
  if (dim === "store") {
    return (
      <div className="bi-store-cell">
        <Flag code={[r.country as string | undefined, r.store as string | undefined]} />
        <span className="bi-store-name">{r.store}</span>
      </div>
    );
  }
  const code = dim === "parent" ? r.parent_asin || "" : r.asin || "";
  const country = typeof r.country === "string" ? r.country.trim() : "";
  const site = /^(?:[a-z]{2}|[\u4e00-\u9fff]+)$/i.test(country) ? resolveCountry(country) : "";
  // 只认报表给出的站点。未核实的商品仍可看行数据，不把跳转扩大到全部站点。
  const sub = [r.store, r.previous_only && "仅上期有记录", dim === "asin" && !site && "站点待核实"].filter(Boolean).join(" · ");
  const to = !offline && dim === "asin" && code && site
    ? `/asin/${encodeURIComponent(code)}?source=${web ? "web" : "api"}&marketplace=${encodeURIComponent(site)}`
    : null;
  return <ProductCell size={30} image={r.image} title={r.item_name || code} asin={code} sub={sub} to={to} />;
}

// 首列固定，表头在排序箭头、数据行改变列宽后可能滑入首列下方。只横向移出被遮住的部分。
function revealHeader(cell: HTMLTableCellElement) {
  const box = cell.closest(".dsx-table-wrap");
  const first = cell.parentElement?.firstElementChild;
  if (!box || !first || box.scrollWidth <= box.clientWidth) return;
  const left = first.getBoundingClientRect().right;
  const right = box.getBoundingClientRect().left + box.clientLeft + box.clientWidth;
  const rect = cell.getBoundingClientRect();
  if (rect.left < left) box.scrollLeft += Math.floor(rect.left - left);
  else if (rect.right > right) box.scrollLeft += Math.ceil(Math.min(rect.left - left, rect.right - right));
}

export function BiTableView({ rows, cols, dim, sort, desc, onSort, currency, compare, web, offline }: {
  web?:boolean; offline?:boolean;
  rows: BiRow[]; cols: Col[]; dim: "asin" | "parent" | "store"; sort: string; desc: boolean;
  onSort?: (key: string) => void; currency: string; compare: boolean;
}) {
  const header = useRef<HTMLTableSectionElement>(null);
  useLayoutEffect(() => {
    const focused = header.current?.querySelector<HTMLTableCellElement>("th.sortable:focus");
    if (focused && rows.length) revealHeader(focused);
  }, [rows, sort, desc]);
  const head = (key: string, label: string, hint?: string, can = !!onSort) => (
    <th key={key} className={"num" + (can ? " sortable" : "") + (sort === key ? " on" : "")}
        title={hint} tabIndex={can ? 0 : undefined} onClick={can ? () => onSort?.(key) : undefined}
        onFocus={can ? event => {
          if (event.currentTarget.matches(":focus-visible")) revealHeader(event.currentTarget);
        } : undefined}
        onKeyDown={can ? event => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onSort?.(key);
          }
        } : undefined}
        aria-sort={sort === key ? (desc ? "descending" : "ascending") : undefined}>
      {label}{sort === key && <span className="dsx-sort"><Icon name={desc ? "arrow-down" : "arrow-up"} size={12} strokeWidth={2} /></span>}
    </th>
  );
  return (
    <div className="dsx-table-wrap">
      <table className="dsx-table bi-tbl">
        <thead ref={header}>
          <tr>
            <th>{dim === "store" ? "店铺" : dim === "parent" ? "父 ASIN" : "商品"}</th>
            {cols.map((c) => head(c.key, c.def?.kind === "money" ? c.label + " (" + (currency || "币种待核实") + ")" : c.label, c.def?.hint, !!onSort && c.sortable !== false))}
            {compare && head("amount_change", "销售额环比", "本期销售额对比上一期")}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={`${r.sid}:${r.asin || r.parent_asin || i}`}>
              <td className="bi-first">{rowLabel(r, dim, web, offline)}</td>
              {cols.map((c) => {
                const v = Number((r as any)[c.key]);
                const neg = (c.key === "predict_gross_profit" || c.key === "margin" || c.key === "gross_profit") && v < 0;
                return (
                  <td key={c.key} className={"num" + (neg ? " neg" : "")}>
                    {c.render ? c.render(r) : c.def ? fmtMetric(c.def, (r as any)[c.key], currency) : String((r as any)[c.key] ?? "—")}
                  </td>
                );
              })}
              {compare && (
                <td className={"num" + ((r.amount_delta || 0) < 0 ? " neg" : (r.amount_delta || 0) > 0 ? " pos" : "")}>
                  {r.amount_change == null ? (r.amount_prev===0 && Number(r.amount)>0 ? <span className="dsx-pill brand">上期为零</span> : "—")
                    : `${r.amount_change > 0 ? "+" : ""}${fmtPct(r.amount_change)}`}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
