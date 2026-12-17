/**
 * 结果的去处（ADR-0084）：存进知识库（下次智能体检索得到）· 在任务台接着聊（带着这份结果预填进输入框）。
 * 卡片结果和工作单汇报都用它：给 card 就是那张卡，不给就是整个工作单的汇报。
 */
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../../components/ds";
import type { Mission, MissionCard } from "../../api/bots";
import { saveToKnowledge } from "../../api/botsExtras";
import { errText } from "../../lib/errText";

/** 任务台预填最多这么多字（地址栏带过去，进页面就抹掉） */
const PREFILL_CHARS = 3000;

export function consolePrefill(title: string, body: string): string {
  const text = body.trim();
  const clip = text.length > PREFILL_CHARS ? text.slice(0, PREFILL_CHARS) + "\n…（后面略）" : text;
  return `接着这份结果聊（来自 Bot 工作单「${title}」）：\n\n${clip}\n\n我想：`;
}

export default function CardShare({ mission, card }: { mission: Mission; card?: MissionCard }) {
  const nav = useNavigate();
  const [state, setState] = useState<{ busy: boolean; msg: string; bad: boolean }>({ busy: false, msg: "", bad: false });
  const body = card ? card.summary : mission.report?.text || "";
  if (!body.trim()) return null;
  const save = async () => {
    setState({ busy: true, msg: "", bad: false });
    try {
      const r = await saveToKnowledge(mission.id, card?.id || "");
      setState({ busy: false, msg: `存进知识库了：「${r.title}」`, bad: false });
    } catch (e) {
      setState({ busy: false, msg: errText(e, "没存进去"), bad: true });
    }
  };
  const title = card ? `${mission.title} · ${card.title}` : mission.title;
  return (
    <div className="bxe-share">
      <Button size="sm" kind="ghost" icon="brain" disabled={state.busy} onClick={() => void save()}
        title="存成知识库里的一张卡：以后智能体检索得到">{state.busy ? "正在存…" : "存进知识库"}</Button>
      <Button size="sm" kind="ghost" icon="console"
        onClick={() => nav(`/console?q=${encodeURIComponent(consolePrefill(title, body))}`)}
        title="打开任务台，把这份结果预填进输入框，接着问">在任务台接着聊</Button>
      {state.msg && <span className={state.bad ? "bx-err" : "bx-muted"}>{state.msg}</span>}
    </div>
  );
}
