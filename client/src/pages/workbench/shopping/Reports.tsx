import { useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import { shopping, type Board, type Task, type Change, type Stats } from "../../../api/shopping";
import { Button, Card, EmptyState, Notice, Pill } from "../../../components/ds";
import FieldSelect from "../../../components/ds/FieldSelect";
import { copyTextToClipboard } from "../../../agents/utils/clipboard";
import { saveText } from "../../../lib/saveBlob";
import { errText } from "../../../lib/errText";
import { hits, stamp, rate } from "./format";
import "./reports.css";

type Inspect = (id: string) => void;
type Report = Board["reports"][number];
const groups = [
  { id: "listing", name: "Listing 改稿", heading: /^Listing\s*(改动|建议|优化|改稿)/i },
  { id: "diagnosis", name: "商品认知", heading: /^商品认知/ },
  { id: "rivals", name: "场景与竞品", heading: /^场景与竞品/ },
  { id: "facts", name: "客观记录", heading: /^客观记录/ },
];

function SafeText({ text, inspect }: { text: string; inspect: Inspect }) {
  return <ReactMarkdown skipHtml
    allowedElements={["h1", "h2", "h3", "h4", "strong", "em", "p", "ul", "li", "ol", "br", "a", "code", "pre", "blockquote"]}
    urlTransform={v => /^#sample-[a-zA-Z0-9_-]{6,80}$/.test(v) ? v : ""}
    components={{ a: ({ href, children }) => href
      ? <button type="button" className="shp-link" title={href.slice(8)}
          onClick={() => inspect(href.slice(8))}>核对原文</button>
      : <>{children}</> }}>
    {text.replace(/\[#([a-zA-Z0-9_-]{6,80})\]/g, "[核对原文](#sample-$1)")}
  </ReactMarkdown>;
}

// 只将服务端“建议 + 引文 + 样本号”的完整条目转为可操作行。旧报告、部分结果和未知段落保留原文。
function splitReport(source: string) {
  const sections = source.replace(/\r\n?/g, "\n").split(/(?=^##[ \t]+)/m);
  return groups.flatMap(group => {
    const sectionsForGroup = sections.filter(part => group.heading.test(part.split("\n", 1)[0].replace(/^##\s+/, "")));
    if (!sectionsForGroup.length) return [];
    const body = sectionsForGroup.map(part => part.replace(/^##[^\n]*\n?/, "")).join("\n\n").trim();
    if (!body) return [];
    const blocks = body.split(/(?=^-\s+\*\*)/m).map(part => {
      const match = /^- \*\*([^*\n]{1,24})\*\* ([^\n]+)\n[ \t]+([^\n]+) \[#([a-zA-Z0-9_-]{6,80})\][ \t]*(?:\n|$)/.exec(part);
      if (!match) return { extra: part };
      const [, label, text, quote, ref] = match;
      return { item: { label, text: text.trim(), quote, ref }, extra: part.slice(match[0].length) };
    });
    return [{ ...group, blocks, count: blocks.filter(block => block.item).length }];
  });
}

function CopySuggestion({ text }: { text: string }) {
  const [result, setResult] = useState("");
  return <Button size="sm" icon={result === "已复制" ? "step-ok" : "copy"} className="shp-copy-edit"
    aria-live="polite" onClick={async () => setResult(await copyTextToClipboard(text) ? "已复制" : "请手动复制")}>
    {result || "复制建议"}
  </Button>;
}

function Reader({ markdown, inspect }: { markdown: string; inspect: Inspect }) {
  const sections = useMemo(() => splitReport(markdown), [markdown]);
  const [selected, select] = useState("");
  const group = selected === "full" ? undefined : sections.find(g => g.id === selected) || sections[0];
  return <article className="shp-report shp-reader">
    {sections.length > 0 && <div className="shp-report-tabs" role="group" aria-label="阅读报告">
      {[...sections, { id: "full", name: "全文", count: 0 }].map(item => (
        <button key={item.id} type="button" data-group={item.id} aria-pressed={(group?.id || "full") === item.id}
          onClick={() => select(item.id)}>
          {item.name}{item.count > 0 && <span>{item.count}</span>}
        </button>
      ))}
    </div>}
    {!group ? <SafeText text={markdown} inspect={inspect}/> : <>
      {group.id !== "facts" && <div className="shp-report-help">
        {group.id === "listing" ? "改稿待验证。请核对原文和商品实物，再修改 Listing。"
          : group.id === "diagnosis" ? "以下是 AI 核查线索，请用实物、说明书和当前商品页确认。"
          : "竞品原因来自 AI 推测，模拟结果不能代表实际流量份额。"}
      </div>}
      {group.blocks.map(({ item, extra }, index) => <div key={group.id + index}>
        {item && <section className="shp-suggestion">
          <div className="shp-suggestion-label">
            <Pill tone={group.id === "listing" ? "brand" : ["疑似错误", "缺失", "歧义"].includes(item.label)
              ? "warn" : "neutral"}>{item.label}</Pill>
          </div>
          <div className="shp-suggestion-text">
            <div>{item.text}</div>
            <small>{item.quote}</small>
          </div>
          <div className="shp-suggestion-actions">
            <button type="button" className="shp-link" title={item.ref} onClick={() => inspect(item.ref)}>核对原文</button>
            {group.id === "listing" && <CopySuggestion text={item.text}/>}
          </div>
        </section>}
        {extra.trim() && <SafeText text={extra} inspect={inspect}/>}
      </div>)}
    </>}
  </article>;
}

export function Reports({ task, board, inspect, refresh }: {
  task: Task; board: Board; inspect: Inspect; refresh: () => void;
}) {
  const [pending, wait] = useState(false);
  const [error, fail] = useState("");
  const [id, choose] = useState("");
  const [fresh, setFresh] = useState<Report>();
  const reports = fresh && !board.reports.some(r => r.id === fresh.id) ? [fresh, ...board.reports] : board.reports;
  const saved = reports.find(r => r.id === id) || reports[0];
  const markdown = saved?.report;

  async function generate() {
    if (pending) return;
    wait(true); fail("");
    try {
      const result: Pick<Report, "report"> & Partial<Report> = await shopping.analyze(task.id);
      const row = { version: task.version, created: Date.now() / 1000, id: "latest", ...result };
      setFresh(row); choose(row.id); refresh();
    } catch (e) { fail(errText(e)); } finally { wait(false); }
  }

  return <Card className="shp-report-card" title="诊断与优化"
    desc="全局智能体最多分析 30 条有效样本，不发起 Alexa 请求，也不修改商品。"
    actions={<Button icon="skill" className="shp-analyze" kind="primary" disabled={pending}
      onClick={() => void generate()}>{pending ? "正在分析…" : markdown ? "重新分析" : "生成分析报告"}</Button>}>
    <div className="shp-stack">
      {error && <Notice tone="bad">{error}</Notice>}
      {!markdown ? <EmptyState compact title={pending ? "正在核对回答与商品资料" : "还没有分析报告"}
        desc="先采集购物回答。在任务里补充商品参数和包装清单，用指定 ASIN 的回答核对商品认知。"/> : <>
        <div className="shp-report-tools">
          {reports.length === 1 ? <small>{stamp(saved.created)} · 问题集 v{saved.version}</small>
            : <FieldSelect title="历史报告" value={saved.id}
                options={reports.map(r => ({ value: r.id, label: stamp(r.created) + " · v" + r.version }))}
                onChange={choose}/>}
          <Button size="sm" icon="download" onClick={() => saveText(markdown, "shopping-" + task.asin + ".md")}>下载整篇</Button>
        </div>
        <Reader key={saved.id} markdown={markdown} inspect={inspect}/>
      </>}
    </div>
  </Card>;
}

function Comparison({ name, s }: { name: string; s: Stats }) {
  return <div className="shp-version">
    <b>{name}</b>
    <strong>{hits(s)}</strong>
    <span>商品卡命中 {s.hits} / {s.valid}</span>
    <span>首位 {rate(s.first, s.valid)} · 正文提及 {rate(s.mentions, s.valid)}</span>
    <span>平均位置 {s.avg_position == null ? "—" : Number(s.avg_position.toFixed(2))} · 排除 {s.failed} 次失败</span>
  </div>;
}

function localMinute(time = new Date()) {
  return new Date(time.getTime() - time.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

export function Versions({ task, board, refresh, locked, retest }: {
  task: Task; board: Board; refresh: () => void; locked: boolean; retest: (c: Change) => void;
}) {
  const [open, setOpen] = useState(false);
  const [date, setDate] = useState("");
  const [before, old] = useState("");
  const [after, next] = useState("");
  const [error, fail] = useState("");
  const [saving, wait] = useState(false);
  const [saved, setSaved] = useState(false);
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  async function save() {
    if (!open || saving) return;
    fail("");
    const instant = new Date(date);
    if (!Number.isFinite(instant.getTime()) || localMinute(instant) !== date || instant.getTime() > Date.now()) {
      fail("请填写已经生效的本地日期和时间。");
      return;
    }
    if (!before.trim() || !after.trim() || before.trim() === after.trim()) {
      fail("请填写不同的优化前后版本。");
      return;
    }
    const changed = Math.floor(instant.getTime() / 1000);
    if (board.changes.some(c => c.version === task.version && c.changed === changed &&
      c.before.trim() === before.trim() && c.after.trim() === after.trim())) {
      fail("已记录这次变更，请查看下方对比。");
      return;
    }
    wait(true);
    try {
      await shopping.change({ task_id: task.id, before, after, changed });
      setDate(""); old(""); next(""); setOpen(false); setSaved(true); refresh();
    } catch (e) { fail(errText(e)); } finally { wait(false); }
  }

  return <>
    {!task.archived && <Card className="shp-change-card" title="Listing 变更"
      desc="商品页更新后，记录生效时间和两个版本。保存不会发布商品或启动采集。"
      actions={!open && <Button icon="plus" className="shp-change-open" aria-expanded={open}
        onClick={() => { setSaved(false); setOpen(true); }} kind="primary">记录变更</Button>}>
      {saved && <Notice tone="good">已保存。需要新样本时，再选择原题复测。</Notice>}
      {!open && !saved && <small>将按问题集 v{task.version} 对比生效前后的推荐表现。</small>}
      {open && <form className="shp-change-form shp-stack" onSubmit={e => { e.preventDefault(); void save(); }}>
        <fieldset className="shp-stack" disabled={saving}>
          <label>实际生效时间 · {zone || "浏览器本地时间"}
            <input aria-label="实际生效时间" type="datetime-local" required value={date}
              max={localMinute()} onFocus={e => { e.currentTarget.max = localMinute(); }}
              onChange={e => setDate(e.target.value)}/>
          </label>
          <div className="shp-pair">
            <label>优化前<textarea value={before} required maxLength={50000} rows={4}
              onChange={e => old(e.target.value)} placeholder="原商品页文案或版本记录"/></label>
            <label>优化后<textarea value={after} required maxLength={50000} rows={4}
              onChange={e => next(e.target.value)} placeholder="已生效的新文案或版本记录"/></label>
          </div>
          {error && <Notice tone="bad">{error}</Notice>}
          <div className="shp-row">
            <Pill>问题集 v{task.version}</Pill>
            <Button className="shp-end" onClick={() => { fail(""); setOpen(false); }}>收起</Button>
            <Button type="submit" className="shp-change-save" kind="primary">{saving ? "保存中…" : "保存记录"}</Button>
          </div>
        </fieldset>
      </form>}
    </Card>}
    {!board.changes.length && task.archived && <EmptyState compact title="没有变更记录" desc="恢复任务后可登记 Listing 变更。"/>}
    {board.changes.map(c => {
      const diff = c.pre.valid && c.post.valid ? 100 * (c.post.hits / c.post.valid - c.pre.hits / c.pre.valid) : null;
      const result = diff === null ? !c.pre.valid ? "缺少生效前样本，无法对比" : "等待生效后的有效样本"
        : "命中率变化 " + (diff > 0 ? "+" : "") + Number(diff.toFixed(1)) + " 个百分点";
      return <Card key={c.id} className="shp-change-row" title={result}
        desc={stamp(c.changed) + " 生效 · 问题集 v" + c.version + " · " + (c.mode === "control" ? "对照测试" : "自然购物")}>
        <div className="shp-stack">
          <div className="shp-pair">
            <Comparison s={c.pre} name="优化前"/>
            <Comparison s={c.post} name="优化后"/>
          </div>
          <details><summary>查看两个版本</summary><div className="shp-pair">
            <div className="shp-copy"><b>优化前</b>{"\n"}{c.before}</div>
            <div className="shp-copy"><b>优化后</b>{"\n"}{c.after}</div>
          </div></details>
          <div className="shp-row shp-retest-row">
            <small className="shp-grow">复测会请求完整问题集 v{c.version}，含其他模式。确认费用后才会采集。</small>
            <Button className="shp-retest" icon="regenerate" disabled={locked || saving || open}
              onClick={() => retest(c)}>原题复测 · {c.total} 次</Button>
          </div>
        </div>
      </Card>;
    })}
    {!!board.changes.length && <div className="shp-note">按当前模式对比同一问题版本在生效前后的全部样本。回答随机性、价格和竞品也可能影响变化。</div>}
  </>;
}
