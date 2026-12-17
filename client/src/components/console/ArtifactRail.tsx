/**
 * 任务台右侧栏 —— 关着是一枚竖排的小卡片（只列真有东西的几格），点开是一张和页面其余卡片
 * 同一套圆角 / 描边 / 影子的面板，顶上一排文字标签切换。
 *
 * 2026-12-15 重做（维护者：「任务台页面对话的右侧边栏看看怎么设计优化」）：
 * - 新增「概览」替掉原来的「会话」：原来只有四行键值，用量那行还一直是 0 in / 0 out（读的是最后一个
 *   final 的 usage，存档恢复的会话没有）。现在读底部统计条同一份数（sessionStats），外加一问一答的
 *   时间线：每问用时、步数、首字多快，点一下滚到那一问。
 * - 「报告」按问归拢（derive.roundsOf）：一问常常对应好几段回答（每次调工具前说的那段话各算一条），
 *   以前全拼在一起，一条只问了两句的会话数出 17 份。现在每问只取最终答案，一问一张卡，可单独复制。
 * - 外观：从「一条贴边的竖栏 + 灰底面板」改成浮在会话区右边的卡片，跟着主题的卡片变量走。
 *
 * 「文件 / 改动」的数据源是 Agent 发来的 file_change 事件（write_file / edit_file
 * 落盘成功后才发），所以这里列的都是**真的改到磁盘上**的东西。
 */
import { useMemo, useState, type ReactNode } from "react";
import Icon from "../Icon";
import { MarkdownReport } from "../../lib/reportFormat";
import { extractInlineArtifacts, inlineKindLabel, openArtifact } from "../../lib/artifactPreview";
import FilePreview, { fmtSize, fmtTime } from "./FilePreview";
import { fmtTok } from "./ContextMeter";
import { type IvyeaFileChange } from "../../api/ivyeaAgent";
import { consoleFileRawUrl, type ConsoleFile } from "../../api/consoleSessions";
import { saveText } from "../../lib/saveBlob";
import { fmtDuration, type TurnStats } from "../../lib/turnStats";

/** 右侧栏加宽与否，存本机（不进账号设置：屏幕宽窄是这台电脑的事）。 */
const RAIL_WIDE_KEY = "ivyea-ops:console-rail-wide";

export type RailTodo = { content?: string; status?: string; [k: string]: any };
export type RailApproval = { title: string; decision: string; at: number };

/** 一次提问和它引出的回答（pages/workbench/console/derive.roundsOf 算）：右侧栏「概览」的时间线、「报告」的逐轮答案都按它排。 */
export type Round = {
  /** 第几问（从 1 数） */
  n: number;
  /** 提问那一格的 id —— 页面上是 `[data-turn=id]`，点时间线滚过去 */
  id: string;
  question: string;
  /** 这一问的最终答案：最后一段非空回答（前面几段多是「我先查一下」这种过程话） */
  answer: string;
  /** 用时：各段回答的计时相加（存档恢复的轮次也带，来自 turn_times，和回答末尾那行同一个数）；都没有才退回「收尾 − 提问」 */
  ms?: number;
  /** 执行步数（不算规划 / 汇报，口径和底部统计条一致） */
  steps: number;
  /** 首字：从发出到第一个正文字（只有本页跑过的轮次有） */
  firstTokenMs?: number;
  running: boolean;
  failed: boolean;
};


type TabKey = "overview" | "report" | "file" | "diff" | "todo" | "approval";

const TABS: { key: TabKey; icon: string; label: string }[] = [
  { key: "overview", icon: "gauge", label: "概览" },
  { key: "report", icon: "report", label: "报告" },
  { key: "file", icon: "file", label: "文件" },
  { key: "diff", icon: "diff", label: "改动" },
  { key: "todo", icon: "todo", label: "待办" },
  { key: "approval", icon: "flag", label: "审批" },
];

/** 秒数的短写法：时间线一行里放不下「1分23秒」那种长格式时用 */
function shortMs(ms?: number): string {
  if (ms === undefined || !Number.isFinite(ms)) return "";
  if (ms < 10_000) return `${(ms / 1000).toFixed(1)}s`;
  if (ms < 60_000) return `${Math.round(ms / 1000)}s`;
  const m = Math.floor(ms / 60_000);
  return m < 60 ? `${m}m${String(Math.round((ms % 60_000) / 1000)).padStart(2, "0")}s` : `${Math.floor(m / 60)}h${m % 60}m`;
}

/** 点时间线 / 报告卡上的「定位」：把那一问滚到会话区顶上，闪一下好认 */
function jumpTo(id: string) {
  const el = document.querySelector<HTMLElement>(`[data-turn="${CSS.escape(id)}"]`);
  if (!el) return;
  el.scrollIntoView({ behavior: "smooth", block: "start" });
  el.classList.remove("cr-flash");
  void el.offsetWidth;                         // 重新触发动画
  el.classList.add("cr-flash");
  window.setTimeout(() => el.classList.remove("cr-flash"), 1600);
}

async function copyText(text: string): Promise<boolean> {
  try { await navigator.clipboard.writeText(text); return true; } catch { return false; }
}

const ACTION_LABEL: Record<string, string> = {
  create: "新建", overwrite: "覆盖", edit: "编辑",
};

/** diff 的一行归到哪一类。render_diff 的格式是「行号 +/- 内容」。 */
function diffLineKind(line: string): "add" | "del" | "ctx" {
  const m = line.match(/^\s*\d*\s*([+-])\s/);
    if (m) return m[1] === "+" ? "add" : "del";
  return "ctx";
}

/**
 * 审批决定的四种归宿。**超时和未决必须和"拒绝"分开显示** ——
 * 都画成红叉的话，"没人理它所以没执行"会被读成"有人看过并否决了"，
 * 这是事后复盘时最要命的一种误读。
 */
const DECISIONS: Record<string, { icon: string; label: string; cls: string }> = {
  approve: { icon: "✓", label: "已批准", cls: "cs-ok" },
  session: { icon: "✓", label: "本会话内都批准", cls: "cs-ok" },
  deny: { icon: "✕", label: "已拒绝", cls: "cs-err" },
  abort: { icon: "✕", label: "已中止", cls: "cs-err" },
  timeout: { icon: "⏱", label: "超时未处理，已自动拒绝", cls: "cs-warn" },
  pending: { icon: "◌", label: "未处理", cls: "cs-dim" },
};

const STATUS_LABEL: Record<string, string> = {
  completed: "已完成",
  in_progress: "进行中",
  pending: "待开始",
};

function Empty({ children }: { children: ReactNode }) {
  return <div className="cr-empty">{children}</div>;
}

export default function ArtifactRail({
  rounds,
  stats,
  todos,
  fileChanges = [],
  files: serverFiles = [],
  approvals,
  sessionId,
  model,
  readOnly,
}: {
  /** 一问一答（derive.roundsOf） */
  rounds: Round[];
  /** 整条会话的累计（和底部统计条同一份：服务端落盘的 + 本页跑的） */
  stats: TurnStats;
  todos: RailTodo[];
  /** Agent 本会话改过的文件（含 diff）。实时事件，页面一刷新就没了。 */
  fileChanges?: IvyeaFileChange[];
  /**
   * 服务端记下的产物索引（含大小 / 修改时间 / 还在不在）。
   * 它是"刷新之后还找得到"的那一半 —— 实时事件只在跑那一轮的标签页里有。
   */
  files?: ConsoleFile[];
  approvals: RailApproval[];
  sessionId: string;
  model?: string;
  readOnly?: boolean;
}) {
  const [open, setOpen] = useState<TabKey | null>(null);
  const [copied, setCopied] = useState<string>("");
  const [preview, setPreview] = useState<ConsoleFile | null>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  /** 面板加宽：报告里的表格、长代码在 340px 里挤成一格一两个字；点一下变宽，记在本机。 */
  const [wide, setWide] = useState(() => {
    try { return localStorage.getItem(RAIL_WIDE_KEY) === "1"; } catch { return false; }
  });
  const toggleWide = () => setWide((w) => {
    try { localStorage.setItem(RAIL_WIDE_KEY, w ? "0" : "1"); } catch { /* 隐私模式存不了：本次有效 */ }
    return !w;
  });

  const answered = useMemo(() => rounds.filter((r) => r.answer.trim()), [rounds]);
  // 整份报告：每问一节（问题做小标题），带走就是一份能读的文档，而不是一串过程话
  const report = useMemo(
    () => answered.map((r) => `## ${r.n}. ${r.question.trim().split("\n")[0].slice(0, 80)}\n\n${r.answer.trim()}`)
      .join("\n\n---\n\n"),
    [answered],
  );

  /*
   * 「文件」按路径去重（同一个文件改三次算一个文件）；「改动」数的是改动次数。
   * 两个数据源要**并起来**：实时的 file_change（这一轮刚写的，服务端可能还没落库）+ 服务端索引
   * （历史会话、刷新之后唯一还在的那份，带大小 / 时间 / 还在不在 / 下载 id）。
   */
  const files = useMemo(() => {
    const by = new Map<string, { path: string; list: IvyeaFileChange[]; meta?: ConsoleFile }>();
    for (const c of fileChanges) {
      const cur = by.get(c.path) || { path: c.path, list: [] };
      cur.list.push(c);
      by.set(c.path, cur);
    }
    for (const f of serverFiles) {
      const cur = by.get(f.path) || { path: f.path, list: [] };
      cur.meta = f;
      by.set(f.path, cur);
    }
    return [...by.values()].sort((a, b) => (b.meta?.last_seen || 0) - (a.meta?.last_seen || 0));
  }, [fileChanges, serverFiles]);

  // 回答里能预览的东西（表格 / 网页 / 流程图 / SVG），和 Agent 写出的文件列在同一格 —— 对标 Claude 的 Artifacts 面板
  const inlineArts = useMemo(
    () => answered.flatMap((r) => extractInlineArtifacts(r.answer, r.id).map((a) => ({ ...a, round: r.n }))),
    [answered],
  );

  const counts: Record<TabKey, number> = {
    overview: 0,
    report: answered.length,
    file: files.length + inlineArts.length,
    diff: fileChanges.length,
    todo: todos.length,
    approval: approvals.length,
  };
  // 只列真有东西的格；概览永远在（有会话就有得看）
  const tabs = TABS.filter((t) => t.key === "overview" || counts[t.key] > 0);

  const flash = (key: string) => { setCopied(key); window.setTimeout(() => setCopied(""), 1600); };
  const copy = async (key: string, text: string) => { if (await copyText(text)) flash(key); };
  const downloadReport = () => saveText(report, `ivyea-${sessionId || "console"}.md`, "text/markdown;charset=utf-8");

  // 一条产物都没有、也还没开始对话时整条栏不渲染（首页右边不挂一条空竖条）
  const hasAnything = !!sessionId || rounds.length > 0 || fileChanges.length > 0 || todos.length > 0 || approvals.length > 0;
  if (!hasAnything) return null;

  const todoDone = todos.filter((t) => t.status === "completed").length;
  const firstTokens = rounds.map((r) => r.firstTokenMs).filter((x): x is number => x !== undefined);
  const lastFirst = firstTokens.length ? firstTokens[firstTokens.length - 1] : stats.firstTokenMs;

  return (
    <aside className={"cc-rail" + (open ? " open" : "")}>
      {!open && (
        <div className="cc-rail-tabs" role="toolbar" aria-label="会话侧栏">
          {tabs.map((t) => (
            <button
              key={t.key}
              type="button"
              className="cc-rail-tab"
              title={t.label + (counts[t.key] ? ` · ${counts[t.key]}` : "")}
              aria-label={t.label}
              onClick={() => setOpen(t.key)}
            >
              <Icon name={t.icon} size={16} />
              {counts[t.key] > 0 && <em className="cc-rail-badge">{counts[t.key]}</em>}
            </button>
          ))}
        </div>
      )}

      {open && (
        <div className={"cc-rail-panel" + (wide ? " is-wide" : "")}>
          <div className="cc-rail-head">
            <nav className="cc-rail-nav" role="tablist">
              {tabs.map((t) => (
                <button key={t.key} type="button" role="tab" aria-selected={open === t.key}
                        className={"cc-rail-navtab" + (open === t.key ? " on" : "")} onClick={() => setOpen(t.key)}>
                  {t.label}{counts[t.key] > 0 && <em>{counts[t.key]}</em>}
                </button>
              ))}
            </nav>
            <button type="button" className="cc-rail-close cc-rail-widen" onClick={toggleWide} aria-pressed={wide}
                    title={wide ? "恢复窄栏" : "加宽（看表格、长代码）"} aria-label={wide ? "恢复窄栏" : "加宽"}>
              <Icon name={wide ? "minimize" : "maximize"} size={14} />
            </button>
            <button type="button" className="cc-rail-close" onClick={() => setOpen(null)} title="收起" aria-label="收起">
              <Icon name="x" size={15} />
            </button>
          </div>

          <div className="cc-rail-body scroll-thin">
          {open === "overview" && (
            <div className="cr-ov">
              <div className="cr-ov-chips">
                {model && <span className="cr-chip"><Icon name="model" size={12} />{model}</span>}
                {/* 只读与否由 start 事件回报（read_only），是**服务端的事实** —— 输入框上那枚芯片是「我想怎么跑」 */}
                <span className={"cr-chip" + (readOnly === false ? " is-write" : "")}>
                  <Icon name={readOnly === false ? "mode-full" : "mode-readonly"} size={12} />
                  {readOnly === false ? "可写" : "只读"}
                </span>
                {todos.length > 0 && <span className="cr-chip">待办 {todoDone}/{todos.length}</span>}
              </div>

              <div className="cr-ov-grid">
                <div><span>提问</span><b>{rounds.length || stats.turns}</b></div>
                <div><span>步数</span><b>{stats.steps}</b></div>
                <div><span>总用时</span><b>{stats.elapsedMs ? shortMs(stats.elapsedMs) : "—"}</b></div>
                <div title="从发出到第一个字（最近一问）。外部智能体要先起命令行，会比 IvyeaAgent 慢一两秒">
                  <span>首字</span><b>{lastFirst !== undefined ? shortMs(lastFirst) : "—"}</b>
                </div>
                <div><span>模型用时</span><b>{stats.llmMs ? shortMs(stats.llmMs) : "—"}</b></div>
                <div><span>缓存命中</span><b>{stats.cacheHitRate !== undefined ? `${Math.round(stats.cacheHitRate * 100)}%` : "—"}</b></div>
              </div>
              {(stats.promptTokens || stats.completionTokens) ? (
                <div className="cr-ov-tok">
                  <span>输入 <b>{fmtTok(stats.promptTokens || 0)}</b></span>
                  <span>输出 <b>{fmtTok(stats.completionTokens || 0)}</b></span>
                  {stats.tokensPerSec ? <span>{Math.round(stats.tokensPerSec)} 字/秒</span> : null}
                </div>
              ) : null}

              {rounds.length > 0 && (
                <>
                  <div className="cr-sec">这次会话</div>
                  <ol className="cr-tl">
                    {rounds.map((r) => (
                      <li key={r.id} className={r.running ? "is-run" : r.failed && !r.answer ? "is-fail" : ""}>
                        <button type="button" onClick={() => jumpTo(r.id)} title="滚到这一问">
                          <i>{r.n}</i>
                          <span className="cr-tl-q">{r.question.trim() || "（只发了附件）"}</span>
                          <span className="cr-tl-meta">
                            {r.running ? "进行中" : r.failed && !r.answer ? "没答完" : [
                              r.ms !== undefined ? shortMs(r.ms) : "",
                              r.steps ? `${r.steps} 步` : "",
                              r.firstTokenMs !== undefined ? `首字 ${shortMs(r.firstTokenMs)}` : "",
                            ].filter(Boolean).join(" · ") || "已答"}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ol>
                </>
              )}

              {sessionId && (
                <button type="button" className="cr-sid" onClick={() => void copy("sid", sessionId)} title="复制会话编号">
                  <span>会话编号</span><code>{sessionId}</code>
                  <Icon name={copied === "sid" ? "check" : "copy"} size={12} />
                </button>
              )}
            </div>
          )}

          {open === "report" && (
            !answered.length
              ? <Empty>这一会话还没有答案。每问的最终答案会收在这里，可以单独复制，也可以整份下载。</Empty>
              : (
                <>
                  <div className="cc-rail-actions">
                    <button className="cs-btn" onClick={() => void copy("all", report)}>{copied === "all" ? "已复制" : "复制全部"}</button>
                    <button className="cs-btn" onClick={downloadReport}>下载 .md</button>
                  </div>
                  <div className="cr-reports">
                    {answered.map((r) => {
                      const long = r.answer.length > 600;
                      const isOpen = !!expanded[r.id];
                      return (
                        <article key={r.id} className="cr-report">
                          <header>
                            <i>{r.n}</i>
                            <b title={r.question}>{r.question.trim().split("\n")[0]}</b>
                            <button type="button" title="复制这一问的答案" onClick={() => void copy(r.id, r.answer)}>
                              <Icon name={copied === r.id ? "check" : "copy"} size={13} />
                            </button>
                            <button type="button" title="滚到这一问" onClick={() => jumpTo(r.id)}>
                              <Icon name="arrow-up-right" size={13} />
                            </button>
                          </header>
                          <div className={"cc-rail-report" + (long && !isOpen ? " is-clamped" : "")}>
                            <MarkdownReport text={r.answer} artifacts />
                          </div>
                          {long && (
                            <button type="button" className="cr-more" onClick={() => setExpanded((m) => ({ ...m, [r.id]: !isOpen }))}>
                              {isOpen ? "收起" : "展开全文"}
                            </button>
                          )}
                        </article>
                      );
                    })}
                  </div>
                </>
              )
          )}

          {open === "file" && inlineArts.length > 0 && (
            <>
              <div className="cr-sub">对话里的</div>
              <ul className="cr-files cr-inline-arts">
                {inlineArts.map((a) => (
                  <li key={a.key}>
                    <span className="cr-file-act act-inline">{inlineKindLabel(a.kind)}</span>
                    <span className="cr-file-name"><b className="cr-file-label">{a.name}</b><em>第 {a.round} 问</em></span>
                    <span className="cr-file-acts">
                      <button type="button" className="cr-file-btn" title="预览" onClick={() => openArtifact(a)}>
                        <Icon name="preview" size={13} />
                      </button>
                    </span>
                  </li>
                ))}
              </ul>
              {files.length > 0 && <div className="cr-sub">Agent 写出的文件</div>}
            </>
          )}
          {open === "file" && (
            files.length === 0
              ? (inlineArts.length ? null : <Empty>这一会话 Agent 还没有写出文件。写入或编辑之后，文件会列在这里，可以直接预览或下载。</Empty>)
              : (
                <ul className="cr-files">
                  {files.map((f) => {
                    const name = f.meta?.name || f.path.split(/[\\/]/).pop() || f.path;
                    const last = f.list[f.list.length - 1];
                    const action = last?.action || f.meta?.action || "";
                    const times = Math.max(f.list.length, f.meta?.changes || 0);
                    const meta = f.meta;
                    // 没有 meta = 服务端索引还没同步过来（刚写完的那一瞬）。
                    // 这时按钮先禁用并说明，比画一个点了报错的按钮好。
                    const gone = !!meta && !meta.exists;
                    return (
                      <li key={f.path} title={f.path}>
                        <span className={"cr-file-act act-" + action}>
                          {ACTION_LABEL[action] || action || "写入"}
                        </span>
                        <span className="cr-file-name">
                          {/* 名字自己截断，右边那几个小标签**不参与挤压** ——
                              一个长文件名不该把"已不在""改 3 次"顶出可视区，
                              那几个字恰恰是决定"还点不点得动"的信息 */}
                          <b className="cr-file-label">{name}</b>
                          {/* 这一行只留"会改变你要不要点它"的标签。
                              大小和时间挪到下面那行 —— 实测它们会把文件名挤成
                              「广…」「草…」，而名字恰恰是扫读时唯一要看的东西。 */}
                          {times > 1 && <em>改 {times} 次</em>}
                          {gone && <em className="cr-file-gone">已不在</em>}
                        </span>
                        <span className="cr-file-acts">
                          <button
                            type="button"
                            className="cr-file-btn"
                            disabled={!meta?.previewable}
                            title={
                              !meta ? "刚写完，稍等一下再试"
                                : gone ? "文件已不在磁盘上"
                                : meta.previewable ? "预览" : "这个类型没法在网页里看，下载吧"
                            }
                            onClick={() => meta && setPreview(meta)}
                          >
                            <Icon name="preview" size={13} />
                          </button>
                          <a
                            className={"cr-file-btn" + (meta?.exists ? "" : " disabled")}
                            href={meta?.exists ? consoleFileRawUrl(meta.id, true) : undefined}
                            download={meta?.name}
                            title={
                              !meta ? "刚写完，稍等一下再试"
                                : gone ? "文件已不在磁盘上" : "下载"
                            }
                            onClick={(e) => { if (!meta?.exists) e.preventDefault(); }}
                          >
                            <Icon name="download" size={13} />
                          </a>
                        </span>
                        {/* 路径与时间同一行：文件名那行要留给"是哪个文件 + 能拿它做什么"。
                            \u202A…\u202C 是 LTR 嵌入 —— 容器是 rtl（为了截断截**头**、
                            保住文件名那一端），不裹的话开头那个 "/" 会被 bidi
                            甩到行尾，显示成 `root/工作区/a.md/`。 */}
                        <span className="cr-file-path">
                          {"\u202A" + f.path + "\u202C"}
                          {/* 时间同样要裹 LTR：容器是 rtl，不裹的话
                              "2026-09-10 00:10" 会被 bidi 反成 "00:10 2026-09-10" */}
                          {meta?.exists && (
                            <b className="cr-file-time">
                              {"\u202A" + [fmtSize(meta.size), meta.mtime > 0 ? fmtTime(meta.mtime) : ""]
                                .filter(Boolean).join(" · ") + "\u202C"}
                            </b>
                          )}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              )
          )}

          {open === "diff" && (
            fileChanges.length === 0
              ? <Empty>还没有改动。Agent 写入或编辑文件后，逐条的前后对比会显示在这里。</Empty>
              : (
                <div className="cr-diffs">
                  {fileChanges.map((c, i) => (
                    <div className="cr-diff" key={i}>
                      <div className="cr-diff-head" title={c.path}>
                        <span className={"cr-file-act act-" + c.action}>
                          {ACTION_LABEL[c.action] || c.action}
                        </span>
                        <span className="cr-file-name">{c.path.split(/[\\/]/).pop()}</span>
                        {/* 片段级 diff 的行号是**片段内**的相对行号，不标出来会被
                            当成文件行号去对，对不上就会以为显示错了 */}
                        {c.scope === "fragment" && <em>仅被替换的片段</em>}
                      </div>
                      <pre className="cr-diff-body scroll-thin">
                        {c.diff.split("\n").map((line, j) => (
                          <div key={j} className={"dl dl-" + diffLineKind(line)}>{line || " "}</div>
                        ))}
                      </pre>
                      {c.truncated && <div className="cr-diff-cut">改动过大，diff 已截断</div>}
                    </div>
                  ))}
                </div>
              )
          )}

          {open === "todo" && (
            todos.length === 0
              ? <Empty>本轮还没有拆出待办。复杂任务 Agent 会自己列计划，这里会同步显示。</Empty>
              : (
                <ul className="cc-rail-todos">
                  {todos.map((t, i) => (
                    <li key={i} className={"st-" + (t.status || "pending")}>
                      <span className="cc-rail-dot" />
                      <span>{t.content || String(t)}</span>
                      <em>{STATUS_LABEL[t.status || ""] || ""}</em>
                    </li>
                  ))}
                </ul>
              )
          )}

          {open === "approval" && (
            approvals.length === 0
              ? <Empty>本轮没有需要确认的写操作。切到「审批放行」后，Agent 想改动线上数据时会在这里留痕。</Empty>
              : (
                <ul className="cc-rail-approvals">
                  {approvals.map((a, i) => {
                    const d = DECISIONS[a.decision] || DECISIONS.pending;
                    return (
                      <li key={i}>
                        <span className={d.cls} title={d.label}>{d.icon}</span>
                        <span>{a.title}</span>
                        <em>{a.at
                          ? new Date(a.at).toLocaleString("zh-CN",
                              { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })
                          : d.label}</em>
                      </li>
                    );
                  })}
                </ul>
              )
          )}

          </div>
        </div>
      )}
      {preview && <FilePreview file={preview} onClose={() => setPreview(null)} />}
    </aside>
  );
}
