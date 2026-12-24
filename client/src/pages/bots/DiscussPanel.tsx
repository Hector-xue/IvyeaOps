/**
 * 群聊讨论（ADR-0084）：选 2–5 个 Bot 就一个问题轮流发言几轮，主持人收束成结论 + 一个能直接开工的目标；
 * 结论一键变工作单（讨论纪要当材料带进去）。只写字、不调工具、不改东西。
 */
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button, Card, EmptyState, Notice, Pill, Segmented, Select } from "../../components/ds";
import Icon from "../../components/Icon";
import type { Bot } from "../../api/bots";
import {
  cancelDiscussion, deleteDiscussion, discussionToMission, getDiscussion, listDiscussions, startDiscussion,
  type Discussion, type DiscussionRow,
} from "../../api/botsExtras";
import { errText } from "../../lib/errText";
import BotMark from "./BotMark";
import { ago } from "./labels";
import { announceBots } from "./useBots";

const ST: Record<string, [string, "info" | "good" | "bad" | "neutral"]> = {
  running: ["讨论中", "info"], done: ["收束了", "good"], failed: ["没成", "bad"], cancelled: ["停了", "neutral"],
};

function Detail({ id, roster, onBack, onChanged }: { id: string; roster: Bot[]; onBack: () => void; onChanged: () => void }) {
  const nav = useNavigate();
  const [d, setD] = useState<Discussion | null>(null);
  const [goal, setGoal] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const label = (b: string) => roster.find((x) => x.id === b)?.label || b;
  useEffect(() => {
    let stop = false;
    const tick = async () => {
      try {
        const x = await getDiscussion(id);
        if (stop) return;
        setD(x);
        setGoal((g) => g || x.summary?.goal || "");
        if (x.status === "running") setTimeout(() => void tick(), 2500);
      } catch (e) {
        if (!stop) setErr(errText(e, "读不到这场讨论"));
      }
    };
    void tick();
    return () => { stop = true; };
  }, [id]);
  if (!d) return err ? <Notice tone="bad">{err}</Notice> : <div className="bx-loading">读取中…</div>;
  const [stTxt, stTone] = ST[d.status] || [d.status, "neutral"];
  const make = async () => {
    setBusy(true);
    setErr("");
    try {
      const m = await discussionToMission(d.id, goal.trim());
      announceBots();
      onChanged();
      nav(`/bots/${m.id}`);
    } catch (e) {
      setErr(errText(e, "没做成工作单"));
      setBusy(false);
    }
  };
  return (
    <div className="bxe-disc">
      <div className="bxe-disc-hd">
        <button type="button" className="bx-link" onClick={onBack}><Icon name="arrow-left" size={12} />全部讨论</button>
        <Pill tone={stTone} dot={d.status === "running"}>{stTxt}</Pill>
        <span className="bx-muted">{d.done_calls}/{d.calls} 次发言 · {d.rounds} 轮</span>
        <span className="bw-grow" />
        {d.status === "running" && <Button size="sm" kind="ghost" icon="stop"
          onClick={() => void cancelDiscussion(d.id).then(setD).catch((e) => setErr(errText(e, "没停下")))}>停下</Button>}
      </div>
      <h3 className="bxe-disc-topic">{d.topic}</h3>
      {d.error && <Notice tone="bad">{d.error}</Notice>}
      <ol className="bxe-turns">
        {d.entries.map((e, i) => (
          <li key={i} className={e.error ? "bad" : ""}>
            <BotMark bot={roster.find((x) => x.id === e.bot)} id={e.bot} size={22} />
            <div>
              <div className="bxe-turn-hd"><b>{label(e.bot)}</b><em>第 {e.round} 轮</em></div>
              {e.error ? <p className="bx-err">没答上来：{e.error}</p> : <p>{e.text}</p>}
            </div>
          </li>
        ))}
        {d.status === "running" && <li className="bxe-turn-wait"><span className="spin" />下一位在想…</li>}
      </ol>
      {d.summary && (
        <div className="bxe-sum">
          <h4>结论（主持人：{label(d.host)}）</h4>
          <p>{d.summary.conclusion}</p>
          {d.summary.disagreements.length > 0 && (
            <><h4>还有分歧</h4><ul>{d.summary.disagreements.map((x, i) => <li key={i}>{x}</li>)}</ul></>
          )}
          {d.mission ? (
            <Button size="sm" onClick={() => nav(`/bots/${d.mission}`)}>打开做成的工作单</Button>
          ) : d.status === "done" && (
            <div className="bxe-form">
              <label className="bxe-row top"><span className="bxe-lb">开工目标</span>
                <textarea rows={3} value={goal} maxLength={6000} onChange={(e) => setGoal(e.target.value)}
                  placeholder="主持人觉得不用开工；要开工就自己写一句" /></label>
              <div className="bxe-acts"><span className="bw-grow" />
                <Button kind="primary" size="sm" icon="bots" disabled={busy || goal.trim().length < 4} onClick={() => void make()}>
                  {busy ? "正在建…" : "做成工作单"}</Button></div>
            </div>
          )}
        </div>
      )}
      {err && <Notice tone="bad">{err}</Notice>}
    </div>
  );
}

export default function DiscussPanel({ roster, participants }: { roster: Bot[]; participants: string[] }) {
  const [rows, setRows] = useState<DiscussionRow[] | null>(null);
  const [limits, setLimits] = useState({ max_bots: 5, max_rounds: 3 });
  const [open, setOpen] = useState("");
  const [topic, setTopic] = useState("");
  const [selection, setPicked] = useState(participants);
  const [rounds, setRounds] = useState("2");
  const [host, setHost] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const agents = roster.filter((b) => b.kind === "agent" && b.ready && b.enabled);
  const picked = selection.filter(id => agents.some(b => b.id === id)).slice(0, limits.max_bots);
  const load = useCallback(() => listDiscussions().then((r) => { setRows(r.items); setLimits({ max_bots: r.max_bots, max_rounds: r.max_rounds }); })
    .catch((e) => setErr(errText(e, "读不到讨论"))), []);
  useEffect(() => { void load(); }, [load]);
  const start = async () => {
    setBusy(true);
    setErr("");
    try {
      const d = await startDiscussion({ topic: topic.trim(), bots: picked, rounds: Number(rounds), host });
      setTopic("");
      void load();
      setOpen(d.id);
    } catch (e) {
      setErr(errText(e, "没开始讨论"));
    }
    setBusy(false);
  };
  if (open) return <Card title="群聊讨论"><Detail id={open} roster={roster} onBack={() => { setOpen(""); void load(); }} onChanged={() => void load()} /></Card>;
  const calls = picked.length * Number(rounds) + 1;
  return (
    <div className="bxe-stack">
      <Card title="开一场讨论" desc="开工前先让几个 Bot 吵一架：选品值不值得做、广告该砍还是该加、方案 A 还是 B。只写字，不调工具、不改东西。">
        <div className="bxe-form">
          <textarea rows={3} value={topic} maxLength={3000} onChange={(e) => setTopic(e.target.value)} aria-label="讨论的问题"
            placeholder="比如：月销 800、毛利 28% 的露营椅，现在进美国站值不值得？预算 3 万" />
          <div className="bxe-row top"><span className="bxe-lb">谁参加</span>
            <div className="bxe-checks">
              {agents.map((b) => (
                <label key={b.id} className="bx-dep">
                  <input type="checkbox" checked={picked.includes(b.id)} disabled={!picked.includes(b.id) && picked.length >= limits.max_bots}
                    onChange={(e) => setPicked(e.target.checked ? [...picked, b.id] : picked.filter((x) => x !== b.id))} />
                  {b.label}{b.role ? <em className="bx-muted"> · {b.role}</em> : null}
                </label>
              ))}
              {agents.length < 2 && <span className="bx-muted">能用的智能体不到两家：先建几个分身（不同角色）再来讨论。</span>}
            </div>
          </div>
          <div className="bxe-row"><span className="bxe-lb">几轮</span>
            <Segmented<string> value={rounds} onChange={setRounds} size="sm"
              options={Array.from({ length: limits.max_rounds }, (_, i) => ({ value: String(i + 1), label: `${i + 1} 轮` }))} />
            <span className="bxe-lb">主持人</span>
            <Select<string> value={host} onChange={setHost}
              options={[{ value: "", label: "第一个参加的" }, ...agents.map((b) => ({ value: b.id, label: b.label }))]} />
          </div>
          {err && <Notice tone="bad">{err}</Notice>}
          <div className="bxe-acts">
            {picked.length >= 2 && <span className="bx-muted">一共 {calls} 次发言（含主持人收束），每次一段文字生成</span>}
            <span className="bw-grow" />
            <Button kind="primary" size="sm" icon="comment" disabled={busy || picked.length < 2 || topic.trim().length < 6}
              onClick={() => void start()}>{busy ? "正在开…" : "开始讨论"}</Button>
          </div>
        </div>
      </Card>
      <Card title="讨论记录" flush={!rows?.length}>
        {!rows ? <div className="bx-loading">读取中…</div> : rows.length === 0 ? (
          <EmptyState icon="comment" compact title="还没讨论过" desc="上面写个问题、挑两三个 Bot 试试。" />
        ) : (
          <ul className="bxe-disc-list">
            {rows.map((r) => {
              const [t, tone] = ST[r.status] || [r.status, "neutral"];
              return (
                <li key={r.id}>
                  <button type="button" className="bxe-disc-row" onClick={() => setOpen(r.id)}>
                    <Pill tone={tone} dot={r.status === "running"}>{t}</Pill>
                    <b>{r.topic}</b>
                    <em>{r.bots.length} 位 · {r.rounds} 轮{r.mission ? " · 已做成工作单" : ""} · {ago(r.created_at)}</em>
                  </button>
                  <button type="button" className="bw-icon-btn" aria-label="删掉这场讨论"
                    onClick={() => void deleteDiscussion(r.id).then(load).catch((e) => setErr(errText(e, "没删掉")))}><Icon name="trash" size={13} /></button>
                </li>
              );
            })}
          </ul>
        )}
      </Card>
    </div>
  );
}
