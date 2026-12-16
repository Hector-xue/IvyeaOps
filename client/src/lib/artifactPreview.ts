/**
 * 产物预览的「打开」入口 —— 谁都能 `openArtifact(...)`，弹层由 `components/preview/PreviewHost` 统一画。
 *
 * 为什么是一个小仓库而不是各处自己挂弹层：对话正文（`MarkdownReport`，在 lib 里，不能引用组件）、
 * 任务台右侧栏、Bot 工作单的产出都要打开同一个预览器。各挂一份就会叠出两层抽屉、两套按钮。
 *
 * 预览器只认 {@link ArtifactSource}：名字、kind（服务端 `file_preview.KIND_BY_EXT` 判定，或前端
 * 对代码块 / 表格直接给）、怎么拿内容。来源各自写一个适配（任务台文件、Bot 产出、对话里的代码块）。
 */

export type SheetData = {
  name: string;
  rows: (string | number | boolean)[][];
  total_rows: number;
  truncated: boolean;
  cols?: number;
  cols_truncated?: boolean;
};

export type SlideData = { index: number; title: string; texts: string[]; notes: string };

/** 预览要的内容：文本类给 text；Excel 给 sheets；PPT 给 slides；对话里的表格给 rows。 */
export type ArtifactPayload = {
  text?: string;
  truncated?: boolean;
  sheets?: SheetData[];
  slides?: SlideData[];
  rows?: string[][];
};

export type ArtifactSource = {
  /** 同一个东西再点一次不重开（也用作 React key） */
  key: string;
  name: string;
  /**
   * markdown | csv | text | html | mermaid | image | pdf | video | audio | sheet | slides | doc | binary
   * （以上是服务端认的文件类型），外加对话里才有的 `table`（markdown 表格）和 `svg`（svg 代码）。
   */
  kind: string;
  /** 元信息行：路径、大小、修改时间（文件才有） */
  path?: string;
  size?: number;
  mtime?: number;
  /** 文件后来被删了 = false。不给当作在。 */
  exists?: boolean;
  /** 文件本体地址；download=false 给 inline 版本（图片 / PDF / 音视频）。对话里的内容没有。 */
  rawUrl?: (download: boolean) => string;
  /** 现取内容（文本 / 表格 / 幻灯片）。和 inline 二选一。 */
  load?: () => Promise<ArtifactPayload>;
  /** 已经在手里的内容（对话里的代码块 / 表格） */
  inline?: ArtifactPayload;
};

type Listener = (src: ArtifactSource | null) => void;

let current: ArtifactSource | null = null;
const listeners = new Set<Listener>();

export function openArtifact(src: ArtifactSource): void {
  current = src;
  listeners.forEach((l) => l(current));
}

export function closeArtifact(): void {
  current = null;
  listeners.forEach((l) => l(null));
}

export function subscribeArtifact(l: Listener): () => void {
  listeners.add(l);
  l(current);
  return () => {
    listeners.delete(l);
  };
}

/** 对话里的代码块哪些能预览：语言标记 → kind。没列的只显示代码。 */
export const CODE_PREVIEW_KIND: Record<string, string> = {
  html: "html",
  htm: "html",
  svg: "svg",
  mermaid: "mermaid",
  mmd: "mermaid",
};

/** 代码块能不能预览（`xml` 标记、内容其实是 svg 的也算）。 */
export function codePreviewKind(lang: string, code: string): string {
  const k = CODE_PREVIEW_KIND[(lang || "").toLowerCase()];
  if (k) return k;
  if (/^(xml)?$/i.test(lang || "") && /^\s*<svg[\s>]/i.test(code)) return "svg";
  if (!lang && /^\s*<!doctype html|^\s*<html[\s>]/i.test(code)) return "html";
  return "";
}

/** 一句话说这种东西为什么不能在网页里看（给 binary 用）。 */
export function binaryNote(name: string): string {
  const ext = name.split(".").pop()?.toUpperCase() || "未知类型";
  return `这是 ${ext} 文件，网页里看不了 —— 下载下来用对应的软件打开。`;
}

function hash(s: string): string {
  let h = 0;
  for (let k = 0; k < s.length; k++) h = (h * 31 + s.charCodeAt(k)) | 0;
  return (h >>> 0).toString(36) + s.length.toString(36);
}

const KIND_LABEL: Record<string, string> = { html: "网页", svg: "SVG 图", mermaid: "流程图", table: "表格" };

export function inlineKindLabel(kind: string): string {
  return KIND_LABEL[kind] || kind;
}

function cells(line: string): string[] {
  return line
    .split("|")
    .slice(1, -1)
    .map((c) => c.replace(/\*\*|`/g, "").replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").trim());
}

/**
 * 从一段回答里捞出能预览的东西：收尾了的 html / svg / mermaid 代码块、markdown 表格（至少两行数据）。
 * 任务台右侧栏「文件」里和 Agent 写出的文件列在一起 —— 对标 Claude 网页端的 Artifacts 面板。
 * 名字取它上面最近的标题；没有就「表格 1」「网页 2」这样编号。
 */
export function extractInlineArtifacts(text: string, scope = ""): ArtifactSource[] {
  const out: ArtifactSource[] = [];
  const lines = (text || "").split("\n");
  let heading = "";
  const seq: Record<string, number> = {};
  const name = (kind: string) => {
    seq[kind] = (seq[kind] || 0) + 1;
    return heading || `${inlineKindLabel(kind)} ${seq[kind]}`;
  };
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const hm = /^#{1,3} (.+)$/.exec(line);
    if (hm) heading = hm[1].replace(/\*\*|`/g, "").trim().slice(0, 40);
    if (line.startsWith("```")) {
      const lang = line.slice(3).trim();
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) body.push(lines[i++]);
      const closed = i < lines.length;
      i++;
      const code = body.join("\n");
      const kind = closed ? codePreviewKind(lang, code) : "";
      if (kind) out.push({ key: `md:${kind}:${scope}:${hash(code)}`, name: name(kind), kind, inline: { text: code } });
      continue;
    }
    if (line.startsWith("|") && i + 1 < lines.length && /^\|[\s\-|:]+\|$/.test(lines[i + 1])) {
      const rows = [cells(line)];
      i += 2;
      while (i < lines.length && lines[i].startsWith("|")) rows.push(cells(lines[i++]));
      if (rows.length >= 3) {
        out.push({ key: `md:table:${scope}:${hash(rows.join("\n"))}`, name: name("table"), kind: "table", inline: { rows } });
      }
      continue;
    }
    i++;
  }
  return out;
}
