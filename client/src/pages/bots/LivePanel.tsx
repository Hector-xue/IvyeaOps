/**
 * 卡片「此刻」：正在做哪一步、正在写什么；等你批准的那一步（逐步审批）；跑着的时候插一句话。
 *
 * 插话怎么送达由服务端按这一家的能力决定（ADR-0081）：支持的当场送进这一轮，不支持的停下带着这句重做 ——
 * 输入框下面那行字提前告诉你是哪一种，免得以为「说了没反应」。
 */
import { useState } from "react";
import { Button } from "../../components/ds";
import Icon from "../../components/Icon";
import { errText } from "../../lib/errText";
import { cardPermission, steerCard, type Bot, type Mission, type MissionCard, type PendingAsk, type PermissionDecision } from "../../api/bots";
import MentionInput from "./MentionInput";
import StepList from "./StepList";
import { cardTrace } from "./flow/model";
import { STEER_HOW } from "./labels";

type Act = (fn: () => Promise<Mission>) => Promise<void>;

function AskBox({ mission, card, ask }: { mission: Mission; card: MissionCard; ask: PendingAsk }) {
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  // 送达就先收起：下一次轮询带回来的 asks 里本来也没有它了，不用等那一拍
  const [done, setDone] = useState(false);
  const decide = async (d: PermissionDecision) => {
    setBusy(d);
    setErr("");
    try {
      await cardPermission(mission.id, card.id, ask.id, d);
      setDone(true);
    } catch (e) {
      setErr(errText(e, "没送出去"));
    }
    setBusy("");
  };
  if (done) return null;
  const input = typeof ask.input === "string" ? ask.input : JSON.stringify(ask.input, null, 1);
  return (
    <div className="bx-ask" role="alert">
      <div className="bx-ask-hd"><Icon name="flag" size={13} />等你批准这一步</div>
      <p className="bx-ask-title">{ask.title}</p>
      {input && input !== "{}" && <pre className="bx-ask-input scroll-thin">{input}</pre>}
      <div className="bx-ask-acts">
        <Button kind="primary" size="sm" disabled={!!busy} onClick={() => void decide("approve")}>批准</Button>
        <Button size="sm" disabled={!!busy} onClick={() => void decide("session")} title="这张卡后面的步骤都不再问">这张卡都批准</Button>
        <Button size="sm" disabled={!!busy} onClick={() => void decide("deny")}>拒绝这一步</Button>
        <Button kind="ghost" size="sm" disabled={!!busy} onClick={() => void decide("abort")}>拒绝并停下</Button>
      </div>
      {err && <p className="bx-err">{err}</p>}
      <p className="bx-muted">30 分钟没人点当作拒绝。</p>
    </div>
  );
}

export default function LivePanel({ mission, card, roster, act }: { mission: Mission; card: MissionCard; roster: Bot[]; act: Act }) {
  const live = mission.live[card.id];
  const caps = mission.live_caps?.[card.assignee];
  const [text, setText] = useState("");
  const [note, setNote] = useState("");
  const send = () => act(async () => {
    const r = await steerCard(mission.id, card.id, text.trim());
    setText("");
    setNote(STEER_HOW[r.how] || STEER_HOW.noted);
    return r.mission;
  });
  return (
    <section className="bx-sec">
      <h3>此刻</h3>
      {cardTrace(mission, card).length
        ? <StepList steps={cardTrace(mission, card)} live keep={8} />
        : <div className="bx-live-step"><i className="bxs-dot info pulse" />{live?.step || card.last_step || "开始了…"}</div>}
      {(live?.asks || []).map((a) => <AskBox key={a.id} mission={mission} card={card} ask={a} />)}
      {live?.text && <pre className="bx-live scroll-thin">{live.text}</pre>}
      {card.status === "running" && (
        <div className="bx-steer">
          <MentionInput rows={2} value={text} maxLength={2000} roster={roster} includeProgram={false}
            placeholder="插一句：方向不对、漏了什么；或者 @ 另一个 Bot 把这张转给它"
            onChange={setText} onSubmit={() => { if (text.trim()) void send(); }} ariaLabel="插话" />
          <div className="bx-steer-ft">
            <span className="bx-muted">{caps?.inject ? "它支持跑着接话：会当场送进去" : "它跑着时接不了话：会停下，带着这句和已写的部分重做"}</span>
            <Button size="sm" kind="primary" disabled={!text.trim()} onClick={() => void send()}>插话</Button>
          </div>
          {note && <p className="bx-muted bx-steer-note">{note}</p>}
        </div>
      )}
    </section>
  );
}
