/**
 * 产物预览的正文：按 kind 分发到各自的画法。外壳（抽屉、下载、全屏）在 ArtifactDrawer。
 *
 * | kind     | 怎么画                                                    |
 * |----------|-----------------------------------------------------------|
 * | markdown / doc | 正文（Word 由服务端转成 markdown）                  |
 * | csv / table    | 表格（table = 对话里的 markdown 表格，可下载 xlsx）  |
 * | sheet    | Excel：多工作表切换                                       |
 * | slides   | PPT：逐页文字 + 备注                                      |
 * | text     | 等宽原文                                                  |
 * | html     | 沙箱 iframe，静态 / 运行两档（见 htmlSandbox.ts）         |
 * | mermaid  | 流程图（mermaid 按需加载，画成 <img> 里的 svg）           |
 * | svg      | <img> 里的 svg（<img> 不跑 svg 里的脚本）                 |
 * | image / pdf / video / audio | 原生元素，走 raw inline                 |
 * | binary   | 只给下载，说清为什么                                      |
 */
import { useEffect, useMemo, useState } from "react";
import { MarkdownReport } from "../../lib/reportFormat";
import { errText } from "../../lib/errText";
import { binaryNote, type ArtifactPayload, type ArtifactSource, type SheetData } from "../../lib/artifactPreview";
import { sandboxAttr, sandboxDoc, type HtmlMode } from "./htmlSandbox";

/** 要先拿内容才能画的类型（其余直接用 rawUrl） */
const NEEDS_PAYLOAD = new Set(["markdown", "csv", "text", "html", "mermaid", "svg", "sheet", "slides", "doc", "table"]);

export function needsPayload(kind: string): boolean {
  return NEEDS_PAYLOAD.has(kind);
}

/**
 * csv 切行切列。**不做完整的 RFC 4180 解析**：这是预览，不是导入。引号里带逗号的字段会被切错，
 * 但用户看的是「这份表大概长什么样」—— 真要精确读，下载下来用表格软件打开。
 */
export function parseCsv(text: string, limit = 500): string[][] {
  const sep = text.includes("\t") && !text.includes(",") ? "\t" : ",";
  return text
    .split(/\r?\n/)
    .filter((l) => l.length > 0)
    .slice(0, limit)
    .map((line) => line.split(sep));
}

/** 拿内容：inline 直接用，否则调 load。 */
export function usePayload(src: ArtifactSource) {
  const [data, setData] = useState<ArtifactPayload | null>(src.inline || null);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (src.inline) {
      setData(src.inline);
      setErr("");
      return;
    }
    if (!needsPayload(src.kind) || src.exists === false || !src.load) return;
    let alive = true;
    setLoading(true);
    setErr("");
    setData(null);
    src
      .load()
      .then((d) => alive && setData(d))
      // 走 errText：422 的 detail 可能是对象数组，直接渲染会把整页崩掉；服务端给的「文件太大 /
      // 加了密码」这类原因要原样露出来，不能只写「加载失败」。
      .catch((e) => alive && setErr(errText(e, "读不到这个文件")))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [src]);
  return { data, err, loading };
}

function Grid({ rows, header = true, numbered = false }: { rows: (string | number | boolean)[][]; header?: boolean; numbered?: boolean }) {
  if (!rows.length) return <div className="apv-note">这张表是空的。</div>;
  const width = Math.max(...rows.map((r) => r.length));
  const pad = (r: (string | number | boolean)[]) => [...r, ...Array(Math.max(0, width - r.length)).fill("")];
  const [head, ...body] = header ? rows : [[], ...rows];
  return (
    <div className="apv-grid-wrap scroll-thin">
      <table className="apv-grid">
        {header && (
          <thead>
            <tr>
              {numbered && <th className="apv-rn" />}
              {pad(head).map((c, j) => <th key={j}>{String(c)}</th>)}
            </tr>
          </thead>
        )}
        <tbody>
          {body.map((r, i) => (
            <tr key={i}>
              {numbered && <td className="apv-rn">{i + 2}</td>}
              {pad(r).map((c, j) => (
                <td key={j} className={typeof c === "number" ? "num" : undefined}>{String(c)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SheetView({ sheets }: { sheets: SheetData[] }) {
  const [at, setAt] = useState(0);
  if (!sheets.length) return <div className="apv-note">这个工作簿里没有工作表。</div>;
  const s = sheets[Math.min(at, sheets.length - 1)];
  return (
    <div className="apv-sheet">
      {sheets.length > 1 && (
        <div className="apv-tabs scroll-thin" role="tablist">
          {sheets.map((sh, i) => (
            <button key={i} type="button" role="tab" aria-selected={i === at}
              className={"apv-tab" + (i === at ? " on" : "")} onClick={() => setAt(i)}>
              {sh.name}
            </button>
          ))}
        </div>
      )}
      {(s.truncated || s.cols_truncated) && (
        <div className="apv-trunc">
          {s.truncated && `只显示前 ${s.rows.length} 行（共 ${s.total_rows} 行）`}
          {s.truncated && s.cols_truncated && "，"}
          {s.cols_truncated && "列太多，后面的列没显示"}
          —— 下载下来看全部
        </div>
      )}
      <Grid rows={s.rows} numbered />
    </div>
  );
}

function SlidesView({ slides }: { slides: NonNullable<ArtifactPayload["slides"]> }) {
  if (!slides.length) return <div className="apv-note">这份演示文稿没有幻灯片。</div>;
  return (
    <div className="apv-slides">
      {slides.map((s) => (
        <section key={s.index} className="apv-slide">
          <div className="apv-slide-no">{s.index}</div>
          <div className="apv-slide-main">
            {s.title && <h3 className="apv-slide-title">{s.title}</h3>}
            {s.texts.map((t, i) => <p key={i} className="apv-slide-line">{t}</p>)}
            {!s.title && !s.texts.length && <p className="apv-slide-line muted">（这一页只有图片或图形）</p>}
            {s.notes && <div className="apv-slide-notes"><b>备注</b>{s.notes}</div>}
          </div>
        </section>
      ))}
    </div>
  );
}

function svgUrl(svg: string): string {
  return "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
}

let mermaidSeq = 0;

function MermaidView({ code }: { code: string }) {
  const [svg, setSvg] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => {
    let alive = true;
    setErr("");
    setSvg("");
    // 按需加载：mermaid 有几 MB，只在真要画流程图时下载
    import("mermaid")
      .then(async ({ default: mermaid }) => {
        // strict：不执行图里的点击回调 / 脚本；htmlLabels 关掉 —— 结果放进 <img>，
        // <img> 里的 svg 画不出 foreignObject，带 HTML 标签的节点会是空的
        mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: "neutral", htmlLabels: false, flowchart: { htmlLabels: false } });
        const { svg: out } = await mermaid.render(`apv-mmd-${++mermaidSeq}`, code);
        if (alive) setSvg(out);
      })
      .catch((e) => alive && setErr(String((e as Error)?.message || e).slice(0, 400)));
    return () => {
      alive = false;
    };
  }, [code]);
  if (err) {
    return (
      <div className="apv-pad">
        <div className="apv-note apv-err">画不出来：图的写法有错 —— {err}</div>
        <pre className="apv-pre scroll-thin">{code}</pre>
      </div>
    );
  }
  if (!svg) return <div className="apv-note">正在画图…</div>;
  return <div className="apv-center"><img className="apv-img" src={svgUrl(svg)} alt="流程图" /></div>;
}

export type PayloadState = ReturnType<typeof usePayload>;

/** 自己取内容的版本（嵌在别处直接用）。外壳要和正文共用内容时用 {@link ArtifactContent}。 */
export default function ArtifactView({ src, htmlMode = "static" }: { src: ArtifactSource; htmlMode?: HtmlMode }) {
  const state = usePayload(src);
  return <ArtifactContent src={src} htmlMode={htmlMode} state={state} />;
}

export function ArtifactContent({ src, htmlMode = "static", state }: { src: ArtifactSource; htmlMode?: HtmlMode; state: PayloadState }) {
  const { data, err, loading } = state;
  const text = data?.text || "";
  const csvRows = useMemo(() => (src.kind === "csv" ? parseCsv(text) : []), [src.kind, text]);
  const raw = src.rawUrl ? src.rawUrl(false) : "";

  if (src.exists === false) {
    return <div className="apv-note">这个文件已经不在磁盘上了 —— 它被删除、移动或改名了。</div>;
  }
  switch (src.kind) {
    case "image":
      return <div className="apv-center"><img className="apv-img" src={raw} alt={src.name} /></div>;
    case "pdf":
      return <iframe className="apv-frame" title={src.name} src={raw} />;
    case "video":
      // preload=metadata：先只拿时长和首帧，点了播放才下整段；服务端支持 Range，能拖进度条
      return <div className="apv-center"><video className="apv-video" src={raw} controls preload="metadata" playsInline /></div>;
    case "audio":
      return <div className="apv-center apv-audio-wrap"><audio className="apv-audio" src={raw} controls preload="metadata" /></div>;
    case "binary":
      return <div className="apv-note">{binaryNote(src.name)}</div>;
  }
  if (loading || (!data && !err)) return <div className="apv-note">读取中…</div>;
  if (err) return <div className="apv-note apv-err">{err}</div>;
  switch (src.kind) {
    case "markdown":
    case "doc":
      return <div className="apv-md"><MarkdownReport text={text} /></div>;
    case "csv":
      return <Grid rows={csvRows} />;
    case "table":
      return <Grid rows={data?.rows || []} />;
    case "sheet":
      return <SheetView sheets={data?.sheets || []} />;
    case "slides":
      return <SlidesView slides={data?.slides || []} />;
    case "html":
      return (
        <iframe
          key={htmlMode}
          className="apv-frame apv-html"
          title={src.name}
          sandbox={sandboxAttr(htmlMode)}
          srcDoc={sandboxDoc(text, htmlMode)}
        />
      );
    case "mermaid":
      return <MermaidView code={text} />;
    case "svg":
      return <div className="apv-center"><img className="apv-img" src={svgUrl(text)} alt={src.name} /></div>;
    default:
      return <pre className="apv-pre scroll-thin">{text}</pre>;
  }
}
