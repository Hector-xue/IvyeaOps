import { newReportId, useReportArchive } from "./useReportArchive";
import ReportHistory, { HistoryButton, toggleHistory, type HistoryRow } from "../../components/ReportHistory";
import { jobStatus } from "../../lib/reportHistory";
import MarketplacePicker from "../../components/MarketplacePicker";
import { Button, MetaItem, Notice, PageHeader, Segmented } from "../../components/ds";
import Icon from "../../components/Icon";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  streamPlaybook,
  fetchHistory,
  saveHistoryEntry,
  deleteHistoryEntry,
  clearHistory as apiClearHistory,
  type PlaybookMode,
  type SseEvent,
  type HistoryEntry,
} from "../../api/playbook";
import {
  MarkdownReport,
  triggerDownload,
  markdownToCsv,
  markdownToHtmlPage,
  extractCsvBlock,
} from "../../lib/reportFormat";
import { LocalWords } from "./commerce/LocalProfile";
import { getDataSource, setDataSource, useWebsiteChoice, dataSourceMeta, useDataSources, researchCards, type DataSourceId } from "../../lib/dataSource";
import DataSourcePicker from "../../components/DataSourcePicker";
import { AgentPicker, useInsightOptions } from "../../components/insight/AnalysisPickers";
import { useAllSources } from "../../components/CrossCheck";
import { allSourcesChoice } from "../../lib/sourceScope";
import CrossProgress, { type CrossState, crossReducer } from "../../components/CrossProgress";
import { currencyOf } from "../../lib/marketplaces";
import DeepAnalysisPanel, { type DeepAnalysisType } from "../../components/DeepAnalysisPanel";
import {
  insightDelete, insightError, insightJobs, insightKinds, insightStart, type InsightJob, type InsightJobMeta,
} from "../../api/insight";
import JobView from "./insight/JobView";

const MARKETPLACES: { code: string; name: string }[] = [
  { code: "US", name: "美国" },
  { code: "UK", name: "英国" },
  { code: "DE", name: "德国" },
  { code: "FR", name: "法国" },
  { code: "CA", name: "加拿大" },
  { code: "JP", name: "日本" },
  { code: "ES", name: "西班牙" },
  { code: "IT", name: "意大利" },
  { code: "MX", name: "墨西哥" },
  { code: "AU", name: "澳大利亚" },
];

const EXAMPLE_QUERIES: Record<PlaybookMode, string[]> = {
  keyword: ["wireless earbuds", "yoga mat", "air fryer", "led desk lamp"],
  asin: ["B08N5WRWNW", "B09G9FPHY6", "B07ZPKN6YR"],
};

// Deep-analysis presets tailored to a 打法手册 (vs. market research).
const PLAYBOOK_ANALYSIS_TYPES: readonly DeepAnalysisType[] = [
  {
    id: "execute",
    icon: "▶",
    label: "落地执行",
    promptFn: (query, mkt, report) =>
      `以下是一份关于「${query}」（${mkt} 站）的亚马逊打法手册，请把它拆解成可直接落地的执行方案：\n1. 分阶段排期（备货/上架/广告开启/爬排名/旺季收割的时间线）\n2. 每阶段的具体动作清单与负责事项\n3. 关键检查点与达标指标（KPI）\n4. 预算与库存的分批投入建议\n\n---\n${report}`,
  },
  {
    id: "ads",
    icon: "▦",
    label: "广告细化",
    promptFn: (query, mkt, report) =>
      `以下是一份关于「${query}」（${mkt} 站）的亚马逊打法手册，请基于其广告策略进一步细化：\n1. 广告活动结构（SP/SB/SD 分层与命名）\n2. 关键词分组与匹配方式、初始竞价与每日预算\n3. 竞品 ASIN 精准拦截清单\n4. 否词与竞价的迭代规则（按 ACOS/出单表现）\n\n---\n${report}`,
  },
  {
    id: "risk",
    icon: "⚠",
    label: "风险推演",
    promptFn: (query, mkt, report) =>
      `以下是一份关于「${query}」（${mkt} 站）的亚马逊打法手册，请推演执行过程中的风险并给出应对：\n1. 主要风险点（库存/合规/竞争/广告成本失控等）\n2. 每个风险的预警信号与触发阈值\n3. 应对预案与止损动作\n4. 最坏情况下的退出/调整策略\n\n---\n${report}`,
  },
];

type Phase = "idle" | "collecting" | "synthesizing" | "done" | "error";

interface ProgressItem {
  step: string;
  done: number;
  total: number;
}

export default function Playbook() {
  const [mode, setMode] = useState<PlaybookMode>("keyword");
  const [query, setQuery] = useState("");
  const [price, setPrice] = useState("");
  const [cost, setCost] = useState("");
  const [marketplace, setMarketplace] = useState("US");
  const [pickedSource, setDataSourceState] = useState<DataSourceId>(getDataSource);
  const [agent, setAgent] = useState("");          // "" = 跟随全局智能体
  const agentOpts = useInsightOptions();
  // 数据源下拉第一项「全部已接的」（ADR-0072）：第一家能用的出报告，其余已接的一起核对核心数字；选某一家 = 只用它
  const all = useAllSources("playbook", mode);
  const sourceList = useDataSources();
  const firstReady = sourceList.map((s) => dataSourceMeta(s.id, "playbook")).find((m) => m.ready && !m.id.startsWith("web:"))?.id;
  const allChoice = allSourcesChoice(dataSourceMeta(firstReady ?? pickedSource, "playbook").name, all.usable.length);
  const allOn = !pickedSource.startsWith("web:") && all.on && allChoice.ready && !!firstReady;
  const dataSource: DataSourceId = allOn && firstReady ? firstReady : pickedSource;
  const changeDataSource = (id: DataSourceId) => { setDataSource(id); setDataSourceState(id); all.setOn(false); };
  const dsReady = dataSourceMeta(dataSource, "playbook").ready;
  const [cross, setCross] = useState<CrossState | null>(null);

  const [phase, setPhase] = useState<Phase>("idle");
  const [progress, setProgress] = useState<ProgressItem | null>(null);
  const [provider, setProvider] = useState("");
  const [actualDataSource, setActualDataSource] = useState<DataSourceId>(dataSource);
  const [actualSourceLabel, setActualSourceLabel] = useState(dataSourceMeta(dataSource, "playbook").name);
  const [attemptingProvider, setAttemptingProvider] = useState("");
  const [report, setReport] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [elapsedS, setElapsedS] = useState<number | null>(null);
  const [errorMsg, setErrorMsg] = useState("");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [copyLabel, setCopyLabel] = useState("复制");
  const [dlMenuOpen, setDlMenuOpen] = useState(false);
  const [liveTimer, setLiveTimer] = useState(0);
  const [historyOpen, setHistoryOpen] = useState(false);
  // 仅生成流结束时新建，打开历史沿用回执中的 ID 和版本。
  const archive = useReportArchive(fetchHistory, saveHistoryEntry, setReport);
  const history = archive.rows;
  const loadedId = archive.active?.id;
  // Sorftime 走统一报告任务：利润、ACoS、出价、预算全由程序按公式算（可在报告里逐行核对），AI 只解读
  const [insightOn, setInsightOn] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const [jobRunning, setJobRunning] = useState(false);
  const [deleteError, setDeleteError] = useState(false);
  const [jobHist, setJobHist] = useState<InsightJobMeta[]>([]);
  const viaInsight = insightOn && dataSource === "sorftime";
  const cur = currencyOf(marketplace);
  // 新流程售价可不填（程序按对标竞品现价 / 主流价格带中位价算）；老流程（AI 直接写）仍然必填
  const priceOk = viaInsight ? (!price.trim() || Number(price) > 0) : !!price.trim();

  const abortRef = useRef<AbortController | null>(null);
  const reportRef = useRef<HTMLDivElement>(null);
  const pickerRef = useRef<HTMLDivElement>(null);
  const dlMenuRef = useRef<HTMLDivElement>(null);
  const startTimeRef = useRef<number>(0);

  const hasCsvBlock = !!extractCsvBlock(report);

  useEffect(() => {
    if (reportRef.current && phase === "synthesizing") {
      reportRef.current.scrollTop = reportRef.current.scrollHeight;
    }
  }, [report, phase]);

  useEffect(() => {
    if (phase !== "collecting" && phase !== "synthesizing") return;
    startTimeRef.current = Date.now();
    setLiveTimer(0);
    const id = setInterval(() => {
      setLiveTimer(Math.round((Date.now() - startTimeRef.current) / 1000));
    }, 1000);
    return () => clearInterval(id);
  }, [phase]);

  useEffect(() => {
    if (!pickerOpen) return;
    const handler = (e: MouseEvent) => {
      if (pickerRef.current && !pickerRef.current.contains(e.target as Node)) setPickerOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [pickerOpen]);

  useEffect(() => {
    if (!dlMenuOpen) return;
    const handler = (e: MouseEvent) => {
      if (dlMenuRef.current && !dlMenuRef.current.contains(e.target as Node)) setDlMenuOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [dlMenuOpen]);

  const handleSubmit = async () => {
    if (!query.trim() || !priceOk || phase === "collecting" || phase === "synthesizing") return;
    if (!dsReady) return;  // selected data source not wired yet — button is disabled
    // 「全部已接的」= 其余已接的几家一起核对核心数字；选了某一家 = 只用它（ADR-0072）。
    // 利润 / 出价仍只用出报告那一家算，交叉验证单列一节（以前新流程不做，用户在下拉里找不到「全部」以为没法比）
    if (!archive.canLeave()) return;
    archive.select(null);
    const crossSources = allOn ? all.crossFor(dataSource) : [];
    if (viaInsight) {
      const stillHere = archive.watchView();
      setErrorMsg("");
      setReport("");
      setWarnings([]);
      setPhase("idle");
      try {
        const meta = await insightStart("playbook", {
          mode, query: query.trim(), site: marketplace,
          price: price.trim() || null, cost: cost.trim() || null, agent, cross_sources: crossSources,
        });
        setJobHist((prev) => [meta, ...prev.filter((x) => x.id !== meta.id)]);
        if (!stillHere()) return;
        setJobRunning(true);
        setJobId(meta.id);
      } catch (e) {
        if (!stillHere()) return;
        setJobId(null);
        setErrorMsg(insightError(e, "没能开始生成"));
        setPhase("error");
      }
      return;
    }
    setJobId(null);
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    setPhase("collecting");
    setProgress(null);
    setReport("");
    setWarnings([]);
    setProvider("");
    setActualDataSource(dataSource);
    setActualSourceLabel(dataSourceMeta(dataSource, "playbook").name);
    setAttemptingProvider("");
    setElapsedS(null);
    setErrorMsg("");
    setCross(null);

    let text = "";
    let source = dataSource;
    let finished = false;
    try {
      if (dataSource.startsWith("web:")) {
        const step = dataSourceMeta(dataSource).onDemand ? "正在查本机记录，缺数据时用已授权的账号查询" : "正在读本机数据仓";
        setProgress({ step, done: 0, total: 1 });
        const notes = await researchCards(dataSource, mode, query, marketplace, ctrl.signal, setProgress);
        if (ctrl.signal.aborted) return;
        setWarnings(notes);
      }
      await streamPlaybook(
        { mode, query: query.trim(), marketplace, price: price.trim(), cost: cost.trim(), data_source: dataSource,
          cross_sources: crossSources, agent },
        (evt: SseEvent) => {
          if (ctrl.signal.aborted || finished) return;
          if (evt.type === "phase") {
            setPhase(evt.phase as Phase);
          } else if (evt.type === "progress") {
            setProgress({ step: evt.step, done: evt.done, total: evt.total });
          } else if (evt.type === "crosscheck") {
            setCross((c) => crossReducer(c, evt));
          } else if (evt.type === "attempt") {
            setAttemptingProvider(evt.provider);
          } else if (evt.type === "source") {
            source = evt.actual as DataSourceId;
            setActualDataSource(source);
            setActualSourceLabel(evt.label);
          } else if (evt.type === "token") {
            setProvider(evt.provider);
            text += evt.text;
            setReport(text);
          } else if (evt.type === "warn") {
            setWarnings((w) => [...w, evt.detail]);
          } else if (evt.type === "error") {
            setErrorMsg(evt.detail);
            setPhase("error");
          } else if (evt.type === "done") {
            setProvider(evt.provider);
            if (evt.data_source) setActualDataSource(evt.data_source as DataSourceId);
            if (evt.data_source_label) setActualSourceLabel(evt.data_source_label);
            setElapsedS(evt.elapsed_s);
            finished = true;
            setPhase("done");
            if (text) void archive.persist({
              id: newReportId(), ts: Date.now(), mode, query: query.trim(), marketplace, price, cost,
              provider: evt.provider, data_source: evt.data_source || source, elapsed_s: evt.elapsed_s, report: text,
            });
          }
        },
        ctrl.signal,
      );
    } catch (err: any) {
      if (!finished && !ctrl.signal.aborted && err?.name !== "AbortError") {
        const raw = String(err?.message || err);
        const friendly = /network error|Failed to fetch|TypeError/i.test(raw)
          ? `与服务器的连接中断。常见原因：(1) AI 合成耗时过长被反代掐断；(2) ${actualSourceLabel} 暂不可用导致采集失败；(3) 服务端 502/503。请检查 IvyeaOps 服务日志，或稍后重试。`
          : raw;
        setErrorMsg(friendly);
        setPhase("error");
      }
    }
  };

  const handleStop = () => {
    abortRef.current?.abort();
    setPhase("idle");
  };

  const handleCopy = () => {
    navigator.clipboard.writeText(report).then(() => {
      setCopyLabel("已复制");
      setTimeout(() => setCopyLabel("复制"), 2000);
    }).catch(() => {});
  };

  const stem = `playbook-${(query.trim() || "report").replace(/\s+/g, "-")}-${marketplace}`;

  const handleDownloadMd = () => {
    triggerDownload(report, `${stem}.md`, "text/markdown");
    setDlMenuOpen(false);
  };

  const handleDownloadCsv = () => {
    // Prefer the AI-emitted ```csv ad-bulksheet block; fall back to all tables.
    const csv = extractCsvBlock(report) || markdownToCsv(report);
    triggerDownload(csv, `${stem}-ads.csv`, "text/csv;charset=utf-8");
    setDlMenuOpen(false);
  };

  const handleDownloadHtml = () => {
    const html = markdownToHtmlPage(report, {
      title: `亚马逊打法手册：${query} (${marketplace})`,
      icon: "◎",
      meta: [
        `🛠 ${query}`,
        `🌍 ${marketplace}`,
        `📊 ${actualSourceLabel}`,
        `💲 目标价 ${price} ${cur}`,
        ...(provider ? [`🤖 ${provider}`] : []),
        ...(elapsedS !== null ? [`⏱ ${elapsedS}s`] : []),
      ],
    });
    triggerDownload(html, `${stem}.html`, "text/html;charset=utf-8");
    setDlMenuOpen(false);
  };

  // ── History ───────────────────────────────────────────────────────────────
  useEffect(() => {
    insightKinds().then((k) => setInsightOn(!!k.configured)).catch(() => {});
    insightJobs({ group: "playbook" }).then((list) => {
      setJobHist(list);
      const live = list.find((j) => j.status === "queued" || j.status === "running");
      if (live && archive.untouched()) openJob(live);
    }).catch(() => {});
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openJob = (j: InsightJobMeta) => {
    if (!archive.canLeave()) return;
    const p = j.params as { mode?: string; query?: string; site?: string; price?: number | null; cost?: number | null };
    setMode(p.mode === "asin" ? "asin" : "keyword");
    setQuery(p.query || "");
    if (p.site) setMarketplace(p.site);
    setPrice(p.price != null ? String(p.price) : "");
    setCost(p.cost != null ? String(p.cost) : "");
    setReport("");
    setPhase("idle");
    setWarnings([]);
    setErrorMsg("");
    setJobRunning(j.status === "queued" || j.status === "running");
    abortRef.current?.abort();
    archive.select(null);
    setJobId(j.id);
    setHistoryOpen(false);
  };

  // 收起报告回到表单 + 历史列表（还在生成的任务后台照跑，历史里能再点开）
  const closeReport = () => {
    if (!archive.canLeave()) return;
    abortRef.current?.abort();
    archive.select(null);
    setJobId(null);
    setReport("");
    setPhase("idle");
    setWarnings([]);
    setErrorMsg("");
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const onJobUpdate = (j: InsightJob) => {
    setJobRunning(j.status === "queued" || j.status === "running");
    setJobHist((prev) => prev.map((x) => (x.id === j.id
      ? { ...x, status: j.status, verdict: j.verdict, spent: j.spent, finished_at: j.finished_at, steps: j.steps } : x)));
  };

  const handleLoadHistory = (entry: HistoryEntry) => {
    if (!archive.canLeave()) return;
    abortRef.current?.abort();
    archive.select(entry);
    setJobId(null);
    setMode(entry.mode);
    setQuery(entry.query);
    setMarketplace(entry.marketplace);
    setPrice(entry.price);
    setCost(entry.cost);
    setProvider(entry.provider);
    const loadedSource = (entry.data_source || "sorftime") as DataSourceId;
    // 查看旧报告不应把已经指定的网页来源改回当时使用的接口。
    if (!getDataSource().startsWith("web:")) {
      setDataSource(loadedSource);
      setDataSourceState(loadedSource);
    }
    setActualDataSource(loadedSource);
    setActualSourceLabel(dataSourceMeta(loadedSource, "playbook").name);
    setElapsedS(entry.elapsed_s);
    setReport(entry.report);
    setPhase("done");
    setWarnings([]);
    setErrorMsg("");
    setHistoryOpen(false);
  };

  const handleDeleteHistory = (id: string) => {
    void archive.remove(() => deleteHistoryEntry(id, history.find(row => row.id === id)?.version), id);
  };

  const handleClearHistory = async () => {
    if (!await archive.remove(() => apiClearHistory(history))) return;
    const done = jobHist.filter((j) => j.status !== "queued" && j.status !== "running");
    for (const j of done) await handleDeleteJob(j.id);
  };

  const handleDeleteJob = async (id: string) => {
    try { await insightDelete(id); } catch { setDeleteError(true); return; }
    setJobHist((prev) => prev.filter((j) => j.id !== id));
    setJobId(current => current === id ? null : current);
  };

  const merged: ({ k: "job"; ts: number; j: InsightJobMeta } | { k: "old"; ts: number; e: HistoryEntry })[] = [
    ...jobHist.map((j) => ({ k: "job" as const, ts: new Date(j.created_at).getTime(), j })),
    ...history.map((e) => ({ k: "old" as const, ts: e.ts, e })),
  ].sort((a, b) => b.ts - a.ts);

  // 历史的每一行（components/ReportHistory 画）：新报告任务 + 老的流式记录
  const archived = archive.active;
  const historyRows: HistoryRow[] = merged.map((row) => {
    if (row.k === "job") {
      const j = row.j;
      const p = j.params as { mode?: string; query?: string; site?: string; price?: number | null };
      const live = j.status === "queued" || j.status === "running";
      return { key: "j" + j.id, mode: p.mode === "asin" ? "asin" : "keyword", title: p.query || j.title, site: p.site || "US",
               status: jobStatus(j.status, j.verdict), ts: row.ts,
               facts: [p.price != null ? `${p.price} ${currencyOf(p.site || "US")}` : "", j.spent > 0 ? `${j.spent} ${j.unit || "点"}` : ""].filter(Boolean),
               active: j.id === jobId, live, onOpen: () => openJob(j), onDelete: () => handleDeleteJob(j.id) };
    }
    const e = row.e;
    return { key: "h" + e.id, mode: e.mode === "asin" ? "asin" : "keyword", title: e.query, site: e.marketplace, ts: e.ts,
             facts: [e.price ? `${e.price} ${currencyOf(e.marketplace)}` : "", e.provider,
                     dataSourceMeta((e.data_source || "sorftime") as DataSourceId, "playbook").name].filter(Boolean),
             active: !jobId && loadedId === e.id, onOpen: () => handleLoadHistory(e), onDelete: () => handleDeleteHistory(e.id) };
  });
  const liveJobs = jobHist.filter((j) => j.status === "queued" || j.status === "running").length;
  const closeHistory = useCallback(() => setHistoryOpen(false), []);

  const isRunning = phase === "collecting" || phase === "synthesizing";
  useWebsiteChoice(setDataSourceState, isRunning || jobRunning);
  // 没打开报告、没在生成：历史直接摆在表单下面（ReportHistory）
  const idle = !jobId && !report && !isRunning;
  const currentMkt = MARKETPLACES.find((m) => m.code === marketplace)!;
  const progressPct = progress
    ? Math.round((progress.done / progress.total) * 100)
    : phase === "synthesizing" ? 100 : 15;

  return (
    <div className="market-page mkx dsx-enter">
      <PageHeader title="打法推荐"
        meta={isRunning ? <MetaItem tone="warn">生成中 · <span className="dsx-num">{liveTimer}s</span></MetaItem> : <MetaItem>{viaInsight ? "给一个产品，算清利润、广告打不打得平、每个词出多少价" : "给一个产品和目标售价，生成纯白帽的站内打法手册"}</MetaItem>}
        actions={<HistoryButton count={merged.length} live={liveJobs} pressed={!idle && historyOpen} onClick={() => toggleHistory(idle, setHistoryOpen)} />} />

      {deleteError && <Notice tone="bad">部分报告任务删除未确认，请刷新后核对。</Notice>}
      {archive.listNotice}
      <section className="dsx-card mkx-hero">
        <div className="mkx-top">
          <Segmented<typeof mode> value={mode} onChange={(m) => { if (!isRunning) { setMode(m); setQuery(""); } }} options={[
            { value: "keyword", label: "产品名 / 类目词" }, { value: "asin", label: "竞品 ASIN" },
          ]} />
          <div className="mkx-src">
            <DataSourcePicker value={pickedSource} onChange={changeDataSource} disabled={isRunning} surface="playbook"
                              all={{ on: allOn, choice: allChoice, onPick: () => {
                                if (firstReady && pickedSource.startsWith("web:")) changeDataSource(firstReady);
                                all.setOn(true);
                              } }} />
            <AgentPicker opts={agentOpts} value={agent} onChange={setAgent} />
            <MarketplacePicker value={marketplace} onChange={setMarketplace} options={MARKETPLACES} />
          </div>
        </div>
        <div className="mkx-row">
          <span className="dsx-search mkx-q">
            <Icon name="search" size={17} />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleSubmit()}
              placeholder={mode === "keyword" ? "产品名或类目词，如 wireless earbuds" : "竞品 ASIN，如 B08N5WRWNW"}
              disabled={isRunning}
              className="dsx-input"
            />
          </span>
          <label className="mkx-num"><span>目标售价</span><input
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && handleSubmit()}
            placeholder={`${cur} ${viaInsight ? "选填" : "必填"}`}
            inputMode="decimal"
            disabled={isRunning}
            className="dsx-input dsx-num"
            title={viaInsight
              ? `目标售价（${cur}，站点本币）。不填就按${mode === "asin" ? "这个竞品的现价" : "主流价格带的中位价"}算`
              : `目标售价（必填，${cur}，站点本币）`}
          /></label>
          <label className="mkx-num"><span>{viaInsight ? "采购+头程" : "单件成本"}</span><input
            value={cost}
            onChange={(e) => setCost(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && handleSubmit()}
            placeholder={`${cur} 选填`}
            inputMode="decimal"
            disabled={isRunning}
            className="dsx-input dsx-num"
            title={viaInsight
              ? `单件采购 + 头程（${cur}，站点本币；FBA 费和佣金程序另算，别加进来）。不填就按 1688 同款中位价 + FBA 费 ×0.4 估`
              : `单件成本估算（选填，${cur}：采购+头程+FBA，用于利润/ACOS 测算）`}
          /></label>
          {isRunning ? (
            <Button kind="danger" onClick={handleStop}>停止</Button>
          ) : (
            <>
              <Button kind="primary" onClick={handleSubmit} disabled={!query.trim() || !priceOk || !dsReady || (viaInsight && jobRunning)}
                      title={!dsReady ? `数据源「${dataSourceMeta(dataSource, "playbook").name}」当前不可用`
                        : viaInsight && jobRunning ? "上一份还在生成，等它跑完（或在下面停止）再开新的" : undefined}>生成打法</Button>
            </>
          )}
        </div>
        {phase === "idle" && !report && !jobId && (
          <div className="mkx-ex">
            <span>试试</span>
            {EXAMPLE_QUERIES[mode].map((ex) => (
              <button key={ex} onClick={() => setQuery(ex)}>{ex}</button>
            ))}
            <span className="mkx-ex-hint">只用站内流量，纯白帽</span>
          </div>
        )}
        {dsReady && dataSource.startsWith("web:") && (
          <><Notice>{dataSourceMeta(dataSource).note}。{dataSourceMeta(dataSource).direct?"生成时会读取网页词表，报告引用搜索量靠前的词。":"仅提供单项数据。"}样本无法推算完整大盘。生成报告会使用所选 AI。</Notice>
          {dataSource==="web:sellersprite"&&dataSourceMeta(dataSource).direct&&query.trim()&&<LocalWords key={mode+marketplace+query} query={query.trim()} site={marketplace} reverse={mode==="asin"}/>}</>
        )}
        {!dsReady && (
          <Notice tone="warn">数据源「{dataSourceMeta(dataSource, "playbook").name}」当前不可用于打法推荐：{dataSourceMeta(dataSource, "playbook").note || "请切换数据源"}。</Notice>
        )}
      </section>

      {/* Progress */}
      {isRunning && (
        <div className="market-progress-wrap">
          <div className="market-progress-label">
            <span>
              {phase === "collecting"
                ? progress
                  ? `采集中 · ${progress.step}（${progress.done}/${progress.total}）`
                  : `连接 ${actualSourceLabel}…`
                : `AI 合成中${provider ? `（${provider}）` : ""}…`}
            </span>
            <span className="market-progress-pct">
              {progress ? `${progressPct}%` : phase === "synthesizing" ? "合成中" : ""}
            </span>
          </div>
          <div className="market-progress-bar">
            <div
              className={"market-progress-fill" + (phase === "synthesizing" ? " shimmer" : "")}
              style={{ width: `${progressPct}%` }}
            />
          </div>
          {cross && <CrossProgress state={cross} />}
          {phase === "synthesizing" && !report && attemptingProvider && liveTimer >= 20 && (
            <div className="market-progress-hint">
              主脑正在写，整篇通常 2-6 分钟。已等待 {liveTimer}s
            </div>
          )}
        </div>
      )}

      {/* Warnings */}
      {warnings.length > 0 && (
        <div className="market-warnings">
          {warnings.map((w, i) => <div key={i} className="rf-warn-line"><Icon name="alert" size={14} />{w}</div>)}
        </div>
      )}

      {/* Error */}
      {phase === "error" && (
        <div className="market-error">{errorMsg || "发生未知错误"}</div>
      )}

      {jobId && (
        <JobView id={jobId} onBack={closeReport} onUpdate={onJobUpdate}
                 askPrompt={(j) => `附件是一份打法推荐报告「${j.title}」（利润、ACoS、出价、预算都由程序按公式算出）。请先读完，再回答我的问题：`} />
      )}

      {/* Report */}
      {!jobId && (report || phase === "synthesizing") && (
        <div className="market-report-wrap wb-enter">
          <div className="market-report-toolbar">
            {phase === "done" && <button type="button" className="sel-back" onClick={closeReport} aria-label="收起报告" title="收起报告，回到历史列表"><Icon name="chev-up" size={16} /></button>}
            <span className="market-report-meta">
              {phase === "done" && elapsedS !== null
                ? `数据：${actualSourceLabel} · AI：${provider} · ${elapsedS}s · ${query} · ${price} ${cur}`
                : phase === "synthesizing"
                  ? `${provider || "AI"} 生成中…`
                  : ""}
            </span>
            {report && (
              <div className="market-report-actions">
                <button onClick={handleCopy} className="market-btn market-btn-copy">
                  {copyLabel}
                </button>
                <div className="market-dl-wrap" ref={dlMenuRef}>
                  <button
                    className="market-btn market-btn-copy market-btn-dl"
                    onClick={() => setDlMenuOpen((o) => !o)}
                  >
                    下载<span className="market-dl-arrow"><Icon name={dlMenuOpen ? "chev-up" : "chev-down"} size={14} /></span>
                  </button>
                  {dlMenuOpen && (
                    <div className="market-dl-menu">
                      <button className="market-dl-item" onClick={handleDownloadMd}>
                        <span className="market-dl-ext md">.md</span>
                        <span className="market-dl-label">手册原文</span>
                      </button>
                      <button className="market-dl-item" onClick={handleDownloadCsv}>
                        <span className="market-dl-ext csv">.csv</span>
                        <span className="market-dl-label">{hasCsvBlock ? "广告批量表" : "表格数据"}</span>
                      </button>
                      <button className="market-dl-item" onClick={handleDownloadHtml}>
                        <span className="market-dl-ext html">.html</span>
                        <span className="market-dl-label">网页手册</span>
                      </button>
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
          {phase === "done" && archive.controls}
          <div ref={reportRef} className="market-report-body">
            {!report && phase === "synthesizing" ? (
              <div aria-busy="true" aria-live="polite">
                <div className="skeleton line lg" />
                <div className="skeleton line md" />
                <div className="skeleton line lg" />
                <div className="skeleton line sm" />
                <div className="skeleton line md" />
                <div className="skeleton line lg" />
              </div>
            ) : (
              <>
                {archived && <p className="cmx-sub">
                  历史报告 · {new Date(archived.ts).toLocaleString("zh-CN")} · {archived.data_source?dataSourceMeta(archived.data_source as DataSourceId, "playbook").name:"来源未记录"}。
                  仅反映当时已采集的样本。未记录的采集时间、样本量和名次无法追溯。
                </p>}
                <MarkdownReport text={report} />
                {phase === "synthesizing" && <span className="cursor-blink">▋</span>}
              </>
            )}
          </div>
        </div>
      )}

      {/* Deep-analysis hand-off (report → native agents session) */}
      {!jobId && phase === "done" && report && (
        <DeepAnalysisPanel
          types={PLAYBOOK_ANALYSIS_TYPES}
          query={query}
          marketplace={marketplace}
          report={report}
          slug={query}
        />
      )}


      {/* 历史：页面空着时摆在表单下面，看报告时收进右侧抽屉 */}
      <ReportHistory inline={idle} open={historyOpen} onClose={closeHistory}
                     onClear={merged.length ? handleClearHistory : undefined} rows={historyRows} />
    </div>
  );
}
