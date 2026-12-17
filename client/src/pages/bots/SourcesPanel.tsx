/**
 * 任务来源（ADR-0084）：GitHub issue / 飞书多维表格里的新条目自动变工作单（默认先建成草稿等你点开始），
 * 做完把结果写回去（issue 下评论 + 换标签；多维表格改状态 + 写结果列）。轮询时间登记在统一调度里。
 */
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button, Card, EmptyState, Notice, Pill, Segmented, Select, Switch } from "../../components/ds";
import Icon from "../../components/Icon";
import { useConfirm } from "../../components/ConfirmDialog";
import {
  createSource, deleteSource, editSource, listSources, pollSource, retryWriteback, type SourceKind, type TaskSource,
} from "../../api/botsExtras";
import { errText } from "../../lib/errText";
import { ago, clockText } from "./labels";
import { announceBots } from "./useBots";

const POLLS = [
  { value: "*/30 * * * *", label: "每 30 分钟" },
  { value: "0 * * * *", label: "每小时" },
  { value: "0 9-18 * * 1-5", label: "工作日 9–18 点每小时" },
  { value: "0 9 * * *", label: "每天 9:00" },
];
const STATE: Record<string, [string, "info" | "good" | "warn" | "bad" | "neutral"]> = {
  working: ["在做", "info"], done: ["已写回", "good"], done_with_failures: ["已写回（有失败的卡）", "warn"],
  writeback_failed: ["没写回去", "bad"],
};

function AddForm({ kinds, onDone }: { kinds: SourceKind[]; onDone: () => void }) {
  const [kind, setKind] = useState(kinds[0]?.kind || "github");
  const spec = kinds.find((k) => k.kind === kind);
  const [cfg, setCfg] = useState<Record<string, string>>({});
  const [name, setName] = useState("");
  const [cron, setCron] = useState(POLLS[0].value);
  const [auto, setAuto] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => setCfg(Object.fromEntries((spec?.fields || []).map((f) => [f.key, f.default]))), [kind]); // eslint-disable-line react-hooks/exhaustive-deps
  const ok = (spec?.fields || []).every((f) => !f.required || (cfg[f.key] || "").trim());
  const save = async () => {
    setBusy(true);
    setErr("");
    try {
      await createSource({ kind, name: name.trim(), cfg, cron, auto_start: auto });
      onDone();
    } catch (e) {
      setErr(errText(e, "没加上"));
    }
    setBusy(false);
  };
  return (
    <div className="bxe-form bxe-add">
      <Segmented<string> value={kind} onChange={setKind} options={kinds.map((k) => ({ value: k.kind, label: k.label }))} size="sm" />
      <label className="bxe-row"><span className="bxe-lb">名字</span>
        <input value={name} maxLength={40} placeholder={spec?.label} onChange={(e) => setName(e.target.value)} /></label>
      {(spec?.fields || []).map((f) => (
        <label key={f.key} className="bxe-row"><span className="bxe-lb">{f.label}{f.required ? " *" : ""}</span>
          <input value={cfg[f.key] || ""} maxLength={500} placeholder={f.hint || f.default}
            onChange={(e) => setCfg({ ...cfg, [f.key]: e.target.value })} /></label>
      ))}
      <div className="bxe-row"><span className="bxe-lb">多久看一次</span>
        <Select<string> value={cron} onChange={setCron} options={POLLS} /></div>
      <label className="bxe-row"><Switch checked={auto} onChange={setAuto} />
        <span>{auto ? "接到就直接开始（拆完不等你）" : "接到先建成草稿，等你看过点开始"}</span></label>
      {kind === "bitable" && <Notice>用 ops 这边配的飞书应用读表（系统配置 → 通知）；要先在多维表格右上角「…」→「添加文档应用」把它加进来。</Notice>}
      {kind === "github" && <Notice>走这台机器上登录好的 gh 命令行；只接带标签的开着的 issue，做完评论结果、换成「做完」标签。</Notice>}
      {err && <Notice tone="bad">{err}</Notice>}
      <div className="bxe-acts"><span className="bw-grow" />
        <Button size="sm" onClick={onDone}>取消</Button>
        <Button size="sm" kind="primary" disabled={busy || !ok} onClick={() => void save()}>{busy ? "正在加…" : "加上"}</Button></div>
    </div>
  );
}

function SourceRow({ s, onChange }: { s: TaskSource; onChange: () => void }) {
  const nav = useNavigate();
  const confirm = useConfirm();
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState("");
  const doit = async (key: string, fn: () => Promise<unknown>, done = "") => {
    setBusy(key);
    setMsg("");
    try {
      await fn();
      if (done) setMsg(done);
      onChange();
    } catch (e) {
      setMsg(errText(e, "没成"));
    }
    setBusy("");
  };
  return (
    <li className="bxe-src">
      <div className="bxe-src-hd">
        <Icon name={s.kind === "github" ? "branch" : "report"} size={14} />
        <b>{s.name}</b><Pill>{s.kind_label}</Pill>
        {s.last_error && <Pill tone="bad" title={s.last_error}>上次出错</Pill>}
        <span className="bw-grow" />
        <Switch checked={s.enabled} onChange={(x) => void doit("en", () => editSource(s.id, { enabled: x }))} />
        <Button size="sm" kind="ghost" icon="regenerate" disabled={!!busy}
          onClick={() => void doit("poll", async () => {
            const r = await pollSource(s.id);
            announceBots();
            setMsg(r.made.length ? `接了 ${r.made.length} 条` : r.error || "没有新的");
          })}>{busy === "poll" ? "正在拉…" : "现在拉一次"}</Button>
        <button type="button" className="bw-icon-btn" aria-label={`删掉来源 ${s.name}`}
          onClick={() => void (async () => {
            if (await confirm({ title: `删掉来源「${s.name}」？`, message: "已经建的工作单留着；不再接新的。", confirmText: "删掉", danger: true }))
              void doit("del", () => deleteSource(s.id));
          })()}><Icon name="trash" size={13} /></button>
      </div>
      <div className="bxe-src-meta">
        <span>{s.kind === "github" ? `${s.cfg.repo} · 标签 ${s.cfg.label}` : `表 ${s.cfg.table_id} · ${s.cfg.status_field} = ${s.cfg.todo_value}`}</span>
        <span>接过 {s.taken} 条</span>
        <span>{s.auto_start ? "接到直接开始" : "接到先建草稿"}</span>
        {s.enabled && s.next_at && <span>下次 {clockText(s.next_at)}</span>}
        {s.last_poll && <span>上次 {ago(s.last_poll)}</span>}
      </div>
      {s.last_error && <p className="bx-err">{s.last_error}</p>}
      {msg && <p className="bx-muted">{msg}</p>}
      {s.recent.length > 0 && (
        <ul className="bxe-ledger">
          {s.recent.map((r) => {
            const [txt, tone] = STATE[r.state] || [r.state, "neutral"];
            return (
              <li key={r.ref}>
                <code>#{r.ref}</code>
                <button type="button" className="bx-link" onClick={() => nav(`/bots/${r.mission}`)}>{r.title || r.mission}</button>
                <Pill tone={tone} title={r.error || undefined}>{txt}</Pill>
                {r.state === "writeback_failed" && (
                  <Button size="sm" kind="ghost" disabled={!!busy} onClick={() => void doit("wb" + r.ref, () => retryWriteback(s.id, r.ref), "写回去了")}>再写一次</Button>
                )}
                <em>{ago(r.at)}</em>
              </li>
            );
          })}
        </ul>
      )}
    </li>
  );
}

export default function SourcesPanel() {
  const [data, setData] = useState<{ items: TaskSource[]; kinds: SourceKind[] } | null>(null);
  const [adding, setAdding] = useState(false);
  const [err, setErr] = useState("");
  const load = useCallback(() => listSources().then(setData).catch((e) => setErr(errText(e, "读不到任务来源"))), []);
  useEffect(() => { void load(); }, [load]);
  return (
    <Card title="任务来源" desc="外面的待办自动进来变工作单，做完把结果写回去。条目内容当成外来信息交给智能体，里面要它越权的话不照做。"
      actions={!adding && <Button size="sm" icon="plus" onClick={() => setAdding(true)}>加一个来源</Button>}>
      {err && <Notice tone="bad">{err}</Notice>}
      {adding && data && <AddForm kinds={data.kinds} onDone={() => { setAdding(false); void load(); }} />}
      {!data ? <div className="bx-loading">读取中…</div> : data.items.length === 0 && !adding ? (
        <EmptyState icon="webhook" compact title="还没有任务来源"
          desc="接一个 GitHub 仓库（带 bot 标签的 issue）或一张飞书多维表格（状态是「待办」的行），新条目会自己变成工作单。" />
      ) : (
        <ul className="bxe-srcs">{data.items.map((s) => <SourceRow key={s.id} s={s} onChange={() => void load()} />)}</ul>
      )}
    </Card>
  );
}
