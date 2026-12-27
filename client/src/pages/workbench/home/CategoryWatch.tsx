import { useEffect, useRef, useState } from "react";
import { fetchCategory, fetchCategoryCached, type CategoryResult } from "../../../api/home";
import type { MarketPanel } from "../../../api/dataSources";
import { amazonAsinImage, amazonDp, currencyOf } from "../../../lib/marketplaces";
import { dataSourceMeta, type DataSourceId } from "../../../lib/dataSource";
import Icon from "../../../components/Icon";
import { Button, Card, EmptyState, Notice, Pill, ProductCell, Segmented, Skeleton } from "../../../components/ds";

const STORAGE_CAT = "ivyea-ops-home-category-q";

function fmtVol(v: number | null | undefined): string {
  if (v == null) return "—";
  if (v >= 1_000_000) return (v / 1_000_000).toFixed(1) + "M";
  if (v >= 1_000) return (v / 1_000).toFixed(1) + "K";
  return String(Math.round(v));
}


type Status = "idle" | "loading" | "ok" | "err";

type Mode = "category" | "keyword";

export default function CategoryWatch({ marketplace, dataSource, snapshot }: {
  marketplace: string; dataSource: DataSourceId;
  snapshot?: {result: CategoryResult | null; ts: number | null; loading: boolean;exact:boolean;panel?:MarketPanel};
}) {
  const [mode, setMode] = useState<Mode>(() => (localStorage.getItem(STORAGE_CAT + "-mode") as Mode) || "category");
  const [input, setInput] = useState(() => localStorage.getItem(STORAGE_CAT) || "");
  const [requestState, setStatus] = useState<Status>("idle");
  const [queried, setResult] = useState<CategoryResult | null>(null);
  const [queriedTs, setCachedTs] = useState<number | null>(null);
  const result = snapshot ? snapshot.result : queried;
  const cachedTs = snapshot ? snapshot.ts : queriedTs;
  const status = snapshot ? result ? "ok" : snapshot.loading ? "loading" : "idle" : requestState;
  const currency = currencyOf(marketplace);
  const fmtPrice = (v: number | null | undefined) => v == null ? "—" :
    v.toLocaleString("zh-CN", {style: "currency", currency, currencyDisplay: "narrowSymbol"});
  const [errMsg, setErrMsg] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const sourceName = dataSourceMeta(dataSource).name;

  // Live analysis (spends the selected provider quota) — explicit only.
  const run = async (q: string) => {
    const query = q.trim();
    if (!query) return;
    setStatus("loading");
    setErrMsg("");
    try {
      const res = await fetchCategory(query, marketplace, mode, dataSource);
      setResult(res);
      setCachedTs(Date.now());
      setStatus(res.error ? "err" : "ok");
      if (res.error) setErrMsg(res.error);
      localStorage.setItem(STORAGE_CAT, query);
    } catch (e: any) {
      setStatus("err");
      setErrMsg(e?.message || "请求失败");
    }
  };

  // Cache-first: cache is isolated by provider and costs no provider quota.
  const loadCache = async (q: string) => {
    const query = q.trim();
    if (!query) { setStatus("idle"); setResult(null); return; }
    try {
      const { cached, ts } = await fetchCategoryCached(query, marketplace, mode, dataSource);
      if (cached) {
        setResult(cached);
        setCachedTs(ts);
        setStatus("ok");
      } else {
        setStatus("idle");
        setResult(null);
      }
    } catch { /* ignore */ }
  };

  const supplied = !!snapshot;
  useEffect(() => { if (!supplied) localStorage.setItem(STORAGE_CAT + "-mode", mode); }, [mode, supplied]);
  useEffect(() => { if (!supplied) loadCache(input); /* eslint-disable-next-line */ }, [marketplace, mode, dataSource, supplied]);

  const maxBand = result ? Math.max(1, ...result.bands.map(b => b.count)) : 1;
  const changes = result?.changes;
  const hasChanges = !!changes && (changes.new_entrants.length > 0 || changes.movers.length > 0);

  const coverage=snapshot?.panel?.coverage;
  const related=snapshot?.panel?.related;
  const desc = supplied
    ? (snapshot.exact ? "标题精准匹配，按同类父体近 30 天销量排序。" : "名次取卖家精灵展示的小类 BSR，保留并列和缺号。")
       +"份额按榜内销量计算，价格取展示子体（"+currency+"）。"
    : mode === "category"
    ? `按已返回商品展示类目样本。推荐用这个品类的真实 ASIN 反查（自动定位所属类目）或粘贴 nodeId；类目词匹配 ${sourceName} 可能有偏差`
    : "这个关键词在亚马逊的真实搜索结果排行：所见即所得，但含广告位与周边配件，天然偏杂";
  return (
    <Card title="类目快照" desc={desc}
      actions={!supplied && (
        <>
          <Segmented<Mode> value={mode} onChange={(m) => status !== "loading" && setMode(m)} options={[
            { value: "category", label: "类目榜" }, { value: "keyword", label: "搜索排行" },
          ]} />
          <span className="dsx-search cw-search">
            <Icon name="search" size={14} />
            <input ref={inputRef} className="dsx-input" value={input} onChange={e => setInput(e.target.value)}
                   onKeyDown={e => e.key === "Enter" && run(input)}
                   placeholder={mode === "category" ? "ASIN（推荐）/ nodeId / 类目词" : "关键词"} />
          </span>
          <Button kind="primary" onClick={() => run(input)} disabled={status === "loading" || !input.trim()}
                  title={`实时分析（消耗 ${sourceName} 调用）`}>
            {status === "loading" ? "分析中…" : (result && status === "ok" ? "刷新" : "分析")}
          </Button>
        </>
      )}>
      {supplied && status === "idle" && <EmptyState compact title={snapshot.exact?"暂无同类精准匹配商品":"暂无可核实的细类榜单"} desc="请核对上方的细类和取数提示。"/>}
      {!supplied && status === "idle" && (
        <EmptyState compact icon="market" title={mode === "category" ? "输入一个 ASIN，看它所在类目的榜单" : "输入一个关键词，看它的搜索排行"}
          desc="出价格带分布、榜单异动和 TOP 榜。每次分析会消耗一次数据源调用，结果会缓存下来。" />
      )}

      {status === "loading" && !result && <Skeleton rows={5} />}
      {status === "err" && <Notice tone="bad">{errMsg || "分析失败"}</Notice>}

      {status === "ok" && result && (
        <div className="cw">
          <div className="cw-resolved">
            {supplied ? (
              <><b>{result.query}</b><Pill>{snapshot.exact?"精准匹配":"小类 BSR"}</Pill>
                <span>{result.category_name} · {result.node_id}</span></>
            ) : result.mode === "category" ? (
              <>
                <span>解析到类目 <b>{result.category_name || "（未知）"}</b></span>
                {result.node_id && <span className="dsx-num">node {result.node_id}</span>}
                <Pill>{result.source === "asin" ? "ASIN 反查" : result.source === "nodeId" ? "nodeId" : "类目词匹配"}</Pill>
              </>
            ) : (
              <span>关键词「<b>{result.query}</b>」的真实搜索排行</span>
            )}
            <span>{sourceName} · {result.top.length} 条样本</span>
            {cachedTs && (
              <span className="cw-ts">数据 {new Date(cachedTs).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}</span>
            )}
          </div>
          {coverage && <div className="cw-coverage">
            已读 {coverage.pages} 页 · {coverage.scanned.toLocaleString()} / {coverage.available.toLocaleString()} 条
            {coverage.positions!=null && <> · 核实前 100 名中的 {coverage.positions} 个名次</>}
            {!!coverage.missing?.length && <details><summary>样本未覆盖 {coverage.missing.length} 个名次</summary>
              <span>{coverage.missing.map(n=>"#"+n).join("、")}</span></details>}
            {coverage.changing && <> · 翻页期间总数有变化</>}
          </div>}
          {result.mode === "category" && result.source === "name" && (
            <Notice tone="warn">类目词匹配 {sourceName} 可能有偏差：如果上面的类目名不对，用这个品类的真实 ASIN 反查，或者直接粘贴正确的 nodeId。</Notice>
          )}

          <div className="cw-stats">
            <div><span>{supplied ? "在榜父体" : "在榜产品"}</span><b className="dsx-num">{result.summary?.count ?? "—"}</b></div>
            <div><span>平均价</span><b className="dsx-num">{fmtPrice(result.summary?.avg_price)}</b></div>
            <div><span>{result.summary_kind === "keyword_purchases" ? "关键词月购买" : "合计月销"}</span><b className="dsx-num">{fmtVol(result.summary?.total_sales)}</b></div>
            {supplied ? <div><span>前三销量份额</span><b className="dsx-num">
              {result.summary?.total_sales && (snapshot.exact ? result.top.length>=3 : [1,2,3].every(i=>result.top.some(r=>r.rank===i))) ?
                (result.top.filter(p=>p.rank<=3).reduce((s,p)=>s+(p.est_sales||0),0)/result.summary.total_sales*100).toFixed(1)+"%" : "—"}
            </b></div> :
              <div><span>节点</span><b className="dsx-num cw-node">{result.node_id || "—"}</b></div>}
          </div>

          <div className="dsx-grid c2">
            {result.bands.length > 0 && (
              <div className="cw-panel">
                <div className="cw-panel-hd">价格带分布</div>
                <ul className="cw-bands">
                  {result.bands.map((b, i) => (
                    <li key={i}>
                      <span className="cw-band-label dsx-num">{supplied && currency!=="USD" ? b.label.replaceAll("$","") : b.label}</span>
                      <span className="cw-band-bar"><i style={{ width: `${(b.count / maxBand) * 100}%` }} /></span>
                      <span className="cw-band-v"><b className="dsx-num">{b.count}</b> 款 · <span className="dsx-num">{fmtVol(b.sales)}</span> 销</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div className="cw-panel">
              <div className="cw-panel-hd">榜单异动</div>
              {hasChanges ? (
                <ul className="cw-moves">
                  {changes!.new_entrants.map(a => (
                    <li key={"n" + a}><Pill tone="brand">新上榜</Pill><span className="dsx-num">{a}</span></li>
                  ))}
                  {changes!.movers.map(m => {
                    const climbed = m.diff < 0; // 名次数字变小 = 往上爬
                    return (
                      <li key={"m" + m.asin}>
                        <Pill tone={climbed ? "good" : "neutral"}>{climbed ? "上升" : "下降"}</Pill>
                        <span className="dsx-num">{m.asin}</span>
                        <span className="cw-rank dsx-num">#{m.from} → #{m.to}</span>
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <div className="cw-none">{changes?.has_baseline ? "榜单稳定，没有显著的排名变化。" : supplied ? "有两天的样本后，显示新上榜和排名变化。" : "这是第一次分析，下次再看就能看到变化。"}</div>
              )}
            </div>
          </div>

          {related && related.length>0 && <details className="cw-related">
            <summary>配件及其他类目 · {related.length} 个父体，已从统计中排除</summary>
            {related.map(p=><div key={p.parent_asin}>
              <a href={amazonDp(p.asin,marketplace)} rel="noreferrer" target="_blank">{p.title || p.asin}</a>
              <span>{p.reason && p.reason+" · "}{p.category_name || "归属待核实"}{p.bsr ? " #"+p.bsr : ""} · {p.asin}</span>
            </div>)}
          </details>}
          <div className="cw-top">
            <div className="cw-panel-hd">{supplied ? (snapshot.exact?"关键词销量榜":"细类排行榜") : "TOP 榜"}<span>{supplied?"共":"前"} {result.top.length}</span></div>
            <div className="dsx-table-wrap">
              <table className={"dsx-table cw-tbl"+(supplied?" cw-verified":"")}>
                <thead><tr><th className="num">{supplied && !snapshot.exact?"BSR":"#"}</th><th>产品</th><th className="num">价格</th><th className="num">{supplied ? "父体销售额" : "BSR"}</th><th className="num">月销</th>{supplied&&<th className="num">销量份额</th>}<th className="num">评分</th><th className="num">评论</th></tr></thead>
                <tbody>
                  {result.top.map(p => (
                    <tr key={p.parent_asin || p.asin || p.rank}>
                      <td className="num cw-rk">{p.rank}</td>
                      <td>
                        <ProductCell image={p.image || amazonAsinImage(p.asin)} title={p.title || p.asin} asin={p.asin} marketplace={marketplace} size={34}
                                     sub={<>{p.parent_asin && <span>父 ASIN {p.parent_asin} · </span>}{p.brand}{p.brand ? " · " : ""}<a href={amazonDp(p.asin, marketplace)} target="_blank" rel="noreferrer" className="cw-amz">亚马逊</a></>} />
                      </td>
                      <td className="num" data-label="价格">{fmtPrice(p.price)}</td>
                      <td className="num" data-label={supplied?"父体销售额":"BSR"}>{supplied ? fmtPrice(p.revenue) : p.bsr != null ? "#" + fmtVol(p.bsr) : "—"}</td>
                      <td className="num" data-label="月销">{fmtVol(p.est_sales)}</td>
                      {supplied && <td className="num" data-label="销量份额">{p.share==null?"—":p.share>0&&p.share<.01?"<0.01%":p.share.toFixed(2)+"%"}</td>}
                      <td className="num" data-label="评分">{p.rating != null ? p.rating.toFixed(1) : "—"}</td>
                      <td className="num" data-label="评论">{fmtVol(p.review_count)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </Card>
  );
}
