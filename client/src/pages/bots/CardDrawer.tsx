/**
 * 任务卡详情（右侧抽屉）：卡住时该你做的决定在最上面；然后是此刻（在写什么、等你批准的那一步、插话）、
 * 交回的结果、几家同时做的各份结果、代码改动（看 diff / 逐行意见 / 合并 / 开 PR）、结果里的网页快照、
 * 产出文件（点开即预览，和任务台同一个预览器）、验收记录、卡片说明（没在跑时能改）、这张卡的动态。
 */
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button, Notice, Pill, Select, Switch } from "../../components/ds";
import EffortPicker, { effortLabel } from "../../components/console/EffortPicker";
import Icon from "../../components/Icon";
import { MarkdownReport } from "../../lib/reportFormat";
import { openArtifact } from "../../lib/artifactPreview";
import { fmtSize } from "../../components/preview/ArtifactDrawer";
import { errText } from "../../lib/errText";
import {
  approveCard, cardFilePreview, cardFileRawUrl, deleteCard, editCard, replyCard, splitCard,
  type Bot, type Mission, type MissionCard, type MissionEvent, type ReplyAction,
} from "../../api/bots";
import CardShare from "./CardShare";
import GitPanel from "./GitPanel";
import { CiFailed, CiLine, LimitWait, PromptReview } from "./NeedsExtra";
import LivePanel from "./LivePanel";
import { cardTrace } from "./flow/model";
import StepList from "./StepList";
import RacePanel from "./RacePanel";
import WebLinks from "./WebLinks";
import { CARD_STATUS, NEEDS_LABEL, ago } from "./labels";

type Act = (fn: () => Promise<Mission>) => Promise<void>;

function NeedsBox({ mission, card, roster, act }: { mission: Mission; card: MissionCard; roster: Bot[]; act: Act }) {
  const [text, setText] = useState("");
  const [bot, setBot] = useState("");
  const kind = card.needs?.kind || "";
  const reply = (a: ReplyAction, b = "") => act(() => replyCard(mission.id, card.id, a, text, b)).then(() => setText(""));
  const others = roster.filter((b) => b.enabled && b.ready && (card.program ? b.kind === "program" : b.kind === "agent") && b.id !== card.assignee);
  const hasResult = !!(card.summary || card.outputs.length);
  if (kind === "prompt") return <PromptReview mission={mission} card={card} act={act} />;
  if (kind === "ci") return <CiFailed mission={mission} card={card} act={act} />;
  if (kind === "question") {
    const answer = (a: string) => act(() => replyCard(mission.id, card.id, "answer", a)).then(() => setText(""));
    return (
      <div className="bx-needs">
        <div className="bx-needs-hd"><Icon name="flag" size={14} />{NEEDS_LABEL[kind]}</div>
        <p className="bx-needs-text bx-question">{card.needs?.text}</p>
        {!!card.needs?.options?.length && (
          <div className="bx-options">
            {card.needs.options.map((o) => <Button key={o} size="sm" onClick={() => void answer(o)}>{o}</Button>)}
          </div>
        )}
        <textarea className="bx-reply" rows={2} value={text} maxLength={2000} placeholder="或者自己写回答"
          onChange={(e) => setText(e.target.value)} />
        <div className="bx-needs-acts">
          <Button kind="primary" disabled={!text.trim()} onClick={() => void answer(text.trim())}>回答，让它接着做</Button>
          <Button kind="ghost" onClick={() => void answer("你按最合理的假设做，在结果里写明假设")}>你自己定</Button>
        </div>
      </div>
    );
  }
  return (
    <div className="bx-needs">
      <div className="bx-needs-hd"><Icon name="flag" size={14} />{NEEDS_LABEL[kind] || "需要你"}</div>
      <p className="bx-needs-text">{card.needs?.text}</p>
      {kind === "limit" && <LimitWait mission={mission} card={card} act={act} />}
      {kind === "race_pick" && <p className="bx-muted">在下面「几家的结果」里挑一份点「用这一份」。</p>}
      <textarea className="bx-reply" rows={2} value={text} maxLength={2000} placeholder="补一句话给它（可不填）：怎么改、注意什么"
        onChange={(e) => setText(e.target.value)} />
      <div className="bx-needs-acts">
        {kind === "approve_write" && <Button kind="primary" icon="step-ok" onClick={() => void act(() => approveCard(mission.id, card.id))}>批准写文件</Button>}
        {kind === "upstream_failed" && <Button kind="primary" onClick={() => void reply("retry")}>不等上游，直接做</Button>}
        {["rework", "failed", "limit", "no_bot", "review", "aborted", "race_pick"].includes(kind) && <Button kind="primary" onClick={() => void reply("retry")}>{kind==="review" && !text.trim() && hasResult ? "重新验收" : "再做一次"}</Button>}
        {["rework", "review", "denied"].includes(kind) && hasResult && <Button onClick={() => void reply("pass")}>结果可以，算通过</Button>}
        {kind === "denied" && card.needs?.link && <a className="dsx-btn secondary" href={card.needs.link}>去页面上做</a>}
        {kind === "denied" && <Button onClick={() => void reply("pass")} disabled={!hasResult} title={hasResult ? "" : "没有结果可判"}>我做完了</Button>}
        <Button kind="ghost" onClick={() => void reply("skip")}>跳过这张</Button>
      </div>
      {others.length > 0 && kind !== "approve_write" && (
        <div className="bx-reassign">
          <Select<string> value={bot} onChange={setBot} label="换一家做"
            options={[{ value: "", label: "选一家…" }, ...others.map((b) => ({ value: b.id, label: b.label, sub: b.role || undefined }))]} />
          <Button disabled={!bot} onClick={() => void reply("reassign", bot)}>改派</Button>
        </div>
      )}
    </div>
  );
}

function Editor({ mission, card, roster, act, onDeleted }: {
  mission: Mission; card: MissionCard; roster: Bot[]; act: Act; onDeleted: () => void;
}) {
  const [title, setTitle] = useState(card.title);
  const [goal, setGoal] = useState(card.goal);
  const [accept, setAccept] = useState(card.accept.join("\n"));
  const [deps, setDeps] = useState<string[]>(card.deps);
  const [assignee, setAssignee] = useState(card.assignee);
  const [write, setWrite] = useState(card.write);
  const [race, setRace] = useState<string[]>(card.race || []);
  const [effort, setEffort] = useState(card.reasoning_effort || "");
  const [stepOk, setStepOk] = useState(!!card.step_approve);
  useEffect(() => {
    setTitle(card.title); setGoal(card.goal); setAccept(card.accept.join("\n"));
    setDeps(card.deps); setAssignee(card.assignee); setWrite(card.write);
    setEffort(card.reasoning_effort || "");
    setRace(card.race || []); setStepOk(!!card.step_approve);
  }, [card.id, card.updated_at]); // eslint-disable-line react-hooks/exhaustive-deps
  const candidates = roster.filter((b) => (card.program ? b.kind === "program" : b.kind === "agent"));
  const racers = candidates.filter((b) => b.ready && b.enabled);
  const dirty = title !== card.title || goal !== card.goal || accept !== card.accept.join("\n")
    || deps.join() !== card.deps.join() || assignee !== card.assignee || write !== card.write
    || effort !== (card.reasoning_effort || "") || race.join() !== (card.race || []).join() || stepOk !== !!card.step_approve;
  const save = () => act(() => editCard(mission.id, card.id, {
    title, goal, accept: accept.split("\n").map((x) => x.trim()).filter(Boolean), deps, assignee, write,
    reasoning_effort: card.program ? undefined : effort,
    race: race.length >= 2 ? race : [], step_approve: stepOk,
  }));
  // 按「跑着时」的能力判（要实现 chat()），不按名册里声明的 caps：声明了但接不进来的那家，说「支持」就是骗人
  const stepCapable = mission.live_caps?.[race[0] || assignee]?.permissions;
  return (
    <div className="bx-edit">
      <label className="bx-field"><span>标题</span><input value={title} maxLength={80} onChange={(e) => setTitle(e.target.value)} /></label>
      <label className="bx-field"><span>要做什么</span><textarea rows={4} value={goal} onChange={(e) => setGoal(e.target.value)} /></label>
      <label className="bx-field"><span>验收标准（一行一条，验收的智能体逐条核对）</span>
        <textarea rows={3} value={accept} onChange={(e) => setAccept(e.target.value)} /></label>
      {card.program && (
        <div className="bx-field"><span>交给程序</span><code className="bx-code">{card.program.tool} {JSON.stringify(card.program.args)}</code></div>
      )}
      <div className="bx-field"><span>谁来做</span>
        <Select<string> value={assignee} onChange={setAssignee}
          options={candidates.map((b) => ({ value: b.id, label: b.label, disabled: !b.ready || !b.enabled,
            sub: !b.enabled ? "已停用" : !b.ready ? b.problem : b.role || undefined }))} />
      </div>
      {mission.cards.length > 1 && (
        <div className="bx-field"><span>要等哪几张做完</span>
          <div className="bx-deps">
            {mission.cards.filter((c) => c.id !== card.id).map((c) => (
              <label key={c.id} className="bx-dep">
                <input type="checkbox" checked={deps.includes(c.id)}
                  onChange={(e) => setDeps(e.target.checked ? [...deps, c.id] : deps.filter((d) => d !== c.id))} />
                {c.title}
              </label>
            ))}
          </div>
        </div>
      )}
      {!card.program && (
        <div><EffortPicker inherit={mission.reasoning_effort || "default"} value={effort} onChange={setEffort}/></div>
      )}
      {!card.program && (
        <label className="bx-field bx-inline"><Switch checked={write} onChange={setWrite} />
          <span>{mission.workspace ? "要改代码 / 文件 —— 在独立副本（git worktree）里做，开始前会先问你" : "要在磁盘上生成文件（表格、网页、图片）—— 开始前会先问你"}</span></label>
      )}
      {!card.program && write && (
        <label className="bx-field bx-inline"><Switch checked={stepOk} onChange={setStepOk} />
          <span>逐步审批：每个改东西的操作都停下来等你点
            {stepOk && stepCapable === false && <em className="bx-muted">（这一家不支持，会在隔离目录里做完再给你看）</em>}</span></label>
      )}
      {!card.program && racers.length >= 2 && (
        <div className="bx-field"><span>几家同时做（选 2～3 家，另一家当评委挑最好的；不选 = 一家做）</span>
          <div className="bx-deps">
            {racers.map((b) => (
              <label key={b.id} className="bx-dep">
                <input type="checkbox" checked={race.includes(b.id)} disabled={!race.includes(b.id) && race.length >= 3}
                  onChange={(e) => setRace(e.target.checked ? [...race, b.id] : race.filter((x) => x !== b.id))} />
                {b.label}
              </label>
            ))}
          </div>
          {race.length === 1 && <em className="bx-muted">再选一家才算同时做</em>}
        </div>
      )}
      <div className="bx-edit-acts">
        <Button kind="primary" disabled={!dirty} onClick={() => void save()}>保存</Button>
        <Button kind="danger" icon="trash" onClick={() => void act(() => deleteCard(mission.id, card.id)).then(onDeleted)}>删掉这张</Button>
      </div>
    </div>
  );
}

export default function CardDrawer({ mission, card, roster, events, label, act, onClose }: {
  mission: Mission; card: MissionCard; roster: Bot[]; events: MissionEvent[];
  label: (id: string) => string; act: Act; onClose: () => void;
}) {
  const st = CARD_STATUS[card.status];
  const running = card.status === "running" || card.status === "review";
  const mine = useMemo(() => events.filter((e) => e.card === card.id).slice(-60).reverse(), [events, card.id]);
  const [editing, setEditing] = useState(mission.status === "draft");
  const [full, setFull] = useState(false);
  // 结果短到不用折叠时，不画底部渐隐、不给「展开全文」（以前一行字也被渐隐盖住，读不清）
  const resultRef = useRef<HTMLDivElement>(null);
  const [clipped, setClipped] = useState(false);
  useLayoutEffect(() => {
    const el = resultRef.current;
    if (!el) return;
    const measure = () => setClipped(el.scrollHeight > el.clientHeight + 4 || el.classList.contains("full") && el.scrollHeight > 264);
    measure();
    // 结果里的图片晚到会把高度撑开：内容尺寸变了重量一次
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    if (ro && el.firstElementChild) ro.observe(el.firstElementChild);
    return () => ro?.disconnect();
  }, [card.summary, card.id]);
  useEffect(() => {
    // 上面还叠着产物预览时，Esc 归预览（先关它）
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !document.querySelector(".apv-drawer") && onClose();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);
  const openFile = (rel: string, name: string, kind: string, size: number) => openArtifact({
    key: `bot:${mission.id}:${card.id}:${rel}:${size}`, name, kind, path: rel, size,
    rawUrl: (dl) => cardFileRawUrl(mission.id, card.id, rel, dl),
    load: () => cardFilePreview(mission.id, card.id, rel),
  });
  const deps = card.deps.map((d) => mission.cards.find((c) => c.id === d)).filter(Boolean) as MissionCard[];
  const parent = card.parent ? mission.cards.find((c) => c.id === card.parent) : null;
  const kids = mission.cards.filter((c) => c.parent === card.id);
  const code = mission.codes?.[card.id];
  const [splitting, setSplitting] = useState(false);
  const [splitErr, setSplitErr] = useState("");
  const canSplit = !mission.manager && !card.program && !card.integrator && (card.depth || 0) < 2 && ["ready", "needs_you", "failed"].includes(card.status);
  const split = async () => {
    setSplitting(true);
    setSplitErr("");
    try {
      await act(async () => (await splitCard(mission.id, card.id)).mission);
    } catch (e) {
      setSplitErr(errText(e, "没拆成"));
    }
    setSplitting(false);
  };
  return (
    <aside className="bx-drawer" aria-label={`任务卡：${card.title}`}>
      <div className="bx-drawer-hd">
        <Pill tone={st.tone} dot={running}>{st.label}</Pill>
        <b className="bx-drawer-title" title={card.title}>{card.title}</b>
        <button type="button" className="cc-rail-close" onClick={onClose} title="关闭" aria-label="关闭"><Icon name="x" size={15} /></button>
      </div>
      <div className="bx-drawer-bd scroll-thin">
        <div className="bx-facts">
          <span><Icon name={card.program ? "all-tools" : "agents"} size={12} />{card.assignee ? label(card.assignee) : "未分派"}</span>
          {card.assign_reason && <span className="bx-muted">{card.assign_reason}</span>}
          {card.attempts > 0 && <span>第 {card.attempts} 次</span>}
          {(card.cost_usd > 0 || card.cost_cny > 0) && <span>{card.cost_usd > 0 ? `$${card.cost_usd.toFixed(2)}` : ""}{card.cost_cny > 0 ? ` ¥${card.cost_cny.toFixed(2)}` : ""}</span>}
          {deps.length > 0 && !card.integrator && <span>等：{deps.map((d) => d.title).join("、")}</span>}
          {(card.race?.length || 0) >= 2 && <span>同时做：{card.race!.map(label).join("、")}</span>}
          {!card.program && <span>推理 · {effortLabel(card.reasoning_effort || mission.reasoning_effort || "default")}</span>}
          {!card.program && card.goal_mode !== false && <span>目标模式 · 独立验收</span>}
          {card.step_approve && <span>逐步审批</span>}
          {code && !mission.manager && <span className="bx-muted" title="飞书里用 /bot 回 编号 … 处理这张卡">编号 {code}</span>}
        </div>
        {(parent || kids.length > 0) && (
          <div className="bx-family">
            {parent && <span>属于「{parent.title}」拆出来的子卡</span>}
            {kids.length > 0 && <span>拆成了 {kids.length} 张子卡：{kids.map((k) => `${k.title}（${CARD_STATUS[k.status].label}）`).join("、")}，都做完它再汇总</span>}
          </div>
        )}

        {mission.manager && card.needs?.text && <Notice tone="warn">{card.needs.text}</Notice>}
        {!mission.manager && card.status === "needs_you" && <NeedsBox mission={mission} card={card} roster={roster} act={act} />}

        {running && mission.manager && <section className="bx-sec">
          <h3>{mission.live[card.id]?.step || card.last_step || st.label}</h3>
          <StepList steps={cardTrace(mission, card)} live keep={12} />
          {mission.live[card.id]?.text && <div className="bx-code">{mission.live[card.id].text}</div>}
        </section>}
        {running && !mission.manager && <LivePanel key={"live-" + card.id} mission={mission} card={card} roster={roster} act={act} />}

        {!running && (card.trace?.length || 0) > 0 && (
          <section className="bx-sec">
            <h3>做了哪些步骤</h3>
            <StepList steps={card.trace!} keep={12} label={(card.race?.length || 0) >= 2 ? label : undefined} />
          </section>
        )}

        {card.summary && (
          <section className="bx-sec">
            <h3>交回的结果
              {(clipped || full) && <button type="button" className="bx-link" onClick={() => setFull(!full)}>{full ? "收起" : "展开全文"}</button>}
            </h3>
            <div ref={resultRef} className={"bx-result" + (full ? " full" : "") + (clipped ? " clipped" : "")}>
              <MarkdownReport text={card.summary} artifacts /></div>
            {!mission.manager && <CardShare mission={mission} card={card} />}
          </section>
        )}

        {!mission.manager && <RacePanel key={"race-" + card.id} mission={mission} card={card} label={label} act={act} />}
        {card.git && <GitPanel key={"git-" + card.id} mission={mission} card={card} act={act} />}
        {card.git && <CiLine card={card} />}
        {!mission.manager && card.summary && <WebLinks key={"web-" + card.id} text={card.summary} />}

        {card.outputs.length > 0 && (
          <section className="bx-sec">
            <h3>产出文件</h3>
            <ul className="bx-files">
              {card.outputs.map((o) => (
                <li key={o.rel}>
                  <button type="button" className="bx-file" onClick={() => openFile(o.rel, o.name, o.kind, o.size)} title="预览">
                    <Icon name="file" size={13} /><span>{o.rel}</span><em>{fmtSize(o.size)}</em>
                  </button>
                  <a className="cr-file-btn" href={cardFileRawUrl(mission.id, card.id, o.rel, true)} download={o.name} title="下载">
                    <Icon name="download" size={13} />
                  </a>
                </li>
              ))}
            </ul>
          </section>
        )}

        {card.reviews.length > 0 && (
          <section className="bx-sec">
            <h3>验收记录</h3>
            {[...card.reviews].reverse().map((r, i) => (
              <div key={i} className={"bx-review " + (r.pass && !r.advisory ? "ok" : "no")}>
                <div className="bx-review-hd">
                  <Pill tone={r.pass && !r.advisory ? "good" : "warn"}>{r.advisory ? "同引擎复查" : r.pass ? (r.independent ? "独立验收通过" : "通过") : "没通过"}</Pill>
                  <span>{r.by === "you" ? "你" : label(r.by)}</span><span className="bx-muted">{ago(r.at)}</span>
                </div>
                {r.note && <p className="bx-muted">{r.note}</p>}
                {r.reason && <p>{r.reason}</p>}
                {r.checks.length > 0 && (
                  <ul className="bx-checks">
                    {r.checks.map((c, j) => (
                      <li key={j} className={c.ok ? "ok" : "no"}><Icon name={c.ok ? "step-ok" : "x"} size={12} />
                        <span>{c.criterion}{c.why && <em>—— {c.why}</em>}</span></li>
                    ))}
                  </ul>
                )}
                {!r.pass && r.fix && <p className="bx-fix">要改：{r.fix}</p>}
              </div>
            ))}
          </section>
        )}

        <section className="bx-sec">
          <h3>任务说明
            {!mission.manager && !running && mission.status !== "draft" && (
              <button type="button" className="bx-link" onClick={() => setEditing(!editing)}>{editing ? "不改了" : "修改"}</button>
            )}
          </h3>
          {!mission.manager && editing && !running ? (
            <Editor mission={mission} card={card} roster={roster} act={act} onDeleted={onClose} />
          ) : (
            <div className="bx-spec">
              <p>{card.goal || card.title}</p>
              {card.accept.length > 0 && <ol>{card.accept.map((a, i) => <li key={i}>{a}</li>)}</ol>}
              {card.program && <code className="bx-code">ops 功能：{card.program.tool}</code>}
              {!mission.manager && card.notes.length > 0 && <div className="bx-notes">{card.notes.map((n, i) => <p key={i}>你说：{n.text}</p>)}</div>}
              {!!card.qa?.length && <div className="bx-notes">{card.qa.map((x, i) => <p key={i}>它问：{x.q}<br />你答：{x.a || "（还没答）"}</p>)}</div>}
            </div>
          )}
          {!mission.manager && running && <Notice>正在跑，停下来之后才能改（要改方向就用上面的「插话」）。</Notice>}
          {canSplit && (
            <div className="bx-split">
              <Button size="sm" icon="regenerate" disabled={splitting} onClick={() => void split()}>
                {splitting ? "正在拆…" : "拆细"}</Button>
              <span className="bx-muted">太大了？让中控把它拆成几张子卡，子卡做完它再汇总</span>
              {splitErr && <p className="bx-err">{splitErr}</p>}
            </div>
          )}
        </section>

        {mine.length > 0 && (
          <section className="bx-sec">
            <h3>动态</h3>
            <ul className="bx-events">
              {mine.map((e) => <li key={e.seq}><time>{new Date(e.ts * 1000).toLocaleTimeString()}</time><span>{e.text}</span></li>)}
            </ul>
          </section>
        )}
      </div>
    </aside>
  );
}

