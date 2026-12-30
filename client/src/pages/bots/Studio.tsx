import { useEffect, useMemo, useRef, useState } from "react";
import { MarkdownReport } from "../../lib/reportFormat";
import { Link } from "react-router-dom";
import { ArrowUpRight, ArrowLeft, Columns2, GitBranch, Search, X, ArrowLeftRight, ChevronDown, FileText, ListChecks, Scissors, CircleAlert } from "lucide-react";
import type { Mission, MissionSummary, Bot, Progress } from "../../api/bots";
import { ago, CARD_STATUS, summaryStatus } from "./labels";
import { useStartBranch, type HandoffSource } from "./handoff";
import { active, attention, excerpts, matches, progressText, usePreview } from "./studioModel";
import "./studio.css";

const lenses = [
  ["全部", () => true],
  ["待处理", attention],
  ["进行中", active],
  ["待确认", (m: MissionSummary) => m.status === "draft" && !m.manager_busy && !m.manager_discussion],
  ["已完成", (m: MissionSummary) => m.status === "done"],
] as const;

function ProgressStrip({ progress: p }: { progress: Progress }) {
  if (!p.total) return null;
  const keys = ["done", "review", "running", "needs_you", "failed", "skipped", "ready"] as const;
  return <span className="bst-strip" aria-label={progressText(p)} title={progressText(p)}>
    {keys.map(k => p[k] > 0 && <i key={k} className={k} style={{ flex: p[k] }} />)}
  </span>;
}

type Slot = "A" | "B";
type Clip = { id: string; key: string; text?: string };
type Panel = { summary: MissionSummary; slot: Slot; roster: Bot[]; panel: Readout };
function usePanel(summary?: MissionSummary) {
  const { data: m, error, reload } = usePreview(summary?.id || "", !!summary && active(summary), summary?.updated_at || 0);
  const [clip, pick] = useState<Clip>();
  const opts = useMemo(() => m ? excerpts(m) : [], [m]);
  const chosen = opts.find(o => clip?.id === m?.id && o.key === clip?.key) || opts[0];
  const selected = clip?.id === m?.id && chosen?.key === clip?.key ? clip?.text : "";
  const source = (label: string): HandoffSource | null => {
    if (!m || !chosen || error) return null;
    const text = selected || chosen.text;
    return { name: label + " · " + (m.title || m.goal).slice(0, 42) + " · " + chosen.title.slice(0, 36),
      href: chosen.href, text: "来源 " + chosen.href + (selected ? "（选段）" : "") + "\n" +
        (text.length > 3100 ? text.slice(0, 3100) + "\n…（已截取前 3100 字）" : text) };
  };
  return { m, error, reload, opts, chosen, selected, pick, source };
}
type Readout = ReturnType<typeof usePanel>;

function RunContrast({ a, b }: { a: Mission; b: Mission }) {
  const measures = [
    ["任务完成", (m: Mission) => m.cards.filter(c => c.status === "done").length],
    ["调用次数", (m: Mission) => m.budget?.runs ?? 0],
    ["重复尝试", (m: Mission) => m.cards.reduce((n,c) => n + Math.max(0,(c.attempts || 0) - 1),0)],
    ["产出文件", (m: Mission) => m.cards.reduce((n,c) => n + c.outputs.length,0)],
  ] as const;
  return <div className="bst-metrics" aria-label="工作单实际记录">
    {measures.map(([label, read]) => {
      const x = read(a), y = read(b), max = Math.max(x, y, 1);
      return <div key={label} className="bst-metric">
        <span>{label}</span>
        {([x,y] as const).map((value,i) => <div key={i}><b>{i ? "B" : "A"}</b>
          <span><i style={{width: value * 100 / max + "%"}}/></span><strong>{value}</strong>
        </div>)}
      </div>;
    })}
  </div>;
}

function CardList({ m, roster }: { m: Mission; roster: Bot[] }) {
  if (!m.cards.length) return null;
  return <div className="bst-cards">
    {m.cards.map((card, i) => {
      const st = CARD_STATUS[card.status];
      const run = m.live?.[card.id];
      const trace = (run?.trace || card.trace || []).slice(-1)[0];
      const step = card.needs?.text || run?.step || (trace && [trace.label, trace.target].join(" ")) || card.last_step;
      return <Link key={card.id} className="bst-task" to={"/bots/" + m.id + "?card=" + encodeURIComponent(card.id)}>
        <span className={"bst-index " + st.tone}>{String(i+1).padStart(2, "0")}</span>
        <span className="bst-title">{card.title}{step && <small>{step}</small>}</span>
        <span className="bst-worker">{roster.find(b => b.id === card.assignee)?.label || card.assignee}</span>
        <span className={"bst-status " + st.tone}>{st.label}</span>
      </Link>;
    })}
  </div>;
}

function Preview({ summary, slot, roster, panel }: Panel) {
  const { m, opts, chosen, selected, pick, error, reload } = panel;
  const box = useRef<HTMLDivElement>(null);
  const [note, setNote] = useState("");
  const state = summaryStatus(summary);
  const name = m?.manager?.leader;
  const checks = m?.cards.flatMap(c => c.reviews.slice(-1).flatMap(r => r.checks)) || [];
  useEffect(() => { setNote(""); if (box.current) box.current.scrollTop = 0; }, [summary.id, chosen?.key]);
  function select() {
    if (!m || !chosen) return;
    const s = window.getSelection();
    if (selected) { pick({ id: m.id, key: chosen.key }); return; }
    if (!s || !box.current?.contains(s.anchorNode) || !box.current.contains(s.focusNode) || !s.toString().trim()) {
      setNote("先在这段正文里选中文字，再点「仅引选段」。"); return;
    }
    pick({ id: m.id, key: chosen.key, text: s.toString().trim() });
    setNote("");
  }
  return <article className={"bst-panel bst-" + slot} data-id={summary.id}>
    <div className="bst-top">
      <span className="bst-letter">{slot}</span><span className={"bst-status " + state.tone}>{state.label}</span>
      <time>{ago(summary.updated_at)}</time>
      <Link className="bst-open" to={"/bots/" + summary.id}>打开工作单 <ArrowUpRight size={15} /></Link>
    </div>
    <h3 title={summary.title}>{summary.title || summary.goal}</h3>
    {error && <div role="alert" className="bst-empty">{error} <button onClick={reload}>重试</button></div>}
    {!error && !m && <div role="status" className="bst-empty">正在读取…</div>}
    {m && !error && <>
      <div className="bst-facts">
        {name && <span>总管 {roster.find(b => b.id === name)?.label || name}</span>}
        {m.progress.total > 0 && <span><ListChecks size={15}/>{progressText(m.progress)}</span>}
        {!!checks.length && <span>验收项通过 {checks.filter(k => k.ok).length}/{checks.length}</span>}
        {!!m.budget?.runs && <span>调用 {m.budget.runs} 次</span>}
        {summary.workspace && <span>{summary.workspace}</span>}
      </div>
      {chosen && <section className="bst-reader">
        <div className="bst-source">
          <label><FileText size={15}/><span>{chosen.title}</span><ChevronDown size={14}/>
            <select aria-label={slot + " 引用内容"} value={chosen.key}
              onChange={e => pick({ id: m.id, key: e.target.value })}>
              {opts.map(o => <option key={o.key} value={o.key}>{o.title}</option>)}
            </select>
          </label>
          <button className="bst-cut" aria-pressed={!!selected} onPointerDown={e => e.preventDefault()} onClick={select}>
            <Scissors size={13}/>{selected ? "恢复全文" : "仅引选段"}
          </button>
        </div>
        <div className="bst-body scroll-thin" ref={box} tabIndex={0}>{selected || <MarkdownReport text={chosen.text} />}</div>
        {(note || (selected || chosen.text).length > 3100 || chosen.href.includes("?")) && <div className="bst-foot">
          <span role="status">{note || ((selected || chosen.text).length > 3100 ? "另开时取前 3100 字，可改选段" : "")}</span>
          {chosen.href.includes("?") && <Link to={chosen.href}>定位原文 ↗</Link>}
        </div>}
      </section>}
      <CardList m={m} roster={roster}/>
    </>}
  </article>;
}

export default function Studio({ items, roster }: { items: MissionSummary[]; roster: Bot[] }) {
  const [lens, setLens] = useState(0);
  const [query, setQuery] = useState("");
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState("");
  const [phase, setPhase] = useState<"list" | "read" | "pick" | "pair">("list");
  const [flip, setFlip] = useState(false);
  const [startPick, setStartPick] = useState(false);
  const [tab, setTab] = useState<Slot>("A");
  const start = useStartBranch();
  const search = useRef<HTMLInputElement>(null);
  const root = useRef<HTMLElement>(null);
  const all = useMemo(() => [...items].sort((a,b) => Number(attention(b))-Number(attention(a)) ||
    Number(active(b))-Number(active(a)) || b.updated_at-a.updated_at), [items]);
  const shown = useMemo(() => all.filter(lenses[lens][1]).filter(m => matches(m, query)), [all, lens, query]);
  const pick = phase === "pick";
  const pair = phase === "pair";
  const a = (pick || pair ? all : shown).find(m => m.id === first) || (pick || pair ? undefined : shown[0]);
  const b = pair ? all.find(m => m.id === second) : undefined;
  const left = usePanel(a);
  const right = usePanel(b);
  const single = !pair && !pick;
  const ready = !!left.chosen && !left.error && (!pair || (!!right.chosen && !right.error));
  useEffect(() => {
    if ((!a && (pair || pick)) || (pair && !b)) { setPhase("list"); setSecond(""); setFlip(false); }
  }, [a, b, pair, pick]);
  function jump() {
    window.requestAnimationFrame(() => {
      const el = root.current;
      if (!el) return;
      const sticky = el.closest(".bx-page")?.querySelector<HTMLElement>(".dsx-head");
      const margin = sticky && getComputedStyle(sticky).position === "sticky" ? sticky.offsetHeight + 16 : 12;
      el.style.scrollMarginTop = margin + "px";
      el.scrollIntoView({ block: "start", behavior: "instant" });
    });
  }
  function choose(id: string) {
    if (startPick) {
      setFirst(id); setStartPick(false); setPhase("pick"); setQuery(""); setLens(0); jump(); return;
    }
    if (pick) {
      if (id === a?.id) return;
      setSecond(id); setTab("A"); setPhase("pair");
    } else { setFirst(id); setPhase("read"); }
    if (pick || (root.current?.clientWidth || 0) <= 680) jump();
  }
  function compare() {
    if (!a) return;
    if (phase === "list" && (root.current?.clientWidth || 0) <= 680) { setStartPick(true); jump(); return; }
    setFirst(a.id); setQuery(""); setLens(0); setPhase("pick"); setFlip(false);
    jump();
  }
  function close() {
    setStartPick(false); setSecond(""); setFlip(false); setTab("A"); setPhase("list");
    if (pick || pair) { setQuery(""); setLens(0); }
    jump();
  }
  function branch() {
    const sources = (pair ? (flip ? [right,left] : [left,right]) : [left]).map((p,i) => p.source(i ? "B" : "A"));
    if (!sources.every((s): s is HandoffSource => !!s)) return;
    start(pair ? "对照材料 A 和 B，先检查口径与证据是否可比，再指出关键差异、各自遗漏和建议采用的方案。缺少依据的地方请标明。"
      : "根据这份材料，找出最值得继续验证的问题，给出依据和下一步建议。", sources);
  }
  function pane(s: MissionSummary, p: Readout, label: Slot) {
    return <Preview key={s.id} slot={label} roster={roster} summary={s} panel={p} />;
  }
  if (!items.length) return <div className="bst-empty dsx-card">还没有工作单。发出第一条讨论后，可以在这里跟进和对照结果。</div>;
  return <section aria-label="工作单预览与对照" ref={root} className={"bst-studio dsx-card bst-" + phase + " bst-tab-" + tab}>
    <header className="bst-head">
      <div className="bst-heading">
        <button className="bst-back" aria-label="返回工作单列表" onClick={close}><ArrowLeft size={17}/></button>
        <strong>{pair ? "双单对照" : pick ? "选择 B" : startPick ? "选择 A" : "工作单"}</strong>
        {single && <span>{items.length}</span>}
      </div>
      {(pair || pick || startPick) && <button className="bst-exit" onClick={close}><X size={15}/>退出对照</button>}
      {pair && <button className="bst-swap" aria-label="交换 A 和 B" onClick={() => setFlip(!flip)}><ArrowLeftRight size={15}/>交换</button>}
      {a && single && !startPick && items.length > 1 && <button className="bst-compare" onClick={compare}><Columns2 size={15}/>对照另一单</button>}
      {a && !pick && !startPick && <button className="bst-branch" disabled={!ready} onClick={branch}><GitBranch size={15}/>{pair ? "引用两份另开" : "引用另开"}</button>}
    </header>
    {pick && a && <div className="bst-prompt"><b>A</b><span>{a.title}</span><span>选 B 后对照</span></div>}
    {pair && left.m && right.m && !left.error && !right.error && <RunContrast a={flip ? right.m : left.m} b={flip ? left.m : right.m}/>}
    {pair && <div className="bst-toggle">{(["A","B"] as const).map(k => <button key={k} aria-pressed={tab === k} onClick={() => setTab(k)}>
      <span>{k} · {((k === "A") !== flip ? a : b)?.title}</span></button>)}</div>}
    <div className="bst-grid">
      {!pair && <div className="bst-queue">
        <label className="bst-search"><Search size={16}/><input type="search" ref={search} placeholder="搜索工作单、目标或仓库" aria-label="搜索工作单"
          onKeyDown={e => {
            if (e.nativeEvent.isComposing) return;
            if (e.key === "Enter") {
              const hit = shown.find(m => !pick || m.id !== a?.id);
              if (hit) choose(hit.id);
            }
            if (e.key === "ArrowDown") root.current?.querySelector<HTMLButtonElement>(".bst-row:not(:disabled)")?.focus();
          }} value={query} onChange={e => setQuery(e.target.value)} /></label>
        <div className="bst-filters scroll-thin">{lenses.map(([name, test],i) =>
          <button key={name} aria-pressed={lens === i} onClick={() => setLens(i)}>{name}{i === 1 && <b>{all.filter(test).length}</b>}</button>)}</div>
        <div className="bst-rows scroll-thin">
          {shown.map(m => {
            const st = summaryStatus(m);
            const p = m.progress;
            return <button key={m.id} data-id={m.id} className="bst-row" disabled={pick && m.id === a?.id}
              aria-pressed={m.id === a?.id} onClick={() => choose(m.id)}
              onKeyDown={e => {
                if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
                e.preventDefault();
                const list = Array.from(root.current!.querySelectorAll<HTMLButtonElement>(".bst-row:not(:disabled)"));
                (list[list.indexOf(e.currentTarget) + (e.key === "ArrowDown" ? 1 : -1)] || search.current)?.focus();
              }}>
              <span className="bst-row-top"><span className={"bst-status " + st.tone}>{attention(m) && <CircleAlert size={13}/>}{st.label}</span>
                <time>{ago(m.updated_at)}</time></span>
              <span className="bst-title">{m.title || m.goal}</span>
              {p.total > 0 && <span className="bst-row-meter"><ProgressStrip progress={p}/>{p.done}/{p.total}
                {p.failed > 0 && <span>失败 {p.failed}</span>}{p.skipped > 0 && <span>跳过 {p.skipped}</span>}</span>}
            </button>;
          })}
          {!shown.some(m => !pick || m.id !== a?.id) && <div className="bst-empty">没有匹配的工作单 <button onClick={() => { setQuery(""); setLens(0); }}>清除筛选</button></div>}
        </div>
      </div>}
      {pair && flip && b && pane(b, right, "A")}
      {a && pane(a, left, pair && flip ? "B" : "A")}
      {pair && !flip && b && pane(b, right, "B")}
      {!pair && !a && <div className="bst-blank"><Search size={24}/>试试其他关键词</div>}
    </div>
  </section>;
}
