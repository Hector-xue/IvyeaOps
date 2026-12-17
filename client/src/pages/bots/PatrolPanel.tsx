/**
 * 巡视（ADR-0084）：定时只读看一圈店铺 / 广告 / 监控，提建议；建议进收件箱，点「做成工作单」才动手。
 * 默认关。时间登记在统一调度里（自动化页「自己写的」也看得到、能停）。
 */
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button, Card, EmptyState, Notice, Pill, Select, Switch } from "../../components/ds";
import type { Bot } from "../../api/bots";
import {
  dismissPatrol, patrolToMission, patrolView, runPatrol, savePatrol, type PatrolRun, type PatrolSettings, type PatrolView,
} from "../../api/botsExtras";
import { errText } from "../../lib/errText";
import { ago } from "./labels";
import { announceBots } from "./useBots";

const TIMES = [
  { value: "0 10 * * 1-5", label: "工作日 10:00" },
  { value: "0 9 * * *", label: "每天 9:00" },
  { value: "0 9,17 * * *", label: "每天 9:00 和 17:00" },
  { value: "0 9 * * 1", label: "每周一 9:00" },
];
const PRIORITY: Record<string, [string, "bad" | "warn" | "neutral"]> = { high: ["要紧", "bad"], mid: ["值得看", "warn"], low: ["可以缓", "neutral"] };

function fmtTime(ts: number | null): string {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  return `${d.getMonth() + 1} 月 ${d.getDate()} 日 ${d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
}

function RunView({ run, onChange, focus }: { run: PatrolRun; onChange: (v: PatrolView) => void; focus: string }) {
  const nav = useNavigate();
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const make = async (sid: string) => {
    setBusy(sid);
    setErr("");
    try {
      const m = await patrolToMission(sid);
      announceBots();
      nav(`/bots/${m.id}`);
    } catch (e) {
      setErr(errText(e, "没做成工作单"));
      setBusy("");
    }
  };
  return (
    <div className="bxe-run">
      <div className="bxe-run-hd">
        <b>{fmtTime(run.at)}</b>
        {run.sensors.map((s) => (
          <Pill key={s.tool} tone={s.ok ? "good" : "neutral"} title={s.note || undefined}>{s.title}{s.ok ? "" : " · 没取到"}</Pill>
        ))}
      </div>
      {run.error && <Notice tone="bad">{run.error}</Notice>}
      {run.summary && <p className="bxe-run-sum">{run.summary}</p>}
      {err && <Notice tone="bad">{err}</Notice>}
      {!run.error && run.suggestions.length === 0 && <p className="bx-muted">看了一圈，没有要处理的。</p>}
      <ul className="bxe-sugs">
        {run.suggestions.map((s) => {
          const [pl, tone] = PRIORITY[s.priority] || PRIORITY.mid;
          return (
            <li key={s.id} className={"bxe-sug " + s.status + (focus === s.id ? " focus" : "")}>
              <div className="bxe-sug-hd">
                <Pill tone={tone}>{pl}</Pill>
                <b>{s.title}</b>
                {s.status === "done" && <button type="button" className="bx-link" onClick={() => nav(`/bots/${s.mission}`)}>已做成工作单</button>}
                {s.status === "dismissed" && <span className="bx-muted">不用了</span>}
              </div>
              {s.why && <p>{s.why}</p>}
              {s.status === "new" && (
                <div className="bxe-sug-acts">
                  <Button size="sm" kind="primary" icon="bots" disabled={!!busy} onClick={() => void make(s.id)}>
                    {busy === s.id ? "正在建…" : "做成工作单"}</Button>
                  <Button size="sm" kind="ghost" disabled={!!busy}
                    onClick={() => void dismissPatrol(s.id).then(onChange).catch((e) => setErr(errText(e, "没成")))}>不用了</Button>
                  <span className="bx-muted" title={s.goal}>目标：{s.goal}</span>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export default function PatrolPanel({ roster, focus = "" }: { roster: Bot[]; focus?: string }) {
  const [v, setV] = useState<PatrolView | null>(null);
  const [draft, setDraft] = useState<PatrolSettings | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [older, setOlder] = useState(false);
  const load = useCallback(() => patrolView().then((x) => { setV(x); setDraft((d) => d || x.settings); })
    .catch((e) => setErr(errText(e, "读不到巡视"))), []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (!v?.running) return;
    const t = setInterval(() => void load(), 4000);
    return () => clearInterval(t);
  }, [v?.running, load]);

  if (!v || !draft) return <Card title="巡视">{err ? <Notice tone="bad">{err}</Notice> : <div className="bx-loading">读取中…</div>}</Card>;
  const agents = roster.filter((b) => b.kind === "agent" && b.ready && b.enabled);
  const dirty = JSON.stringify(draft) !== JSON.stringify(v.settings);
  const custom = !TIMES.some((t) => t.value === draft.cron);
  const save = async () => {
    setBusy(true);
    setErr("");
    try {
      const x = await savePatrol(draft);
      setV(x);
      setDraft(x.settings);
    } catch (e) {
      setErr(errText(e, "没保存上"));
    }
    setBusy(false);
  };
  const runNow = async () => {
    setErr("");
    try {
      if (dirty) await savePatrol(draft);
      setV(await runPatrol());
    } catch (e) {
      setErr(errText(e, "没开始巡视"));
    }
  };
  const [latest, ...rest] = v.runs;
  return (
    <div className="bxe-stack">
      <Card title="巡视" desc="定时只读看一圈，挑出今天值得处理的事；建议进收件箱，你点「做成工作单」才会动手。不改任何东西。"
        actions={<Button size="sm" icon="play" disabled={!!v.running} onClick={() => void runNow()}>{v.running ? "正在巡视…" : "现在巡视一次"}</Button>}>
        <div className="bxe-form">
          <label className="bxe-row"><Switch checked={draft.enabled} onChange={(x) => setDraft({ ...draft, enabled: x })} />
            <span>{draft.enabled ? "定时巡视开着" : "定时巡视关着（还是可以手动巡视）"}</span>
            {v.next_at && v.settings.enabled && <em className="bx-muted">下次 {fmtTime(v.next_at)}</em>}
          </label>
          <div className="bxe-row">
            <span className="bxe-lb">什么时候</span>
            <Select<string> value={custom ? "custom" : draft.cron} onChange={(x) => setDraft({ ...draft, cron: x === "custom" ? draft.cron : x })}
              options={[...TIMES, { value: "custom", label: "自己写 cron" }]} />
            {custom && <input className="bxe-cron" value={draft.cron} maxLength={100} onChange={(e) => setDraft({ ...draft, cron: e.target.value })}
              aria-label="cron 表达式" placeholder="分 时 日 月 周" />}
          </div>
          <div className="bxe-row">
            <span className="bxe-lb">谁来看</span>
            <Select<string> value={draft.bot} onChange={(x) => setDraft({ ...draft, bot: x })}
              options={[{ value: "", label: "自动（第一个能用的）" }, ...agents.map((b) => ({ value: b.id, label: b.label, sub: b.role || undefined }))]} />
          </div>
          <div className="bxe-row top">
            <span className="bxe-lb">看哪几样</span>
            <div className="bxe-checks">
              {v.sensors.map((s) => (
                <label key={s.tool} className={"bx-dep" + (s.allowed ? "" : " off")} title={s.allowed ? "" : "你的账号看不了这一项"}>
                  <input type="checkbox" disabled={!s.allowed} checked={draft.sensors.includes(s.tool)}
                    onChange={(e) => setDraft({ ...draft, sensors: e.target.checked ? [...draft.sensors, s.tool] : draft.sensors.filter((x) => x !== s.tool) })} />
                  {s.title}
                </label>
              ))}
            </div>
          </div>
          <label className="bxe-row top"><span className="bxe-lb">特别关心</span>
            <textarea rows={2} value={draft.focus} maxLength={600} placeholder="可不填。比如：只看美国站；ACOS 超过 35% 的都提一下"
              onChange={(e) => setDraft({ ...draft, focus: e.target.value })} /></label>
          {err && <Notice tone="bad">{err}</Notice>}
          <div className="bxe-acts">
            {v.running && <span className="bx-muted"><span className="spin" />{v.running.progress || "巡视中"}</span>}
            <span className="bw-grow" />
            <Button kind="primary" size="sm" disabled={!dirty || busy || !draft.sensors.length} onClick={() => void save()}>保存</Button>
          </div>
        </div>
      </Card>
      <Card title="最近一次" flush={!latest}>
        {latest ? <RunView run={latest} onChange={setV} focus={focus} /> : (
          <EmptyState icon="search" compact title="还没巡视过" desc="点右上角「现在巡视一次」先看看效果，觉得有用再打开定时。" />
        )}
        {rest.length > 0 && (
          <div className="bxe-older">
            <button type="button" className="bx-link" onClick={() => setOlder(!older)}>{older ? "收起" : `更早的 ${rest.length} 次`}</button>
            {older && rest.map((r) => <RunView key={r.id} run={r} onChange={setV} focus={focus} />)}
          </div>
        )}
        {latest && <p className="bx-muted bxe-foot">最近 {ago(latest.at)}</p>}
      </Card>
    </div>
  );
}
