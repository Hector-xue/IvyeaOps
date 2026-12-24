import { useEffect, useRef, useState } from "react";
import {
  listMarketWatch, addMarketWatch, deleteMarketWatch,
  fetchMarketSeries, recordMarketNow, backfillMarket, marketDailyBackfill,
  type MarketWatchItem, type MarketSeries,
} from "../../../api/home";
import { TrendPair, familyColor, type TrendSeries } from "../../../components/TrendChart";
import { dataSourceMeta, type DataSourceId } from "../../../lib/dataSource";
import { useToast } from "../../../components/toast";
import { useAutoRecord } from "./useAutoRecord";
import Icon from "../../../components/Icon";
import { Button, Card, EmptyState, Segmented, Skeleton } from "../../../components/ds";

function fmtVol(v: number): string {
  if (v >= 1_000_000) return (v / 1_000_000).toFixed(1) + "M";
  if (v >= 1_000) return (v / 1_000).toFixed(1) + "K";
  return String(Math.round(v));
}

type View = "day" | "week" | "month";

// Monday of the week for a 'YYYY-MM-DD' date.
function weekKey(day: string): string {
  const d = new Date(day + "T00:00:00");
  const dow = (d.getDay() + 6) % 7;
  d.setDate(d.getDate() - dow);
  return d.toISOString().slice(0, 10);
}

// Aggregate daily points into day/week/month buckets (average within bucket).
function bucketPoints(points: { day: string; value: number }[], view: View): { day: string; value: number }[] {
  if (view === "day") return points;
  const keyOf = view === "week" ? weekKey : (d: string) => d.slice(0, 7) + "-01";
  const m = new Map<string, { sum: number; n: number }>();
  for (const p of points) {
    const k = keyOf(p.day);
    const e = m.get(k) || { sum: 0, n: 0 };
    e.sum += p.value; e.n += 1;
    m.set(k, e);
  }
  return [...m.entries()].sort((a, b) => (a[0] < b[0] ? -1 : 1))
    .map(([day, e]) => ({ day, value: Math.round((e.sum / e.n) * 100) / 100 }));
}

export default function MarketTraffic({ marketplace, dataSource }: { marketplace: string; dataSource: DataSourceId }) {
  const [items, setItems] = useState<MarketWatchItem[]>([]);
  const [selected, setSelected] = useState<string>("");
  const [series, setSeries] = useState<MarketSeries | null>(null);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [recording, setRecording] = useState(false);
  const [backfilling, setBackfilling] = useState(false);
  const [view, setView] = useState<View>(() => (localStorage.getItem("ivyea-ops-mkt-view") as View) || "month");
  const [catInput, setCatInput] = useState("");
  const [dailyBusy, setDailyBusy] = useState(false);
  const [dailyMsg, setDailyMsg] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const notify = useToast();
  const autoRecord = useAutoRecord();
  const sourceName = dataSourceMeta(dataSource).name;

  useEffect(() => { localStorage.setItem("ivyea-ops-mkt-view", view); }, [view]);

  const mine = items.filter(it => it.marketplace === marketplace);

  // Load the watchlist and pick a baseline for the current site, based on the
  // freshly-fetched list (not stale state): keep the current selection when it
  // still exists for this site, otherwise fall back to the site's first entry.
  const loadList = async (pickQuery?: string) => {
    try {
      const all = await listMarketWatch(dataSource);
      setItems(all);
      const forMkt = all.filter(it => it.marketplace === marketplace);
      setSelected(prev => pickQuery ?? (forMkt.some(it => it.query === prev) ? prev : forMkt[0]?.query ?? ""));
    } catch { /* ignore */ }
  };

  useEffect(() => { loadList(); /* eslint-disable-next-line */ }, [marketplace, dataSource]);

  // Load series when selection changes.
  useEffect(() => {
    if (!selected) { setSeries(null); return; }
    let alive = true;
    setLoading(true);
    fetchMarketSeries(selected, marketplace, dataSource)
      .then(s => { if (alive) setSeries(s); })
      .catch(() => { if (alive) setSeries(null); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [selected, marketplace, dataSource]);

  const handleAdd = async () => {
    const q = input.trim();
    if (!q) return;
    setInput("");
    try {
      await addMarketWatch({ query: q, marketplace, data_source: dataSource });
      await loadList(q);
    } catch (e: any) {
      notify("error", `添加基线失败：${e?.message || "请求失败"}`);
    }
    inputRef.current?.focus();
  };

  const handleRemove = async (item: MarketWatchItem) => {
    await deleteMarketWatch(item.id).catch(() => notify("warn", `「${item.query}」服务端删除失败，刷新后可能回来`));
    await loadList();
  };

  const handleRecordNow = async () => {
    setRecording(true);
    try {
      await recordMarketNow(dataSource);
      if (selected) {
        const s = await fetchMarketSeries(selected, marketplace, dataSource);
        setSeries(s);
      }
    } catch (e: any) {
      notify("error", `记录失败：${e?.message || "请求失败"}`);
    } finally { setRecording(false); }
  };

  const handleBackfill = async () => {
    if (!selected) return;
    setBackfilling(true);
    try {
      await backfillMarket(selected, marketplace, dataSource);
      const s = await fetchMarketSeries(selected, marketplace, dataSource);
      setSeries(s);
    } catch (e: any) {
      notify("error", `导入历史失败：${e?.message || "请求失败"}`);
    } finally { setBackfilling(false); }
  };

  const handleDailyBackfill = async () => {
    if (!selected || !catInput.trim()) return;
    setDailyBusy(true);
    setDailyMsg("");
    try {
      const r = await marketDailyBackfill(selected, marketplace, catInput.trim(), 31, dataSource);
      const asinPart = r.asins ? ` · ${r.asins} 个监控 ASIN 共 ${r.asin_daily ?? 0} 个日点` : "";
      const missed = (r.days ?? 0) - r.filled;
      setDailyMsg(r.error
        ? `失败：${r.error}`
        : `已拉 ${r.filled} 天（${r.range?.[0] ?? ""} ~ ${r.range?.[1] ?? ""}）· 类目：${r.category_name || r.node_id}${asinPart}`
          + (missed > 0 ? ` · ${missed} 天没拉到` : ""));
      const s = await fetchMarketSeries(selected, marketplace, dataSource);
      setSeries(s);
    } catch (e: any) {
      setDailyMsg(e?.message || "请求失败");
    } finally { setDailyBusy(false); }
  };

  // Build chart series, aggregated to the chosen view (day/week/month).
  const B = (pts: { day: string; value: number }[]) => bucketPoints(pts, view);

  // 大盘：搜索量（需求）与类目总销量（出货）量纲不同 —— 并排两张小图，各自一条 Y 轴。
  const searchTrend: TrendSeries[] = series ? [
    { name: "搜索量", fmt: fmtVol, color: familyColor("traffic"),
      points: B(series.market.filter(p => p.search_volume != null).map(p => ({ day: p.day, value: p.search_volume as number }))) },
  ].filter(s => s.points.length > 0) : [];
  const salesTrend: TrendSeries[] = series ? [
    { name: "类目总销量", fmt: fmtVol, color: familyColor("sales"),
      points: B(series.market.filter(p => p.total_sales != null).map(p => ({ day: p.day, value: p.total_sales as number }))) },
  ].filter(s => s.points.length > 0) : [];

  // Attribution: 大盘(category total sales, left) vs 自有 / 竞对 (right, shared scale).
  const marketBaseline = series
    ? (series.market.some(p => p.total_sales != null)
        ? series.market.filter(p => p.total_sales != null).map(p => ({ day: p.day, value: p.total_sales as number }))
        : series.market.filter(p => p.search_volume != null).map(p => ({ day: p.day, value: p.search_volume as number })))
    : [];
  // 归因：大盘一张；我的 vs 竞对同量纲放一张。以前是双轴叠在一起，两条线谁高谁低
  // 取决于随手选的比例尺，看起来同涨同跌其实可能只是轴刻度巧合。
  const baseTrend: TrendSeries[] = series && marketBaseline.length
    ? [{ name: "大盘（类目总销量）", fmt: fmtVol, color: familyColor("sales"), points: B(marketBaseline) }] : [];
  const mineTrend: TrendSeries[] = series ? [
    { name: "我的销量", fmt: fmtVol, area: false, points: B(series.own.map(p => ({ day: p.day, value: p.value }))) },
    { name: "竞对销量", fmt: fmtVol, area: false, points: B(series.competitor.map(p => ({ day: p.day, value: p.value }))) },
  ].filter(s => s.points.length > 0) : [];
  const attrTrend = [...baseTrend, ...mineTrend];

  const addBox = (
    <span className="mt-add">
      <Icon name="plus" size={14} />
      <input ref={inputRef} className="dsx-input" value={input} onChange={e => setInput(e.target.value)}
             onKeyDown={e => e.key === "Enter" && handleAdd()} placeholder="添加类目词，回车" aria-label="添加类目基线" />
    </span>
  );

  return (
    <div className="dsx-stack mt">
      {mine.length === 0 ? (
        <Card>
          <EmptyState icon="market" title="添加一个类目基线，开始记录大盘"
            desc="每天自动记录这个类目的需求（搜索量）、TOP 合计销量与均价，累积成日曲线；再叠上自有 / 竞对销量，判断涨跌是大盘原因还是自身原因。曲线从开始记录当天累积，需要几天才有趋势意义。"
            action={<div className="mt-onboard-add">{addBox}<Button kind="primary" onClick={handleAdd} disabled={!input.trim()}>添加</Button></div>} />
        </Card>
      ) : (
        <>
          <div className="ads-toolbar">
            <div className="dsx-toolbar-start mt-baselines">
              {mine.map(it => (
                <span key={it.id} className={"mt-chip" + (selected === it.query ? " on" : "")}>
                  <button className="mt-chip-name" onClick={() => setSelected(it.query)}>{it.query}</button>
                  <button className="mt-chip-del" onClick={() => handleRemove(it)} title="移除" aria-label={`移除 ${it.query}`}><Icon name="close" size={12} /></button>
                </span>
              ))}
              {addBox}
            </div>
            <div className="dsx-toolbar-end">
              <Segmented<View> value={view} onChange={setView} options={[
                { value: "day", label: "日" }, { value: "week", label: "周" }, { value: "month", label: "月" },
              ]} />
              <Button kind="ghost" icon="history" onClick={handleBackfill} disabled={backfilling || !selected}
                      title={`用 ${sourceName} 趋势数据回填历史月度点`}>{backfilling ? "导入中…" : "导入历史"}</Button>
              <Button kind="primary" onClick={handleRecordNow} disabled={recording || mine.length === 0}>{recording ? "记录中…" : "立即记录"}</Button>
            </div>
          </div>

          {loading && <Card><Skeleton rows={5} height={22} /></Card>}

          {!loading && series && (
            <>
              <Card title={<>大盘热度<span className="mt-q">{selected}</span></>}
                    desc={dataSource === "sellersprite"
                      ? "搜索量、类目销量与 ASIN 销量用卖家精灵月度趋势；卖家精灵暂不提供近 31 天类目日历史"
                      : "搜索量是月度数据；类目销量填下面的类目 ASIN 后可以按日拉近 31 天"}>
                {searchTrend.length || salesTrend.length
                  ? <TrendPair left={{ title: "搜索量（需求）", series: searchTrend }}
                               right={{ title: "类目总销量（出货）", series: salesTrend }} />
                  : <EmptyState compact icon="schedule" title="还没有数据点" desc={autoRecord === false ? "点「立即记录」。后台每日自动记录关着，要打开在上方「异动」栏右边。" : "点「立即记录」，或者等每天的自动记录。"} />}
                {dataSource === "sorftime" && (
                  <div className="mt-daily">
                    <span className="mt-daily-label">按日拉类目销量</span>
                    <input className="dsx-input" value={catInput} onChange={e => setCatInput(e.target.value)}
                           placeholder="这个品类的真实 ASIN 或 nodeId" />
                    <Button onClick={handleDailyBackfill} disabled={dailyBusy || !catInput.trim()}
                            title="按日拉近 31 天类目 Top100 月销 / 均价（每天约 2 点），并拉监控 ASIN 的每日近 30 天销量（每个约 5 点）。数据最新到前天。">{dailyBusy ? "拉取中…" : "拉近 31 天"}</Button>
                    {dailyMsg && <span className="mt-daily-msg">{dailyMsg}</span>}
                  </div>
                )}
              </Card>

              <Card title="涨跌归因" desc="自有线随大盘同涨同跌 → 大盘原因；大盘平稳而自有独跌 → Listing 或竞对原因">
                {attrTrend.length > 0
                  ? <TrendPair left={{ title: "大盘", series: baseTrend }}
                               right={{ title: "我的 vs 竞对", series: mineTrend }} />
                  : <EmptyState compact icon="market" title="还没有可比的销量" desc="在「竞品」「自有 ASIN」里添加并刷新几天后就有。" />}
              </Card>
            </>
          )}
        </>
      )}
    </div>
  );
}
