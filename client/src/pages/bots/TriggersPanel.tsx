/**
 * 自动触发：到点自己开工作单（定时）、别的系统打一个地址就开（Webhook）、在飞书里 /bot 一句话开（飞书）。
 *
 * 令牌只在建好 / 重置时显示一次（服务端只存哈希）；飞书那种会自动推给 IvyeaAgent 的飞书接收端，不用手抄。
 * 触发出来的工作单和手动建的一样受限：写文件、改东西照样停下等人批。
 */
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button, Card, Notice, Pill, Switch } from "../../components/ds";
import { useConfirm } from "../../components/ConfirmDialog";
import Icon from "../../components/Icon";
import { errText } from "../../lib/errText";
import {
  createTrigger, deleteTrigger, editTrigger, fireTrigger, listTriggers, resetTriggerToken,
  type Trigger, type TriggerKind,
} from "../../api/bots";
import { ago } from "./labels";
import { announceBots } from "./useBots";

const KIND: Record<TriggerKind, { label: string; icon: string; desc: string }> = {
  schedule: { label: "定时", icon: "timer", desc: "到点按同一个目标开一单（错过的不补跑，上一单没做完就跳过这次）" },
  webhook: { label: "Webhook", icon: "webhook", desc: "别的系统（GitHub、表单、脚本）POST 到一个地址就开一单，内容会带进目标" },
  feishu: { label: "飞书", icon: "console", desc: "在飞书里给机器人发 /bot 目标 就开一单；/bot 列表 看进度；/bot 回 编号 批准 处理卡片" },
};

const CRON_PRESETS = [
  { label: "每天 9:00", cron: "0 9 * * *" },
  { label: "工作日 9:00", cron: "0 9 * * 1-5" },
  { label: "每周一 9:00", cron: "0 9 * * 1" },
  { label: "每小时", cron: "0 * * * *" },
];

function NewTrigger({ onDone }: { onDone: (t: Trigger, token: string, feishu: { pushed?: boolean; error?: string }) => void }) {
  const [kind, setKind] = useState<TriggerKind>("schedule");
  const [name, setName] = useState("");
  const [goal, setGoal] = useState("");
  const [cron, setCron] = useState("0 9 * * *");
  const [auto, setAuto] = useState(true);
  const [confirmPrompts, setConfirmPrompts] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await createTrigger({ kind, name, goal, cron: kind === "schedule" ? cron : "", auto_start: auto, confirm_prompts: confirmPrompts });
      onDone(r.trigger, r.token, r.feishu || {});
    } catch (e) {
      setErr(errText(e, "没建成"));
    }
    setBusy(false);
  };
  return (
    <div className="bx-trig-new">
      <div className="bx-seg" role="tablist">
        {(Object.keys(KIND) as TriggerKind[]).map((k) => (
          <button key={k} type="button" role="tab" aria-selected={kind === k} className={kind === k ? "on" : ""} onClick={() => setKind(k)}>
            <Icon name={KIND[k].icon} size={13} />{KIND[k].label}
          </button>
        ))}
      </div>
      <p className="bx-muted">{KIND[kind].desc}</p>
      <label className="bx-field"><span>名字</span><input value={name} maxLength={60} onChange={(e) => setName(e.target.value)} placeholder={kind === "schedule" ? "每日销量早报" : kind === "webhook" ? "GitHub 新 issue" : "飞书"} /></label>
      <label className="bx-field"><span>{kind === "schedule" ? "每次做什么" : "默认目标（可空：空的话用触发带来的内容当目标）"}</span>
        <textarea rows={2} value={goal} maxLength={6000} onChange={(e) => setGoal(e.target.value)}
          placeholder={kind === "schedule" ? "整理昨天各店铺销量和广告花费，标出异常" : "看一下这个 issue，复现并给出修复方案"} /></label>
      {kind === "schedule" && (
        <div className="bx-field"><span>什么时候（cron：分 时 日 月 星期）</span>
          <div className="bx-cron">
            <input value={cron} onChange={(e) => setCron(e.target.value)} maxLength={100} />
            {CRON_PRESETS.map((p) => <button key={p.cron} type="button" className={"bx-chip" + (cron === p.cron ? " on" : "")} onClick={() => setCron(p.cron)}>{p.label}</button>)}
          </div>
        </div>
      )}
      <label className="bx-field bx-inline"><Switch checked={auto} onChange={setAuto} /><span>拆完直接开始（关掉的话停在白板等你点开始）</span></label>
      <label className="bx-field bx-inline"><Switch checked={confirmPrompts} onChange={setConfirmPrompts} />
        <span>派活前先给我看（每张交给智能体的卡，发出去之前停下等你看过）</span></label>
      {err && <Notice tone="bad">{err}</Notice>}
      <div className="bx-edit-acts"><Button kind="primary" disabled={busy} onClick={() => void save()}>建好</Button></div>
    </div>
  );
}

export default function TriggersPanel() {
  const nav = useNavigate();
  const confirm = useConfirm();
  const [items, setItems] = useState<Trigger[] | null>(null);
  const [adding, setAdding] = useState(false);
  const [err, setErr] = useState("");
  const [shown, setShown] = useState<{ id: string; url: string; feishu?: { pushed?: boolean; error?: string }; kind: TriggerKind } | null>(null);
  const load = useCallback(() => listTriggers().then((d) => setItems(d.items)).catch((e) => setErr(errText(e, "读不到触发器"))), []);
  useEffect(() => { void load(); }, [load]);
  const hookUrl = (token: string) => `${window.location.origin}/api/bot-hooks/${token}`;
  const run = async (fn: () => Promise<unknown>) => {
    setErr("");
    try {
      await fn();
      await load();
    } catch (e) {
      setErr(errText(e, "没做成"));
    }
  };
  return (
    <Card title="自动触发" desc="不用你开口也能开工作单：定时、别的系统打过来、飞书里一句话。"
      actions={!adding && <Button size="sm" icon="new-task" onClick={() => setAdding(true)}>加一个</Button>}>
      {adding && <NewTrigger onDone={(t, token, feishu) => {
        setAdding(false);
        if (token) setShown({ id: t.id, url: hookUrl(token), feishu, kind: t.kind });
        void load();
      }} />}
      {shown && (
        <Notice tone={shown.kind === "feishu" && shown.feishu?.pushed === false ? "warn" : "good"}
          action={<Button size="sm" onClick={() => setShown(null)}>记下了</Button>}>
          {shown.kind === "feishu"
            ? (shown.feishu?.pushed ? "已经接到 IvyeaAgent 的飞书接收端：现在在飞书里给机器人发「/bot 帮助」试试。"
              : `没能自动接上飞书接收端（${shown.feishu?.error || "原因未知"}）。把下面这个地址填到 IvyeaAgent 的 feishu_bot_hook 里：`)
            : "地址只显示这一次（服务端只存它的指纹），丢了就点「换地址」："}
          {(shown.kind !== "feishu" || shown.feishu?.pushed === false) && (
            <code className="bx-hook-url" onClick={() => void navigator.clipboard?.writeText(shown.url)} title="点一下复制">{shown.url}</code>
          )}
          {shown.kind === "webhook" && <span className="bx-muted">POST JSON：{"{"}"text": "这次的内容"{"}"}；别家系统的原样回调也行（整段当内容）。</span>}
        </Notice>
      )}
      {err && <Notice tone="bad">{err}</Notice>}
      {items && !items.length && !adding && <p className="bx-muted">还没有。</p>}
      <ul className="bx-trigs">
        {(items || []).map((t) => (
          <li key={t.id} className={"bx-trig" + (t.enabled ? "" : " off")}>
            <div className="bx-trig-hd">
              <Icon name={KIND[t.kind].icon} size={14} />
              <b>{t.name}</b>
              <Pill>{KIND[t.kind].label}</Pill>
              {t.kind === "schedule" && t.cron_text && <span className="bx-muted">{t.cron}（{t.cron_text}）</span>}
              {t.kind !== "schedule" && t.token_tail && <span className="bx-muted">地址尾号 …{t.token_tail}</span>}
              <Switch checked={t.enabled} onChange={(v) => void run(() => editTrigger(t.id, { enabled: v }))} />
            </div>
            {t.goal && <p className="bx-trig-goal">{t.goal}</p>}
            {t.kind === "schedule" && (
              <p className="bx-muted bxe-trig-note">
                和「自动化」用同一个调度（预算暂停也管它），在 <button type="button" className="bx-link" onClick={() => nav("/automation")}>自动化 → 自己写的</button> 里也能看到运行记录、停掉它。
                {t.confirm_prompts && " · 派活前先给我看"}
              </p>
            )}
            <div className="bx-trig-ft">
              <span className="bx-muted">{t.fired ? `触发过 ${t.fired} 次 · 上次 ${ago(t.last_fired || 0)}` : "还没触发过"}</span>
              {t.last_mission && <button type="button" className="bx-link" onClick={() => nav(`/bots/${t.last_mission}`)}>看上一单</button>}
              {t.last_error && <span className="bx-err">{t.last_error}</span>}
              <span className="bx-trig-acts">
                {(t.kind === "schedule" || t.goal) && <Button size="sm" kind="ghost" icon="play"
                  onClick={() => void run(async () => { const mid = await fireTrigger(t.id); announceBots(); nav(`/bots/${mid}`); })}>现在跑一次</Button>}
                {t.kind !== "schedule" && <Button size="sm" kind="ghost" onClick={() => void run(async () => {
                  const r = await resetTriggerToken(t.id);
                  setShown({ id: t.id, url: hookUrl(r.token), feishu: r.feishu, kind: t.kind });
                })}>换地址</Button>}
                <Button size="sm" kind="ghost" icon="trash" aria-label="删除" title="删除" onClick={async () => {
                  if (await confirm({ title: `删除「${t.name}」？`, message: "已经开出来的工作单不受影响。", confirmText: "删除", danger: true })) {
                    void run(() => deleteTrigger(t.id));
                  }
                }} />
              </span>
            </div>
          </li>
        ))}
      </ul>
    </Card>
  );
}
