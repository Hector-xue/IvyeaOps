import { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronLeft, ChevronRight, FileCode2, Maximize2, MessageSquarePlus, Minimize2, Search } from "lucide-react";
import { Button, Notice } from "../../components/ds";
import { currentContext } from "../../api/sessionContext";
import { useAuth } from "../../App";
import { useConfirm } from "../../components/ConfirmDialog";
import { errText } from "../../lib/errText";
import { cardDiff, commentCard, mergeCard, openPr, type Mission, type MissionCard } from "../../api/bots";
import { useStartBranch } from "./handoff";
import { draftAt, makeNote, parseDiff, rangeLabel, reviewSource, type Pending, type ReviewNote } from "./gitReview";
import "./git-review.css";

export { parseDiff } from "./gitReview";

type Props = { mission: Mission; card: MissionCard; act: (fn: () => Promise<Mission>) => Promise<void> };
type Saved = { commit: string; notes: ReviewNote[]; seen: string[]; file: string; draft?: Pending };
// Page memory only. Code excerpts must never be persisted to browser storage.
const reviews = new Map<string, Saved>();
window.addEventListener("ivyea-auth-change", () => reviews.clear());
const empty = (commit: string): Saved => ({ commit, notes: [], seen: [], file: "" });

export default function GitPanel(props: Props) {
  const { mission, card } = props;
  const { username, role } = useAuth();
  let account = "";
  try { account = JSON.stringify([username, role, currentContext()]); } catch { return null; }
  const id = JSON.stringify([account, mission.id, card.id]);
  return <Review key={id + card.git!.commit} {...props} id={id}/>;
}

function Review({ id, mission, card, act }: Props & { id: string }) {
  const g = card.git!;
  const confirm = useConfirm();
  const branch = useStartBranch();
  const [snapshot, setSnapshot] = useState<Awaited<ReturnType<typeof cardDiff>>>();
  const [loadError, setLoadError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState("");
  const [wide, setWide] = useState(false);
  const [filter, setFilter] = useState("");
  const [unread, setUnread] = useState(false);
  const [saving, setSaving] = useState(false);
  const panel = useRef<HTMLElement>(null);
  const [saved, setSaved] = useState<Saved>(() => {
    const last = reviews.get(id);
    return last && (last.commit === g.commit || last.notes.length || last.draft?.text) ? last : empty(g.commit);
  });
  const { seen, file, notes, draft } = saved;
  const stale = saved.commit !== g.commit;
  const update = (change: Partial<Saved>) => {
    const next = { ...saved, ...change };
    reviews.set(id, next);
    setSaved(next);
  };
  useEffect(() => {
    let alive = true;
    setLoadError("");
    cardDiff(mission.id, card.id).then(result => {
      if (!alive) return;
      if (result.git.commit !== g.commit) setLoadError("代码版本已更新，等待卡片同步。");
      else setSnapshot(result);
    }).catch(e => { if (alive) setLoadError(errText(e, "读不到改动")); });
    return () => { alive = false; };
  }, [mission.id, card.id, g.commit, refresh]);
  const files = useMemo(() => parseDiff(snapshot?.diff || "", snapshot?.git.files.map(f => f.path)), [snapshot]);
  const available = g.files.filter(f => (!unread || !seen.includes(f.path)) &&
    f.path.toLowerCase().includes(filter.trim().toLowerCase()));
  const active = available.find(f => f.path === file) || available[0];
  const rows = active ? files[active.path] || [] : [];
  const index = available.indexOf(active);
  const queue = stale && draft?.text.trim() ? [...notes, draft] : notes;
  const source = reviewSource(saved.commit, queue);
  const long = source.length > 3150;
  const busy = saving || card.status === "running" || card.status === "review";
  const legacy = snapshot && snapshot.review_version !== 2;
  const direct = !mission.manager && !mission.workflow && !g.merged;
  const composing = !!draft && !stale;
  const choose = (file: string) => {
    update({ file });
    const el = panel.current?.querySelector(".bgr-lines");
    if (el) el.scrollTop = 0;
  };
  const save = () => {
    if (!draft?.text.trim() || stale || !files[draft.file]) return;
    const next = notes.slice();
    next[draft.editing ?? notes.length] = makeNote(draft, files[draft.file]);
    update({ notes: next, draft: undefined });
    setError("");
  };
  const send = async () => {
    if (busy || !notes.length || stale || !snapshot || !direct || legacy || draft || !g.commit) return;
    setSaving(true);
    setError("");
    await act(async () => {
      try {
        const result = await commentCard(mission.id, card.id, notes.map(({ excerpt, ...body }) => body), "", g.commit);
        update({ notes: [] });
        return result;
      } catch (e) {
        setError(errText(e, "提交失败，已保留批注。"));
        throw e;
      }
    });
    setSaving(false);
  };
  const handoff = () => branch("请结合这些审阅意见，先分析修改方案和验证方法。", [{
    name: "代码审阅 · " + card.title, text: source,
    href: "/bots/" + encodeURIComponent(mission.id) + "?card=" + encodeURIComponent(card.id),
  }]);
  const toggleWide = () => {
    setWide(!wide);
    requestAnimationFrame(() => panel.current?.scrollIntoView({ block: "start" }));
  };
  return <section className={"bx-sec bgr" + (wide ? " bgr-expanded" : "")} ref={panel} aria-label="审阅代码改动">
    <header>
      <strong>代码改动</strong>
      <code title={g.branch + " · " + g.commit}>{g.commit?.slice(0, 8)}</code>
      <button type="button" className="bgr-expand" onClick={toggleWide}>
        {wide ? <Minimize2 size={14}/> : <Maximize2 size={14}/>}{wide ? "返回任务" : "展开审阅"}
      </button>
    </header>
    {g.merged && <Notice tone="good">已合并进工作区（{g.merged.slice(0, 8)}）</Notice>}
    {g.pr && <Notice tone="good">已开 PR · <a href={g.pr} target="_blank" rel="noreferrer">{g.pr}</a></Notice>}
    {stale && <div className="bgr-old" role="alert">
      卡片已更新，以下批注属于旧版 {saved.commit.slice(0, 8)}，不能直接发回修改。
      <button type="button" onClick={async () => {
        if (await confirm({ title: "清空旧版批注？", message: "旧版的批注和未写完的草稿将被清空。", confirmText: "清空" })) {
          update(empty(g.commit));
        }
      }}>清空旧版批注</button>
    </div>}
    {loadError && <div role="alert">{loadError}<button type="button" onClick={() => setRefresh(v => v + 1)}>重试</button></div>}
    {!g.changed ? <p className="bx-muted">这次没有改任何文件。</p> :
      <div className="bgr-layout">
        <div className="bgr-nav">
          <div className="bgr-filter">
            <label><Search size={14}/><input type="search" aria-label="筛选改动文件" placeholder="筛选文件" value={filter}
              onChange={e => setFilter(e.target.value)}/></label>
            <button type="button" className="bgr-unread" aria-pressed={unread} disabled={stale}
              onClick={() => setUnread(!unread)}>仅未阅</button>
          </div>
          <div className="bgr-count">
            <span>已阅 {stale ? 0 : seen.length}/{g.files.length}</span>
            <span className="bgr-branch" title={g.branch}>{g.branch}</span>
          </div>
          <div className="bgr-files scroll-thin">
            {available.map(f => <button type="button" key={f.path} className="bx-git-file"
              aria-pressed={active === f} onClick={() => choose(f.path)}>
              {!stale && seen.includes(f.path) ? <Check size={14} aria-label="已阅"/> : <FileCode2 size={14}/>}
              <span>{f.path}</span>
              {!stale && notes.some(n => n.file === f.path) && <i>{notes.filter(n => n.file === f.path).length} 条</i>}
              {f.binary ? <small>二进制</small> : <><em className="add">+{f.add}</em><em className="del">−{f.del}</em></>}
            </button>)}
            {!active && <p>{filter.trim() ? "没有匹配的文件" : "已审阅全部文件"}</p>}
          </div>
        </div>
        {active && <div className="bgr-code">
          <div className="bgr-focus">
            <button type="button" aria-label="上一个文件" disabled={index <= 0}
              onClick={() => choose(available[index - 1].path)}><ChevronLeft size={16}/></button>
            <button type="button" aria-label="下一个文件" disabled={index >= available.length - 1}
              onClick={() => choose(available[index + 1].path)}><ChevronRight size={16}/></button>
            <span>{active.path}</span>
            <label><input type="checkbox" checked={!stale && seen.includes(active.path)} disabled={stale || !snapshot}
              onChange={e => update({ seen: e.target.checked ? [...seen, active.path] : seen.filter(p => p !== active.path) })}/>已阅</label>
          </div>
          <div className="bgr-lines scroll-thin" key={active.path}>
            {!snapshot ? !loadError && <p role="status">读取中…</p>
              : active.binary ? <p>二进制文件不显示逐行差异。</p>
              : !rows.length ? <p>没有可显示的文本改动，可能仅改名或预览不完整。</p>
              : rows.map((row, i) => {
                const side = row.kind === "del" ? "old" : "new";
                const line = side === "old" ? row.oldNo : row.newNo;
                const here = draft && draft.file === active.path && draft.side === side && draft.start_line === line;
                return <div key={i} className={"bx-dl " + row.kind + (composing && here ? " annotating" : "")}>
                  <span>{row.oldNo}</span><span>{row.newNo}</span>
                  <code>{row.kind === "add" ? "+" : row.kind === "del" ? "−" : " "}{row.text}</code>
                  {line !== null && !stale && <button type="button" className="bx-dl-cm"
                    disabled={composing || saving || notes.length >= 60}
                    title="写批注" aria-label={"批注" + (side === "old" ? "旧版" : "新版") + "第 " + line + " 行"}
                    onClick={() => update({ file: active.path, draft: { ...draftAt(active.path, rows, row), excerpt: line + " " + row.text.slice(0, 160) } })}>
                    <MessageSquarePlus size={14}/>
                  </button>}
                  {composing && here && draft && <div className="bx-dl-draft">
                    <label>{side === "old" ? "旧版" : "新版"}第 {line} 行
                      {draft.limit > draft.start_line! && <> 至
                        <input type="number" aria-label="结束行号" min={draft.start_line} max={draft.limit}
                          value={draft.line || ""} onChange={e => update({ draft: { ...draft, line: Number(e.target.value) } })}/> 行</>}
                    </label>
                    <textarea rows={2} autoFocus value={draft.text} maxLength={1000} placeholder="具体要如何修改？"
                      onChange={e => update({ draft: { ...draft, text: e.target.value } })}/>
                    <div><Button size="sm" kind="primary" disabled={!draft.text.trim() || draft.line < draft.start_line! ||
                      !Number.isInteger(draft.line) || draft.line > draft.limit} onClick={save}>记下</Button>
                      <Button size="sm" kind="ghost" onClick={() => update({ draft: undefined })}>取消</Button></div>
                  </div>}
                  {!stale && notes.map((n, j) => n.file === active.path && (n.start_line ?? n.line) === line && n.side === side &&
                    <div className="bx-dl-comment" data-note={j} key={j}>
                      <b>{rangeLabel(n)}</b> {n.text}
                      <div>
                        <button type="button" disabled={composing || saving}
                          onClick={() => update({ draft: { ...draftAt(n.file, rows, row, j), ...n } })}>编辑</button>
                        <button type="button" disabled={composing || saving}
                          onClick={() => update({ notes: notes.filter(note => note !== n) })}>移除</button>
                      </div>
                    </div>)}
                </div>;
              })}
          </div>
        </div>}
      </div>}
    {snapshot && (snapshot.diff.length >= 200000 || g.files.length >= 300) &&
      <small>预览可能不完整，合并前请核对全部文件。</small>}
    {composing && draft && <button className="bgr-back" type="button" onClick={() => {
      setUnread(false); setFilter(""); choose(draft.file);
      requestAnimationFrame(() => panel.current?.querySelector<HTMLTextAreaElement>(".bx-dl-draft textarea")?.focus());
    }}>继续编辑 · {draft.file} 第 {draft.start_line} 行</button>}
    {queue.length > 0 && <details className="bgr-queue" open={stale || undefined}>
      <summary>待发批注 · {queue.length} 条</summary>
      {queue.map((note, i) => <button key={i} type="button" disabled={stale}
        onClick={() => {
          setFilter(""); setUnread(false); choose(note.file);
          requestAnimationFrame(() => panel.current?.querySelector('[data-note="' + i + '"]')?.scrollIntoView({ block: "center" }));
        }}><b>{note.file} · {rangeLabel(note)}</b>{note.text}</button>)}
    </details>}
    {error && <p className="bgr-failed" role="alert">{error}</p>}
    {queue.length > 0 && long && <small>批注明细超过总管单次可读长度（3150 字），请精简后再带入。</small>}
    {legacy && direct && notes.length > 0 && <small>当前服务无法核对版本，升级后可直接发回修改。</small>}
    <div className="bx-git-acts">
      {direct && !stale && g.changed && notes.length > 0 && <Button kind="primary"
        disabled={busy || composing || !snapshot || !!legacy || !g.commit} onClick={() => void send()}>
        {saving ? "发送中…" : "发回修改 · " + notes.length + " 条意见"}
      </Button>}
      {queue.length > 0 && <Button kind={direct && !stale ? "secondary" : "primary"} disabled={saving || composing || long}
        onClick={handoff}>带入总管草稿</Button>}
      {direct && !stale && g.changed && !queue.length && !composing && <>
        <Button disabled={busy} icon="step-ok" title="合进工作区当前分支" onClick={async () => {
          if (await confirm({ title: "合并进工作区？", message: "把 " + g.branch + " 合进 " + mission.workspace + " 的当前分支。", confirmText: "合并" })) {
            void act(() => mergeCard(mission.id, card.id));
          }
        }}>合并进工作区</Button>
        {!g.pr && <Button disabled={busy} onClick={async () => {
          if (await confirm({ title: "推送并开 PR？", message: "会把 " + g.branch + " 推到远端 origin，再用 gh 开一个 PR。", confirmText: "推送并开 PR" })) {
            void act(async () => (await openPr(mission.id, card.id)).mission);
          }
        }}>推送并开 PR</Button>}
      </>}
    </div>
  </section>;
}
