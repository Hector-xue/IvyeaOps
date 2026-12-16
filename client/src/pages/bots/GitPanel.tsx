/**
 * 代码类卡片的改动：改了哪些文件（+/-）、逐文件的 diff；在某一行上点一下写意见，攒好一起「发回去改」；
 * 满意就「合并进工作区」（工作区有没提交的改动会被拒，不替你收拾现场）或「推送并开 PR」（你点了才推）。
 */
import { useEffect, useMemo, useState } from "react";
import { Button, Notice, Pill } from "../../components/ds";
import { useConfirm } from "../../components/ConfirmDialog";
import Icon from "../../components/Icon";
import { errText } from "../../lib/errText";
import { cardDiff, commentCard, mergeCard, openPr, type LineComment, type Mission, type MissionCard } from "../../api/bots";

type Act = (fn: () => Promise<Mission>) => Promise<void>;
type Line = { kind: "add" | "del" | "ctx" | "hunk"; text: string; newNo: number | null };

/** 统一 diff → 按文件分好的行（带新文件里的行号，意见按新行号记）。纯函数。 */
export function parseDiff(diff: string): Record<string, Line[]> {
  const out: Record<string, Line[]> = {};
  let file = "";
  let n = 0;
  for (const raw of diff.split("\n")) {
    if (raw.startsWith("diff --git ")) { file = raw.split(" b/").pop() || raw; out[file] = []; continue; }
    if (!file || raw.startsWith("index ") || raw.startsWith("--- ") || raw.startsWith("+++ ") || raw.startsWith("new file") || raw.startsWith("deleted file")) continue;
    if (raw.startsWith("@@")) {
      const m = /\+(\d+)/.exec(raw);
      n = m ? Number(m[1]) : 0;
      out[file].push({ kind: "hunk", text: raw, newNo: null });
    } else if (raw.startsWith("+")) out[file].push({ kind: "add", text: raw.slice(1), newNo: n++ });
    else if (raw.startsWith("-")) out[file].push({ kind: "del", text: raw.slice(1), newNo: null });
    else out[file].push({ kind: "ctx", text: raw.slice(1), newNo: n++ });
  }
  return out;
}

export default function GitPanel({ mission, card, act }: { mission: Mission; card: MissionCard; act: Act }) {
  const g = card.git!;
  const confirm = useConfirm();
  const [diff, setDiff] = useState<string | null>(null);
  const [err, setErr] = useState("");
  const [open, setOpen] = useState("");
  const [draft, setDraft] = useState<{ file: string; line: number } | null>(null);
  const [draftText, setDraftText] = useState("");
  const [comments, setComments] = useState<LineComment[]>([]);
  useEffect(() => {
    let alive = true;
    setDiff(null);
    cardDiff(mission.id, card.id).then((d) => alive && setDiff(d.diff)).catch((e) => alive && setErr(errText(e, "读不到改动")));
    return () => { alive = false; };
  }, [mission.id, card.id, g.commit]);
  const files = useMemo(() => parseDiff(diff || ""), [diff]);
  const busy = ["running", "review"].includes(card.status);
  const addComment = () => {
    if (!draft || !draftText.trim()) return;
    setComments([...comments, { ...draft, text: draftText.trim() }]);
    setDraft(null);
    setDraftText("");
  };
  return (
    <section className="bx-sec">
      <h3>代码改动
        <span className="bx-muted bx-git-branch"><Icon name="branch" size={12} />{g.branch}</span>
      </h3>
      {g.merged && <Notice tone="good">已合并进工作区（{g.merged.slice(0, 8)}）</Notice>}
      {g.pr && <Notice tone="good">已开 PR：<a href={g.pr} target="_blank" rel="noreferrer">{g.pr}</a></Notice>}
      {!g.changed ? <p className="bx-muted">这次没有改任何文件。</p> : (
        <ul className="bx-git-files">
          {g.files.map((f) => (
            <li key={f.path}>
              <button type="button" className={"bx-git-file" + (open === f.path ? " on" : "")} onClick={() => setOpen(open === f.path ? "" : f.path)}>
                <Icon name={open === f.path ? "chev-down" : "chev-right"} size={12} />
                <span className="bx-git-path">{f.path}</span>
                {f.binary ? <em>二进制</em> : <><em className="add">+{f.add}</em><em className="del">-{f.del}</em></>}
                {comments.some((c) => c.file === f.path) && <Pill tone="warn">{comments.filter((c) => c.file === f.path).length} 条意见</Pill>}
              </button>
              {open === f.path && (
                <div className="bx-diff scroll-thin" role="table">
                  {diff === null ? <p className="bx-muted">读取中…</p> : (files[f.path] || []).map((ln, i) => (
                    <div key={i} className={"bx-dl " + ln.kind}>
                      <span className="bx-dl-no">{ln.newNo ?? ""}</span>
                      <code>{ln.text || " "}</code>
                      {ln.newNo !== null && !g.merged && (
                        <button type="button" className="bx-dl-cm" title="对这一行写意见" aria-label="对这一行写意见"
                          onClick={() => { setDraft({ file: f.path, line: ln.newNo! }); setDraftText(""); }}>
                          <Icon name="comment" size={11} />
                        </button>
                      )}
                      {draft && draft.file === f.path && draft.line === ln.newNo && (
                        <div className="bx-dl-draft">
                          <textarea rows={2} autoFocus value={draftText} maxLength={1000} placeholder={`第 ${ln.newNo} 行要怎么改`}
                            onChange={(e) => setDraftText(e.target.value)} />
                          <div><Button size="sm" kind="primary" disabled={!draftText.trim()} onClick={addComment}>记下</Button>
                            <Button size="sm" kind="ghost" onClick={() => setDraft(null)}>算了</Button></div>
                        </div>
                      )}
                      {comments.filter((c) => c.file === f.path && c.line === ln.newNo && ln.kind !== "del").map((c, j) => (
                        <div key={j} className="bx-dl-comment"><Icon name="comment" size={11} />{c.text}
                          <button type="button" className="bx-link" onClick={() => setComments(comments.filter((x) => x !== c))}>删</button></div>
                      ))}
                    </div>
                  ))}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {err && <p className="bx-err">{err}</p>}
      {!g.merged && g.changed && (
        <div className="bx-git-acts">
          {comments.length > 0 && (
            <Button kind="primary" disabled={busy} onClick={() => void act(() => commentCard(mission.id, card.id, comments)).then(() => setComments([]))}>
              把 {comments.length} 条意见发回去改
            </Button>
          )}
          <Button kind={comments.length ? "secondary" : "primary"} disabled={busy || comments.length > 0} icon="step-ok"
            title={comments.length ? "还有没发出去的意见" : "合进工作区当前分支（工作区有没提交的改动会被拒）"}
            onClick={async () => {
              if (await confirm({ title: "合并进工作区？", message: `把 ${g.branch} 合进 ${mission.workspace} 的当前分支。`, confirmText: "合并" })) {
                void act(() => mergeCard(mission.id, card.id));
              }
            }}>合并进工作区</Button>
          {!g.pr && (
            <Button disabled={busy} onClick={async () => {
              if (await confirm({ title: "推送并开 PR？", message: `会把 ${g.branch} 推到远端 origin，再用 gh 开一个 PR。这是对外的动作。`, confirmText: "推送并开 PR" })) {
                void act(async () => (await openPr(mission.id, card.id)).mission);
              }
            }}>推送并开 PR</Button>
          )}
        </div>
      )}
    </section>
  );
}
