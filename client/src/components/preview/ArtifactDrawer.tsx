/**
 * 产物预览的外壳：右侧抽屉（可全屏）+ 头部按钮。正文在 ArtifactView。
 *
 * 右侧抽屉而不是居中弹窗：看的是一份文档，左边的对话得留着 —— 一边对照原文一边看结论是最常见的用法。
 * 真要细看就点「全屏」。
 *
 * 头部按钮按内容来：
 * - HTML：「静态 / 运行」两档（默认静态，见 htmlSandbox）+「新标签打开」；
 * - 文件：「下载」原文件；对话里的表格：「下载 Excel」（服务端生成真 xlsx）；对话里的代码：「下载」成文件。
 */
import { useEffect, useState } from "react";
import Icon from "../Icon";
import { saveBlob, saveText } from "../../lib/saveBlob";
import { errText } from "../../lib/errText";
import { tableToXlsx } from "../../api/preview";
import type { ArtifactSource } from "../../lib/artifactPreview";
import { ArtifactContent, usePayload, type PayloadState } from "./ArtifactView";
import { openHtmlInNewTab, type HtmlMode } from "./htmlSandbox";

export function fmtSize(n: number): string {
  if (!n) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function fmtTime(sec: number): string {
  if (!sec) return "";
  const d = new Date(sec * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/** 对话里的代码块下载时的扩展名 */
const INLINE_EXT: Record<string, string> = { html: "html", svg: "svg", mermaid: "mmd", markdown: "md", text: "txt", csv: "csv" };

function HeadButtons({ src, data, mode, setMode, full, setFull, onMsg }: {
  src: ArtifactSource; data: PayloadState["data"]; mode: HtmlMode; setMode: (m: HtmlMode) => void;
  full: boolean; setFull: (f: boolean) => void; onMsg: (m: string) => void;
}) {
  const html = data?.text || "";
  const [busy, setBusy] = useState(false);

  const downloadTable = async () => {
    const rows = src.inline?.rows || [];
    setBusy(true);
    try {
      saveBlob(await tableToXlsx(rows, src.name), `${src.name}.xlsx`);
    } catch (e) {
      onMsg(errText(e, "生成 Excel 失败"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {src.kind === "html" && (
        <div className="apv-seg" role="group" aria-label="HTML 预览方式">
          <button type="button" className={mode === "static" ? "on" : ""} onClick={() => setMode("static")}
            title="只看样子：不跑脚本、不联网">静态</button>
          <button type="button" className={mode === "run" ? "on" : ""} onClick={() => setMode("run")}
            title="让图表、小工具真跑起来：在隔离沙箱里运行，碰不到你的登录信息，不能往外发数据">运行</button>
        </div>
      )}
      {src.kind === "html" && html && (
        <button type="button" className="cs-btn" title="在新标签页里看（仍在沙箱里）"
          onClick={() => !openHtmlInNewTab(html, mode, src.name) && onMsg("浏览器拦了弹窗：允许本站弹出窗口后再点一次")}>
          新标签
        </button>
      )}
      {src.rawUrl ? (
        <a className="cs-btn" href={src.rawUrl(true)} download={src.name}
          title={src.exists === false ? "文件已不在" : "下载这个文件"} aria-disabled={src.exists === false}>
          下载
        </a>
      ) : src.kind === "table" ? (
        <button type="button" className="cs-btn" disabled={busy} onClick={downloadTable}>
          {busy ? "生成中…" : "下载 Excel"}
        </button>
      ) : src.inline?.text ? (
        <button type="button" className="cs-btn"
          onClick={() => saveText(src.inline?.text || "", `${src.name}.${INLINE_EXT[src.kind] || "txt"}`)}>
          下载
        </button>
      ) : null}
      <button type="button" className="cc-rail-close" onClick={() => setFull(!full)}
        title={full ? "退出全屏" : "全屏"} aria-label={full ? "退出全屏" : "全屏"}>
        <Icon name={full ? "minimize" : "maximize"} size={15} />
      </button>
    </>
  );
}

export default function ArtifactDrawer({ src, onClose }: { src: ArtifactSource; onClose: () => void }) {
  const [mode, setMode] = useState<HtmlMode>("static");
  const [full, setFull] = useState(false);
  const [msg, setMsg] = useState("");
  // 内容只取一次，正文和头部按钮（新标签打开 HTML）共用
  const state = usePayload(src);
  const { data } = state;

  useEffect(() => {
    setMode("static");
    setMsg("");
  }, [src.key]);

  // Esc 关闭：弹层不给键盘出口，等于把人困在里面（全屏时先退全屏）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (full) setFull(false);
      else onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose, full]);

  const truncated = !!data?.truncated;
  return (
    <div className="cfp-bd" onClick={onClose}>
      <div className={"cfp-drawer apv-drawer" + (full ? " full" : "")} onClick={(e) => e.stopPropagation()}
        role="dialog" aria-label={`预览：${src.name}`}>
        <div className="m-head">
          <Icon name="file" size={15} />
          <span className="m-title" title={src.name}>{src.name}</span>
          <HeadButtons src={src} data={data} mode={mode} setMode={setMode} full={full} setFull={setFull} onMsg={setMsg} />
          <button type="button" className="cc-rail-close" onClick={onClose} title="关闭" aria-label="关闭">
            <Icon name="x" size={15} />
          </button>
        </div>
        {(src.path || truncated || (src.exists !== false && src.size)) && (
          <div className="cfp-meta" title={src.path}>
            {src.path && <code>{src.path}</code>}
            {src.exists !== false && !!src.size && <span>{fmtSize(src.size)}</span>}
            {src.exists !== false && !!src.mtime && <span>{fmtTime(src.mtime)}</span>}
            {truncated && <em>内容过大，只显示前 512KB</em>}
          </div>
        )}
        {msg && <div className="apv-runnote apv-err" role="alert">{msg}</div>}
        {mode === "run" && src.kind === "html" && (
          <div className="apv-runnote">正在运行页面里的脚本：隔离沙箱，读不到你的登录信息，也不能往外发数据。</div>
        )}
        <div className="m-body cfp-body apv-body">
          <ArtifactContent src={src} htmlMode={mode} state={state} />
        </div>
      </div>
    </div>
  );
}
