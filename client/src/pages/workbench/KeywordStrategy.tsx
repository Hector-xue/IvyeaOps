/* 关键词策略（对标 Helium 10 的「一次出完整广告关键词策略」，ADR-0059 / ADR-0065）。
   给 ASIN 或种子词 → 后台报告任务：读懂产品 → 定位 → 多源取词 → 逐词核对产品 → 程序分组 + 否定词 + 出价 → 广告批量表。
   数据源、补充词源、谁来分析（智能体）都能选；种子词模式可以贴产品规格，没有就没法按产品属性筛词。
   跑在统一报告引擎里：可停止、切走不丢、历史可回看、导出 Excel 就是批量表。 */
import ReportHistory, { toggleHistory } from "../../components/ReportHistory";
import { useEffect, useState } from "react";
import MarketplacePicker from "../../components/MarketplacePicker";
import { Button, MetaItem, Notice, PageHeader, Segmented, Select } from "../../components/ds";
import Icon from "../../components/Icon";
import { listSellers } from "../../api/lingxing";
import {
  insightDelete, insightError, insightEstimate, insightJobs, insightKinds, insightStart,
  type InsightJob, type InsightJobMeta,
} from "../../api/insight";
import { FLAG_URL, currencyOf } from "../../lib/marketplaces";
import { relativeTime } from "../../lib/reportFormat";
import { groupedStoreOptions } from "../../lib/storeGroups";
import JobView from "./insight/JobView";
import { AgentPicker, ExtraSourcePicker, SourcePicker, useInsightOptions } from "../../components/insight/AnalysisPickers";
import { ALL_SOURCES, allSourcesChoice } from "../../lib/sourceScope";

type Mode = "asin" | "keyword";

const MARKETPLACES = [
  { code: "US", name: "美国" }, { code: "UK", name: "英国" }, { code: "DE", name: "德国" }, { code: "FR", name: "法国" },
  { code: "CA", name: "加拿大" }, { code: "JP", name: "日本" }, { code: "ES", name: "西班牙" }, { code: "IT", name: "意大利" },
  { code: "MX", name: "墨西哥" }, { code: "AU", name: "澳大利亚" },
];
const EXAMPLES: Record<Mode, string[]> = {
  asin: ["B08N5WRWNW", "B07ZPKN6YR"],
  keyword: ["yoga mat", "wireless earbuds", "led desk lamp"],
};
const ASIN_RE = /^[A-Z0-9]{10}$/;

type Seller = { sid: number | string; name?: string; account_name?: string; erp_account_name?: string; country?: string };

export default function KeywordStrategy() {
  const [mode, setMode] = useState<Mode>("asin");
  const [query, setQuery] = useState("");
  const [site, setSite] = useState("US");
  const [rivals, setRivals] = useState("");
  const [price, setPrice] = useState("");
  const [acos, setAcos] = useState("");
  const [sid, setSid] = useState("");
  const [source, setSource] = useState("sorftime");
  const [agent, setAgent] = useState("");
  const [extras, setExtras] = useState<string[]>([]);
  const [productText, setProductText] = useState("");
  const opts = useInsightOptions();
  const [more, setMore] = useState(false);
  const [sellers, setSellers] = useState<Seller[]>([]);
  const [ready, setReady] = useState<boolean | null>(null);
  const [estimate, setEstimate] = useState<number | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [hist, setHist] = useState<InsightJobMeta[]>([]);
  const [histOpen, setHistOpen] = useState(false);
  const [err, setErr] = useState("");
  const cur = currencyOf(site);
  // 「全部已接的」（ADR-0072）= 默认那家出报告 + 其余已接的交叉验证核心数字；primaryId 是这次真正出报告的那家
  const isAll = source === ALL_SOURCES;
  const primaryId = isAll ? (opts?.default_ready || opts?.default_source || "sorftime") : source;
  // 能不能跑看出报告的那个数据源（Helium 10 / 西柚 接好了也能跑，不一定要 Sorftime）
  const srcOpt = opts?.sources.find((x) => x.id === primaryId);
  const allOpt = opts ? allSourcesChoice(srcOpt?.label || "", (opts.cross_sources || []).length) : null;
  const srcList = opts && allOpt ? [allOpt, ...opts.sources] : undefined;
  const srcReady = isAll ? (allOpt ? allOpt.ready && !!srcOpt?.ready : ready) : (srcOpt ? srcOpt.ready : ready);
  const unitOf = (id?: string) => opts?.sources.find((x) => x.id === (id || "sorftime"))?.unit || "点";
  // 选项到了、默认那家没接好而别家接好了：直接换成接好的那家，别让人对着灰按钮找原因
  useEffect(() => {
    if (!opts) return;
    const now = opts.sources.find((x) => x.id === source);
    const alt = opts.sources.find((x) => x.ready);
    if (now && !now.ready && alt) setSource(alt.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opts]);

  const q = mode === "asin" ? query.trim().toUpperCase() : query.trim();
  const rivalList = rivals.split(/[\s,，;；]+/).map((x) => x.trim().toUpperCase()).filter(Boolean);
  const rivalsOk = rivalList.length <= 3 && rivalList.every((x) => ASIN_RE.test(x));
  const qOk = mode === "asin" ? ASIN_RE.test(q) : q.length > 0;

  useEffect(() => {
    insightKinds().then((k) => setReady(!!k.configured)).catch(() => setReady(false));
    insightJobs({ kind: ["keyword_strategy"] }).then((list) => {
      setHist(list);
      const live = list.find((j) => j.status === "queued" || j.status === "running");
      if (live) { setJobId(live.id); setRunning(true); }
    }).catch(() => undefined);
    // 连了领星就能读店铺：选了店铺，否定词会用它近 7 天真实的「高点击 0 单」搜索词
    listSellers<Seller>()
      .then(setSellers)
      .catch(() => setSellers([]));
  }, []);

  useEffect(() => {
    let alive = true;
    // 带上出报告的那家：以前没带，换成 Helium 10 / 西柚 时还按 Sorftime 的扣法估
    insightEstimate("keyword_strategy", { mode, query: qOk ? q : (mode === "asin" ? "B000000000" : "x"), site, source: primaryId })
      .then((n) => { if (alive) setEstimate(n); }).catch(() => undefined);
    return () => { alive = false; };
  }, [mode, site, qOk, q, primaryId]);

  const start = async () => {
    if (!qOk || !rivalsOk || running) return;
    setErr("");
    try {
      const meta = await insightStart("keyword_strategy", {
        mode, query: q, site, competitors: rivalList,
        price: price.trim() || null, target_acos: acos.trim() || null, sid: sid || null,
        source, agent, cross_sources: extras, product_text: productText.trim(),
      });
      setHist((prev) => [meta, ...prev.filter((x) => x.id !== meta.id)]);
      setJobId(meta.id);
      setRunning(true);
    } catch (e) {
      setErr(insightError(e, "没能开始生成"));
    }
  };

  const open = (j: InsightJobMeta) => {
    const p = j.params as { mode?: Mode; query?: string; site?: string; source?: string; cross_all?: boolean; agent?: string; product_text?: string };
    setMode(p.mode === "keyword" ? "keyword" : "asin");
    setQuery(p.query || "");
    if (p.site) setSite(p.site);
    setSource(p.cross_all ? ALL_SOURCES : (p.source || "sorftime"));
    setAgent(p.agent || "");
    setProductText(p.product_text || "");
    setJobId(j.id);
    setRunning(j.status === "queued" || j.status === "running");
    setHistOpen(false);
  };

  const onUpdate = (j: InsightJob) => {
    setRunning(j.status === "queued" || j.status === "running");
    setHist((prev) => prev.map((x) => (x.id === j.id
      ? { ...x, status: j.status, verdict: j.verdict, spent: j.spent, finished_at: j.finished_at, steps: j.steps } : x)));
  };

  const remove = (id: string, e: React.MouseEvent) => {
    e.stopPropagation();
    insightDelete(id).catch(() => undefined);
    setHist((prev) => prev.filter((j) => j.id !== id));
    if (jobId === id) setJobId(null);
  };

  // 没打开报告、没在生成：历史直接摆在表单下面（ReportHistory）
  // 没打开报告就把历史摆在表单下面（收起一份还在跑的也一样：它在历史里，能再点开）
  const idle = !jobId;

  const storeOptions = [{ value: "", label: "不用店铺数据" },
    ...groupedStoreOptions(sellers, (s) => String(s.sid))];

  return (
    <div className="market-page mkx kws-page dsx-enter">
      <PageHeader title="关键词策略"
        meta={<MetaItem>给一个 ASIN 或种子词，出一套能直接建广告的关键词分组、出价和否定词</MetaItem>}
        actions={<Button kind="ghost" icon="history" onClick={() => toggleHistory(idle, setHistOpen)}>历史{hist.length > 0 && <span className="dsx-num"> {hist.length}</span>}</Button>} />

      <section className="dsx-card mkx-hero">
        <div className="mkx-top">
          <Segmented<Mode> value={mode} onChange={(m) => { if (!running) { setMode(m); setQuery(""); } }} options={[
            { value: "asin", label: "我的 ASIN" }, { value: "keyword", label: "种子词" },
          ]} />
          <div className="mkx-src">
            <SourcePicker opts={opts} list={srcList} value={source} onChange={setSource} />
            <AgentPicker opts={opts} value={agent} onChange={setAgent} />
            <MarketplacePicker value={site} onChange={setSite} options={MARKETPLACES} />
          </div>
        </div>
        <div className="mkx-row">
          <span className="dsx-search mkx-q">
            <Icon name="search" size={17} />
            <input className="dsx-input" value={query} disabled={running}
                   onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === "Enter" && start()}
                   placeholder={mode === "asin" ? "你的 ASIN（新品没上架就切到「种子词」）" : "产品的核心词，如 yoga mat"} />
          </span>
          <label className="mkx-num"><span>售价</span><input className="dsx-input dsx-num" value={price} inputMode="decimal"
            disabled={running} onChange={(e) => setPrice(e.target.value)} placeholder={`${cur} 选填`}
            title={`售价（${cur}）。和目标 ACoS 一起填，出价会按「售价 × 转化率 × 目标 ACoS」压线；ASIN 模式不填就用它的现价`} /></label>
          <label className="mkx-num"><span>目标 ACoS</span><input className="dsx-input dsx-num" value={acos} inputMode="decimal"
            disabled={running} onChange={(e) => setAcos(e.target.value)} placeholder="% 选填"
            title="目标 ACoS（%）。不填就用数据源的推荐出价" /></label>
          <Button kind="primary" onClick={start} disabled={!qOk || !rivalsOk || running || srcReady === false}
                  title={running ? "上一份还在生成，等它跑完（或在下面停止）再开新的" : undefined}>生成策略</Button>
        </div>
        <div className="kws-more">
          <button type="button" className="kws-more-btn" onClick={() => setMore((o) => !o)}>
            <Icon name={more ? "chev-up" : "chev-down"} size={14} />产品规格、竞品、店铺和补充词源（选填）
          </button>
          {estimate != null && <span className="kws-est">预计扣 {srcOpt?.label || "Sorftime"} 约 {estimate} {unitOf(primaryId)}{isAll ? "（交叉验证另有几家各取一次核心指标）" : ""}</span>}
        </div>
        {mode === "keyword" && !productText.trim() && (
          <Notice tone="warn">种子词模式没有 Listing 可读：在「产品规格」里贴上标题和五点，才会按产品属性挡掉不该投的词（比如产品不带 Wi-Fi，就不会推 wifi 词）。</Notice>
        )}
        {more && (
          <div className="kws-more-body">
            <label className="kws-f kws-f-wide">
              <span>产品规格 / 卖点<i>{mode === "keyword" ? "新品没上架就贴标题和五点；有了它才能按产品属性筛词" : "ASIN 模式会自动读 Listing 和买家评价；这里补 Listing 里没写的（比如「不带 Wi-Fi、不带蜂窝」）"}</i></span>
              <textarea className="dsx-input kws-textarea" value={productText} disabled={running} rows={4} maxLength={4000}
                        onChange={(e) => setProductText(e.target.value)}
                        placeholder="例：36MP 2.7K trail camera，2 寸屏，0.1s 触发，IP66 防水。不带 Wi-Fi、不带蜂窝网络，装 8 节 AA 电池，SD 卡另购。" />
            </label>
            <label className="kws-f">
              <span>竞品 ASIN<i>最多 3 个；不填就取主词首页月销最高的 3 个</i></span>
              <input className="dsx-input" value={rivals} disabled={running} onChange={(e) => setRivals(e.target.value)}
                     placeholder="B0XXXXXXXX, B0YYYYYYYY" />
              {!rivalsOk && <em className="kws-bad">要 10 位 ASIN，最多 3 个</em>}
            </label>
            <div className="kws-f">
              <span>补充词源<i>和主数据源一起取拓展词；不选 = 全部已配好的</i></span>
              <ExtraSourcePicker opts={opts} value={extras} onChange={setExtras} />
            </div>
            {sellers.length > 0 && (
              <label className="kws-f">
                <span>用店铺的真实搜索词<i>近 7 天高点击 0 单的进否定，≥3 单的优先放进精准</i></span>
                <Select<string> icon="store" value={sid} onChange={setSid} options={storeOptions} />
              </label>
            )}
          </div>
        )}
        {!jobId && !running && (
          <div className="mkx-ex">
            <span>试试</span>
            {EXAMPLES[mode].map((ex) => <button key={ex} onClick={() => setQuery(ex)}>{ex}</button>)}
            <span className="mkx-ex-hint">先读懂产品（规格、有什么、没有什么、卖给谁）再挑词，不该投的词直接进否定</span>
          </div>
        )}
        {srcReady === false && <Notice tone="warn">{srcOpt ? `${srcOpt.label} 还没接好：${srcOpt.note}` : "关键词策略需要 Sorftime 数据：到「系统配置 → 市场数据」填 Sorftime Key。"}{opts?.sources.some((x) => x.ready && x.id !== source) ? "（也可以在「数据源」里换一家已接好的）" : ""}</Notice>}
        {err && <Notice tone="bad">{err}</Notice>}
      </section>

      {jobId && (
        <JobView id={jobId} onBack={() => { setJobId(null); window.scrollTo({ top: 0, behavior: "smooth" }); }} onUpdate={onUpdate}
                 askPrompt={(j) => `附件是一份关键词策略「${j.title}」（分组、出价、否定词都由程序算出）。请先读完，再回答我的问题：`} />
      )}

      <ReportHistory inline={idle} open={histOpen} onClose={() => setHistOpen(false)}>
        {hist.map((j) => {
            const p = j.params as { mode?: string; query?: string; site?: string; source?: string };
            const live = j.status === "queued" || j.status === "running";
            return (
              <div key={j.id} className={"market-history-item" + (j.id === jobId ? " is-on" : "")} onClick={() => open(j)}>
                <div className="market-history-item-top">
                  <span className={"market-history-mode " + (p.mode === "asin" ? "asin" : "keyword")}>{p.mode === "asin" ? "ASIN" : "词"}</span>
                  <span className="market-history-item-query" title={p.query}>{p.query}</span>
                  {!live && <button className="market-history-item-del" onClick={(e) => remove(j.id, e)} title="删除" aria-label="删除"><Icon name="x" size={13} /></button>}
                </div>
                <div className="market-history-item-meta">
                  <span><img src={FLAG_URL(p.site || "US")} alt="" style={{ width: 16, height: 12, verticalAlign: "middle" }} /> {p.site}</span>
                  <span>{live ? "生成中" : j.status === "done" ? (j.verdict?.label || "已完成") : j.status === "failed" ? "失败" : "已停止"}</span>
                  {j.spent > 0 && <span>{j.spent} {unitOf(p.source)}</span>}
                  <span className="market-history-item-time">{relativeTime(new Date(j.created_at).getTime())}</span>
                </div>
              </div>
            );
        })}
      </ReportHistory>
    </div>
  );
}
