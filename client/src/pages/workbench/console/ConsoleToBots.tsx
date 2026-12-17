/**
 * 任务台的一段对话 → Bot 工作台（ADR-0084）：
 * 「做成工作单」—— 带着这段对话（当材料）开一张工作单，谁要的记成「任务台」；
 * 「存成 Bot」（管理员）—— 让智能体从对话里提炼名字 / 角色 / 工作要求 / 几条要记住的，你改过再建成分身。
 */
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import AppDialog from "../../../components/AppDialog";
import { Button, Notice, Select, Switch } from "../../../components/ds";
import Icon from "../../../components/Icon";
import { useAuth } from "../../../App";
import { botRoster, createMission, type Bot } from "../../../api/bots";
import { createBotFromDraft, distillBot, type BotDraft } from "../../../api/botsExtras";
import { errText } from "../../../lib/errText";
import type { Turn } from "../consoleModel";

/** 带进工作单的对话最多这么多字（后端材料上限 80000，留余量） */
const TRANSCRIPT_CHARS = 60000;

export function transcriptOf(turns: Turn[], limit = TRANSCRIPT_CHARS): string {
  const parts = turns.filter((t) => t.text?.trim()).map((t) => `**${t.role === "user" ? "我" : "智能体"}**：\n${t.text.trim()}`);
  let text = parts.join("\n\n");
  if (text.length > limit) text = "…（前面略）\n\n" + text.slice(text.length - limit);
  return text;
}

function lastAsk(turns: Turn[]): string {
  return [...turns].reverse().find((t) => t.role === "user" && t.text?.trim())?.text.trim().slice(0, 600) || "";
}

function MissionDialog({ turns, sessionId, onClose }: { turns: Turn[]; sessionId: string; onClose: () => void }) {
  const nav = useNavigate();
  const [goal, setGoal] = useState(() => lastAsk(turns));
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const make = async () => {
    setBusy(true);
    setErr("");
    try {
      const m = await createMission(goal.trim(), false, {
        attachments: [{ kind: "doc", name: "任务台对话.md", text: transcriptOf(turns) }],
        from_session: sessionId, confirm_prompts: confirm,
      });
      nav(`/bots/${m.id}`);
    } catch (e) {
      setErr(errText(e, "没开成工作单"));
      setBusy(false);
    }
  };
  return (
    <AppDialog title="做成工作单" onClose={onClose} width={560}>
      <div className="bw-pd">
        <p className="bw-pd-lead">把这段对话交给 Bot 工作台：拆成任务卡、分给各家做、互相验收。整段对话会作为材料带进去。</p>
        <label className="bw-pd-field"><span>目标（拆任务按它来）</span>
          <textarea rows={4} value={goal} maxLength={6000} onChange={(e) => setGoal(e.target.value)} autoFocus /></label>
        <label className="bx-auto"><Switch checked={confirm} onChange={setConfirm} /><span>派活前先给我看</span></label>
        {err && <Notice tone="bad">{err}</Notice>}
        <div className="bw-pd-acts"><span className="bw-grow" />
          <Button onClick={onClose}>取消</Button>
          <Button kind="primary" icon="bots" disabled={busy || goal.trim().length < 4} onClick={() => void make()}>{busy ? "正在开…" : "拆任务"}</Button>
        </div>
      </div>
    </AppDialog>
  );
}

function BotDialog({ turns, onClose }: { turns: Turn[]; onClose: () => void }) {
  const nav = useNavigate();
  const [draft, setDraft] = useState<BotDraft | null>(null);
  const [memText, setMemText] = useState("");
  const [engines, setEngines] = useState<Bot[]>([]);
  const [engine, setEngine] = useState("");
  const [busy, setBusy] = useState(true);
  const [err, setErr] = useState("");
  const [done, setDone] = useState("");
  useEffect(() => {
    botRoster().then((rs) => setEngines(rs.filter((b) => b.kind === "agent" && !b.persona))).catch(() => setEngines([]));
    distillBot(transcriptOf(turns, 16000))
      .then((r) => { setDraft(r.draft); setMemText(r.draft.memory.join("\n")); })
      .catch((e) => setErr(errText(e, "没提炼出来")))
      .finally(() => setBusy(false));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setErr("");
    try {
      const p = await createBotFromDraft({ ...draft, engine, memory: memText.split("\n").map((x) => x.trim()).filter(Boolean) });
      setDone(p.name || draft.name);
    } catch (e) {
      setErr(errText(e, "没建成"));
    }
    setBusy(false);
  };
  const set = (k: keyof BotDraft, v: string) => draft && setDraft({ ...draft, [k]: v });
  return (
    <AppDialog title="存成 Bot" onClose={onClose} width={580}>
      <div className="bw-pd">
        {done ? (
          <>
            <Notice tone="good">建好了「{done}」。名册里能看到它，拆任务时会按它的角色派活。</Notice>
            <div className="bw-pd-acts"><span className="bw-grow" />
              <Button onClick={onClose}>关闭</Button><Button kind="primary" onClick={() => nav("/bots")}>去 Bot 中控台</Button></div>
          </>
        ) : !draft ? (
          busy ? <div className="cc-thinking"><span className="spin" /> 正在从对话里提炼它该是个什么样的 Bot…</div>
            : <>{err && <Notice tone="bad">{err}</Notice>}<div className="bw-pd-acts"><span className="bw-grow" /><Button onClick={onClose}>关闭</Button></div></>
        ) : (
          <>
            <p className="bw-pd-lead">智能体从这段对话里提炼的，改到你满意再建。下面「要记住的」会记成它关于你的记忆。</p>
            <label className="bw-pd-field"><span>名字</span><input value={draft.name} maxLength={16} onChange={(e) => set("name", e.target.value)} /></label>
            <label className="bw-pd-field"><span>负责什么</span><input value={draft.role} maxLength={60} onChange={(e) => set("role", e.target.value)} /></label>
            <label className="bw-pd-field"><span>工作要求</span><textarea rows={4} value={draft.brief} maxLength={600} onChange={(e) => set("brief", e.target.value)} /></label>
            <label className="bw-pd-field"><span>要记住的（一行一条）</span><textarea rows={3} value={memText} onChange={(e) => setMemText(e.target.value)} /></label>
            <div className="bw-pd-field"><span>跑在哪家</span>
              <Select<string> value={engine} onChange={setEngine}
                options={[{ value: "", label: "跟随全局智能体" }, ...engines.map((b) => ({ value: b.id, label: b.label, sub: b.ready ? undefined : (b.problem || "现在用不了") }))]} /></div>
            {err && <Notice tone="bad">{err}</Notice>}
            <div className="bw-pd-acts"><span className="bw-grow" />
              <Button onClick={onClose}>取消</Button>
              <Button kind="primary" disabled={busy || !draft.name.trim()} onClick={() => void save()}>{busy ? "正在建…" : "建好"}</Button></div>
          </>
        )}
      </div>
    </AppDialog>
  );
}

export default function ConsoleToBots({ turns, sessionId, busy }: { turns: Turn[]; sessionId: string; busy: boolean }) {
  const { role } = useAuth();
  const [open, setOpen] = useState<"" | "mission" | "bot">("");
  if (turns.filter((t) => t.text?.trim()).length < 2) return null;
  return (
    <div className="cce-tobots">
      <span>这段对话</span>
      <button type="button" disabled={busy} onClick={() => setOpen("mission")} title="交给 Bot 工作台拆成任务卡去做">
        <Icon name="bots" size={12} />做成工作单</button>
      {role === "admin" && (
        <button type="button" disabled={busy} onClick={() => setOpen("bot")} title="提炼成一个以后能反复派活的 Bot（分身）">
          <Icon name="agents" size={12} />存成 Bot</button>
      )}
      {open === "mission" && <MissionDialog turns={turns} sessionId={sessionId} onClose={() => setOpen("")} />}
      {open === "bot" && <BotDialog turns={turns} onClose={() => setOpen("")} />}
    </div>
  );
}
