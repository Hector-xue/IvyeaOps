/* 深度分析的六个工具（关键词竞争 / 竞品反查 / 流量异动 / 评论聚类 / Listing 改写 / 产品定义）共用一个外壳：
   填参数 → 后台任务（显示预计扣点）→ 报告。下面是这个工具最近的报告，点开就看，跑着的可以切走再回来。
   2026-12-15 起直接摆在「专项分析」的卡片里（DeepAnalysis），不再点开 / 返回：这里不再套自己的卡片，
   打开报告时 onOpen(true) 让外面那张卡片撑满整行。
   数字全由程序从所选数据源算出（server/app/services/insight/deep.py），这里只收参数、摆结果。
   数据源选项来自 /insight/kinds：每种分析自己声明能用哪几家，不能用的也列出来、灰掉、写明为什么。 */
import { useEffect, useMemo, useState } from "react";
import { Button, Notice, Segmented } from "../../../components/ds";
import Icon from "../../../components/Icon";
import SheetSelect from "../../../components/SheetSelect";
import { ANALYSIS_SITES as SITES, marketplaceOptions } from "../../../lib/marketplaces";
import {
  insightDelete, insightError, insightEstimate, insightJobs, insightStart, type InsightJob, type InsightJobMeta,
} from "../../../api/insight";
import { getDataSource, setDataSource } from "../../../lib/dataSource";
import JobView from "./JobView";
import { AgentPicker, SourcePicker, useInsightKind, useInsightOptions } from "../../../components/insight/AnalysisPickers";
import { HistoryList, type HistoryRow } from "../../../components/ReportHistory";
import { jobStatus } from "../../../lib/reportHistory";

export type DeepKind = "deep_keyword" | "deep_competitor" | "deep_traffic" | "deep_reviews" | "deep_listing" | "deep_spec";

const ASIN_RE = /^[A-Z0-9]{10}$/;
const MAX_ASINS = 5;

const FIELDS = [
  { value: "title", label: "标题" },
  { value: "bullets", label: "五点" },
  { value: "description", label: "描述" },
];
const STYLES = [
  { value: "professional", label: "专业可信" },
  { value: "friendly", label: "亲切口语" },
  { value: "premium", label: "高端质感" },
  { value: "concise", label: "简洁直接" },
];


/** 评论聚类的三种模式：一个 ASIN 看自己；几个 ASIN 同一套主题横向比；类目 TOP 商品的痛点地图（服务端 insight/reviews.py）。 */
type ReviewMode = "single" | "multi" | "category";
const REVIEW_MODES: { value: ReviewMode; label: string; hint: string }[] = [
  { value: "single", label: "单个 ASIN", hint: "差评、好评各一页，分主题数占比" },
  { value: "multi", label: "多个 ASIN", hint: "自己的 + 竞品，同一套主题横向比谁的问题更突出" },
  { value: "category", label: "类目", hint: "取类目 BestSeller 前几名的差评，看哪些痛点是品类通病" },
];
const TOPS = [5, 8, 10];

/** 产品定义（规格级选品，服务端 insight/spec）：样本几个商品、看几个商品的差评。默认值和服务端一致（40 / 10）。 */
const SPEC_SAMPLES = [20, 40, 60, 100];
const SPEC_REVIEWS = [
  { value: "0", label: "不看差评" }, { value: "5", label: "前 5 个看差评" },
  { value: "10", label: "前 10 个看差评" }, { value: "20", label: "前 20 个看差评" },
];
const MONEY_RE = /^\d+(\.\d+)?$/;

export function asinList(text: string): string[] {
  const out: string[] = [];
  for (const raw of text.split(/[\s,，;；]+/)) {
    const a = raw.trim().toUpperCase();
    if (a && !out.includes(a)) out.push(a);
  }
  return out;
}

export default function DeepTool({ kind, onOpen, preset }: {
  kind: DeepKind; onOpen?: (open: boolean) => void;
  /** 别处跳过来时预填（目前只有产品定义 / 类目模式用 query） */
  preset?: { query: string; site?: string; report?: string };
}) {
  const [site, setSite] = useState("US");
  const [keyword, setKeyword] = useState("");
  const [asin, setAsin] = useState("");
  const [asinsText, setAsinsText] = useState("");
  const [fields, setFields] = useState<string[]>(["title", "bullets"]);
  const [style, setStyle] = useState("professional");
  const [estimate, setEstimate] = useState<number | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const [jobId, setJobId] = useState<string | null>(null);
  const [recent, setRecent] = useState<InsightJobMeta[] | null>(null);
  const [source, setSource] = useState<string>(() => getDataSource() === "web:sellersprite" ? "web:sellersprite" : "sorftime");
  const local = source === "web:sellersprite";
  function changeSource(value:string) {
    setSource(value);
    if (value === "web:sellersprite" || value === "sorftime") setDataSource(value);
  }
  const [agent, setAgent] = useState("");                // "" = 跟随全局智能体
  const [reviewMode, setReviewMode] = useState<ReviewMode>("single");
  const [catQuery, setCatQuery] = useState("");
  const [top, setTop] = useState("8");
  const [specSample, setSpecSample] = useState("40");
  const [specReviews, setSpecReviews] = useState("10");
  const [specVision, setSpecVision] = useState(true);
  const [costOpen, setCostOpen] = useState(false);
  const [purchase, setPurchase] = useState("");          // 采购价（元 / 件，选填）
  const [freight, setFreight] = useState("");            // 头程（元 / 件，选填）
  const opts = useInsightOptions();
  const kindDef = useInsightKind(kind);
  const sources = kindDef?.sources;
  const unit = sources?.find((s) => s.id === source)?.unit || "点";
  const sourceLabel = sources?.find((s) => s.id === source)?.label || "Sorftime";

  useEffect(() => { onOpen?.(!!jobId); }, [jobId, onOpen]);
  useEffect(() => {
    if (!preset) return;
    if (preset.report) { setJobId(preset.report); return; }
    setCatQuery(preset.query);
    if (preset.site && SITES.includes(preset.site.toUpperCase())) setSite(preset.site.toUpperCase());
    setJobId(null);                       // 正开着一份旧报告也收起，回到表单
  }, [preset]);

  const asins = useMemo(() => asinList(asinsText), [asinsText]);
  const params = useMemo<Record<string, unknown>>(() => {
    const common = { site, source, agent };
    if (kind === "deep_keyword") return { ...common, keyword: keyword.trim(), asin: asin.trim().toUpperCase() };
    if (kind === "deep_listing") return { ...common, asins, fields, style };
    if (kind === "deep_reviews" && reviewMode === "multi") return { ...common, mode: "multi", asins };
    if (kind === "deep_reviews" && reviewMode === "category") return { ...common, mode: "category", query: catQuery.trim(), top: Number(top) };
    if (kind === "deep_spec") {
      return { ...common, query: catQuery.trim(), sample: Number(specSample), review_top: Number(specReviews), vision: specVision,
               purchase_cny: purchase.trim() || null, freight_cny: freight.trim() || null };
    }
    return { ...common, asin: asin.trim().toUpperCase() };
  }, [kind, keyword, asin, asins, site, fields, style, source, agent, reviewMode, catQuery, top,
      specSample, specReviews, specVision, purchase, freight]);

  // 参数够了才能开始；不够时说清差什么
  const missing = (() => {
    if (local && !sources?.find(s => s.id === source)?.ready) return sources?.find(s => s.id === source)?.note || "该分析暂无本机网页数据，未切换到付费接口";
    if (kind === "deep_keyword") {
      if (!keyword.trim()) return "填一个关键词";
      if (asin.trim() && !ASIN_RE.test(asin.trim().toUpperCase())) return "ASIN 应为 10 位字母数字";
      return "";
    }
    if (kind === "deep_listing") {
      if (!asins.length) return "至少填一个 ASIN";
      if (asins.length > MAX_ASINS) return `一次最多 ${MAX_ASINS} 个 ASIN`;
      const bad = asins.find((a) => !ASIN_RE.test(a));
      if (bad) return `「${bad}」不是 10 位 ASIN`;
      if (!fields.length) return "至少选一个要改写的字段";
      return "";
    }
    if (kind === "deep_reviews" && reviewMode === "multi") {
      if (asins.length < 2) return "至少填 2 个 ASIN";
      if (asins.length > MAX_ASINS) return `一次最多 ${MAX_ASINS} 个 ASIN`;
      const bad = asins.find((a) => !ASIN_RE.test(a));
      return bad ? `「${bad}」不是 10 位 ASIN` : "";
    }
    if (kind === "deep_reviews" && reviewMode === "category") return catQuery.trim() ? "" : "填品类词、类目 nodeId 或一个 ASIN";
    if (kind === "deep_spec") {
      if (!catQuery.trim()) return "填品类词、类目 nodeId 或一个 ASIN";
      if (purchase.trim() && !MONEY_RE.test(purchase.trim())) return "采购价填数字（元 / 件）";
      if (freight.trim() && !MONEY_RE.test(freight.trim())) return "头程填数字（元 / 件）";
      return "";
    }
    if (!asin.trim()) return "填一个 ASIN";
    if (!ASIN_RE.test(asin.trim().toUpperCase())) return "ASIN 应为 10 位字母数字";
    return "";
  })();

  // 预计扣点：参数齐了再问后端（扣点表只在后端一份）
  useEffect(() => {
    if (missing) { setEstimate(null); return; }
    let alive = true;
    const t = window.setTimeout(() => {
      insightEstimate(kind, params).then((n) => { if (alive) setEstimate(n); });
    }, 250);
    return () => { alive = false; window.clearTimeout(t); };
  }, [kind, params, missing]);

  const loadRecent = () => {
    insightJobs({ kind: [kind] }).then(setRecent).catch(() => setRecent([]));
  };
  useEffect(() => {
    insightJobs({ kind: [kind] }).then((list) => {
      setRecent(list);
      const live = list.find((j) => j.status === "queued" || j.status === "running");
      if (live) setJobId(current => current || live.id);
    }).catch(() => setRecent([]));
  }, [kind]);

  const start = async () => {
    if (missing || starting) return;
    setStarting(true);
    setError("");
    try {
      const meta = await insightStart(kind, params);
      setRecent((prev) => [meta, ...(prev || []).filter((x) => x.id !== meta.id)]);
      setJobId(meta.id);
    } catch (e) {
      setError(insightError(e, "没能开始分析"));
    } finally {
      setStarting(false);
    }
  };

  const onUpdate = (j: InsightJob) => {
    setRecent((prev) => (prev || []).map((x) => (x.id === j.id
      ? { ...x, status: j.status, verdict: j.verdict, spent: j.spent, finished_at: j.finished_at } : x)));
  };

  const remove = async (id: string) => {
    try {
      await insightDelete(id);
      setRecent((prev) => (prev || []).filter((x) => x.id !== id));
      if (jobId === id) setJobId(null);
    } catch (e) {
      setError(insightError(e, "删除失败"));
    }
  };

  if (jobId) {
    return <JobView id={jobId} onBack={() => { setJobId(null); loadRecent(); }} onUpdate={onUpdate} />;
  }

  const enter = (e: React.KeyboardEvent) => { if (e.key === "Enter" && !missing) void start(); };
  return (
    <div className="ins-tool">
      <div className="ins-form">
        {kind === "deep_reviews" && (
          <div className="ins-mode">
            <Segmented<ReviewMode> size="sm" value={reviewMode} onChange={setReviewMode}
              options={REVIEW_MODES.map((m) => ({ value: m.value, label: m.label }))} />
            <span className="sel-muted">{REVIEW_MODES.find((m) => m.value === reviewMode)?.hint}</span>
          </div>
        )}
        {kind === "deep_listing" ? (
          <>
            <textarea className="inp ins-asins" value={asinsText} rows={3} onChange={(e) => setAsinsText(e.target.value)}
                      placeholder={`ASIN，每行一个或逗号分隔，最多 ${MAX_ASINS} 个`} />
            <div className="sel-find-row">
              <SheetSelect className="inp" value={site} onChange={setSite} style={{ width: 92 }} flags title="站点" options={marketplaceOptions(SITES)} />
              <span className="ins-chips" role="group" aria-label="改写字段">
                {FIELDS.map((f) => {
                  const on = fields.includes(f.value);
                  return (
                    <button key={f.value} type="button" className={"ins-chip" + (on ? " on" : "")} aria-pressed={on}
                            onClick={() => setFields((prev) => (on ? prev.filter((x) => x !== f.value) : [...prev, f.value]))}>
                      {on && <Icon name="check" size={13} />}{f.label}
                    </button>
                  );
                })}
              </span>
              <SheetSelect className="inp" value={style} onChange={setStyle} style={{ width: 120 }} title="改写风格" options={STYLES} />
            </div>
          </>
        ) : kind === "deep_spec" ? (
          <>
            <div className="sel-find-row">
              <input className="inp sel-q" value={catQuery} maxLength={120} onChange={(e) => setCatQuery(e.target.value)} onKeyDown={enter}
                     placeholder="品类词（electric kettle）、类目 nodeId，或一个 ASIN 用它的类目" />
              <SheetSelect className="inp" value={site} onChange={setSite} style={{ width: 92 }} flags title="站点" options={marketplaceOptions(SITES)} />
            </div>
            <div className="sel-find-row">
              <SheetSelect className="inp" value={specSample} onChange={setSpecSample} style={{ width: 128 }} title="取类目里月销最高的几个商品，逐个读参数"
                           options={SPEC_SAMPLES.map((n) => ({ value: String(n), label: `样本 ${n} 个` }))} />
              <SheetSelect className="inp" value={specReviews} onChange={setSpecReviews} style={{ width: 140 }} title="月销最高的几个商品各取一页差评，按参数段归因"
                           options={SPEC_REVIEWS} />
              <span className="ins-chips" role="group" aria-label="选项">
                <button type="button" className={"ins-chip" + (specVision ? " on" : "")} aria-pressed={specVision}
                        title="主图交给看图模型归类颜色、风格、形态" onClick={() => setSpecVision((v) => !v)}>
                  {specVision && <Icon name="check" size={13} />}看主图
                </button>
                <button type="button" className={"ins-chip" + (costOpen || purchase || freight ? " on" : "")} aria-expanded={costOpen}
                        title="填了采购价和头程，定义书里会算单件净利；不填也能出报告" onClick={() => setCostOpen((v) => !v)}>
                  成本（选填）<Icon name={costOpen ? "chev-up" : "chev-down"} size={13} />
                </button>
              </span>
            </div>
            {costOpen && (
              <div className="sel-find-row">
                <input className="inp" inputMode="decimal" value={purchase} onChange={(e) => setPurchase(e.target.value)} style={{ width: 150 }}
                       placeholder="采购价 元/件" aria-label="采购价（元 / 件）" />
                <input className="inp" inputMode="decimal" value={freight} onChange={(e) => setFreight(e.target.value)} style={{ width: 150 }}
                       placeholder="头程 元/件" aria-label="头程（元 / 件）" />
                <span className="sel-muted">按汇率折成站点币种；佣金 15%、广告占售价 15% 按默认算</span>
              </div>
            )}
          </>
        ) : kind === "deep_reviews" && reviewMode !== "single" ? (
          reviewMode === "multi" ? (
            <>
              <textarea className="inp ins-asins" value={asinsText} rows={3} onChange={(e) => setAsinsText(e.target.value)}
                        placeholder={`2~${MAX_ASINS} 个 ASIN（自己的 + 竞品），每行一个或逗号分隔`} />
              <div className="sel-find-row">
                <SheetSelect className="inp" value={site} onChange={setSite} style={{ width: 92 }} flags title="站点" options={marketplaceOptions(SITES)} />
              </div>
            </>
          ) : (
            <div className="sel-find-row">
              <input className="inp sel-q" value={catQuery} maxLength={120} onChange={(e) => setCatQuery(e.target.value)} onKeyDown={enter}
                     placeholder="品类词（yoga mat）、类目 nodeId，或一个 ASIN 用它的类目" />
              <SheetSelect className="inp" value={top} onChange={setTop} style={{ width: 120 }} title="取 BestSeller 前几名"
                           options={TOPS.map((n) => ({ value: String(n), label: `前 ${n} 名` }))} />
              <SheetSelect className="inp" value={site} onChange={setSite} style={{ width: 92 }} flags title="站点" options={marketplaceOptions(SITES)} />
            </div>
          )
        ) : (
          <div className="sel-find-row">
            {kind === "deep_keyword" && (
              <input className="inp sel-q" value={keyword} maxLength={120} onChange={(e) => setKeyword(e.target.value)} onKeyDown={enter}
                     placeholder="关键词，如 yoga mat" />
            )}
            <input className={"inp tlx-asin " + (kind === "deep_keyword" ? "ins-asin-opt" : "sel-q")} value={asin} maxLength={10}
                   onChange={(e) => setAsin(e.target.value.toUpperCase())} onKeyDown={enter}
                   placeholder={kind === "deep_keyword" ? "自己的 ASIN（选填）" : kind === "deep_traffic" ? "自己的 ASIN" : "ASIN"} />
            <SheetSelect className="inp" value={site} onChange={setSite} style={{ width: 92 }} flags title="站点" options={marketplaceOptions(SITES)} />
          </div>
        )}
        <div className="ins-go">
          <SourcePicker opts={opts} list={sources} value={source} onChange={changeSource} />
          <AgentPicker opts={opts} value={agent} onChange={setAgent} />
          <Button kind="primary" icon="search" onClick={start} disabled={!!missing || starting}>{starting ? "提交中…" : "开始分析"}</Button>
          <span className="sel-muted">{missing || (estimate != null ? `预计约 ${estimate} ${unit}（${sourceLabel}）` : "")}</span>
        </div>
        {error && <Notice tone="bad">{error}</Notice>}
      </div>

      <RecentList rows={recent} onOpen={(j) => setJobId(j.id)} onDelete={remove} />
    </div>
  );
}

export function RecentList({ rows, onOpen, onDelete, title = "最近的报告", showKind, limit = 3 }: {
  rows: InsightJobMeta[] | null;
  onOpen: (j: InsightJobMeta) => void;
  onDelete: (id: string) => void;
  title?: string;
  showKind?: boolean;
  limit?: number;          // 卡片里先露几条，其余点「全部」展开
}) {
  const [all, setAll] = useState(false);
  if (rows === null) return null;
  const shown = all ? rows : rows.slice(0, limit);
  return (
    <div className="ins-recent">
      <div className="ins-recent-hd">
        <span>{title}</span>
        {rows.length > 0 && <span className="ins-muted dsx-num">{rows.length}</span>}
        {rows.length > limit && (
          <button type="button" className="ins-more" onClick={() => setAll((v) => !v)} aria-expanded={all}>
            {all ? "收起" : `全部 ${rows.length} 份`}<Icon name={all ? "chev-up" : "chev-down"} size={13} />
          </button>
        )}
      </div>
      {rows.length === 0 ? (
        <div className="sel-muted ins-empty">还没有。跑完的报告都留在这里，换台设备也看得到。</div>
      ) : (
        <HistoryList rows={shown.map((j): HistoryRow => ({
          key: j.id, badge: showKind ? j.kind_label : undefined, title: j.title, status: jobStatus(j.status, j.verdict),
          facts: j.spent > 0 ? [`${j.spent} ${j.unit || "点"}`] : [], ts: new Date(j.created_at).getTime(),
          live: j.status === "queued" || j.status === "running", onOpen: () => onOpen(j), onDelete: () => onDelete(j.id),
        }))} />
      )}
    </div>
  );
}
