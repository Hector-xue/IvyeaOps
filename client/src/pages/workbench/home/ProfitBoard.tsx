import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchProfit, type ProfitResult } from "../../../api/insights";
import { errText } from "../../../lib/errText";
import { AsinLink, Chips, FailedStores, StaleBanner, fmtMoney, fmtPct } from "../../../components/insights/ui";

/**
 * 我的店铺 · 利润。
 *
 * 毛利用领星利润报表的口径（它那边按配好的成本、佣金、FBA 费算），这里不重算。
 * **金额永远按店铺自己的币种显示，不跨币种相加** —— 所以顶部是逐店的小卡片，
 * 而不是一个「总利润」。
 */

type Days = "1" | "3" | "7";
type Filter = "all" | "losing";

export default function ProfitBoard() {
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
      const d = await fetchProfit({ days: Number(days), force });
      if (my === seq.current) setData(d);
    } catch (e) {
      if (my === seq.current) setErr(errText(e, "读取利润失败"));
    } finally {
      if (my === seq.current) setLoading(false);
    }
  }, [days]);

  useEffect(() => { localStorage.setItem("ivyea-ops.profit.days", days); void load(false); }, [days, load]);

  const rows = useMemo(() => (data?.rows || []).filter((r) =>
    (filter === "all" || (r.profit ?? 0) < 0) && (!store || String(r.sid) === store)), [data, filter, store]);
  const stores = (data?.stores || []).filter((x) => !x.error);
  const failed = (data?.stores || []).filter((x) => x.error);
  const oldest = stores.map((x) => x.synced_at || "").filter(Boolean).sort()[0];

  return (
    <div className="ov-board">
      <div className="ov-toolbar">
        <Chips<Days> value={days} onChange={setDays} options={[
          { value: "1", label: "昨天" }, { value: "3", label: "近 3 天" }, { value: "7", label: "近 7 天" },
        ]} />
        <span className="ov-spacer" />
        {data?.window && <span className="ov-muted">{data.window}</span>}
        <button className="cp-btn" onClick={() => void load(true)} disabled={loading}>{loading ? "读取中…" : "刷新"}</button>
      </div>

      <StaleBanner reason={data?.stale || ""} syncedAt={oldest} fixLink="/store?panel=config" />
      {err && <div className="ov-error">{err}</div>}

      {loading && !data ? (
        <div className="ov-skel">{[0, 1, 2].map((i) => <div key={i} className="skeleton line lg" />)}</div>
      ) : data && (
        <>
          {/* 只给有利润记录的店铺出卡片：一排全是 0.00 的卡片只是噪音。 */}
          {stores.some((x) => (x.asins || 0) > 0) && (
            <div className="ov-store-cards">
              {stores.filter((x) => (x.asins || 0) > 0).map((x) => (
                <button key={x.sid} className={"ov-store-card" + (store === String(x.sid) ? " active" : "")}
                        onClick={() => setStore((cur) => (cur === String(x.sid) ? "" : String(x.sid)))}>
                  <div className="ov-store-card-name">{x.store}</div>
                  <div className={"ov-store-card-v" + ((x.profit ?? 0) < 0 ? " neg" : "")}>{fmtMoney(x.profit as number, x.currency)}</div>
                  <div className="ov-store-card-sub">
                    销售 {fmtMoney(x.sales as number, x.currency)} · 毛利率 {fmtPct(x.margin)} · TACoS {fmtPct(x.tacos)}
                  </div>
                  {(x.losing || 0) > 0 && <div className="ov-store-card-warn">{x.losing} 个 ASIN 在亏钱</div>}
                </button>
              ))}
            </div>
          )}

          <div className="ov-filters">
            <Chips<Filter> value={filter} onChange={setFilter} options={[
              { value: "all", label: "全部 ASIN", count: data.summary.asins },
              { value: "losing", label: "在亏钱的", count: data.summary.losing },
            ]} />
            {store && <button className="ov-link-btn" onClick={() => setStore("")}>看全部店铺</button>}
          </div>

          {rows.length === 0 ? (
            <div className="ov-empty">
              {data.summary.asins === 0
                ? "这段时间领星没有返回利润数据。利润报表要在领星里配好商品成本才有数。"
                : "没有符合条件的 ASIN。"}
            </div>
          ) : (
            <div className="ov-table-wrap">
              <table className="ov-table">
                <thead>
                  <tr>
                    <th>ASIN</th><th>店铺</th>
                    <th className="num">销售额</th><th className="num">广告花费</th>
                    <th className="num">毛利</th><th className="num">毛利率</th>
                    <th className="num" title="广告花费 ÷ 总销售额">TACoS</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.slice(0, 500).map((r) => (
                    <tr key={`${r.sid}:${r.asin}`}>
                      <td><AsinLink asin={r.asin} /></td>
                      <td>{r.store}</td>
                      <td className="num">{fmtMoney(r.sales, r.currency)}</td>
                      <td className="num">{fmtMoney(r.ads_cost, r.currency)}</td>
                      <td className={"num" + ((r.profit ?? 0) < 0 ? " ov-neg" : "")}>{fmtMoney(r.profit, r.currency)}</td>
                      <td className="num">{fmtPct(r.margin)}</td>
                      <td className="num">{fmtPct(r.tacos)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <FailedStores stores={failed} />
        </>
      )}
    </div>
  );
}
