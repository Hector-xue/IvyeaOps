/* 一份统一报告任务：跑的时候显示步骤进度（可停止、可切走），跑完显示报告头 + 文档。
   报告在后台跑、跑完落盘：中途离开页面不丢，回来从历史里打开就是。 */
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button, Notice, Pill, Skeleton } from "../../../components/ds";
import Icon from "../../../components/Icon";
import {
  insightCancel, downloadInsight, type InsightFormat, insightError, insightJob, type InsightJob, type Tone,
} from "../../../api/insight";
import { StepList } from "../selection/Report";
import { StepDots } from "../selection/ui";
import DocView from "./DocView";
import { JOB_ACTIONS } from "./actions";

const POLL_MS = 1500;

function fmtElapsed(s: number): string {
  if (s < 60) return `${s} 秒`;
  if (s < 3600) return `${Math.floor(s / 60)} 分 ${s % 60} 秒`;
  return `${Math.floor(s / 3600)} 小时 ${Math.floor((s % 3600) / 60)} 分`;
}

export function pillTone(t: Tone | undefined): "good" | "warn" | "bad" | "brand" | "info" | "neutral" {
  return t === "good" || t === "warn" || t === "bad" || t === "brand" || t === "info" ? t : "neutral";
}

/** 按 id 拉任务，没跑完就每 1.5 秒拉一次。onUpdate 让外面（历史列表）同步状态。 */
export function useInsightJob(id: string | null, onUpdate?: (job: InsightJob) => void) {
  const [job, setJob] = useState<InsightJob | null>(null);
  const [error, setError] = useState("");
  const cb = useRef(onUpdate);
  cb.current = onUpdate;
  useEffect(() => {
    setJob(null);
    setError("");
    if (!id) return;
    let alive = true;
    let timer: number | undefined;
    const tick = async () => {
      try {
        const j = await insightJob(id);
        if (!alive) return;
        setJob(j);
        cb.current?.(j);
        if (j.status === "queued" || j.status === "running") timer = window.setTimeout(tick, POLL_MS);
      } catch (e) {
        if (!alive) return;
        setError(insightError(e, "读取报告失败"));
      }
    };
    void tick();
    return () => { alive = false; if (timer) window.clearTimeout(timer); };
  }, [id]);
  return { job, error, setJob };
}

export default function JobView({ id, onBack, onUpdate, askPrompt }: {
  id: string;
  onBack?: () => void;
  onUpdate?: (job: InsightJob) => void;
  /** 「在任务台追问」预填的问题；不给就用通用的一句。 */
  askPrompt?: (job: InsightJob) => string;
}) {
  const { job, error, setJob } = useInsightJob(id, onUpdate);
  const [stopping, setStopping] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const running = !!job && (job.status === "queued" || job.status === "running");

  useEffect(() => {
    if (!running || !job?.created_at) return;
    const start = new Date(job.created_at).getTime();
    const t = window.setInterval(() => setElapsed(Math.max(0, Math.round((Date.now() - start) / 1000))), 1000);
    return () => window.clearInterval(t);
  }, [running, job?.created_at]);

  if (error) return <Notice tone="bad">{error}</Notice>;
  if (!job) return <section className="dsx-card sel-wait"><Skeleton rows={4} /></section>;

  const stop = async () => {
    setStopping(true);
    try {
      await insightCancel(job.id);
      setJob({ ...job, status: "cancelled" });
    } catch {
      /* 已经跑完了就停不了，下次轮询会拿到真实状态 */
    } finally {
      setStopping(false);
    }
  };

  if (job.status !== "done" || !job.result?.doc) {
    return (
      <section className="dsx-card sel-wait dsx-enter">
        <div className="sel-head-main">
          {onBack && <button type="button" className="sel-back" onClick={onBack} aria-label="收起报告" title="收起报告，回到列表"><Icon name="chev-up" size={16} /></button>}
          <div className="sel-head-titles">
            <div className="sel-head-kicker">{job.kind_label} · {job.unit==="次网页读取"?<>本机数据仓 · 已读网页 {job.spent||0} 次</>:<>预计约 {job.estimate} {job.unit || "点"}{job.spent ? ` · 已扣 ${job.spent} ${job.unit || "点"}` : ""}</>}</div>
            <h2>{job.title}</h2>
          </div>
          {running && <Button kind="ghost" icon="stop" onClick={stop} disabled={stopping}>停止</Button>}
        </div>
        {job.status === "failed" && <Notice tone="bad">{job.error || "失败了"}</Notice>}
        {job.status === "cancelled" && <Notice>{job.unit==="次网页读取"?"已停止生成，已完成的网页读取保留在本机。":"已停止。已经发出的调用照常扣点，之后的没再发。"}</Notice>}
        <StepList job={job} />
        {running && <div className="sel-muted">后台在跑（已 {fmtElapsed(elapsed)}），可以切走，跑完会留在历史里。</div>}
      </section>
    );
  }

  const doc = job.result.doc;
  return (
    <div className="sel-report ins-report dsx-enter">
      <Head job={job} onBack={onBack} askPrompt={askPrompt} />
      {(job.result.warnings || []).length > 0 && (
        <Notice tone="warn">{(job.result.warnings || []).join("；")}</Notice>
      )}
      <DocView doc={doc} />
    </div>
  );
}

function Head({ job, onBack, askPrompt }: { job: InsightJob; onBack?: () => void; askPrompt?: (job: InsightJob) => string }) {
  const navigate = useNavigate();
  const doc = job.result!.doc;
  const Action = JOB_ACTIONS[job.kind];
  const [failed, setFailed] = useState(false);
  const download = (fmt: InsightFormat) => {
    setFailed(false);
    void downloadInsight(job.id, fmt).catch(() => setFailed(true));
  };
  const ask = () => {
    const q = askPrompt ? askPrompt(job)
      : `附件是一份「${doc.title}」报告（数字都由程序从数据源算出）。请先读完，再回答我的问题：`;
    navigate(`/console?q=${encodeURIComponent(q)}&insight=${encodeURIComponent(job.id)}`);
  };
  return (
    <section className="dsx-card sel-head">
      <div className="sel-head-main">
        {onBack && <button type="button" className="sel-back" onClick={onBack} aria-label="收起报告" title="收起报告，回到列表"><Icon name="chev-up" size={16} /></button>}
        <div className="sel-head-titles">
          {doc.kicker && <div className="sel-head-kicker">{doc.kicker}</div>}
          <h2>{doc.title}</h2>
          {doc.verdict && (
            <div className="sel-head-verdict">
              <Pill tone={pillTone(doc.verdict.tone)} dot>{doc.verdict.label}</Pill>
              {doc.verdict_text && <span>{doc.verdict_text}</span>}
            </div>
          )}
        </div>
        <span className="ins-head-acts">
          {Action && <Action job={job} />}
          <Button kind="secondary" icon="console" onClick={ask} title="把这份报告作为附件带进任务台，接着问">在任务台追问</Button>
        </span>
      </div>
      <div className="sel-head-foot">
        <StepDots steps={job.steps} />
        <span className="sel-muted">
          {doc.meta}
          {job.finished_at ? ` · ${new Date(job.finished_at).toLocaleString("zh-CN", { hour12: false })}` : ""}
        </span>
        <span className="sel-head-dl">
          {failed && <span role="alert">下载失败，请核对登录状态后重试。</span>}
          <button type="button" className="dsx-btn ghost sm" onClick={() => download("html")} title="一个文件，浏览器直接打开就是这份报告（含图表），可打印"><Icon name="download" size={14} />HTML</button>
          <button type="button" className="dsx-btn ghost sm" onClick={() => download("md")}><Icon name="download" size={14} />Markdown</button>
          <button type="button" className="dsx-btn ghost sm" onClick={() => download("xlsx")} title="每张表一个工作表，数字是原始数值，可以再算"><Icon name="download" size={14} />Excel</button>
          <button type="button" className="dsx-btn ghost sm" onClick={() => download("json")}><Icon name="download" size={14} />JSON</button>
        </span>
      </div>
    </section>
  );
}
