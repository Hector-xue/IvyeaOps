import { newReportId, useReportArchive } from "./useReportArchive";
import ReportHistory, { HistoryButton, toggleHistory, type HistoryRow } from "../../components/ReportHistory";
import { jobStatus } from "../../lib/reportHistory";
import MarketplacePicker from "../../components/MarketplacePicker";
import { Button, MetaItem, Notice, PageHeader, Segmented } from "../../components/ds";
import Icon from "../../components/Icon";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  streamResearch,
  fetchHistory,
  saveHistoryEntry,
  deleteHistoryEntry,
  clearHistory as apiClearHistory,
  type ResearchMode,
  type SseEvent,
  type HistoryEntry,
} from "../../api/market";
import { MarkdownReport, markdownToCsv, parseCells, isTableDivider } from "../../lib/reportFormat";
import { MARKETPLACES } from "../../lib/marketplaces";
import { LocalWords } from "./commerce/LocalProfile";
import { getDataSource, setDataSource, useWebsiteChoice, dataSourceMeta, useDataSources, researchCards, type DataSourceId } from "../../lib/dataSource";
import DataSourcePicker from "../../components/DataSourcePicker";
import { AgentPicker, useInsightOptions } from "../../components/insight/AnalysisPickers";
import { useAllSources } from "../../components/CrossCheck";
import { allSourcesChoice } from "../../lib/sourceScope";
import CrossProgress, { type CrossState, crossReducer } from "../../components/CrossProgress";
import DeepAnalysisPanel from "../../components/DeepAnalysisPanel";
import { saveText } from "../../lib/saveBlob";
import {
  insightDelete, insightError, insightJobs, insightKinds, insightStart, type InsightJob, type InsightJobMeta,
} from "../../api/insight";
import JobView from "./insight/JobView";

// ── Deep-analysis panel ───────────────────────────────────────────────────────

const ANALYSIS_TYPES = [
  {
    id: "market",
    icon: "◈",
    label: "市场诊断",
    promptFn: (query: string, mkt: string, report: string) =>
      `以下是一份关于「${query}」（${mkt} 站）的亚马逊市场调研报告，请基于内容进行深度市场诊断：\n1. 整体市场机会评估（规模、趋势）\n2. 竞争格局解读（头部玩家、集中度）\n3. 差异化切入点建议\n4. 主要风险提示\n\n---\n${report}`,
  },
  {
    id: "asin",
    icon: "⬡",
    label: "ASIN 深析",
    promptFn: (query: string, mkt: string, report: string) =>
      `以下是一份关于「${query}」（${mkt} 站）的亚马逊市场调研报告，请基于内容进行 ASIN 深度分析：\n1. 头部 ASIN 产品特征与共性\n2. 用户评价中的痛点与亮点\n3. 产品差异化改进方向\n4. 具体选品建议\n\n---\n${report}`,
  },
  {
    id: "ads",
    icon: "▦",
    label: "广告策略",
    promptFn: (query: string, mkt: string, report: string) =>
      `以下是一份关于「${query}」（${mkt} 站）的亚马逊市场调研报告，请基于内容制定广告策略：\n1. 核心关键词布局（品类词、长尾词优先级）\n2. 竞品流量拦截策略（ASIN 精准投放）\n3. 竞价策略与预算分配建议\n4. 广告结构优化方案\n\n---\n${report}`,
  },
] as const;

const EXAMPLE_QUERIES: Record<ResearchMode, string[]> = {
  keyword: ["wireless earbuds", "yoga mat", "air fryer", "led desk lamp"],
  asin: ["B08N5WRWNW", "B09G9FPHY6", "B07ZPKN6YR"],
};

type Phase = "idle" | "collecting" | "synthesizing" | "done" | "error";

interface ProgressItem {
  step: string;
  done: number;
  total: number;
}

export default function Market() {
  // 自动化报告里的「看这个词」带着 ?q= 进来：填好，点不点「开始」由人定（要花额度）
  const [linked] = useState(() => new URLSearchParams(window.location.search));
  const [mode, setMode] = useState<ResearchMode>(linked.get("mode") === "asin" ? "asin" : "keyword");
  const [query, setQuery] = useState(linked.get("q") || "");
  const [marketplace, setMarketplace] = useState(() => MARKETPLACES.find(m=>m.code===linked.get("site"))?.code || "US");
  const [pickedSource, setDataSourceState] = useState<DataSourceId>(getDataSource);
  const [agent, setAgent] = useState("");          // "" = 跟随全局智能体
  const agentOpts = useInsightOptions();
  // 数据源下拉第一项「全部已接的」（ADR-0072）：第一家能用的出报告，其余已接的一起核对核心数字；选某一家 = 只用它
  const all = useAllSources("market", mode);
  const sourceList = useDataSources();
  const firstReady = sourceList.map((s) => dataSourceMeta(s.id, "market")).find((m) => m.ready && !m.id.startsWith("web:"))?.id;
  const allChoice = allSourcesChoice(dataSourceMeta(firstReady ?? pickedSource, "market").name, all.usable.length);
  const allOn = !pickedSource.startsWith("web:") && all.on && allChoice.ready && !!firstReady;
  const dataSource: DataSourceId = allOn && firstReady ? firstReady : pickedSource;
  const changeDataSource = (id: DataSourceId) => { setDataSource(id); setDataSourceState(id); all.setOn(false); };
  const dsReady = dataSourceMeta(dataSource, "market").ready;
  const [cross, setCross] = useState<CrossState | null>(null);

  const [phase, setPhase] = useState<Phase>("idle");
  const [progress, setProgress] = useState<ProgressItem | null>(null);
  const [provider, setProvider] = useState("");
  const [actualDataSource, setActualDataSource] = useState<DataSourceId>(dataSource);
  const [actualSourceLabel, setActualSourceLabel] = useState(dataSourceMeta(dataSource, "market").name);
  // Which provider the backend is currently trying (set by the 'attempt' SSE
  // event, before any token arrives). Used to show "正在尝试 hermes…" in real time.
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
  // Sorftime 走统一报告任务（程序算数、AI 只解读，后台跑、落盘）：当前打开的任务 + 它的历史
  const [insightOn, setInsightOn] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const [jobRunning, setJobRunning] = useState(false);
  const [deleteError, setDeleteError] = useState(false);
  const [jobHist, setJobHist] = useState<InsightJobMeta[]>([]);
  const viaInsight = insightOn && dataSource === "sorftime";

  const abortRef = useRef<AbortController | null>(null);
  const reportRef = useRef<HTMLDivElement>(null);
  const pickerRef = useRef<HTMLDivElement>(null);
  const dlMenuRef = useRef<HTMLDivElement>(null);
  const startTimeRef = useRef<number>(0);

  // Auto-scroll during streaming
  useEffect(() => {
    if (reportRef.current && phase === "synthesizing") {
      reportRef.current.scrollTop = reportRef.current.scrollHeight;
    }
  }, [report, phase]);

  // Live elapsed timer while running
  useEffect(() => {
    if (phase !== "collecting" && phase !== "synthesizing") return;
    startTimeRef.current = Date.now();
    setLiveTimer(0);
    const id = setInterval(() => {
      setLiveTimer(Math.round((Date.now() - startTimeRef.current) / 1000));
    }, 1000);
    return () => clearInterval(id);
  }, [phase]);

  // Close marketplace picker on outside click
  useEffect(() => {
    if (!pickerOpen) return;
    const handler = (e: MouseEvent) => {
      if (pickerRef.current && !pickerRef.current.contains(e.target as Node)) {
        setPickerOpen(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [pickerOpen]);

  // Close download menu on outside click
  useEffect(() => {
    if (!dlMenuOpen) return;
    const handler = (e: MouseEvent) => {
      if (dlMenuRef.current && !dlMenuRef.current.contains(e.target as Node)) {
        setDlMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [dlMenuOpen]);

  const handleSubmit = async () => {
    if (!query.trim() || phase === "collecting" || phase === "synthesizing") return;
    if (!dsReady) return;  // selected data source not wired yet — button is disabled
    // 「全部已接的」= 其余已接的几家一起核对核心数字；选了某一家 = 只用它（ADR-0072）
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
        const meta = await insightStart(mode === "asin" ? "market_asin" : "market_keyword",
          { query: query.trim(), site: marketplace, cross_sources: crossSources, agent });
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
    setActualSourceLabel(dataSourceMeta(dataSource, "market").name);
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
      await streamResearch(
        { mode, query: query.trim(), marketplace, data_source: dataSource, cross_sources: crossSources, agent },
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
              id: newReportId(), ts: Date.now(), mode, query: query.trim(), marketplace,
              provider: evt.provider, data_source: evt.data_source || source, elapsed_s: evt.elapsed_s, report: text,
            });
          }
        },
        ctrl.signal,
      );
    } catch (err: any) {
      if (!finished && !ctrl.signal.aborted && err?.name !== "AbortError") {
        const raw = String(err?.message || err);
        // Browser fetch with a streaming response surfaces transport
        // failures as the unhelpful "TypeError: network error". Translate
        // that to something the user can act on.
        const friendly = /network error|Failed to fetch|TypeError/i.test(raw)
          ? "与服务器的连接中断：可能是生成太久被反向代理掐断，也可能是服务在重启。请核对历史记录后再重试。"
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

  const stem = `market-${(query.trim() || "report").replace(/\s+/g, "-")}-${marketplace}`;

  const handleDownloadMd = () => {
    triggerDownload(report, `${stem}.md`, "text/markdown");
    setDlMenuOpen(false);
  };

  const handleDownloadCsv = () => {
    triggerDownload(markdownToCsv(report), `${stem}.csv`, "text/csv;charset=utf-8");
    setDlMenuOpen(false);
  };

  const handleDownloadHtml = () => {
    const html = markdownToHtmlPage(report, query, marketplace, provider, elapsedS, actualSourceLabel);
    triggerDownload(html, `${stem}.html`, "text/html;charset=utf-8");
    setDlMenuOpen(false);
  };

  // ── History ───────────────────────────────────────────────────────────────
  // 旧浏览器缓存没有用户标识，须由本人确认归属，全部回读一致才移除。
  const legacyKey = "ops-market-history";
  const [legacy, setLegacy] = useState(() => {
    try { return localStorage.getItem(legacyKey); } catch { return null; }
  });
  const [importing, setImporting] = useState(false);
  const [importError, setImportError] = useState(false);
  const importLegacy = async () => {
    if (!legacy || importing) return;
    setImporting(true);
    try {
      const records: (HistoryEntry & { elapsedS?: number })[] = JSON.parse(legacy);
      if (!Array.isArray(records) || records.length > 60) throw new Error();
      const receipts = [];
      for (const e of records) {
        if (!e.id || !e.report || !Number.isSafeInteger(e.ts)) throw new Error();
        receipts.push(await saveHistoryEntry({
          id: e.id, mode: e.mode, query: e.query, marketplace: e.marketplace, ts: e.ts, report: e.report,
          provider: e.provider ?? "", data_source: e.data_source ?? "sorftime", elapsed_s: e.elapsedS ?? e.elapsed_s ?? 0,
        }));
      }
      const latest = await archive.refresh();
      if (!latest || !receipts.every((r, i) => latest.some(x => x.id === r.id && x.version === r.version &&
          x.report === records[i].report)) || localStorage.getItem(legacyKey) !== legacy) throw new Error();
      localStorage.removeItem(legacyKey);
      setLegacy(null);
    } catch {
      setImportError(true);
      void archive.refresh();
    } finally {
      setImporting(false);
    }
  };

  useEffect(() => {
    insightKinds().then((k) => setInsightOn(!!k.configured)).catch(() => {});
    insightJobs({ group: "market" }).then((list) => {
      setJobHist(list);
      // 上次离开时还在跑的那份：回来直接接着看进度（自动化带 ?q= 进来的不抢）
      const live = list.find((j) => j.status === "queued" || j.status === "running");
      if (live && archive.untouched() && !linked.get("q")) openJob(live);
    }).catch(() => {});
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openJob = (j: InsightJobMeta) => {
    if (!archive.canLeave()) return;
    const p = j.params as { keyword?: string; asin?: string; site?: string };
    setMode(j.kind === "market_asin" ? "asin" : "keyword");
    setQuery(p.asin || p.keyword || "");
    if (p.site) setMarketplace(p.site);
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
    setProvider(entry.provider);
    const loadedSource = (entry.data_source || "sorftime") as DataSourceId;
    // 查看旧报告不应把已经指定的网页来源改回当时使用的接口。
    if (!getDataSource().startsWith("web:")) {
      setDataSource(loadedSource);
      setDataSourceState(loadedSource);
    }
    setActualDataSource(loadedSource);
    setActualSourceLabel(dataSourceMeta(loadedSource, "market").name);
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

  // 抽屉里新报告和老记录按时间合成一列
  const merged: ({ k: "job"; ts: number; j: InsightJobMeta } | { k: "old"; ts: number; e: HistoryEntry })[] = [
    ...jobHist.map((j) => ({ k: "job" as const, ts: new Date(j.created_at).getTime(), j })),
    ...history.map((e) => ({ k: "old" as const, ts: e.ts, e })),
  ].sort((a, b) => b.ts - a.ts);

  // 历史的每一行（components/ReportHistory 画）：新报告任务 + 老的流式记录
  const archived = archive.active;
  const historyRows: HistoryRow[] = merged.map((row) => {
    if (row.k === "job") {
      const j = row.j;
      const p = j.params as { keyword?: string; asin?: string; site?: string };
      const live = j.status === "queued" || j.status === "running";
      return { key: "j" + j.id, mode: j.kind === "market_asin" ? "asin" : "keyword", title: p.asin || p.keyword || j.title, site: p.site || "US",
               status: jobStatus(j.status, j.verdict), facts: j.spent > 0 ? [`${j.spent} ${j.unit || "点"}`] : [], ts: row.ts,
               active: j.id === jobId, live, onOpen: () => openJob(j), onDelete: () => handleDeleteJob(j.id) };
    }
    const e = row.e;
    return { key: "h" + e.id, mode: e.mode === "asin" ? "asin" : "keyword", title: e.query, site: e.marketplace, ts: e.ts,
             facts: [dataSourceMeta((e.data_source || "sorftime") as DataSourceId, "market").name, e.provider, e.elapsed_s > 0 ? `${e.elapsed_s}s` : ""].filter(Boolean),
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
      <PageHeader title="市场调研"
        meta={isRunning ? <MetaItem tone="warn">生成中 · <span className="dsx-num">{liveTimer}s</span></MetaItem> : <MetaItem>一个关键词或 ASIN，出一份多维度的市场调研报告</MetaItem>}
        actions={<HistoryButton count={merged.length} live={liveJobs} pressed={!idle && historyOpen} onClick={() => toggleHistory(idle, setHistoryOpen)} />} />

      {deleteError && <Notice tone="bad">部分报告任务删除未确认，请刷新后核对。</Notice>}
      {archive.listNotice}
      {legacy && <Notice tone="warn" action={<button className="market-btn" disabled={importing}
        onClick={importLegacy}>确认属于当前账号并导入</button>}>
        {importError ? "有记录未确认导入，已保留本机副本。" : "浏览器留有旧版报告，无法自动识别归属。"}
      </Notice>}
      <section className="dsx-card mkx-hero">
        <div className="mkx-top">
          <Segmented<typeof mode> value={mode} onChange={(m) => { if (!isRunning) { setMode(m); setQuery(""); } }} options={[
            { value: "keyword", label: "关键词" }, { value: "asin", label: "ASIN" },
          ]} />
          <div className="mkx-src">
            <DataSourcePicker value={pickedSource} onChange={changeDataSource} disabled={isRunning} surface="market"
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
              placeholder={mode === "keyword" ? "输入关键词，如 wireless earbuds" : "输入 ASIN，如 B08N5WRWNW"}
              disabled={isRunning}
              className="dsx-input"
            />
          </span>

          {isRunning ? (
            <Button kind="danger" onClick={handleStop}>停止</Button>
          ) : (
            <>
              <Button kind="primary" onClick={handleSubmit} disabled={!query.trim() || !dsReady || (viaInsight && jobRunning)}
                      title={!dsReady ? `数据源「${dataSourceMeta(dataSource, "market").name}」当前不可用`
                        : viaInsight && jobRunning ? "上一份还在生成，等它跑完（或在下面停止）再开新的" : undefined}>生成报告</Button>
            </>
          )}
        </div>
        {phase === "idle" && !report && !jobId && (
          <div className="mkx-ex">
            <span>试试</span>
            {EXAMPLE_QUERIES[mode].map((ex) => (
              <button key={ex} onClick={() => setQuery(ex)}>{ex}</button>
            ))}

          </div>
        )}
        {dsReady && dataSource.startsWith("web:") && (
          <><Notice>{dataSourceMeta(dataSource).note}。{dataSourceMeta(dataSource).direct?"生成时会读取网页词表，报告引用搜索量靠前的词。":"仅提供单项数据。"}样本无法推算完整大盘。生成报告会使用所选 AI。</Notice>
          {dataSource==="web:sellersprite"&&dataSourceMeta(dataSource).direct&&query.trim()&&<LocalWords key={mode+marketplace+query} query={query.trim()} site={marketplace} reverse={mode==="asin"}/>}</>
        )}
        {!dsReady && (
          <Notice tone="warn">数据源「{dataSourceMeta(dataSource, "market").name}」当前不可用于市场调研：{dataSourceMeta(dataSource, "market").note || "请切换数据源"}。</Notice>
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
          {/* 超过 20 秒还没出字时说明在等什么 */}
          {phase === "synthesizing" && !report && attemptingProvider && liveTimer >= 20 && (
            <div className="market-progress-hint">
              主脑正在写，整篇通常 2-6 分钟（命中知识引证时只输出终稿，前面看不到字是正常的）。已等待 {liveTimer}s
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
                 askPrompt={(j) => `附件是一份市场调研报告「${j.title}」（数字都由程序从 Sorftime 算出）。请先读完，再回答我的问题：`} />
      )}

      {/* Report */}
      {!jobId && (report || phase === "synthesizing") && (
        <div className="market-report-wrap wb-enter">
          <div className="market-report-toolbar">
            {phase === "done" && <button type="button" className="sel-back" onClick={closeReport} aria-label="收起报告" title="收起报告，回到历史列表"><Icon name="chev-up" size={16} /></button>}
            <span className="market-report-meta">
              {phase === "done" && elapsedS !== null
                ? `数据：${actualSourceLabel} · AI：${provider} · ${elapsedS}s · ${query}`
                : phase === "synthesizing"
                  ? `${provider || "AI"} 生成中…`
                  : ""}
            </span>
            {report && (
              <div className="market-report-actions">
                <button onClick={handleCopy} className="market-btn market-btn-copy">
                  {copyLabel}
                </button>
                {/* Download dropdown */}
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
                        <span className="market-dl-label">Markdown 原文</span>
                      </button>
                      <button className="market-dl-item" onClick={handleDownloadCsv}>
                        <span className="market-dl-ext csv">.csv</span>
                        <span className="market-dl-label">表格数据</span>
                      </button>
                      <button className="market-dl-item" onClick={handleDownloadHtml}>
                        <span className="market-dl-ext html">.html</span>
                        <span className="market-dl-label">网页报告</span>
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
                  历史报告 · {new Date(archived.ts).toLocaleString("zh-CN")} · {archived.data_source?dataSourceMeta(archived.data_source as DataSourceId, "market").name:"来源未记录"}。
                  仅反映当时已采集的样本。未记录的采集时间、样本量和名次无法追溯。
                </p>}
                <MarkdownReport text={report} />
                {phase === "synthesizing" && <span className="cursor-blink">▋</span>}
              </>
            )}
          </div>
        </div>
      )}


      {/* Deep analysis panel — visible after report is done */}
      {!jobId && phase === "done" && report && (
        <DeepAnalysisPanel types={ANALYSIS_TYPES} query={query} marketplace={marketplace} report={report} />
      )}

      {/* 历史：页面空着时摆在表单下面，看报告时收进右侧抽屉 */}
      <ReportHistory inline={idle} open={historyOpen} onClose={closeHistory}
                     onClear={merged.length ? handleClearHistory : undefined} rows={historyRows} />
    </div>
  );
}


// ─── Download Utilities ───────────────────────────────────────────────────────

function triggerDownload(content: string, filename: string, mime: string) {
  saveText(content, filename, mime);
}

function stripMd(text: string): string {
  return text
    .replace(/\*\*(.+?)\*\*/g, "$1")
    .replace(/\*(.+?)\*/g, "$1")
    .replace(/`(.+?)`/g, "$1")
    .trim();
}

interface HtmlChartSpec {
  id: string;
  type: "line" | "bar" | "doughnut";
  title: string;
  labels: string[];
  datasets: Array<{ label: string; data: number[]; color: string }>;
}

// HTML: render full standalone page with Chart.js visualizations + print-friendly light theme.
function markdownToHtmlPage(
  text: string,
  query: string,
  marketplace: string,
  provider: string,
  elapsedS: number | null,
  dataSource: string,
): string {
  const chartSpecs: HtmlChartSpec[] = [];
  const body = buildHtmlWithCharts(text, chartSpecs);
  const date = new Date().toLocaleString("zh-CN");
  const hasCharts = chartSpecs.length > 0;
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>市场调研：${esc(query)} (${esc(marketplace)})</title>
<style>
  *,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
  body{font-family:'Segoe UI',system-ui,-apple-system,sans-serif;font-size:14px;line-height:1.8;color:#1a1a2e;background:#fff;max-width:960px;margin:0 auto;padding:36px 28px 72px}
  .rpt-header{border-bottom:3px solid #16a34a;padding-bottom:18px;margin-bottom:32px}
  .rpt-header h1{font-size:22px;color:#1a1a2e;font-weight:700;margin-bottom:8px;display:flex;align-items:center;gap:10px}
  .rpt-header h1 .ico{color:#16a34a}
  .rpt-meta{font-size:12px;color:#6b7280;display:flex;flex-wrap:wrap;gap:6px 20px}
  h1{font-size:19px;font-weight:700;color:#1a1a2e;border-bottom:2px solid #16a34a;padding-bottom:8px;margin:28px 0 14px}
  h2{font-size:16px;font-weight:600;color:#1a1a2e;margin:22px 0 10px;padding-left:10px;border-left:3px solid #16a34a}
  h3{font-size:14px;font-weight:600;color:#374151;margin:16px 0 8px}
  p{margin:6px 0;color:#374151}
  ul,ol{padding-left:22px;margin:8px 0}
  li{margin:4px 0;line-height:1.7;color:#374151}
  ul li::marker{color:#16a34a}
  blockquote{border-left:3px solid #16a34a;padding:6px 0 6px 16px;color:#6b7280;font-style:italic;margin:10px 0;background:#f0fdf4;border-radius:0 4px 4px 0}
  hr{border:none;border-top:1px solid #e5e7eb;margin:20px 0}
  code{background:#f0fdf4;padding:2px 6px;border-radius:4px;font-family:'JetBrains Mono','Fira Code',monospace;font-size:0.87em;color:#166534;border:1px solid #bbf7d0}
  pre{background:#f8fafb;border:1px solid #e5e7eb;border-radius:8px;padding:14px 18px;overflow-x:auto;margin:14px 0}
  pre .lang{font-size:10px;color:#9ca3af;letter-spacing:.06em;margin-bottom:8px;text-transform:uppercase}
  pre code{background:none;border:none;padding:0;font-size:12.5px;color:#1f2937;white-space:pre}
  table{border-collapse:collapse;width:100%;margin:14px 0;font-size:13px;border-radius:8px;overflow:hidden;box-shadow:0 1px 4px rgba(0,0,0,.06)}
  thead{background:#f0fdf4}
  th{text-align:left;padding:9px 14px;border-bottom:2px solid #16a34a;font-weight:600;color:#1a1a2e;white-space:nowrap;font-size:12px;letter-spacing:.02em}
  td{padding:8px 14px;border-bottom:1px solid #f3f4f6;color:#374151;vertical-align:top}
  tr:last-child td{border-bottom:none}
  tbody tr:hover td{background:#fafff9}
  strong{font-weight:600;color:#111827}
  em{font-style:italic;color:#6b7280}
  .chart-wrap{margin:6px 0 28px;background:#fafff9;border:1px solid #dcfce7;border-radius:10px;padding:16px 20px}
  .chart-wrap canvas{max-height:300px}
  @media print{
    body{max-width:100%;padding:20px}
    .rpt-header{page-break-after:avoid}
    table,h2,h3,.chart-wrap{page-break-inside:avoid}
    pre{white-space:pre-wrap;word-break:break-word}
  }
</style>
</head>
<body>
<div class="rpt-header">
  <h1><span class="ico">◈</span> 亚马逊市场调研报告</h1>
  <div class="rpt-meta">
    <span>🔍 ${esc(query)}</span>
    <span>🌍 ${esc(marketplace)}</span>
    <span>📅 ${date}</span><span>📊 ${esc(dataSource)}</span>${provider ? `\n    <span>🤖 ${esc(provider)}</span>` : ""}${elapsedS !== null ? `\n    <span>⏱ ${elapsedS}s</span>` : ""}
  </div>
</div>
${body}
${hasCharts ? `<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.3/dist/chart.umd.min.js"></script>\n<script>${buildChartInitJs(chartSpecs)}</script>` : ""}
</body>
</html>`;
}

function markdownToHtml(text: string): string {
  const lines = text.split("\n");
  const out: string[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Code fence
    if (line.startsWith("```")) {
      const lang = esc(line.slice(3).trim());
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) {
        codeLines.push(esc(lines[i]));
        i++;
      }
      out.push(`<pre>${lang ? `<div class="lang">${lang}</div>` : ""}<code>${codeLines.join("\n")}</code></pre>`);
      i++;
      continue;
    }

    // Table
    if (line.startsWith("|") && i + 1 < lines.length && isTableDivider(lines[i + 1])) {
      const headers = parseCells(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].startsWith("|")) {
        rows.push(parseCells(lines[i]));
        i++;
      }
      const ths = headers.map((h) => `<th>${inlineToHtml(h)}</th>`).join("");
      const trs = rows.map((row) => "<tr>" + row.map((c) => `<td>${inlineToHtml(c)}</td>`).join("") + "</tr>").join("\n");
      out.push(`<table><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>`);
      continue;
    }

    if (line.startsWith("# "))        out.push(`<h1>${inlineToHtml(line.slice(2))}</h1>`);
    else if (line.startsWith("## "))  out.push(`<h2>${inlineToHtml(line.slice(3))}</h2>`);
    else if (line.startsWith("### ")) out.push(`<h3>${inlineToHtml(line.slice(4))}</h3>`);
    else if (line.startsWith("> "))   out.push(`<blockquote><p>${inlineToHtml(line.slice(2))}</p></blockquote>`);
    else if (line.startsWith("- ") || line.startsWith("* ")) out.push(`<ul><li>${inlineToHtml(line.slice(2))}</li></ul>`);
    else if (/^\d+\. /.test(line))    out.push(`<ol><li>${inlineToHtml(line.replace(/^\d+\. /, ""))}</li></ol>`);
    else if (line.startsWith("---") || line.startsWith("===")) out.push("<hr>");
    else if (line.trim() === "")      out.push("");
    else                              out.push(`<p>${inlineToHtml(line)}</p>`);

    i++;
  }

  // Merge adjacent list items so they form a single <ul>/<ol>
  return out.join("\n")
    .replace(/<\/ul>\n<ul>/g, "")
    .replace(/<\/ol>\n<ol>/g, "");
}

function inlineToHtml(text: string): string {
  return esc(text)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\*(.+?)\*/g, "<em>$1</em>")
    .replace(/`(.+?)`/g, "<code>$1</code>");
}

function parseNum(s: string | undefined): number {
  if (!s) return NaN;
  return parseFloat(s.replace(/[,，%％万亿\s]/g, "").trim());
}

function detectChartForTable(
  heading: string,
  headers: string[],
  rows: string[][],
  chartId: string,
): HtmlChartSpec | null {
  const firstColVals = rows.map((r) => (r[0] || "").trim());

  // Monthly trend → line chart
  const isMonthly =
    /趋势|月度|淡旺季|月份|搜索趋势/.test(heading) ||
    firstColVals.filter((v) => /^\d{1,2}月$/.test(v)).length >= 6;

  if (isMonthly) {
    const numericCols: number[] = [];
    for (let ci = 1; ci < headers.length; ci++) {
      const vals = rows.map((r) => parseNum(r[ci]));
      if (vals.filter((v) => !isNaN(v)).length >= Math.floor(rows.length * 0.5)) {
        numericCols.push(ci);
      }
    }
    if (numericCols.length === 0) return null;
    const palette = ["#16a34a", "#3b82f6", "#f59e0b"];
    return {
      id: chartId,
      type: "line",
      title: heading || "月度趋势",
      labels: firstColVals,
      datasets: numericCols.slice(0, 3).map((ci, i) => ({
        label: headers[ci] || `指标${i + 1}`,
        data: rows.map((r) => parseNum(r[ci])),
        color: palette[i % 3],
      })),
    };
  }

  // Price distribution → bar chart
  const isPriceDist =
    /价格区间|价格带|价格分布/.test(heading) ||
    /价格区间|价格段/.test(headers[0] || "");
  if (isPriceDist) {
    const preferOrder = ["产品数", "asin数", "月销量", "月均销量", "占比", "数量", "销售额"];
    let targetCol = 1;
    for (const pref of preferOrder) {
      const idx = headers.findIndex((h) => h.toLowerCase().includes(pref.toLowerCase()));
      if (idx > 0) { targetCol = idx; break; }
    }
    return {
      id: chartId,
      type: "bar",
      title: heading || "价格区间分布",
      labels: firstColVals,
      datasets: [{ label: headers[targetCol] || "数量", data: rows.map((r) => parseNum(r[targetCol])), color: "#16a34a" }],
    };
  }

  // Market share → doughnut
  const shareColIdx = headers.findIndex((h) => /市场份额|占比|份额/.test(h));
  if (
    shareColIdx > 0 &&
    rows.length <= 12 &&
    /市场格局|垄断|竞争格局|份额|top|TOP/.test(heading)
  ) {
    return {
      id: chartId,
      type: "doughnut",
      title: heading || "市场份额",
      labels: firstColVals.slice(0, 8),
      datasets: [{ label: "市场份额", data: rows.slice(0, 8).map((r) => parseNum(r[shareColIdx])), color: "#16a34a" }],
    };
  }

  return null;
}

function buildHtmlWithCharts(text: string, chartSpecs: HtmlChartSpec[]): string {
  const lines = text.split("\n");
  const out: string[] = [];
  let i = 0;
  let currentHeading = "";
  let chartCounter = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (line.startsWith("```")) {
      const lang = esc(line.slice(3).trim());
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) {
        codeLines.push(esc(lines[i]));
        i++;
      }
      out.push(`<pre>${lang ? `<div class="lang">${lang}</div>` : ""}<code>${codeLines.join("\n")}</code></pre>`);
      i++;
      continue;
    }

    if (line.startsWith("|") && i + 1 < lines.length && isTableDivider(lines[i + 1])) {
      const headers = parseCells(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].startsWith("|")) {
        rows.push(parseCells(lines[i]));
        i++;
      }
      const ths = headers.map((h) => `<th>${inlineToHtml(h)}</th>`).join("");
      const trs = rows
        .map((row) => "<tr>" + row.map((c) => `<td>${inlineToHtml(c)}</td>`).join("") + "</tr>")
        .join("\n");
      out.push(`<table><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>`);

      const chartId = `chrt${chartCounter++}`;
      const spec = detectChartForTable(
        currentHeading,
        headers.map(stripMd),
        rows.map((r) => r.map(stripMd)),
        chartId,
      );
      if (spec) {
        chartSpecs.push(spec);
        out.push(`<div class="chart-wrap"><canvas id="${spec.id}"></canvas></div>`);
      }
      continue;
    }

    if (line.startsWith("# ")) {
      currentHeading = line.slice(2).trim();
      out.push(`<h1>${inlineToHtml(line.slice(2))}</h1>`);
    } else if (line.startsWith("## ")) {
      currentHeading = line.slice(3).trim();
      out.push(`<h2>${inlineToHtml(line.slice(3))}</h2>`);
    } else if (line.startsWith("### ")) {
      currentHeading = line.slice(4).trim();
      out.push(`<h3>${inlineToHtml(line.slice(4))}</h3>`);
    } else if (line.startsWith("> ")) {
      out.push(`<blockquote><p>${inlineToHtml(line.slice(2))}</p></blockquote>`);
    } else if (line.startsWith("- ") || line.startsWith("* ")) {
      out.push(`<ul><li>${inlineToHtml(line.slice(2))}</li></ul>`);
    } else if (/^\d+\. /.test(line)) {
      out.push(`<ol><li>${inlineToHtml(line.replace(/^\d+\. /, ""))}</li></ol>`);
    } else if (line.startsWith("---") || line.startsWith("===")) {
      out.push("<hr>");
    } else if (line.trim() === "") {
      out.push("");
    } else {
      out.push(`<p>${inlineToHtml(line)}</p>`);
    }
    i++;
  }

  return out.join("\n").replace(/<\/ul>\n<ul>/g, "").replace(/<\/ol>\n<ol>/g, "");
}

function buildChartInitJs(specs: HtmlChartSpec[]): string {
  const js = (s: string) => s.replace(/\\/g, "\\\\").replace(/'/g, "\\'").replace(/[\r\n]/g, "");
  const PALETTE = ["#16a34a","#3b82f6","#f59e0b","#ef4444","#8b5cf6","#06b6d4","#ec4899","#14b8a6","#f97316","#6366f1"];
  const lines: string[] = ["(function(){var C=window.Chart;if(!C)return;"];
  for (const spec of specs) {
    lines.push(`(function(){var el=document.getElementById('${spec.id}');if(!el)return;`);
    const labels = JSON.stringify(spec.labels);
    if (spec.type === "doughnut") {
      const data = JSON.stringify(spec.datasets[0]?.data ?? []).replace(/\bNaN\b/g, "0");
      const colors = JSON.stringify(PALETTE.slice(0, spec.labels.length));
      lines.push(`new C(el,{type:'doughnut',data:{labels:${labels},datasets:[{data:${data},backgroundColor:${colors},borderWidth:2,borderColor:'#fff'}]},options:{responsive:true,plugins:{legend:{position:'right'},title:{display:true,text:'${js(spec.title)}',font:{size:13,weight:'600'}}}}});`);
    } else if (spec.type === "bar") {
      const data = JSON.stringify(spec.datasets[0]?.data ?? []).replace(/\bNaN\b/g, "0");
      const lbl = js(spec.datasets[0]?.label ?? "");
      lines.push(`new C(el,{type:'bar',data:{labels:${labels},datasets:[{label:'${lbl}',data:${data},backgroundColor:'rgba(22,163,74,0.65)',borderColor:'#16a34a',borderWidth:1,borderRadius:4}]},options:{responsive:true,plugins:{legend:{display:false},title:{display:true,text:'${js(spec.title)}',font:{size:13,weight:'600'}}},scales:{y:{beginAtZero:true,grid:{color:'#f3f4f6'}}}}});`);
    } else {
      const datasets = spec.datasets.map((ds) => {
        const data = JSON.stringify(ds.data).replace(/\bNaN\b/g, "null");
        return `{label:'${js(ds.label)}',data:${data},borderColor:'${ds.color}',backgroundColor:'${ds.color}22',tension:0.4,fill:false,pointRadius:4,pointHoverRadius:6}`;
      }).join(",");
      lines.push(`new C(el,{type:'line',data:{labels:${labels},datasets:[${datasets}]},options:{responsive:true,plugins:{title:{display:true,text:'${js(spec.title)}',font:{size:13,weight:'600'}}},scales:{y:{grid:{color:'#f3f4f6'}},x:{grid:{display:false}}}}});`);
    }
    lines.push("})();");
  }
  lines.push("})();");
  return lines.join("\n");
}

function esc(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
