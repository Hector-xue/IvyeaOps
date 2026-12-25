import { StoreRefresh, useStoreReads } from "./storeData";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { type ProfitResult } from "../../../api/insights";
import { errText } from "../../../lib/errText";
import { FailedStores, StaleBanner, fmtMoney, fmtPct } from "../../../components/insights/ui";
import { Button, Card, EmptyState, Notice, Pill, ProductCell, Segmented, Skeleton } from "../../../components/ds";
import Flag from "../../../components/Flag";

/**
 * 我的店铺 · 利润。
 *
 * 毛利用领星利润报表的口径（它那边按配好的成本、佣金、FBA 费算），这里不重算。
 * **金额永远按店铺自己的币种显示，不跨币种相加** —— 所以顶部是逐店的小卡片，
 * 而不是一个「总利润」。
 */

type Days = "1" | "3" | "7";
type Filter = "all" | "losing";

/** 广告花费占销售额（TACoS）高过毛利率：广告在吃利润。标橙提醒。 */
const eats = (tacos: number | null | undefined, margin: number | null | undefined) =>
  tacos != null && margin != null && tacos > margin;
const EATS_TIP = "广告花费占比高于毛利率：广告在吃利润";

export default function ProfitBoard() {
  const {reads, warehouse} = useStoreReads();
  const [days, setDays] = useState<Days>(() => (localStorage.getItem("ivyea-ops.profit.days") as Days) || "7");
  const [data, setData] = useState<ProfitResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [store, setStore] = useState("");
  const seq = useRef(0);

  const load = useCallback(async (force = false) => {
    const my = ++seq.current;
    setLoading(true);
    setErr("");
    try {
      const d = await reads.fetchProfit({ days: Number(days), force });
      if (my === seq.current) setData(d);
    } catch (e) {
      if (my === seq.current && warehouse) setData(null);
      if (my === seq.current) setErr(errText(e, "读取利润失败"));
    } finally {
      if (my === seq.current) setLoading(false);
    }
  }, [reads, days]);

  useEffect(() => { localStorage.setItem("ivyea-ops.profit.days", days); void load(false); }, [days, load]);

  const [limit, setLimit] = useState(100);
  const rows = useMemo(() => (data?.rows || []).filter((r) =>
    (filter === "all" || (r.profit ?? 0) < 0) && (!store || String(r.sid) === store)), [data, filter, store]);
  const stores = (data?.stores || []).filter((x) => !x.error);
  const failed = (data?.stores || []).filter((x) => x.error);
  const oldest = stores.map((x) => x.synced_at || "").filter(Boolean).sort()[0];

  const selStore = stores.find((x) => String(x.sid) === store);
  return (
    <div className="dsx-stack">
      <div className="ads-toolbar">
        <div className="dsx-toolbar-start">
          {!warehouse && <Segmented<Days> value={days} onChange={setDays} options={[
            { value: "1", label: "昨天" }, { value: "3", label: "近 3 天" }, { value: "7", label: "近 7 天" },
          ]} />}
          {data?.window && <span className="ads-asof">{data.window}</span>}
        </div>
        <div className="dsx-toolbar-end">
          <StoreRefresh><Button icon="regenerate" onClick={() => void load(true)} disabled={loading}>{loading ? "读取中…" : "刷新"}</Button></StoreRefresh>
        </div>
      </div>

      <StaleBanner reason={data?.stale || ""} syncedAt={oldest} fixLink="/store?panel=config" />
      {err && <Notice tone="bad">{err}</Notice>}
      {!!data?.without_asin && <Notice tone="neutral">{data.without_asin} 条记录缺少 ASIN，未计入店铺和 ASIN 汇总，可在 MSKU 结算明细中查看。</Notice>}

      {loading && !data ? <Card><Skeleton rows={4} height={20} /></Card> : data && (
        <>
          {/* 只给有利润记录的店铺出卡片：一排全是 0.00 的卡片只是噪音。金额按各店自己的币种，不跨币种相加。 */}
          {stores.some((x) => (x.asins || 0) > 0) && (
            <div className="pf-stores">
              {stores.filter((x) => (x.asins || 0) > 0).map((x) => {
                const on = store === String(x.sid);
                return (
                  <button key={x.sid} className={"dsx-card pf-store" + (on ? " on" : "")}
                          onClick={() => setStore((cur) => (cur === String(x.sid) ? "" : String(x.sid)))}
                          aria-pressed={on} title={on ? "再点一次看全部店铺" : "只看这家店"}>
                    <span className="pf-store-hd">
                      <Flag code={[x.country as string | undefined, x.marketplace as string | undefined, x.store]} />
                      <span className="pf-store-name">{x.store}</span>
                      {(x.losing || 0) > 0 && <Pill tone="bad">{x.losing} 个亏钱</Pill>}
                    </span>
                    <span className="pf-store-cap">毛利</span>
                    <span className={"pf-store-v dsx-num" + ((x.profit ?? 0) < 0 ? " neg" : "")}>{fmtMoney(x.profit, x.currency)}</span>
                    <span className="pf-store-sub">
                      <span>销售 <b className="dsx-num">{fmtMoney(x.sales, x.currency)}</b></span>
                      <span>毛利率 <b className="dsx-num">{fmtPct(x.margin)}</b></span>
                      <span>TACoS <b className={"dsx-num" + (eats(x.tacos, x.margin) ? " pf-warn" : "")} title={eats(x.tacos, x.margin) ? EATS_TIP : undefined}>{fmtPct(x.tacos)}</b></span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          <Card flush title={selStore ? `${selStore.store} 的 ASIN` : "ASIN 毛利"}
                desc="毛利按领星利润报表的口径（它那边按配好的成本、佣金、FBA 费算），这里不重算"
                actions={
                  <>
                    {store && <Button size="sm" kind="ghost" onClick={() => setStore("")}>看全部店铺</Button>}
                    <Segmented<Filter> size="sm" value={filter} onChange={setFilter} options={[
                      { value: "all", label: "全部", count: data.summary.asins },
                      { value: "losing", label: "在亏钱的", count: data.summary.losing },
                    ]} />
                  </>
                }>
            {rows.length === 0 ? (
              data.summary.asins === 0
                ? <EmptyState icon="wallet" title={warehouse?"暂无带 ASIN 的结算记录":"这段时间领星没有返回利润数据"} desc={warehouse?"可展开结算明细核对 MSKU 和报表日期。":"利润报表要在领星里配好商品成本才有数。"} />
                : <EmptyState compact icon="step-ok" title={filter === "losing" ? "没有亏钱的 ASIN" : "没有符合条件的 ASIN"} />
            ) : (
              <div className="dsx-table-wrap">
                <table className="dsx-table">
                  <thead>
                    <tr>
                      <th>ASIN</th><th>店铺</th>
                      <th className="num">销售额</th><th className="num">广告花费</th>
                      <th className="num">毛利</th><th className="num">毛利率</th>
                      <th className="num" title="广告花费 ÷ 总销售额">TACoS</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.slice(0, limit).map((r) => (
                      <tr key={`${r.sid}:${r.asin}`}>
                        <td><ProductCell title={r.asin} to={`/asin/${encodeURIComponent(r.asin)}`} size={32} /></td>
                        <td className="muted pf-location">{r.store}</td>
                        <td className="num">{fmtMoney(r.sales, r.currency)}</td>
                        <td className="num">{fmtMoney(r.ads_cost, r.currency)}</td>
                        <td className={"num" + ((r.profit ?? 0) < 0 ? " neg" : "")}><b>{fmtMoney(r.profit, r.currency)}</b></td>
                        <td className={"num" + ((r.margin ?? 0) < 0 ? " neg" : "")}>{fmtPct(r.margin)}</td>
                        <td className={"num" + (eats(r.tacos, r.margin) ? " pf-warn" : "")} title={eats(r.tacos, r.margin) ? EATS_TIP : undefined}>{fmtPct(r.tacos)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {rows.length > limit && <div className="dsx-table-foot"><Button size="sm" onClick={()=>setLimit(n=>n+100)}>显示更多（已显示 {limit} / {rows.length}）</Button></div>}
              </div>
            )}
          </Card>
          <FailedStores stores={failed} />
        </>
      )}
    </div>
  );
}
