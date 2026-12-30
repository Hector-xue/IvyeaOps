import { ReportNotice } from "./ReportWarnings";
import { StoreRefresh, useStoreReads } from "./storeData";
import { WARN_KEY, inventoryWarningDays } from "./inventoryPreferences";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { type InventoryResult, type InventoryRow, type InventoryStatus } from "../../../api/insights";
import { errText } from "../../../lib/errText";
import { FailedStores, StaleBanner, fmtMoney, fmtNum, fmtWhen } from "../../../components/insights/ui";
import { labels } from "./storeMetrics";
import "./stock-detail.css";
import Icon from "../../../components/Icon";
import { Button, Card, EmptyState, FilterTiles, Meter, Notice, Pill, ProductCell, Select, Skeleton } from "../../../components/ds";

/**
 * 我的店铺 · 库存。
 *
 * 一句话：**哪些 SKU 快断了、该补多少、哪些压着在交仓储费。**
 * 补货量是估算（日均 = 可售 ÷ 亚马逊给的可售天数），表头悬浮提示里写明算法；
 * 推不出日均的 SKU 不给建议，宁缺毋滥。
 */

type Filter = "all" | InventoryStatus | "restock";

const STATUS_ZH: Record<InventoryStatus, string> = { unknown:"待核实",dormant:"无库存记录",inbound:"在途待补",reserved:"预留占用",transfer:"待调拨",unsellable:"不可售",out: "断货", low: "快断货", excess: "冗余", ok: "正常" };
const TARGET_KEY = "ivyea-ops.inventory.target-days";

function readInt(key: string, dflt: number): number {
  const v = Number(localStorage.getItem(key));
  return Number.isFinite(v) && v > 0 ? v : dflt;
}

function stockTotal(rows: InventoryRow[], key: "fulfillable" | "inbound") {
  if (!rows.length) return null;
  let total = 0;
  for (const row of rows) {
    const value = row[key];
    if (value == null || !Number.isFinite(value)) return null;
    total += value;
  }
  return total;
}

export default function InventoryBoard() {
  const {reads, warehouse} = useStoreReads();
  const [data, setData] = useState<InventoryResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [store, setStore] = useState<string>("");
  const [q, setQ] = useState(() => new URLSearchParams(window.location.search).get("q") || "");
  const [showDormant, setShowDormant] = useState(false);
  const [targetDays, setTargetDays] = useState(() => readInt(TARGET_KEY, 60));
  const [warnDays, setWarnDays] = useState(inventoryWarningDays);
  const seq = useRef(0);

  // 事件驱动 + 序号防串：参数连改几次时，只认最后一次请求的结果。
  const load = useCallback(async (force = false) => {
    const my = ++seq.current;
    setLoading(true);
    setErr("");
    try {
      const d = await reads.fetchInventory({ targetDays, warnDays, force });
      if (my === seq.current) setData(d);
    } catch (e) {
      if (my === seq.current) setData(null);
      if (my === seq.current) setErr(errText(e, "读取库存失败"));
    } finally {
      if (my === seq.current) setLoading(false);
    }
  }, [reads, targetDays, warnDays]);

  useEffect(() => { void load(false); }, [load]);

  const commitDays = (kind: "target" | "warn", raw: string) => {
    const n = Math.round(Number(raw));
    if (!Number.isFinite(n) || n <= 0) return;
    if (kind === "target") { setTargetDays(n); localStorage.setItem(TARGET_KEY, String(n)); }
    else { setWarnDays(n); localStorage.setItem(WARN_KEY, String(n)); }
  };

  const [limit, setLimit] = useState(100);
  const rows = useMemo(() => {
    const all = data?.rows || [];
    const needle = q.trim().toLowerCase();
    return all.filter((r) => {
      if (r.dormant && !showDormant && !needle) return false;
      if (store && String(r.sid) !== store) return false;
      if (filter === "restock" ? !r.restock : filter !== "all" && r.status !== filter) return false;
      if (needle && ![r.asin,r.msku,r.name,r.store,r.detail?.fnsku,r.detail?.sku,r.detail?.warehouse].join(" ").toLowerCase().includes(needle)) return false;
      return true;
    });
  }, [data, filter, store, q, showDormant]);

  const s = data?.summary;
  const partial = data?.quality === "partial" || data?.rows.some(r => r.status === "unknown");
  const stores = (data?.stores || []).filter((x) => !x.error);
  const failedStores = (data?.stores || []).filter((x) => x.error);

  const storage = stores.filter((x) => x.storage_next_month != null);
  return (
    <div className="dsx-stack">
      <div className="ads-toolbar">
        <div className="dsx-toolbar-start inv-params">
          <label title="建议补货量 = 日均销量 × 这么多天 − (可售 + 在途)">
            补到能撑
            <input className="dsx-input" disabled={warehouse?.historyOnly} type="number" min={7} max={365} defaultValue={targetDays}
                   onBlur={(e) => commitDays("target", e.target.value)}
                   onKeyDown={(e) => e.key === "Enter" && commitDays("target", (e.target as HTMLInputElement).value)} />
            天
          </label>
          <span className="dsx-vsep" />
          <label title="可撑天数低于这个值标为「快断货」">
            低于
            <input className="dsx-input" disabled={warehouse?.historyOnly} type="number" min={1} max={180} defaultValue={warnDays}
                   onBlur={(e) => commitDays("warn", e.target.value)}
                   onKeyDown={(e) => e.key === "Enter" && commitDays("warn", (e.target as HTMLInputElement).value)} />
            天预警
          </label>
        </div>
        <div className="dsx-toolbar-end">
          {data?.synced_at && !data.stale && <span className="ads-asof">更新于 {fmtWhen(data.synced_at)}</span>}
          <StoreRefresh scope="fba"><Button icon="regenerate" onClick={() => void load(true)} disabled={loading}>{loading ? "读取中…" : "刷新"}</Button></StoreRefresh>
        </div>
      </div>

      <StaleBanner reason={data?.stale || ""} syncedAt={data?.synced_at} fixLink={warehouse ? undefined : "/store?panel=config"} />
      {err && <Notice tone="bad">{err}</Notice>}
      {partial && <ReportNotice state={["inventory", data?.note]}>库存数据不完整。{data?.note || "缺项显示为 —，断货及补货统计仅含能核实的记录。"}</ReportNotice>}

      {loading && !data ? <Card><Skeleton rows={4} height={20} /></Card> :
        warehouse && data && !data.synced_at ? <Card><EmptyState icon="store" title="本机暂无 FBA 库存报表"
          desc={warehouse.historyOnly?"可展开 Listing 查看已有商品。":"可查看上方读取进度，或展开 Listing 查看已有商品。"}/></Card> : data && (
        <>
          <FilterTiles<Filter> value={filter} onChange={(v) => setFilter(v === filter ? "all" : v)} items={[
            { key: "all", label: warehouse?"有库存记录":"在售 SKU", value: fmtNum(s?.skus) },
            { key: "out", label: "断货", value: fmtNum(s?.out), tone: s?.out ? "bad" : undefined },
            { key: "low", label: "快断货", value: fmtNum(s?.low), tone: s?.low ? "warn" : undefined, hint: `可撑天数低于 ${data.params.warn_days} 天` },
            { key: "excess", label: "冗余 / 长库龄", value: fmtNum(s?.excess), tone: s?.excess ? "warn" : undefined },
            { key: "restock", label: "建议补货", value: fmtNum(s?.restock_skus), hint: `按补到能撑 ${data.params.target_days} 天估算`, tone: s?.restock_skus ? "brand" : undefined },
          ]} />

          <Card flush title={FILTER_TITLE[filter]}
                desc={storage.length > 0
                  ? <>下月预估仓储费：{storage.map((x, i) => <span key={x.sid}>{i > 0 && "，"}{x.store} <b className="dsx-num">{fmtMoney(x.storage_next_month as number, x.currency)}</b></span>)}</>
                  : warehouse ? "按仓库和 MSKU 查看。日均销量按历史供货天数估算，补货量已扣除在途。" : `补货量是估算：日均 = 可售 ÷ 亚马逊给的可售天数；推不出日均的不给建议`}
                actions={
                  <>
                    <Select<Filter> value={filter} onChange={v=>{setFilter(v);if(v==="dormant")setShowDormant(true)}}
                      options={(Object.keys(FILTER_TITLE) as Filter[]).map(value=>({value,label:FILTER_TITLE[value]}))}/>
                    {stores.length > 1 && (
                      <Select<string> icon="store" value={store} onChange={setStore}
                        options={[{ value: "", label: warehouse?"全部仓库 / 店铺":"全部店铺" }, ...stores.map((x) => ({ value: String(x.sid), label: x.store }))]} />
                    )}
                    <span className="dsx-search">
                      <Icon name="search" size={14} />
                      <input className="dsx-input" placeholder="ASIN / SKU / 品名" value={q} onChange={(e) => setQ(e.target.value)} />
                    </span>
                  </>
                }>
            <div className="stock-count">
              <span>匹配 <b>{fmtNum(rows.length)}</b> / {fmtNum(data.rows.length)} 条</span>
              <span>可售 <b>{fmtNum(stockTotal(rows, "fulfillable"))}</b></span>
              <span>在途 <b>{fmtNum(stockTotal(rows, "inbound"))}</b></span>
              {!!s?.dormant && !q.trim() && <label><input type="checkbox" checked={showDormant} onChange={e=>setShowDormant(e.target.checked)}/> 含休眠 SKU（{s.dormant}）</label>}
            </div>
            {rows.length === 0 ? (
              partial ? <EmptyState compact icon="package" title="没有可核实的匹配库存，请核对同步状态和筛选范围" /> :
              (s?.skus || 0) === 0
                ? <EmptyState icon="package" title="没有在售库存" desc="领星里没有 FBA 库存记录，或者这些 SKU 都已经清空。" />
                : <EmptyState compact icon="step-ok" title={filter === "all" ? "没有符合条件的 SKU" : `没有「${FILTER_TITLE[filter]}」的 SKU`} />
            ) : (
              <div className="dsx-table-wrap">
                <table className="dsx-table inv-tbl">
                  <thead>
                    <tr>
                      <th>商品</th>
                      <th className="num">可售</th>
                      <th className="num">在途</th>
                      <th className="num" title="可售 ÷ 亚马逊给的历史可售天数">日均</th>
                      <th title="(可售 + 在途) ÷ 日均">可撑天数</th>
                      <th className="num" title={`日均 × ${data.params.target_days} 天 − (可售 + 在途)，估算`}>建议补货</th>
                      <th>状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.slice(0, limit).map((r,i) => <InvRow offline={warehouse?.historyOnly} key={`${r.sid}:${r.msku}:${i}`} r={r} target={data.params.target_days} />)}
                  </tbody>
                </table>
              </div>
            )}
            {((s?.dormant || 0) > 0 || rows.length > limit) && (
              <div className="dsx-table-foot">
                {rows.length > limit && <Button size="sm" onClick={()=>setLimit(n=>n+100)}>显示更多（已显示 {limit} / {rows.length}）</Button>}
                {(s?.dormant || 0) > 0 && (
                  <Button size="sm" kind="ghost" onClick={() => setShowDormant((v) => !v)}>
                    {showDormant ? "隐藏" : "显示"} {s?.dormant} 个无库存及供货记录的 SKU
                  </Button>
                )}
              </div>
            )}
          </Card>
          <FailedStores stores={failedStores} />
        </>
      )}
    </div>
  );
}

const FILTER_TITLE: Record<Filter, string> = { all: "全部 SKU", unknown:"待核实", dormant:"无库存记录",inbound:"在途待补",reserved:"预留占用",transfer:"待调拨",unsellable:"不可售",out: "断货", low: "快断货", excess: "冗余 / 长库龄", ok: "正常", restock: "需要补货" };
const STATUS_TONE: Record<InventoryStatus, "bad" | "warn" | "good" | "neutral"> = { unknown:"warn",dormant:"neutral",inbound:"warn",reserved:"warn",transfer:"warn",unsellable:"bad",out: "bad", low: "warn", excess: "warn", ok: "good" };

/** 亚马逊库存健康报告里的「建议操作」原样是英文；认得的翻成中文，不认得的原样给。 */
const ACTION_ZH: [RegExp, string][] = [
  [/no action/i, "无需处理"],
  [/removal/i, "建议移除"],
  [/liquidat/i, "建议清算"],
  [/(reduce|lower).*price|price.*(reduce|lower)/i, "建议降价"],
  [/promotion|deal|coupon|outlet/i, "建议做促销"],
  [/restock|replenish|send inventory/i, "建议补货"],
  [/fix.*listing|listing.*(issue|fix)/i, "修复 Listing"],
];
function actionZh(a: string): string {
  for (const [re, zh] of ACTION_ZH) if (re.test(a)) return zh;
  return a;
}

function InvRow({ r, target, offline }: { offline?:boolean; r: InventoryRow; target: number }) {
  const cover = r.cover_days;
  const [open,setOpen]=useState(false);
  return (<>
    <tr className={r.dormant ? "inv-dim" : undefined}>
      <td><button type="button" className="stock-more" aria-expanded={open} onClick={()=>setOpen(!open)}>{open?"收起":"库存明细"}</button><ProductCell to={offline?null:undefined} image={r.image} title={r.name || r.msku} asin={r.asin} sub={`${r.msku} · ${r.store}`} /></td>
      <td className={"num" + (r.fulfillable === 0 ? " inv-zero" : "")}>{fmtNum(r.fulfillable)}</td>
      <td className="num">{r.inbound != null ? fmtNum(r.inbound) : <span className="muted">—</span>}</td>
      <td className="num">{fmtNum(r.daily_sales, 1)}</td>
      <td className="inv-cover">
        {cover != null
          ? <Meter value={cover / Math.max(target, 1)} tone={r.status === "out" ? "bad" : r.status === "low" ? "warn" : "brand"} label={`${fmtNum(cover)} 天`} />
          : <span className="muted">—</span>}
      </td>
      <td className="num">{r.restock ? <b className="inv-restock">{fmtNum(r.restock)}</b> : r.restock === 0 ? <span className="muted">够用</span> : "—"}</td>
      <td>
        <div className="inv-status">
          <Pill tone={STATUS_TONE[r.status]} dot>{STATUS_ZH[r.status]}</Pill>
          {r.status !== "unknown" && r.recommended_action && <span className="inv-action" title={"亚马逊的建议：" + r.recommended_action}>{actionZh(r.recommended_action)}</span>}
        </div>
      </td>
    </tr>
    {open && <tr><td colSpan={7}><StockDetail row={r}/></td></tr>}
  </>);
}

function StockDetail({row:r}:{row:InventoryRow}){
  const values:Record<string,number|string|null|undefined>={
    pending_transfer:r.pending_transfer,reserved:r.reserved,unsellable:r.unsellable,days:r.days_of_supply,excess:r.detail?null:r.excess,health:r.health,
    ...r.detail,
  };
  const names:Record<string,string>={...labels,health:"库况",excess:"冗余数量",age_181_365:"181–365 天"};
  if(!r.detail){
    values.age_181_365=r.age_181_365;
    values.age_365=r.age_365_plus;
  }
  const groups=[
    ["货品信息","warehouse","sku","fnsku","warning","health","days"],
    ["FBA 库存","pending_transfer","total_stock","usable","reserved","unsellable","excess","merchant"],
    ["FBA 出入库","planned","marked","receiving","pending_transfer","transferring","shipping","investigating"],
    ["库龄分布 · 件","age_0","age_31","age_61","age_91","age_181","age_271","age_331","age_181_365","age_365"],
    ["AWD 海外仓","awd_stock","awd_available","awd_shipping","awd_marked","awd_inbound","awd_to_fba","awd_fba_marked","awd_total"],
  ];
  return <div className="stock-breakdown">{groups.map(([title,...keys])=>{
    const present=keys.filter(k=>values[k]!=null && values[k]!=="");
    return present.length>0 && <section key={title}><b>{title}</b>{present.map(k=>{
      const v=values[k];
      return <span key={k}>{names[k]} <strong>{typeof v==="number"?fmtNum(v):v}</strong></span>;
    })}</section>;
  })}</div>;
}
