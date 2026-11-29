import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { fetchAsinDetail, type AsinDetail as Detail, type AsinHistoryPoint } from "../../api/insights";
import { addWatch, pulseAsin } from "../../api/home";
import { errText } from "../../lib/errText";
import { amazonDp } from "../../lib/marketplaces";
import { useAuth } from "../../App";
import TrendChart, { type TrendSeries } from "./home/TrendChart";
import { Chips, Kpi, fmtMoney, fmtNum, fmtPct, fmtWhen } from "../../components/insights/ui";

/**
 * ASIN 详情：同一个 ASIN 散在各板块的东西收到一页。
 *
 * 打开时**只读已有的存储**（后端 /api/asin/:asin 不发起任何外部调用），不替用户烧
 * Sorftime / 领星的配额。要最新行情点「刷新行情」，走的是市场看板里同一条按需拉取。
 */

type Metric = "est_sales" | "bsr" | "price" | "review_count";
const METRIC_LABEL: Record<string, string> = {
  price: "价格", bsr: "大类排名", est_sales: "预估月销", rating: "评分", review_count: "评论数", inventory: "库存",
};
const TOOL_LABEL: Record<string, string> = { keyword: "关键词竞争", competitor: "竞品反查", traffic: "流量异动诊断" };
const LISTING_STATUS: Record<string, string> = {
  created: "已创建", scraped: "已采集", analyzed: "已分析", copywritten: "文案已出", imaged: "套图已出", delivered: "已交付",
};

function day(ts: number): string {
  const d = new Date(ts > 1e12 ? ts : ts * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/** 同一天多次快照只取最后一次，图上一天一个点。 */
function dailySeries(history: AsinHistoryPoint[], key: Metric) {
  const byDay = new Map<string, number>();
  for (const h of history) {
    const v = h[key];
    if (v == null) continue;
    byDay.set(day(h.ts), v);
  }
  return [...byDay.entries()].map(([d, value]) => ({ day: d, value }));
}

function fmtMetric(metric: string, v: number): string {
  if (metric === "price") return `$${v.toFixed(2)}`;
  if (metric === "rating") return v.toFixed(1);
  return fmtNum(v);
}

export default function AsinDetail() {
  const { asin = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const { role } = useAuth();
  const marketplace = (params.get("marketplace") || "").toUpperCase();
  const [data, setData] = useState<Detail | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const [metric, setMetric] = useState<Metric>("est_sales");
  const [jump, setJump] = useState("");
  const seq = useRef(0);

  const load = useCallback(async () => {
    const my = ++seq.current;
    setLoading(true);
    setErr("");
    try {
      const d = await fetchAsinDetail(asin, marketplace);
      if (my === seq.current) setData(d);
    } catch (e) {
      if (my === seq.current) { setErr(errText(e, "读取失败")); setData(null); }
    } finally {
      if (my === seq.current) setLoading(false);
    }
  }, [asin, marketplace]);

  useEffect(() => { void load(); }, [load]);

  const latest = data?.monitor.latest?.metrics || {};
  const mkt = marketplace || data?.monitor.latest?.marketplace || data?.monitor.watch[0]?.marketplace || "US";
  const watch = data?.monitor.watch.find((w) => w.marketplace === mkt) || data?.monitor.watch[0];
  const series: TrendSeries[] = useMemo(() => {
    if (!data) return [];
    const pts = dailySeries(data.monitor.history.filter((h) => h.marketplace === mkt), metric);
    // SVG 的 stop-color / stroke 属性吃不了 var()，取当前主题算好的颜色。
    const acc = getComputedStyle(document.documentElement).getPropertyValue("--acc").trim() || "#3d5a2a";
    return pts.length ? [{
      name: METRIC_LABEL[metric], color: acc, points: pts, area: true,
      fmt: (n: number) => fmtMetric(metric, n),
    }] : [];
  }, [data, metric, mkt]);

  const refresh = async () => {
    setBusy("refresh");
    setNote("");
    try {
      await pulseAsin(asin, mkt, (watch?.data_source as "sorftime") || "sorftime");
      await load();
      setNote("行情已更新。");
    } catch (e) {
      setNote(errText(e, "刷新失败"));
    } finally {
      setBusy("");
    }
  };

  const follow = async (kind: "own" | "competitor") => {
    setBusy("watch");
    setNote("");
    try {
      await addWatch({ asin, marketplace: mkt, data_source: "sorftime", kind });
      await pulseAsin(asin, mkt, "sorftime").catch(() => undefined);
      await load();
      setNote(kind === "own" ? "已加入自有 ASIN 监控。" : "已加入竞品监控。");
    } catch (e) {
      setNote(errText(e, "加入监控失败"));
    } finally {
      setBusy("");
    }
  };

  const go = () => {
    const v = jump.trim().toUpperCase();
    if (/^[A-Z0-9]{10}$/.test(v)) navigate(`/asin/${v}${mkt ? `?marketplace=${mkt}` : ""}`);
  };

  const inv = data?.store?.inventory || [];
  const prof = data?.store?.profit || [];

  return (
    <div className="ad-page">
      <div className="ad-head">
        {latest.image ? <img className="ad-img" src={String(latest.image)} alt="" /> : <div className="ad-img ad-img-empty" />}
        <div className="ad-head-main">
          <div className="ad-crumb"><Link to="/dashboard?tab=own">市场看板</Link><span>/</span>ASIN</div>
          <h1 className="ptitle ad-title">
            {watch?.label || asin}
            {watch && <span className={"ad-tag " + watch.kind}>{watch.kind === "own" ? "自有" : "竞品"}</span>}
          </h1>
          <div className="ad-sub">
            <span className="ad-asin">{asin}</span>
            <span>{mkt}</span>
            {latest.brand && <span>{String(latest.brand)}</span>}
            {latest.sub_category && <span>{String(latest.sub_category)}</span>}
            {data?.monitor.latest?.ts && <span>行情 {fmtWhen(data.monitor.latest.ts)}</span>}
          </div>
        </div>
        <div className="ad-actions">
          <input className="inp ad-jump" placeholder="打开另一个 ASIN" value={jump}
                 onChange={(e) => setJump(e.target.value)} onKeyDown={(e) => e.key === "Enter" && go()} />
          <a className="cp-btn" href={amazonDp(asin, mkt)} target="_blank" rel="noreferrer">亚马逊页面</a>
          {data && !watch ? (
            <>
              <button className="cp-btn" disabled={!!busy} onClick={() => void follow("competitor")}>加为竞品</button>
              <button className="cp-btn primary" disabled={!!busy} onClick={() => void follow("own")}>加为自有</button>
            </>
          ) : (
            <button className="cp-btn primary" disabled={!!busy || !data} onClick={() => void refresh()}>
              {busy === "refresh" ? "刷新中…" : "刷新行情"}
            </button>
          )}
        </div>
      </div>

      {note && <div className="ov-muted ad-note" role="status">{note}</div>}
      {err && <div className="ov-error">{err}</div>}

      {loading && !data ? (
        <div className="ov-skel">{[0, 1, 2, 3].map((i) => <div key={i} className="skeleton line lg" />)}</div>
      ) : data && (
        <>
          {Object.keys(latest).length > 0 ? (
            <div className="ov-kpis">
              <Kpi label="价格" value={latest.price != null ? `$${Number(latest.price).toFixed(2)}` : "—"} />
              <Kpi label="大类排名" value={latest.bsr != null ? `#${fmtNum(Number(latest.bsr))}` : "—"} hint={String(latest.bsr_category || "")} />
              <Kpi label="预估月销" value={fmtNum(latest.est_sales as number)} />
              <Kpi label="评分" value={latest.rating != null ? Number(latest.rating).toFixed(1) : "—"} />
              <Kpi label="评论数" value={fmtNum(latest.review_count as number)} />
            </div>
          ) : (
            <div className="ov-empty ad-empty">
              还没有这个 ASIN 的行情记录。{watch ? "点右上角「刷新行情」拉一次。" : "加入监控后会开始记录每天的价格、排名和销量。"}
            </div>
          )}

          {data.monitor.history.length > 1 && (
            <section className="ad-section">
              <div className="ad-section-hd">
                <h2>走势</h2>
                <Chips<Metric> value={metric} onChange={setMetric} options={[
                  { value: "est_sales", label: "预估月销" }, { value: "bsr", label: "大类排名" },
                  { value: "price", label: "价格" }, { value: "review_count", label: "评论数" },
                ]} />
              </div>
              {series.length ? <TrendChart series={series} height={220} /> : <div className="ov-empty">这个指标还没有数据。</div>}
            </section>
          )}

          <div className="ad-grid">
            <section className="ad-section">
              <div className="ad-section-hd"><h2>最近的变化</h2></div>
              {data.monitor.changes.length === 0 ? (
                <div className="ov-muted">还没有明显变化。</div>
              ) : (
                <ul className="ad-list">
                  {data.monitor.changes.slice(0, 8).map((c, i) => (
                    <li key={i}>
                      <span className="ad-list-when">{fmtWhen(c.ts)}</span>
                      <span>{METRIC_LABEL[c.metric] || c.metric}</span>
                      <span className="ad-list-v">{fmtMetric(c.metric, c.from)} → <b>{fmtMetric(c.metric, c.to)}</b></span>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            {role === "admin" && (
              <section className="ad-section">
                <div className="ad-section-hd">
                  <h2>我的库存与利润</h2>
                  <Link className="ov-link-btn" to={`/bi?tab=detail&q=${encodeURIComponent(asin)}`}>在经营分析里看趋势</Link>
                </div>
                {inv.length === 0 && prof.length === 0 ? (
                  <div className="ov-muted">领星里没有这个 ASIN 的库存或利润记录（只看已缓存的数据，打开这页不会去拉领星）。</div>
                ) : (
                  <ul className="ad-list">
                    {inv.map((r) => (
                      <li key={`i:${r.msku}`}>
                        <span className="ad-list-when">{r.store || r.msku}</span>
                        <span>可售 {fmtNum(r.fulfillable)}{r.inbound ? ` · 在途 ${fmtNum(r.inbound)}` : ""}</span>
                        <span className="ad-list-v">{r.cover_days != null ? `可撑 ${fmtNum(r.cover_days)} 天` : ""}{r.restock ? ` · 建议补 ${fmtNum(r.restock)}` : ""}</span>
                      </li>
                    ))}
                    {prof.map((r, i) => (
                      <li key={`p:${i}`}>
                        <span className="ad-list-when">{r.store || "利润"}</span>
                        <span>毛利 {fmtMoney(r.profit, r.currency)}</span>
                        <span className="ad-list-v">毛利率 {fmtPct(r.margin)} · TACoS {fmtPct(r.tacos)}</span>
                      </li>
                    ))}
                    {(data.store?.inventory_synced_at || data.store?.profit_synced_at) && (
                      <li className="ad-list-foot">数据时间 {fmtWhen(data.store?.inventory_synced_at || data.store?.profit_synced_at || "")}</li>
                    )}
                  </ul>
                )}
              </section>
            )}

            <section className="ad-section">
              <div className="ad-section-hd">
                <h2>Listing</h2>
                <Link className="ov-link-btn" to="/listing">Listing 工作台</Link>
              </div>
              {data.listing.length === 0 ? (
                <div className="ov-muted">还没有为它建过 Listing 项目。</div>
              ) : (
                <ul className="ad-list">
                  {data.listing.map((p) => (
                    <li key={p.id}>
                      <span className="ad-list-when">{fmtWhen(p.updated_at)}</span>
                      <Link to={`/listing?project=${encodeURIComponent(p.id)}`}>{p.title || `${p.asin} · ${p.marketplace}`}</Link>
                      <span className="ad-list-v">{LISTING_STATUS[p.status] || p.status}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="ad-section">
              <div className="ad-section-hd">
                <h2>分析与审计</h2>
                <Link className="ov-link-btn" to="/tools">分析工具</Link>
              </div>
              {data.analyses.length === 0 && data.audits.length === 0 ? (
                <div className="ov-muted">还没有针对它的分析报告。可以在任务台说「审计 {asin}」。</div>
              ) : (
                <ul className="ad-list">
                  {data.audits.map((a) => (
                    <li key={a.job_id}>
                      <span className="ad-list-when">{fmtWhen(a.created_at)}</span>
                      <span>ASIN 深度审计{a.mode === "rewrite_only" ? "（精简）" : ""}</span>
                      <span className="ad-list-v">{a.status === "done" ? "已完成" : a.status === "failed" ? "失败" : a.status}</span>
                    </li>
                  ))}
                  {data.analyses.map((a) => (
                    <li key={a.id}>
                      <span className="ad-list-when">{fmtWhen(a.ts)}</span>
                      <span>{TOOL_LABEL[a.tool] || a.title || a.tool}</span>
                      <span className="ad-list-v">{a.country}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          {data.monitor.watch.length > 1 && (
            <div className="ov-muted">
              其他站点：{data.monitor.watch.filter((w) => w.marketplace !== mkt).map((w) => (
                <button key={w.id} className="ov-link-btn ad-mkt" onClick={() => setParams({ marketplace: w.marketplace })}>{w.marketplace}</button>
              ))}
            </div>
          )}
          {Object.keys(data.errors).length > 0 && (
            <div className="ov-muted">部分信息没读到：{Object.entries(data.errors).map(([k, v]) => `${k}（${v}）`).join("；")}</div>
          )}
        </>
      )}
    </div>
  );
}
