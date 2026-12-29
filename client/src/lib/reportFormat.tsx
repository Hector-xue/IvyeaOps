/**
 * Shared report-formatting helpers: a lightweight Markdown renderer, CSV/HTML
 * exporters, and small utilities. Extracted so multiple workbench pages (market
 * research, launch playbook, …) can render and export AI reports consistently.
 *
 * Pure functions + one presentational React component — no app state.
 */
import React from "react";
import { openLightbox } from "./lightbox";
import { citationSourceLabel, parseCitationSource, requestOpenSource } from "./citationSource";
import { saveText } from "./saveBlob";
import { codePreviewKind, openArtifact } from "./artifactPreview";

// ─── Markdown → React ─────────────────────────────────────────────────────────

/**
 * ⚠️ 导出的是 `React.memo` 包过的版本（见文件末尾的 `MarkdownReport`）。
 * 流式对话里父组件每帧重渲染一次，不 memo 的话**每一轮**的整篇 markdown 都会
 * 跟着重新解析 —— 长报告下这是每秒几十次的整页重排。text 没变就别重算。
 */
/** 多源交叉验证表的「一致性」一列按结论上色。只认这一列，别的表里碰巧出现「一致」两个字不受影响。 */
function verdictTone(header: string | undefined, cell: string): string {
  if ((header || "").trim() !== "一致性") return "";
  const c = cell.trim();
  if (c.startsWith("差异大")) return " md-v-bad";
  if (c.startsWith("有出入")) return " md-v-warn";
  if (c.startsWith("一致")) return " md-v-good";
  return " md-v-muted";
}

/** 短哈希：同一段内容再点一次预览不重开（openArtifact 的 key 用） */
function shortHash(s: string): string {
  let h = 0;
  for (let k = 0; k < s.length; k++) h = (h * 31 + s.charCodeAt(k)) | 0;
  return (h >>> 0).toString(36) + s.length.toString(36);
}

const VIDEO_RE = /\.(mp4|webm|mov|m4v)(\?[^\s)]*)?$/i;
const AUDIO_RE = /\.(mp3|wav|m4a|ogg|aac|flac)(\?[^\s)]*)?$/i;

/** 整行只有一个音视频链接（裸地址或 [名字](地址)）→ 地址；否则空。 */
function soleMedia(line: string): string {
  const t = line.trim();
  const m = /^\[[^\]]*\]\((\S+?)\)$/.exec(t) || /^<?(https?:\/\/\S+?|\/api\/\S+?)>?$/.exec(t);
  const url = m?.[1] || "";
  return url && (VIDEO_RE.test(url) || AUDIO_RE.test(url)) ? url : "";
}

/** markdown 表格的一格 → 纯文字（下载 / 放大看用）：去掉加粗、行内代码、链接语法。 */
function plainCell(c: string): string {
  return c.replace(/\*\*|`/g, "").replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").trim();
}

/** 显示宽度：中文、全角算 2，其余算 1。 */
function textWidth(s: string): number {
  let n = 0;
  for (const ch of s) n += /[\u2e80-\uffef]/.test(ch) ? 2 : 1;
  return n;
}

/**
 * 每一列按内容给个宽窄档，窄地方（任务台右侧栏）的样式据此决定谁不换行、谁有最小宽度。
 * 以前窄栏里四列表格一律按字折行，「暂停后观察7天」被拆成四行、一格一两个字（2026-12-16）。
 * - `md-col-s`：这一列最长的格也不超过 20 个半角宽（约 10 个汉字）—— 一行放得下，别折；
 * - `md-col-l`：有格超过 28 个半角宽 —— 是句子，给最小宽度让它成段折行；
 * - 中间的不标，按浏览器默认分。宽地方（报告页、对话正文）不认这两个类，排版不变。
 */
export function columnSizes(headers: string[], rows: string[][]): string[] {
  return headers.map((h, ci) => {
    let max = 0;
    for (const c of [h, ...rows.map((r) => r[ci] ?? "")]) max = Math.max(max, textWidth(plainCell(c)));
    return max <= 20 ? " md-col-s" : max > 28 ? " md-col-l" : "";
  });
}

/**
 * `artifacts`：对话 / Bot 产出里打开「预览」能力 —— html / svg / mermaid 代码块旁边出「预览」，
 * 表格上方出「放大看」（里面能下载 Excel），整行音视频链接直接给播放器。报告页不开：那里的表格和代码
 * 是报告正文的一部分，多一排按钮是噪音。
 */
function MarkdownReportImpl({ text, artifacts = false }: { text: string; artifacts?: boolean }) {
  if (!text) return null;
  const lines = text.split("\n");
  const elements: React.ReactNode[] = [];
  let i = 0;
  let lastHeading = "";

  while (i < lines.length) {
    const line = lines[i];

    if (line.startsWith("```")) {
      const lang = line.slice(3).trim();
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) {
        codeLines.push(lines[i]);
        i++;
      }
      const code = codeLines.join("\n");
      // 流式输出时代码块还没收尾（没有结束的 ```）就先不给预览：半截 HTML 画出来只会误导
      const closed = i < lines.length;
      const pkind = artifacts && closed ? codePreviewKind(lang, code) : "";
      const label = pkind === "mermaid" ? "流程图" : pkind === "svg" ? "SVG 图" : "网页";
      // 先取出来：lastHeading 是循环里一直在变的 let，闭包里读到的会是最后一个标题
      const pvName = lastHeading || label;
      elements.push(
        <pre key={i} className={"md-pre" + (pkind ? " md-pre-pv" : "")}>
          {(lang || pkind) && (
            <div className="md-pre-lang">
              {lang}
              {pkind && (
                <button type="button" className="md-pv-btn"
                  onClick={() => openArtifact({ key: `md:${pkind}:${shortHash(code)}`, name: pvName, kind: pkind, inline: { text: code } })}>
                  预览{label}
                </button>
              )}
            </div>
          )}
          <code className="md-code">{code}</code>
        </pre>
      );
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
      const tableName = lastHeading || "表格";
      const sizes = columnSizes(headers, rows);
      elements.push(
        <div key={i} className={"md-table-wrap" + (artifacts ? " md-table-pv" : "")}>
          {artifacts && (
            <button type="button" className="md-pv-btn md-pv-table"
              onClick={() => {
                const all = [headers, ...rows].map((r) => r.map(plainCell));
                openArtifact({ key: `md:table:${shortHash(all.join("\n"))}`, name: tableName, kind: "table", inline: { rows: all } });
              }}>
              放大看 · 下载 Excel
            </button>
          )}
          <table className="md-table">
            <thead>
              <tr>
                {headers.map((h, hi) => (
                  <th key={hi} className={"md-th" + sizes[hi]}>
                    {renderInline(h)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, ri) => (
                <tr key={ri} className="md-tr">
                  {row.map((cell, ci) => (
                    <td key={ci} className={"md-td" + (sizes[ci] || "") + verdictTone(headers[ci], cell)}>
                      {renderInline(cell)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    const media = artifacts ? soleMedia(line) : "";
    if (media) {
      elements.push(
        VIDEO_RE.test(media)
          // preload=none：不点播放就不下载，也不在打开对话时就去碰别人的服务器
          ? <video key={i} className="md-video" src={media} controls preload="none" playsInline />
          : <audio key={i} className="md-audio" src={media} controls preload="none" />,
      );
      i++;
      continue;
    }

    const only = soleImage(line);
    if (only) {
      elements.push(mdImage(only.src, only.alt, i, true));
      i++;
      continue;
    }

    const hm = /^#{1,3} (.+)$/.exec(line);
    if (hm) lastHeading = plainCell(hm[1]).slice(0, 40);
    if (line.startsWith("# ")) {
      elements.push(<h1 key={i} className="md-h1">{line.slice(2)}</h1>);
    } else if (line.startsWith("## ")) {
      elements.push(<h2 key={i} className="md-h2">{line.slice(3)}</h2>);
    } else if (line.startsWith("### ")) {
      elements.push(<h3 key={i} className="md-h3">{line.slice(4)}</h3>);
    } else if (line.startsWith("> ")) {
      elements.push(
        <div key={i} className="md-quote">
          {renderInline(line.slice(2))}
        </div>
      );
    } else if (subItem(line)) {
      // 缩进的子项（「  - …」「    1. …」）：模型写汇报常这么分层，以前掉进普通段落、连「- 」一起原样显示
      const it = subItem(line)!;
      elements.push(<div key={i} className={"md-li lv" + it.level}>
        <span className={it.num ? "md-num" : "md-bullet"}>{it.num ? it.num + "." : "◦"}</span><span>{renderInline(it.text)}</span></div>);
    } else if (line.startsWith("- ") || line.startsWith("* ")) {
      elements.push(<div key={i} className="md-li"><span className="md-bullet">•</span><span>{renderInline(line.slice(2))}</span></div>);
    } else if (/^\d+\. /.test(line)) {
      const num = line.match(/^(\d+)\. /)?.[1] ?? "";
      elements.push(<div key={i} className="md-li"><span className="md-num">{num}.</span><span>{renderInline(line.replace(/^\d+\. /, ""))}</span></div>);
    } else if (line.startsWith("---") || line.startsWith("===")) {
      elements.push(<hr key={i} className="md-hr" />);
    } else if (line.trim() === "") {
      elements.push(<div key={i} className="md-gap" />);
    } else {
      elements.push(<div key={i} className="md-p">{renderInline(line)}</div>);
    }

    i++;
  }

  return <>{elements}</>;
}

export const MarkdownReport = React.memo(MarkdownReportImpl);

/** 缩进的列表子项：两个空格（或一个 Tab）算一级，最多三级。顶格的不算（走原来的列表分支）。 */
export function subItem(line: string): { level: number; num: string; text: string } | null {
  const m = /^((?: {2}|\t)+)(?:([-*])|(\d+)\.) (.*)$/.exec(line);
  if (!m) return null;
  const width = m[1].replace(/\t/g, "  ").length;
  return { level: Math.min(3, Math.floor(width / 2)), num: m[3] || "", text: m[4] };
}

export function isTableDivider(line: string): boolean {
  if (!line.startsWith("|")) return false;
  const cells = parseCells(line);
  return cells.length > 0 && cells.every((cell) => /^:?-+:?$/.test(cell));
}

/** 表格可以省略末尾的竖线。反斜线转义的竖线属于单元格，不能使金额和币种串列。 */
export function parseCells(line: string): string[] {
  const cells: string[] = [];
  const row = line.trimEnd();
  let value = "";
  for (let i = row.startsWith("|") ? 1 : 0; i < row.length; i++) {
    const ch = row[i];
    if (ch === "\\" && (row[i + 1] === "|" || row[i + 1] === "\\")) {
      value += row[++i];
    } else if (ch === "|") {
      cells.push(value.trim());
      value = "";
    } else {
      value += ch;
    }
  }
  if (value) cells.push(value.trim());
  return cells;
}

/**
 * 只放行能安全塞进 src/href 的协议。模型的输出等同于外部输入 ——
 * `javascript:` 之类的伪协议必须在这里挡掉，不能指望调用方记得过滤。
 */
function safeUrl(raw: string): string {
  const u = (raw || "").trim();
  if (/^https?:\/\//i.test(u)) return u;
  if (/^data:image\//i.test(u)) return u;
  if (u.startsWith("/")) return u;   // 本站相对路径
  return "";
}

const IMG_EXT = /\.(png|jpe?g|gif|webp|svg|bmp|avif)(\?|#|$)/i;

/** 这个地址看着是不是一张图 —— 决定裸链接渲染成图还是渲染成链接。 */
function looksLikeImage(url: string): boolean {
  return /^data:image\//i.test(url) || IMG_EXT.test(url);
}

/**
 * 点开正文里的图看原图。同一块内容里的图算一组，可以左右翻。
 *
 * 「同一块」靠往上找最近的、装着多张图的祖先来定 —— 渲染器返回的是 fragment，
 * 没有自己的根容器，消费方(任务台 / 各板块报告)的外层类名也各不一样，硬编码
 * 选择器迟早漏掉一处。
 */
function openImageGroup(el: HTMLImageElement): void {
  let scope: HTMLElement = el;
  for (let n: HTMLElement | null = el.parentElement, hop = 0; n && hop < 6; n = n.parentElement, hop++) {
    if (n.querySelectorAll("img.md-img").length > 1) { scope = n; break; }
  }
  const all = scope === el ? [el]
    : [...scope.querySelectorAll<HTMLImageElement>("img.md-img")];
  openLightbox(all.map((n) => ({ src: n.currentSrc || n.src, alt: n.alt })),
               Math.max(all.indexOf(el), 0));
}

/**
 * 正文里的图片。点图看原图；右上角那枚角标带 `data-md-img`，是给任务台用的 ——
 * 它在容器上挂一个委托点击，点一下就把这张图收进输入框当下一轮的原图。
 *
 * 角标默认不显示，由消费方的 CSS 决定要不要露出来(见 workbench.css 里
 * `.cc-answer .md-img-pick`)。渲染器自己仍然不认识任务台：它只负责把钩子留在
 * DOM 上，谁想用谁自己接。
 *
 * ⚠️ `data-md-img` 只挂在角标上，不能挂回 `<img>`：挂上去的话点图会同时触发
 * 「看原图」和容器上那个「收进输入框」的委托，一次点击干两件事。
 */
function mdImage(src: string, alt: string, key: React.Key, block: boolean): React.ReactNode {
  const img = (
    <img
      key="img"
      className={block ? "md-img md-img-block" : "md-img"}
      src={src}
      alt={alt || "生成的图片"}
      loading="lazy"
      /* 配图来自第三方站点，带 Referer 会被防盗链挡掉（实测百度百科图床带
         Referer 直接 403、不带就 200）。图裂了整段回答就毁了，一律不发来源。 */
      referrerPolicy="no-referrer"
      title="点击查看原图"
      onClick={(e) => openImageGroup(e.currentTarget)}
    />
  );
  const pick = (
    <button
      key="pick"
      type="button"
      className="md-img-pick"
      data-md-img={src}
      title="用作下一轮的原图"
      aria-label="用作下一轮的原图"
    >
      ⤴
    </button>
  );
  return (
    <span key={key} className={block ? "md-figure" : "md-img-wrap"}>
      {img}
      {pick}
    </span>
  );
}

/** 整行只有一张图时按大图渲染 —— 出的图挤成一行文字里的小方块等于没出。 */
function soleImage(line: string): { src: string; alt: string } | null {
  const t = line.trim();
  const md = t.match(/^!\[([^\]]*)\]\(([^)\s]+)\)$/);
  if (md) {
    const src = safeUrl(md[2]);
    return src ? { src, alt: md[1] } : null;
  }
  const src = safeUrl(t);
  return src && looksLikeImage(src) && !/\s/.test(t) ? { src, alt: "" } : null;
}

function renderInline(text: string): React.ReactNode {
  const parts: React.ReactNode[] = [];
  //  ![alt](src) | [text](href) | **粗** | `码` | *斜* | 裸链接 | 站内来源协议
  //
  // 最后那一组是引用来源里的 `ivyea://` / `ivyea-upload://`：它们在互联网上没有原文，
  // 原文在系统里。不放行进 href（那是伪协议防线，不能开口子），而是渲染成一个
  // 「查看原文」按钮，由 Console 去站内取。见 lib/citationSource。
  const re = /!\[([^\]]*)\]\(([^)\s]+)\)|\[([^\]]+)\]\(([^)\s]+)\)|\*\*(.+?)\*\*|`(.+?)`|\*(.+?)\*|(https?:\/\/[^\s<>"'）】]+)|((?:ivyea|ivyea-upload):\/\/[^\s<>"'）】]+)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parts.push(text.slice(last, m.index));
    if (m[2] !== undefined) {
      const src = safeUrl(m[2]);
      parts.push(src ? mdImage(src, m[1], m.index, false) : m[0]);
    } else if (m[4] !== undefined) {
      const href = safeUrl(m[4]);
      parts.push(href
        ? <a key={m.index} className="md-a" href={href} target="_blank" rel="noreferrer noopener">{m[3]}</a>
        : m[3]);
    } else if (m[5] !== undefined) {
      parts.push(<strong key={m.index} style={{ color: "var(--t)", fontWeight: 600 }}>{m[5]}</strong>);
    } else if (m[6] !== undefined) {
      parts.push(<code key={m.index} style={{ background: "var(--bg3)", padding: "1px 5px", borderRadius: 3, fontSize: "0.88em", border: "1px solid var(--b)" }}>{m[6]}</code>);
    } else if (m[7] !== undefined) {
      parts.push(<em key={m.index} style={{ color: "var(--t2)", fontStyle: "italic" }}>{m[7]}</em>);
    } else if (m[8] !== undefined) {
      // 裸地址：图就直接显示成图（模型经常只甩一个 URL 就不管了），其余变成可点链接。
      const href = safeUrl(m[8]);
      if (!href) parts.push(m[8]);
      else if (looksLikeImage(href)) parts.push(mdImage(href, "", m.index, false));
      else parts.push(<a key={m.index} className="md-a" href={href} target="_blank" rel="noreferrer noopener">{m[8]}</a>);
    } else if (m[9] !== undefined) {
      // 站内来源：不显示原始 URI —— `ivyea-upload://up-20260713-…/knowledge-….md`
      // 对用户没有任何意义，它杵在屏幕上本身就是这个 bug 的一部分。
      const src = parseCitationSource(m[9]);
      parts.push(src
        ? <button key={m.index} type="button" className="md-cite"
                  onClick={() => requestOpenSource(src)}
                  title={m[9]}>{citationSourceLabel(src)}</button>
        : m[9]);
    }
    last = m.index + m[0].length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts.length === 1 ? parts[0] : <>{parts}</>;
}

// ─── Download utility ─────────────────────────────────────────────────────────

export function triggerDownload(content: string, filename: string, mime: string) {
  saveText(content, filename, mime);
}

// ─── Fenced ```csv block extraction ───────────────────────────────────────────
// Returns the contents of the first ```csv fenced block (BOM-prefixed for Excel),
// or "" if the report contains no such block.

export function extractCsvBlock(text: string): string {
  const lines = text.split("\n");
  let i = 0;
  while (i < lines.length) {
    const fence = lines[i].trim().toLowerCase();
    if (fence === "```csv" || fence === "``` csv") {
      const out: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) {
        out.push(lines[i]);
        i++;
      }
      return "﻿" + out.join("\r\n");
    }
    i++;
  }
  return "";
}

// ─── CSV: extract all markdown tables; fall back to section→content pairs ──────

export function markdownToCsv(text: string): string {
  const lines = text.split("\n");
  const sections: Array<{ heading: string; headers: string[]; rows: string[][] }> = [];
  let currentHeading = "";
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    // 与屏幕和 HTML 同步，代码示例中的表格不是业务数据。
    if (line.startsWith("```")) {
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) i++;
      i++;
      continue;
    }
    if (/^#{1,3} /.test(line)) {
      currentHeading = line.replace(/^#+\s*/, "").trim();
    }
    if (line.startsWith("|") && i + 1 < lines.length && isTableDivider(lines[i + 1])) {
      const headers = parseCells(line).map(stripMd);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].startsWith("|")) {
        rows.push(parseCells(lines[i]).map(stripMd));
        i++;
      }
      sections.push({ heading: currentHeading, headers, rows });
      continue;
    }
    i++;
  }

  if (sections.length === 0) return exportReportStructure(lines);

  const out: string[] = ["﻿"];
  for (const sec of sections) {
    if (sec.heading) out.push(csvCell("# " + sec.heading));
    out.push(sec.headers.map(csvCell).join(","));
    for (const row of sec.rows) out.push(row.map(csvCell).join(","));
    out.push("");
  }
  return out.join("\r\n");
}

function exportReportStructure(lines: string[]): string {
  const out: string[] = ["﻿章节,内容"];
  let heading = "";
  const buf: string[] = [];
  const flush = () => {
    const content = buf.join(" ").trim();
    if (heading || content) out.push(csvCell(heading) + "," + csvCell(content));
    buf.length = 0;
  };
  for (const line of lines) {
    if (/^#{1,3} /.test(line)) {
      flush();
      heading = line.replace(/^#+\s*/, "").trim();
    } else if (line.trim() && !line.startsWith("|")) {
      buf.push(stripMd(line));
    }
  }
  flush();
  return out.join("\r\n");
}

function stripMd(text: string): string {
  return text
    .replace(/\*\*(.+?)\*\*/g, "$1")
    .replace(/\*(.+?)\*/g, "$1")
    .replace(/`(.+?)`/g, "$1")
    .trim();
}

function csvCell(s: string): string {
  if (s.includes(",") || s.includes('"') || s.includes("\n") || s.includes("\r")) {
    return '"' + s.replace(/"/g, '""') + '"';
  }
  return s;
}

// ─── HTML: standalone page with Chart.js visualizations ───────────────────────

interface HtmlChartSpec {
  id: string;
  type: "line" | "bar" | "doughnut";
  title: string;
  labels: string[];
  datasets: Array<{ label: string; data: number[]; color: string }>;
}

export interface HtmlPageMeta {
  /** H1 heading, e.g. "亚马逊打法手册". */
  title: string;
  /** Icon glyph shown before the heading. */
  icon?: string;
  /** Meta chips under the heading, e.g. ["🔍 wireless earbuds", "🌍 US"]. */
  meta?: string[];
}

export function markdownToHtmlPage(text: string, page: HtmlPageMeta): string {
  const chartSpecs: HtmlChartSpec[] = [];
  const body = buildHtmlWithCharts(text, chartSpecs);
  const date = new Date().toLocaleString("zh-CN");
  const hasCharts = chartSpecs.length > 0;
  const metaChips = (page.meta ?? []).map((m) => `<span>${esc(m)}</span>`).join("\n    ");
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>${esc(page.title)}</title>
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
  ul.lv1,ol.lv1{margin:0;padding-left:44px} ul.lv2,ol.lv2{margin:0;padding-left:66px} ul.lv3,ol.lv3{margin:0;padding-left:88px}
  li{margin:4px 0;line-height:1.7;color:#374151}
  ul li::marker{color:#16a34a}
  blockquote{border-left:3px solid #16a34a;padding:6px 0 6px 16px;color:#6b7280;font-style:italic;margin:10px 0;background:#f0fdf4;border-radius:0 4px 4px 0}
  hr{border:none;border-top:1px solid #e5e7eb;margin:20px 0}
  .md-img{max-width:100%;border-radius:8px;border:1px solid #e5e7eb;margin:10px 0}
  a{color:#16a34a}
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
  <h1><span class="ico">${esc(page.icon ?? "◈")}</span> ${esc(page.title)}</h1>
  <div class="rpt-meta">
    ${metaChips}${metaChips ? "\n    " : ""}<span>📅 ${date}</span>
  </div>
</div>
${body}
${hasCharts ? `<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.3/dist/chart.umd.min.js"></script>\n<script>${buildChartInitJs(chartSpecs)}</script>` : ""}
</body>
</html>`;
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

  const isMonthly =
    /趋势|月度|淡旺季|月份|搜索趋势/.test(heading) ||
    firstColVals.filter((v) => /^\d{1,2}月$/.test(v)).length >= 6;
  if (isMonthly) {
    const numericCols: number[] = [];
    for (let ci = 1; ci < headers.length; ci++) {
      const vals = rows.map((r) => parseNum(r[ci]));
      if (vals.filter((v) => !isNaN(v)).length >= Math.floor(rows.length * 0.5)) numericCols.push(ci);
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

  const isPriceDist = /价格区间|价格带|价格分布/.test(heading) || /价格区间|价格段/.test(headers[0] || "");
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

  const shareColIdx = headers.findIndex((h) => /市场份额|占比|份额/.test(h));
  if (shareColIdx > 0 && rows.length <= 12 && /市场格局|垄断|竞争格局|份额|top|TOP/.test(heading)) {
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
      const trs = rows.map((row) => "<tr>" + row.map((c) => `<td>${inlineToHtml(c)}</td>`).join("") + "</tr>").join("\n");
      out.push(`<table><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>`);

      const chartId = `chrt${chartCounter++}`;
      const spec = detectChartForTable(currentHeading, headers.map(stripMd), rows.map((r) => r.map(stripMd)), chartId);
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
    } else if (subItem(line)) {
      const it = subItem(line)!;
      const tag = it.num ? "ol" : "ul";
      out.push(`<${tag} class="lv${it.level}"${it.num ? ` start="${it.num}"` : ""}><li>${inlineToHtml(it.text)}</li></${tag}>`);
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

function inlineToHtml(text: string): string {
  // 先转义再替换：URL 里的 & 变成 &amp; 正是属性里该有的写法。
  // 图片和链接要跟屏幕上看到的一致 —— 导出的报告里图不能丢。
  return esc(text)
    .replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (whole, alt: string, src: string) => {
      const u = safeUrl(src.replace(/&amp;/g, "&"));
      return u ? `<img class="md-img" src="${esc(u)}" alt="${alt}" />` : whole;
    })
    .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (whole, label: string, href: string) => {
      const u = safeUrl(href.replace(/&amp;/g, "&"));
      return u ? `<a href="${esc(u)}" target="_blank" rel="noreferrer noopener">${label}</a>` : whole;
    })
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\*(.+?)\*/g, "<em>$1</em>")
    .replace(/`(.+?)`/g, "<code>$1</code>");
}

function esc(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function relativeTime(ts: number): string {
  const diff = Date.now() - ts;
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins}分钟前`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}小时前`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}天前`;
  return new Date(ts).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
}
