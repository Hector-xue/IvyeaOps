import type { CampaignScope, CampaignDays } from "../../../api/dataSources";
import AdDetails, { type View as AdView } from "./AdDetails";
import { StoreRefresh, useStoreReads } from "./storeData";
import { groupedStoreOptions } from "../../../lib/storeGroups";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  fetchHourly,
  type AdsBoard as AdsBoardData, type AdjustIntent, type Campaign,
  type HourlyResult, type Metrics,
} from "../../../api/cockpit";
import AdjustDrawer from "./AdjustDrawer";
import { errText } from "../../../lib/errText";
import { fmtMoney } from "../lingxingCurrency";
import LingXingGate from "./LingXingGate";
import TrendChart from "../../../components/TrendChart";
import {
  Button, Card, Delta as DsDelta, EmptyState, InsightCard, Meter, Notice, Pill, Select, Skeleton, StatGroup,
  type InsightTone, type MetricItem,
} from "../../../components/ds";
import Flag from "../../../components/Flag";

/**
 * 广告看板。
 *
 * 和亚马逊后台的差别全在"把数字翻译成该不该动手"：每个活动都拿它自己的
 * 目标 ACOS（毛利率推的）当尺子，超了就标红并给出**能直接点的**调整建议；
 * 今日预算进度条让"下午就烧完"这件事在列表里一眼可见；小时曲线是后台最难看的
 * 那块，这里点开就有。
 */

const HEALTH_TEXT: Record<string, string> = {
  good: "达标", watch: "偏高", bad: "亏损", unknown: "无基准",
};

function pct(v: number | null | undefined, digits = 1): string {
  if (v == null) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}

function hhmm(iso: string): string {
  const d = new Date(iso);
  return isNaN(d.getTime()) ? "" : d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
}

function num(v: number | null | undefined, digits = 0): string {
  if (v == null) return "—";
  return v.toLocaleString(undefined, { maximumFractionDigits: digits });
}

/** 环比（百分比数值，如 16.6 表示 +16.6%）→ 精装环比胶囊。invert：变大是坏事（花费、ACOS）。 */
function deltaItem(value: number | null | undefined, invert?: boolean, unit = "%"): MetricItem["delta"] {
  if (value == null || !Number.isFinite(value)) return null;
  const zero = Math.abs(value) < 0.05;
  const good = invert ? value < 0 : value > 0;
  return { text: zero ? "持平" : `${Math.abs(value).toFixed(1)}${unit}`, up: value > 0, tone: zero ? "flat" : good ? "good" : "bad" };
}

function InlineDelta({ value }: { value: number | null }) {
  const d = deltaItem(value, true);
  return d ? <DsDelta {...d} /> : null;
}

/** 24 小时累计花费：用全站统一的趋势图（横轴是「几时」）。 */
function HourChart({ result, names }: { result: HourlyResult; names?: Record<string, string> }) {
  const series = result.series.filter(s => s.points.length > 0);
  if (series.length === 0) return <EmptyState compact icon="schedule" title="这天没有小时数据" />;
  return (
    <TrendChart height={220} series={series.map((s) => ({
      name: names?.[s.campaign_id] || `活动 ${s.campaign_id}`,
      fmt: (n: number) => num(n, 2),
      points: s.points.map((p) => ({ day: `${String(p.hour).padStart(2, "0")}时`, value: p.spend_cumulative })),
    }))} />
  );
}

const SEV_TONE: Record<string, InsightTone> = { crit: "bad", warn: "warn", info: "info" };
const SEV_IMPACT: Record<string, string> = { crit: "影响大", warn: "留意", info: "提醒" };

function CampaignRow({ c, onAdjust, onHourly, local }: {
  local:boolean;
  c: Campaign;
  onAdjust: (intent: AdjustIntent, label: string, unit: string) => void;
  onHourly: (c: Campaign) => void;
}) {
  const [open, setOpen] = useState(false);
  const used = c.budget_used_pct;
  const budget = c.daily_budget;
  const over = c.health === "bad" || c.health === "watch";
  return (
    <>
      <tr className={"ads-row" + (open ? " open" : "")}>
        <td>
          <div className="ads-camp">
            <button className={"ads-toggle" + (open ? " open" : "")} onClick={() => setOpen(o => !o)}
                    aria-label={open ? "收起" : "展开"} aria-expanded={open}>
              <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path d="M3.5 2l3 3-3 3" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"/></svg>
            </button>
            <div className="ads-camp-text">
              <span className="ads-camp-name" title={c.name}>{c.name}</span>
              <span className="ads-camp-sub">
                <Flag code={[c.marketplace, c.store]} />
                <span>{c.store}</span>
                {c.ad_type && <span>{[c.ad_type,c.targeting_type].filter(Boolean).join(" · ")}</span>}
                {c.state && c.state !== "enabled" && <Pill>{c.state}</Pill>}
                {c.serving_status?.includes("OUT_OF_BUDGET") && <Pill tone="warn">出预算</Pill>}
                {c.anomalies.length > 0 && <Pill tone="bad" title={c.anomalies.map(a => a.label).join("、")}>{c.anomalies.length} 个问题</Pill>}
              </span>
            </div>
          </div>
        </td>
        <td className="num"><span className="ads-cell-v">{fmtMoney(c.spend, c.currency)}<InlineDelta value={c.spend_change_pct} /></span></td>
        <td className="num">{fmtMoney(c.sales, c.currency)}</td>
        <td className="num">{c.orders ?? "—"}</td>
        <td className="num">
          <span className={"ads-acos " + c.health}>{pct(c.acos)}</span>
          <span className="ads-target"> / {c.target_acos != null ? pct(c.target_acos, 0) : "—"}</span>
        </td>
        <td className="num">{fmtMoney(c.cpc, c.currency)}</td>
        <td className="ads-pace-cell" title={used != null ? `今日已花 ${fmtMoney(c.today_spend, c.currency)} / 预算 ${fmtMoney(c.daily_budget, c.currency)}` : undefined}>
          {used != null ? <Meter value={used / 100} tone={used >= 90 ? "warn" : "brand"} label={`${used}%`} /> : <span className="muted">{fmtMoney(c.daily_budget, c.currency)}</span>}
        </td>
        <td className="ads-actions">
          {!local && <><Button size="sm" kind="ghost" icon="report" onClick={() => onHourly(c)}>小时</Button>
          {budget != null && <Button size="sm" onClick={() => onAdjust({
            op_type: "campaign_budget", sid: c.sid, target_id: c.campaign_id,
            target_name: c.name, cur_value: budget,
            new_value: Number((budget * 0.85).toFixed(2)),
            rationale: "驾驶舱手动调整",
          }, "调整日预算", "")}>调预算</Button>}</>}
        </td>
      </tr>
      {open && (
        <tr className="ads-detail-row">
          <td colSpan={8}>
            <div className="ads-detail">
              <dl className="ads-detail-metrics">
                <div><dt>曝光</dt><dd className="dsx-num">{num(c.impressions)}</dd></div>
                <div><dt>点击</dt><dd className="dsx-num">{num(c.clicks)}</dd></div>
                <div><dt>CTR</dt><dd className="dsx-num">{pct(c.ctr, 2)}</dd></div>
                <div><dt>CVR</dt><dd className="dsx-num">{pct(c.cvr, 1)}</dd></div>
                <div><dt>ROAS</dt><dd className="dsx-num">{num(c.roas, 2)}</dd></div>
                <div><dt>健康度</dt><dd><Pill tone={c.health === "good" ? "good" : over ? (c.health === "bad" ? "bad" : "warn") : "neutral"}>{HEALTH_TEXT[c.health]}</Pill></dd></div>
                {c.serving_status && <div><dt>服务状态</dt><dd>{c.serving_status}</dd></div>}
                {c.portfolio && <div><dt>广告组合</dt><dd>{c.portfolio}</dd></div>}
                {c.direct_sales != null && <div><dt>直接销售额</dt><dd>{fmtMoney(c.direct_sales,c.currency)}</dd></div>}
                {c.direct_orders != null && <div><dt>直接订单</dt><dd>{num(c.direct_orders)}</dd></div>}
                {c.ad_units != null && <div><dt>广告销量</dt><dd>{num(c.ad_units)}</dd></div>}
                {c.cpa != null && <div><dt>CPA</dt><dd>{fmtMoney(c.cpa,c.currency)}</dd></div>}
                {c.avg_order != null && <div><dt>广告笔单价</dt><dd>{fmtMoney(c.avg_order,c.currency)}</dd></div>}
                {c.out_hours && <div><dt>日均超预算时长</dt><dd>{c.out_hours}</dd></div>}
                {c.breakeven_acos != null && <div><dt>盈亏平衡 ACOS</dt><dd className="dsx-num">{pct(c.breakeven_acos, 0)}</dd></div>}
              </dl>
              {c.anomalies.length > 0 && (
                <div className="ads-detail-issues">
                  {c.anomalies.map(a => (
                    <InsightCard key={a.code} tone={SEV_TONE[a.severity] || "info"} impact={SEV_IMPACT[a.severity]}
                      title={a.label} detail={a.detail}
                      actions={a.intent && (
                        <Button size="sm" kind="primary" onClick={() => onAdjust(a.intent!, a.label, "")}>
                          按建议调整 → {a.intent.new_value}
                        </Button>
                      )} />
                  ))}
                </div>
              )}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

type StoreOpt = { sid: number; store: string; marketplace: string };

export default function AdsBoard({lead,scope,days}: {
  lead: React.ReactNode; scope:CampaignScope|"settlement"; days:CampaignDays;
}) {
  const {reads, warehouse} = useStoreReads();
  const [detail,setDetail]=useState<AdView>("campaign");
  const [board, setBoard] = useState<AdsBoardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const report = scope==="settlement" ? "settlement" : "campaign";
  const [search,setSearch] = useState("");
  const [limit,setLimit] = useState(100);
  const [store, setStore] = useState<number | "all">("all");
  // 店铺下拉的选项单独存：选中某店后后端只回这一家，不能再从 board.by_store 取选项。
  const [stores, setStores] = useState<StoreOpt[]>([]);
  const [hourly, setHourly] = useState<HourlyResult | null>(null);
  const [hourlyBusy, setHourlyBusy] = useState(false);
  const [drawer, setDrawer] = useState<
    { intent: AdjustIntent; label: string; unit: string } | null>(null);
  const [showNotes, setShowNotes] = useState(false);
  const [allIssues, setAllIssues] = useState(false);
  const hourRef = useRef<HTMLDivElement>(null);

  /**
   * 选店要让**后端**按这家店重算，而不是前端过滤：
   *  · 合计 / 环比 / 目标 ACOS 都是按所选范围算的，前端过滤只能改活动表，
   *    顶部 KPI 还是全部店铺的数（以前就是这样，选了店 KPI 不变）；
   *  · 活动表是全局 top 25，前端过滤会把这家店排在 25 名以外的活动全丢掉。
   */
  const sequence = useRef(0);
  const load = (force = false) => {
    const ticket = ++sequence.current;
    setLoading(true); setError("");
    reads.fetchAdsBoard({ report, days, force, sids: store === "all" ? "" : String(store) })
      .then(b => {
        if(ticket!==sequence.current)return;
        setBoard(b);
        if (store === "all") {
          setStores(b.by_store.map(s => ({ sid: s.sid, store: s.store, marketplace: s.marketplace })));
        }
      })
      .catch(e => {if (ticket===sequence.current) {setBoard(null);setError(errText(e, "加载失败"));}})
      .finally(() => {if(ticket===sequence.current)setLoading(false);});
  };

  useEffect(() => { load(); /* eslint-disable-next-line */ }, [reads, days, store, report]);

  const campaigns = board?.by_campaign ?? [];
  const query = search.trim().toLowerCase();
  const matching = query ? campaigns.filter(c =>
    [c.name,c.store,c.portfolio,c.state,c.serving_status,c.ad_type,c.targeting_type]
      .some(value => value?.toLowerCase().includes(query))) : campaigns;
  const campaignNames = useMemo(
    () => Object.fromEntries(campaigns.map(c => [c.campaign_id, c.name])), [campaigns]);

  const showHourly = async (c: Campaign) => {
    setHourlyBusy(true);
    try {
      setHourly(await fetchHourly(c.sid, [c.campaign_id]));
      requestAnimationFrame(() => hourRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }));
    } catch (e: any) {
      setError(errText(e, "小时数据取不到"));
    } finally { setHourlyBusy(false); }
  };

  const t = board?.totals as Metrics | undefined;
  const target = store === "all"
    ? (board?.by_store?.length === 1 ? board.by_store[0].target : undefined)
    : board?.by_store?.find(s => s.sid === store)?.target;

  /**
   * 全部店铺是不是同一种币。
   *
   * **后端的 totals 是各店直接相加的** —— 店铺币种不同时那个数字是把美元和欧元
   * 加在一起，本身没有意义。所以：只有全场同币时才给它标符号；一旦跨币种，
   * 顶部合计不标符号并明说不能当钱看，准确的口径去看下面的分店表（各店本币）。
   * 领星大盘当年写的"各店本币，不跨币种汇总"就是这个意思，合并过来不能丢。
   */
  const currencies = useMemo(
    () => Array.from(new Set((board?.by_store ?? []).map(s => s.currency).filter(Boolean))),
    [board]);
  const oneCur = currencies.length === 1 ? currencies[0] : undefined;
  const mixed = currencies.length > 1;
  const mixedHint = warehouse ? (mixed?"请按店铺查看金额":undefined) : mixed ? `跨 ${currencies.join(" / ")} 直接相加，只看趋势；准确金额见「分店对比」` : undefined;

  const notes: string[] = [];
  if (warehouse && board?.incomplete) notes.push(board.incomplete+" 个活动缺少花费或销售额，标为「—」。合计仅统计领星已显示的数值。");
  if (mixed && warehouse) notes.push("不同币种分店显示，未合计金额。");
  if (mixed && !warehouse) notes.push(`所选店铺横跨 ${currencies.join(" / ")} ${currencies.length} 种货币，顶部花费 / 销售额 / CPC 是直接相加的，只能看涨跌，不能当金额读。按店的准确数字见「分店对比」。`);
  if (store === "all" && (board?.by_store?.length ?? 0) > 1) {
    const withTarget = board!.by_store.filter(s => s.target?.note);
    withTarget.forEach(s => notes.push(`${s.store}：${s.target.note}`));
  } else if (target?.note) {
    notes.push(target.note);
  }
  const skipped = board?.scope.skipped ?? [];
  if (skipped.length) notes.push(`已跳过 ${skipped.map(s => `${s.name}（${s.reason}）`).join("、")}`);

  const kpis: MetricItem[] = [
    { key: "spend", color: "var(--viz-ads)", label: "广告花费", icon: "wallet", value: fmtMoney(t?.spend, oneCur), delta: deltaItem(board?.delta.spend_pct, true), hint: mixedHint },
    { key: "sales", color: "var(--viz-sales)", label: "广告销售额", icon: "trend-up", value: fmtMoney(t?.sales, oneCur), delta: deltaItem(board?.delta.sales_pct), hint: mixedHint },
    { key: "orders", color: "var(--viz-sales)", label: "订单", icon: "orders", value: num(t?.orders), delta: deltaItem(board?.delta.orders_pct) },
    { key: "acos", color: "var(--viz-ads)", label: "ACOS", icon: "percent", value: pct(t?.acos), hint: target?.note || "",
      delta: deltaItem(board?.delta.acos_delta != null ? board.delta.acos_delta * 100 : null, true, " 个点") },
    { key: "cpc", color: "var(--viz-ads)", label: "CPC", icon: "coins", value: fmtMoney(t?.cpc, oneCur), hint: mixedHint },
    { key: "clicks", color: "var(--viz-traffic)", label: "点击", icon: "click", value: num(t?.clicks) },
  ];
  const issues = board?.anomalies ?? [];
  const shownIssues = allIssues ? issues : issues.slice(0, 3);

  return (
    <div className="dsx-stack ads-board">
      <div className="ads-toolbar">
        <div className="dsx-toolbar-start">
          {lead}
          {warehouse && board?.generated_at && <span className="ads-asof">{board.window}</span>}
          {stores.length > 1 && (
            <Select<string> icon="store" value={String(store)} onChange={(v) => setStore(v === "all" ? "all" : Number(v))}
              options={[{ value: "all", label: "全部店铺" }, ...groupedStoreOptions(stores, (x) => String(x.sid))]} />
          )}
        </div>
        <div className="dsx-toolbar-end">
          {board?.generated_at && !loading && <span className="ads-asof">{warehouse ?
            (board.origin==="import"?"导入于 ":"更新于 ")+new Date(board.generated_at).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"}) :
            "更新于 "+hhmm(board.generated_at)}</span>}
          <StoreRefresh scope={scope}><Button icon="regenerate" onClick={() => load(true)} disabled={loading}>{loading ? "刷新中…" : "刷新"}</Button></StoreRefresh>
        </div>
      </div>

      {warehouse ? error && <Notice tone="bad">{error}</Notice> : <LingXingGate error={error} />}
      {loading && !board && <Card><Skeleton rows={4} height={22} /></Card>}

      {board && (!warehouse || campaigns.length>0) && (
        <div className={loading ? "ads-stale" : undefined}>
          <StatGroup items={kpis} cols={6} />
        </div>
      )}

      {notes.length > 0 && (
        <Notice tone={mixed ? "warn" : "neutral"}
                action={notes.length > 1 && (
                  <Button size="sm" kind="ghost" onClick={() => setShowNotes(v => !v)}>
                    {showNotes ? "收起" : `还有 ${notes.length - 1} 条`}
                  </Button>
                )}>
          {notes[0]}
          {showNotes && notes.slice(1).map((n, i) => <div key={i} className="ads-note-line">{n}</div>)}
        </Notice>
      )}

      {issues.length > 0 && (
        <section className="ads-issues">
          <div className="dsx-section-label">
            需要处理 <span className="ads-count dsx-num">{issues.length}</span>
            {issues.length > 3 && (
              <button className="ads-more" onClick={() => setAllIssues(v => !v)}>{allIssues ? "收起" : `全部 ${issues.length} 条`}</button>
            )}
          </div>
          <div className="dsx-insights">
            {shownIssues.map((a, i) => (
              <InsightCard key={i} tone={SEV_TONE[a.severity] || "info"} impact={SEV_IMPACT[a.severity]}
                title={a.label} detail={a.detail}
                meta={[a.name, a.store].filter(Boolean).join(" · ")}
                actions={a.intent && (
                  <Button size="sm" kind="primary" onClick={() => setDrawer({ intent: a.intent!, label: a.label, unit: "" })}>
                    按建议调整
                  </Button>
                )} />
            ))}
          </div>
        </section>
      )}

      {detail==="campaign" && !loading && campaigns.length === 0 && !error && (
        <Card>
          <EmptyState icon="ad-waste" title="这段时间没有广告数据"
            desc={warehouse?(report==="campaign"?"从领星广告的「全部活动」读取所选时段。可手动刷新，或在下方查看导入记录。":"正在核对本机结算报表，可手动刷新。"):"活动都在归档或暂停，或者这段时间没有投放。未开通广告的店铺已自动跳过。"} />
        </Card>
      )}

      {warehouse && report==="campaign" && <AdDetails view={detail} setView={setDetail} days={days} store={stores.find(x=>x.sid===store)?.store}/>}
      {detail==="campaign" && campaigns.length > 0 && (
        <Card title={board?.report==="settlement"?"商品广告表现":"活动"}
          actions={<input className="dsx-input" type="search" aria-label="筛选广告明细"
            placeholder={board?.report==="settlement"?"搜索商品":"搜索活动、店铺或状态"}
            value={search} onChange={e=>{setSearch(e.target.value);setLimit(100);}}/>} desc={warehouse ? "按币种和花费排序 · 共 "+campaigns.length+" 项" : `按花费排序 · 前 ${campaigns.length} 个 · ACOS 后面是这个活动自己的目标`} flush>
          <div className="dsx-table-wrap">
            <table className="dsx-table ads-tbl">
              <thead>
                <tr>
                  <th>{board?.report==="settlement"?"MSKU / ASIN":"活动"}</th><th className="num">花费</th><th className="num">销售额</th><th className="num">订单</th>
                  <th className="num">ACOS / 目标</th><th className="num">CPC</th><th>{warehouse?"日预算":"今日预算"}</th><th></th>
                </tr>
              </thead>
              <tbody>
                {!matching.length && <tr><td colSpan={8}>未找到匹配的明细</td></tr>}
                {matching.slice(0,limit).map(c => (
                  <CampaignRow key={`${c.sid}:${c.campaign_id}`} c={c} local={!!warehouse}
                               onAdjust={(intent, label, unit) => setDrawer({ intent, label, unit })}
                               onHourly={showHourly} />
                ))}
              </tbody>
            </table>
          </div>
          {matching.length>limit && <Button size="sm" onClick={()=>setLimit(n=>n+100)}>显示更多（还有 {matching.length-limit} 项）</Button>}
        </Card>
      )}

      {hourlyBusy && <Card><Skeleton rows={3} /></Card>}
      {hourly && (
        <div ref={hourRef}>
          <Card title="累计花费（按小时）" desc={hourly.date}
                actions={<Button size="sm" kind="ghost" icon="close" onClick={() => setHourly(null)}>关闭</Button>}>
            <HourChart result={hourly} names={campaignNames} />
          </Card>
        </div>
      )}

      {(board?.by_store?.length ?? 0) > 1 && (
        <Card title="分店对比" desc="各店本币，不跨币种汇总；点店名只看这家" flush>
          <div className="dsx-table-wrap">
            <table className="dsx-table ads-tbl">
              <thead>
                <tr><th>店铺</th><th className="num">花费</th><th className="num">销售额</th><th className="num">订单</th><th className="num">ACOS</th><th className="num">目标</th><th className="num">CPC</th></tr>
              </thead>
              <tbody>
                {board!.by_store.map(st => {
                  const overT = st.target?.target_acos != null && st.acos != null && st.acos > st.target.target_acos;
                  return (
                    <tr key={st.sid}>
                      <td>
                        <button className="ads-store-link" onClick={() => setStore(st.sid)} title={`只看 ${st.store}`}>
                          <Flag code={[st.marketplace, st.store]} /><span className="rf-ellipsis">{st.store}</span>
                        </button>
                      </td>
                      <td className="num">{fmtMoney(st.spend, st.currency)}</td>
                      <td className="num">{fmtMoney(st.sales, st.currency)}</td>
                      <td className="num">{st.orders ?? "—"}</td>
                      <td className="num"><span className={"ads-acos " + (overT ? "watch" : st.target?.target_acos != null && st.acos != null ? "good" : "")}>{pct(st.acos)}</span></td>
                      <td className="num muted">{st.target?.target_acos != null ? pct(st.target.target_acos, 0) : "—"}</td>
                      <td className="num">{fmtMoney(st.cpc, st.currency)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {drawer && (
        <AdjustDrawer
          payload={{ ...drawer.intent, label: drawer.label, unit: drawer.unit }}
          onClose={() => setDrawer(null)}
          onDone={() => { setDrawer(null); load(true); }}
        />
      )}
    </div>
  );
}
