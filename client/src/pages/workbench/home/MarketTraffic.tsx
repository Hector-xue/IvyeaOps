import { useEffect, useRef, useState } from "react";
import {
  listMarketWatch, addMarketWatch, deleteMarketWatch,
  fetchMarketSeries, recordMarketNow, backfillMarket, marketDailyBackfill,
  type MarketWatchItem, type MarketSeries,
} from "../../../api/home";
import { TrendPair, familyColor, type TrendSeries } from "../../../components/TrendChart";
import { dataSourceMeta, type DataSourceId } from "../../../lib/dataSource";
import WarehouseRefresh from "./WarehouseRefresh";
import CategoryWatch from "./CategoryWatch";
import "./market-mobile.css";
import { warehouseCategory, warehouseMarket } from "./marketWarehouse";
import { loadRefresh, saveRefresh, type WebRefresh } from "../../../api/dataSources";
import { errText } from "../../../lib/errText";
import { useToast } from "../../../components/toast";
import { useAutoRecord } from "./useAutoRecord";
import Icon from "../../../components/Icon";
import { Button, Card, EmptyState, Segmented, Select, Skeleton } from "../../../components/ds";

function fmtVol(v: number): string {
  if (v >= 1_000_000) return (v / 1_000_000).toFixed(1) + "M";
  if (v >= 1_000) return (v / 1_000).toFixed(1) + "K";
  return String(Math.round(v));
}

type View = "day" | "week" | "month";

// Monday of the week for a 'YYYY-MM-DD' date.
function weekKey(day: string): string {
  const d = new Date(day + "T00:00:00");
  const dow = (d.getUTCDay() + 6) % 7;
  d.setUTCDate(d.getUTCDate() - dow);
  return d.toISOString().slice(0, 10);
}

// Aggregate daily points into day/week/month buckets (average within bucket).
function bucketPoints(points: { day: string; value: number }[], view: View): { day: string; value: number }[] {
  if (view === "day") return points;
  const keyOf = view === "week" ? weekKey : (d: string) => d.slice(0, 7);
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
  const [apiSeries, setSeries] = useState<MarketSeries | null>(null);
  const [board, setBoard] = useState<WebRefresh>();
  const [rankView,setRankView] = useState<"category"|"keyword">("category");
  const [switching,setSwitching] = useState(false);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [recording, setRecording] = useState(false);
  const [backfilling, setBackfilling] = useState(false);
  const [view, setView] = useState<View>(() => (localStorage.getItem("ivyea-ops-mkt-view") as View) || "month");
  const [catInput, setCatInput] = useState("");
  const [dailyBusy, setDailyBusy] = useState(false);
  const [dailyMsg, setDailyMsg] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const [adding, setAdding] = useState(false);
  const chipList = useRef<HTMLDivElement>(null);
  const notify = useToast();
  const autoRecord = useAutoRecord();
  const sourceName = dataSourceMeta(dataSource).name;
  const source = dataSourceMeta(dataSource, "home");
  const historyOnly = source.historyOnly;
  const direct = source.direct || historyOnly;
  const [legacy, setLegacy] = useState(false);
  const current = board && (selected ? board.query === selected : legacy) && board.site === marketplace ? board : undefined;
  const exact = rankView === "keyword";
  const panel = exact ? current?.exact : current;
  const busy = current?.status==="running" || current?.status==="queued";
  const series = direct ? current && panel && warehouseMarket(current,panel) : apiSeries;
  const [listing, setListing] = useState(true);
  const [listError, setListError] = useState(false);
  const seq = useRef(0);

  useEffect(() => { localStorage.setItem("ivyea-ops-mkt-view", view); }, [view]);

  const mine = items.filter(it => it.marketplace === marketplace);

  useEffect(() => { if (adding) inputRef.current?.focus(); }, [adding]);
  useEffect(() => {
    // 手机切换或恢复到靠后的类目时，只滚动词条栏，保持图表位置。
    const list = chipList.current;
    const active = list?.querySelector<HTMLElement>(".mt-chip.on");
    if (!list || !active || list.scrollWidth <= list.clientWidth) return;
    const outer = list.getBoundingClientRect(), inner = active.getBoundingClientRect();
    if (inner.left < outer.left) list.scrollLeft += inner.left - outer.left;
    else if (inner.right > outer.right) list.scrollLeft += inner.right - outer.right;
  }, [selected, items]);

  async function chooseCategory(path:string) {
    if(historyOnly || !current || switching || busy || path===current.node_path)return;
    setSwitching(true);
    try {
      const r=await saveRefresh(current,"ensure",current.clock,current.zone||"UTC",current.query,path);
      setBoard(r);
    } catch(e:any) {
      notify("error",errText(e, "切换类目失败，请稍后重试"));
    } finally { setSwitching(false); }
  }

  // Load the watchlist and pick a baseline for the current site, based on the
  // freshly-fetched list (not stale state): keep the current selection when it
  // still exists for this site, otherwise fall back to the site's first entry.
  const loadList = async (pickQuery?: string) => {
    const ticket = ++seq.current;
    try {
      const all = await listMarketWatch(dataSource);
      const saved = direct && !pickQuery ? await loadRefresh("market", marketplace) : null;
      if (ticket !== seq.current) return;
      setListError(false);
      setLegacy(!!(saved?.enabled || (!saved?.job_query && saved?.query)));
      const forMkt = all.filter(it => it.marketplace === marketplace);
      const match = (q?: string) => forMkt.find(it => it.query.toLowerCase() === q?.toLowerCase())?.query;
      if (historyOnly && saved?.query && !match(saved.query)) {
        // 老版只记录过站点的当前品类词，即使没有新监控项也要能看到这一份存档。
        forMkt.push({id:"saved", query:saved.query, marketplace, label:"", ts:0, data_source:dataSource});
      }
      setItems(forMkt);
      setSelected(prev => match(pickQuery) ?? match(prev) ?? match(saved?.query) ?? forMkt[0]?.query ?? "");
      if (historyOnly && saved?.history_only) setBoard(saved);
    } catch { if (ticket === seq.current) setListError(true); }
    finally { if (ticket === seq.current) setListing(false); }
  };

  useEffect(() => { loadList(); /* eslint-disable-next-line */ }, [marketplace, dataSource]);

  useEffect(() => {
    if (!historyOnly || !selected || current || listError) return;
    let active = true;
    void loadRefresh("market", marketplace, selected).then(snapshot => {
      if (!active) return;
      if (snapshot.history_only && snapshot.query === selected) setBoard(snapshot);
      else setListError(true);
    }).catch(() => { if (active) setListError(true); });
    return () => { active = false; };
  }, [current, historyOnly, listError, marketplace, selected]);

  // Load series when selection changes.
  useEffect(() => {
    if (direct || !selected) { setSeries(null); return; }
    let alive = true;
    setLoading(true);
    fetchMarketSeries(selected, marketplace, dataSource)
      .then(s => { if (alive) setSeries(s); })
      .catch(() => { if (alive) setSeries(null); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [selected, marketplace, dataSource, direct]);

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

  const refreshAfterWrite = async () => {
    try { setSeries(await fetchMarketSeries(selected, marketplace, dataSource)); }
    catch { notify("warn", "趋势刷新失败，请刷新页面核对"); }
  };

  const handleRecordNow = async () => {
    setRecording(true);
    try {
      await recordMarketNow(dataSource);
      if (selected) await refreshAfterWrite();
    } catch (e: any) {
      notify("error", `记录失败：${e?.message || "请求失败"}`);
    } finally { setRecording(false); }
  };

  const handleBackfill = async () => {
    if (!selected) return;
    setBackfilling(true);
    try {
      showImportResult(await backfillMarket(selected, marketplace, dataSource), notify);
      await refreshAfterWrite();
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
      await refreshAfterWrite();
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
    { name: direct ? "榜内父体销量" : "类目总销量", fmt: fmtVol, color: familyColor("sales"),
      points: B(series.market.filter(p => p.total_sales != null).map(p => ({ day: p.day, value: p.total_sales as number }))) },
  ].filter(s => s.points.length > 0) : [];

  // Attribution: 大盘(category total sales, left) vs 自有 / 竞对 (right, shared scale).
  const marketBaseline = series
    ? (direct || series.market.some(p => p.total_sales != null)
        ? series.market.filter(p => p.total_sales != null).map(p => ({ day: p.day, value: p.total_sales as number }))
        : series.market.filter(p => p.search_volume != null).map(p => ({ day: p.day, value: p.search_volume as number })))
    : [];
  // 归因：大盘一张；我的 vs 竞对同量纲放一张。以前是双轴叠在一起，两条线谁高谁低
  // 取决于随手选的比例尺，看起来同涨同跌其实可能只是轴刻度巧合。
  const baseTrend: TrendSeries[] = series && marketBaseline.length
    ? [{ name: salesTrend.length ? salesTrend[0].name : "搜索量", fmt: fmtVol, color: familyColor("sales"), points: B(marketBaseline) }] : [];
  const mineTrend: TrendSeries[] = series ? [
    { name: direct ? "自有父体均销" : "我的销量", fmt: fmtVol, area: false, points: B(series.own.map(p => ({ day: p.day, value: p.value }))) },
    { name: direct ? "竞对父体均销" : "竞对销量", fmt: fmtVol, area: false, points: B(series.competitor.map(p => ({ day: p.day, value: p.value }))) },
  ].filter(s => s.points.length > 0) : [];
  const attrTrend = [...baseTrend, ...mineTrend];

  const addBox = (
    <span className="mt-add">
      <Icon name="plus" size={14} />
      <input ref={inputRef} className="dsx-input" value={input} onChange={e => setInput(e.target.value)}
             onKeyDown={e => e.key === "Enter" && !e.nativeEvent.isComposing && handleAdd()} placeholder="添加类目词" aria-label="添加类目基线" />
    </span>
  );

  if (listing) return <Card><Skeleton rows={4} /></Card>;
  if (listError) return <Card><EmptyState title="类目清单读取失败" action={<Button onClick={()=>void loadList()}>重试</Button>} /></Card>;
  const charts = !loading && series && (
    <>
      <Card className="mt-heat" title={<>大盘热度<span className="mt-q">{series.query}</span></>}
            desc={direct ? "搜索量为该词月搜索量，销量统计"+(exact?"精准匹配的同类商品":"小类 BSR 前 100 名中已核实的商品")+"。周、月取观测日均值。"
              : dataSource === "sellersprite"
              ? "搜索量、类目销量与 ASIN 销量用卖家精灵月度趋势；卖家精灵暂不提供近 31 天类目日历史"
              : "搜索量是月度数据；类目销量填下面的类目 ASIN 后可以按日拉近 31 天"}>
        {searchTrend.length || salesTrend.length
          ? <TrendPair singlePeriodBars left={{ title: "搜索量（需求）", series: searchTrend }}
                       right={{ title: direct ? "榜内父体近 30 天销量" : "类目总销量（出货）", series: salesTrend }} />
          : <EmptyState compact icon="schedule" title="还没有数据点" desc={historyOnly ? "该站点和类目暂无已保存的观测。" : direct ? "请查看上方的网页读取进度。" : autoRecord === false ? "点「立即记录」。后台每日自动记录关着，要打开在上方「异动」栏右边。" : "点「立即记录」，或者等每天的自动记录。"} />}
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

      <Card className="mt-compare" title="涨跌归因" desc={direct ? "按榜内父体合计，对照同榜自有与竞对父体的平均销量。未上榜的监控商品不参与。单期只比较规模。" :
        "对照大盘和监控商品的销售变化，判断涨跌是否与大盘同步。"}>
        {attrTrend.length > 0
          ? <TrendPair singlePeriodBars left={{ title: direct && !salesTrend.length ? "大盘搜索量" : "大盘", series: baseTrend }}
                       right={{ title: direct && !mineTrend.length ? "暂无同榜监控商品" : "我的 vs 竞对", series: mineTrend }} />
          : <EmptyState compact icon="market" title="还没有可比的销量"
              desc={historyOnly ? "本机尚未保存该榜单的销量记录。" : "在「竞品」「自有 ASIN」里添加并刷新几天后就有。"} />}
      </Card>
    </>
  );
  const refresh = direct && !historyOnly && !switching && <WarehouseRefresh scope="market" site={marketplace} key={selected}
    baseline={selected || undefined} onPoints={setBoard} />;
  return (
    <div className="dsx-stack mt">
      {historyOnly && !mine.length ? <Card><EmptyState icon="market" title="本站暂无已保存的类目记录" /></Card>
        : mine.length === 0 ? (
        <><Card>
          <EmptyState icon="market" title="添加一个类目基线，开始记录大盘"
            desc={direct ? "添加类目词后，自动从卖家精灵网页补齐月搜索量、精准匹配商品和细类榜单，保存到本机。" : "记录搜索量、TOP 合计销量与均价，叠加自有和竞对销量。曲线从开始记录当天累积。"}
            action={<div className="mt-onboard-add">{addBox}<Button kind="primary" onClick={handleAdd} disabled={!input.trim()}>添加</Button></div>} />
        </Card>{legacy && refresh}</>
      ) : (
        <>
          <div className="ads-toolbar">
            <div className="dsx-toolbar-start mt-baselines">
              <div className="mt-chip-list" ref={chipList}>
                {mine.map(it => (
                  <span key={it.id} className={"mt-chip" + (selected === it.query ? " on" : "")}>
                    <button className="mt-chip-name" aria-pressed={selected === it.query}
                            title={it.query} onClick={() => setSelected(it.query)}>{it.query}</button>
                    {!historyOnly && <button className="mt-chip-del" onClick={() => handleRemove(it)} title="移除" aria-label={`移除 ${it.query}`}><Icon name="close" size={12} /></button>}
                  </span>
                ))}
              </div>
              {!historyOnly && <>
              <Button className="mt-toggle-add" icon={adding ? "close" : "plus"}
                      aria-label={adding ? "收起添加框" : "添加类目词"} aria-expanded={adding}
                      onClick={() => setAdding(!adding)} />
              <div className={"mt-compose" + (adding ? " open" : "")}>
                {addBox}
                <Button onClick={handleAdd} disabled={!input.trim()}>添加</Button>
              </div>
              </>}
            </div>
            <div className="dsx-toolbar-end mt-actions">
              <Segmented<View> value={view} onChange={setView} options={[
                { value: "day", label: "日" }, { value: "week", label: "周" }, { value: "month", label: "月" },
              ]} />
              {direct ? refresh : <><Button kind="ghost" icon="history" onClick={handleBackfill} disabled={backfilling || !selected}
                      title={`用 ${sourceName} 趋势数据回填历史月度点`}>{backfilling ? "导入中…" : "导入历史"}</Button>
              <Button kind="primary" onClick={handleRecordNow} disabled={recording || mine.length === 0}>{recording ? "记录中…" : "立即记录"}</Button></>}
            </div>
          </div>

          {loading && <Card><Skeleton rows={5} height={22} /></Card>}
        </>
      )}
      {historyOnly && current && !panel && <Card><EmptyState compact title="本机暂无对应榜单记录" /></Card>}
      {direct && current && <div className="mt-ranks">
        <Segmented<"category"|"keyword"> value={rankView} onChange={setRankView} options={[
          {value:"category",label:"类目榜"},{value:"keyword",label:"关键词榜"},
        ]}/>
        {!!current.choices?.length && <Select<string> value={current.node_path||""}
          label={current.category_name || (current.node_id ? "节点 "+current.node_id : "请选择细类")}
          disabled={historyOnly || switching || busy} onChange={chooseCategory}
          options={current.choices.map(c=>({value:c.path,label:c.name,sub:"节点 "+c.path.split(":").at(-1)+" · 匹配 "+c.count+" 个父体"}))}/>}
        {current.expired && <span>已过期，显示上次记录</span>}
        {historyOnly && !!panel?.fetched && <span>保存于 {new Date(panel.fetched * 1000).toLocaleString()}</span>}
        {!historyOnly && !current.node_path && !!current.choices?.length && <span>匹配到多个细类，选定后读取对应榜单。</span>}
      </div>}
      {switching || (historyOnly && !!selected && !current) ? <Card><Skeleton rows={4}/></Card> : charts}
      {(!historyOnly || !!panel?.sample?.length) && (!direct || !!selected || legacy) && <CategoryWatch marketplace={marketplace} dataSource={dataSource}
        snapshot={direct ? {
          result: switching ? null : warehouseCategory(current,panel,exact), ts: panel?.fetched ? panel.fetched * 1000 : null,
          loading: !current || busy || switching, exact, panel,
        } : undefined}/>}
    </div>
  );
}

function showImportResult(r: Awaited<ReturnType<typeof backfillMarket>>, notify: ReturnType<typeof useToast>) {
  const count = r.market_points + r.asin_points;
  if (!Number.isFinite(count)) {
    notify("warn", "导入结果无法确认，请刷新后核对");
  } else if (r.sv_error || r.sales_error || r.asin_errors) {
    if (count > 0) notify("warn", `已导入 ${count} 个历史数据点，部分数据未取得，请核对数据源`);
    else if (r.sv_error || r.sales_error) notify("error", "未能导入历史，请检查数据源");
    else notify("warn", "商品历史数据未取得，请核对数据源");
  } else {
    notify("success", count ? `已导入 ${count} 个历史数据点` : "没有新的历史数据点");
  }
}
