import { useEffect, useState } from "react";
import { MarkdownReport, relativeTime, triggerDownload } from "../../../lib/reportFormat";
import { KeywordResult, CompetitorResult, TrafficResult } from "./resultViews";
import { insightDelete, insightJobs, type InsightJobMeta } from "../../../api/insight";
import JobView from "../insight/JobView";
import { RecentList } from "../insight/DeepTool";
import Icon from "../../../components/Icon";

interface Entry {
  id: string;
  tool: string;
  title: string;
  query: string;
  country: string;
  provider: string;
  elapsed_s: number;
  ts: number;
  report: string;
}

// 结构化条目（关键词/竞品/流量面板保存的原始 JSON 结果）→ 解析出数据；
// 解析不出（agent 生成的 Markdown 叙述报告）返回 null 走 MarkdownReport。
function parseStructured(e: Entry): any | null {
  if (!["keyword", "competitor", "traffic"].includes(e.tool)) return null;
  const text = (e.report || "").trim();
  if (!text.startsWith("{")) return null;
  try { return JSON.parse(text); } catch { return null; }
}

function StructuredView({ entry, data }: { entry: Entry; data: any }) {
  if (entry.tool === "keyword") return <KeywordResult data={data} keyword={entry.query} />;
  if (entry.tool === "competitor") return <CompetitorResult data={data} asin={entry.query} />;
  return <TrafficResult data={data} asin={entry.query} />;
}

export default function DeepHistory() {
  const [rows, setRows] = useState<Entry[]>([]);
  const [active, setActive] = useState<Entry | null>(null);
  const [loading, setLoading] = useState(true);
  // 新报告（统一报告任务，含任务台 deep_generate_report 生成的）；老记录照旧在下面
  const [jobs, setJobs] = useState<InsightJobMeta[] | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const loadJobs = () => { insightJobs({ group: "deep" }).then(setJobs).catch(() => setJobs([])); };
  useEffect(loadJobs, []);

  const load = () => {
    setLoading(true);
    fetch("/api/deep-analysis/history", { credentials: "include" })
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => setRows(Array.isArray(d) ? d : []))
      .catch(() => setRows([]))
      .finally(() => setLoading(false));
  };
  useEffect(load, []);

  const del = async (id: string) => {
    await fetch(`/api/deep-analysis/history/${encodeURIComponent(id)}`, {
      method: "DELETE",
      credentials: "include",
    });
    setActive(null);
    load();
  };

  if (openId) {
    return <JobView id={openId} onBack={() => { setOpenId(null); loadJobs(); }} />;
  }

  const removeJob = (id: string) => {
    insightDelete(id).then(() => setJobs((prev) => (prev || []).filter((j) => j.id !== id))).catch(() => {});
  };
  const newList = <RecentList rows={jobs} onOpen={(j) => setOpenId(j.id)} onDelete={removeJob} title="报告" showKind />;

  if (active) {
    const structured = parseStructured(active);
    const slug = `${active.tool}-${active.query}-${active.country}`.replace(/[^\w一-龥.-]+/g, "_");
    return (
      <div>
        <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 12, flexWrap: "wrap" }}>
          <button className="tbtn" style={{ fontSize: "var(--fs-11)" }} onClick={() => setActive(null)}>
            ← 返回历史
          </button>
          <button
            className="tbtn"
            style={{ fontSize: "var(--fs-10)", marginLeft: "auto" }}
            onClick={() =>
              structured
                ? triggerDownload(JSON.stringify(structured, null, 2), `${slug}.json`, "application/json")
                : triggerDownload(active.report, `${slug}.md`, "text/markdown")}
          >
            ⬇ 下载 {structured ? "JSON" : "Markdown"}
          </button>
        </div>
        <div style={{ fontSize: "var(--fs-11)", color: "var(--t3)", marginBottom: 8 }}>
          {active.title} · {active.query} · {active.country} · {relativeTime(active.ts * 1000)}
        </div>
        {structured ? (
          <StructuredView entry={active} data={structured} />
        ) : (
          <div className="market-report-body">
            <MarkdownReport text={active.report} />
          </div>
        )}
      </div>
    );
  }

  if (loading) return <div className="ins-tool">{newList}</div>;
  if (rows.length === 0) return <div className="ins-tool">{newList}</div>;

  return (
    <div className="ins-tool">
    {newList}
    <section className="dsx-card ins-recent">
    <div className="sel-block-hd">早期记录<span className="ins-muted">改版前的格式，只读</span></div>
    <ul className="ins-rows">
      {rows.map((e) => (
        <li key={e.id}>
          <button type="button" className="ins-row" onClick={() => setActive(e)}>
            <span className="ins-row-title"><span className="ins-row-kind">{e.title}</span>{e.query}</span>
            <span className="ins-row-meta">
              <span>{e.country}</span>
              <span>{e.provider || "ivyea-agent"}</span>
              <span>{relativeTime(e.ts * 1000)}</span>
            </span>
          </button>
          <button type="button" className="ins-row-del" onClick={() => del(e.id)} title="删除" aria-label="删除">
            <Icon name="x" size={14} />
          </button>
        </li>
      ))}
    </ul>
    </section>
    </div>
  );
}
