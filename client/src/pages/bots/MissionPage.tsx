/**
 * 一个工作单：页头（目标、进度、调用次数、开始 / 暂停 / 先汇报 / 取消），三个页签 ——
 * 白板（点卡片右侧出详情）、汇报（汇报正文 + 「接着做」批注成新卡）、动态（整单的流水）。
 *
 * 数据全来自服务端：每来一批动态就重取整份工作单，前端不重放状态机。
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Button, EmptyState, MetaItem, Notice, PageHeader, Pill } from "../../components/ds";
import { useConfirm } from "../../components/ConfirmDialog";
import Icon from "../../components/Icon";
import { MarkdownReport } from "../../lib/reportFormat";
import { errText } from "../../lib/errText";
import {
  addCard, deleteMission, missionAction, missionFollowup,
  type Mission, type MissionAction,
} from "../../api/bots";
import Board from "./Board";
import CardDrawer from "./CardDrawer";
import { MISSION_STATUS, NEEDS_LABEL, ago, duration, isActive } from "./labels";
import { announceBots, useBotsOverview, useMission } from "./useBots";

type Tab = "board" | "report" | "events";

function ReportTab({ mission, act }: { mission: Mission; act: (fn: () => Promise<Mission>) => Promise<void> }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    await act(() => missionFollowup(mission.id, text.trim()));
    setBusy(false);
    setText("");
  };
  return (
    <div className="bx-report">
      {mission.report ? (
        <article className="bx-report-body">
          <div className="bx-report-meta">
            {mission.report.partial && <Pill tone="warn">阶段汇报（还没全部做完）</Pill>}
            <span>{ago(mission.report.at)}</span>
          </div>
          <MarkdownReport text={mission.report.text} artifacts />
        </article>
      ) : (
        <EmptyState icon="report" compact title="还没有汇报"
          desc={isActive(mission.status) ? "全部卡片做完会自动写；等不及可以点页头的「先汇报」。" : "开始之后，全部做完会自动写汇报。"} />
      )}
      <section className="bx-followup">
        <h3>接着做</h3>
        <p className="bx-muted">看完觉得哪里不够？写下来，中控会把它拆成新的任务卡接到这张白板后面（不改已经完成的）。</p>
        <textarea rows={3} value={text} maxLength={4000} onChange={(e) => setText(e.target.value)}
          placeholder="比如：第二个竞品的价格带再细分一下；结论里补一句风险" />
        <div className="bx-followup-acts">
          <Button kind="primary" disabled={!text.trim() || busy} onClick={() => void send()}>{busy ? "正在拆…" : "追加任务"}</Button>
        </div>
        {mission.followups.length > 0 && (
          <ul className="bx-followups">
            {[...mission.followups].reverse().map((f, i) => (
              <li key={i}><span>{f.text}</span><em>{f.note || (f.cards?.length ? `加了 ${f.cards.length} 张卡` : "")} · {ago(f.at)}</em></li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

export default function MissionPage() {
  const { id = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const confirm = useConfirm();
  const { mission, setMission, events, err, reload } = useMission(id);
  const { roster } = useBotsOverview(15000);
  const [tab, setTab] = useState<Tab>("board");
  const [msg, setMsg] = useState("");
  const current = params.get("card") || "";
  const open = useCallback((cid: string) => {
    const p = new URLSearchParams(params);
    if (cid) p.set("card", cid); else p.delete("card");
    setParams(p, { replace: true });
  }, [params, setParams]);

  const label = useCallback((bid: string) => roster?.find((b) => b.id === bid)?.label || bid, [roster]);
  const act = useCallback(async (fn: () => Promise<Mission>) => {
    setMsg("");
    try {
      const m = await fn();
      setMission(m);
      announceBots();
    } catch (e) {
      setMsg(errText(e, "没做成"));
      void reload();
    }
  }, [setMission, reload]);

  // 汇报写好了自动切过去一次
  const hasReport = !!mission?.report;
  useEffect(() => {
    if (hasReport && mission?.status === "done") setTab("report");
  }, [hasReport, mission?.status]);

  const card = useMemo(() => mission?.cards.find((c) => c.id === current) || null, [mission, current]);

  if (!mission) {
    return (
      <div className="bx-page">
        {err ? <Notice tone="bad" action={<Button onClick={() => nav("/bots")}>回总览</Button>}>{err}</Notice>
          : <div className="bx-loading">读取中…</div>}
      </div>
    );
  }

  const st = MISSION_STATUS[mission.status];
  const p = mission.progress;
  const settled = (p.done || 0) + (p.skipped || 0) + (p.failed || 0);
  const pct = p.total ? Math.round((settled / p.total) * 100) : 0;
  const s = mission.status;
  const run = (a: MissionAction) => act(() => missionAction(mission.id, a));
  const actions = (
    <>
      {(s === "draft" || s === "paused") && (
        <Button kind="primary" icon="play" disabled={!mission.cards.length} onClick={() => void run("start")}>
          {s === "draft" ? "确认，开始" : "继续"}
        </Button>
      )}
      {s === "needs_you" && mission.needs?.kind === "budget" && (
        <Button kind="primary" onClick={() => void run("continue")}>再给 {Math.max(6, mission.estimate)} 次，继续</Button>
      )}
      {(s === "running" || s === "needs_you") && <Button icon="pause" onClick={() => void run("pause")}>暂停</Button>}
      {(s === "running" || s === "needs_you" || s === "paused") && settled > 0 && (
        <Button onClick={() => void run("report")}>先汇报</Button>
      )}
      {(s === "draft" || s === "failed") && <Button icon="regenerate" onClick={() => void run("replan")}>重新拆</Button>}
      {!["done", "cancelled", "failed", "draft", "planning"].includes(s) && (
        <Button kind="ghost" onClick={async () => {
          if (await confirm({ title: "取消这个工作单？", message: "在跑的卡会被停下，已经完成的结果保留。", confirmText: "取消工作单", danger: true })) void run("cancel");
        }}>取消</Button>
      )}
      {!isActive(s) && (
        <Button kind="ghost" icon="trash" title="删除" aria-label="删除工作单" onClick={async () => {
          if (!(await confirm({ title: "删除这个工作单？", message: "白板、结果、产出文件都会删掉，不能恢复。", confirmText: "删除", danger: true }))) return;
          try {
            await deleteMission(mission.id);
            announceBots();
            nav("/bots");
          } catch (e) {
            setMsg(errText(e, "删除失败"));
          }
        }} />
      )}
    </>
  );

  return (
    <div className={"bx-page bx-mission-page" + (card ? " has-drawer" : "")}>
      <PageHeader<Tab>
        title={mission.title}
        meta={(
          <>
            <MetaItem tone={st.tone === "good" ? "good" : st.tone === "warn" ? "warn" : st.tone === "bad" ? "bad" : "idle"}>{st.label}</MetaItem>
            {p.total > 0 && <MetaItem>{settled}/{p.total} 张</MetaItem>}
            {mission.budget.max_runs > 0 && <MetaItem title="调智能体的次数：拆任务、执行、验收、汇报、追加都算（程序卡不算）。到上限先停下问你">调用 {mission.budget.runs}/{mission.budget.max_runs}</MetaItem>}
            {mission.started_at && <MetaItem>{duration(mission.started_at, mission.finished_at)}</MetaItem>}
          </>
        )}
        tabs={[
          { key: "board", label: "白板", badge: p.needs_you || undefined },
          { key: "report", label: "汇报" },
          { key: "events", label: "动态" },
        ]}
        tab={tab}
        onTab={setTab}
        actions={actions}
      />
      <div className="bx-goalbar">
        <span className="bx-bar" aria-hidden><i style={{ width: `${pct}%` }} /></span>
        <p className="bx-goal-text" title={mission.goal}>{mission.goal}</p>
      </div>
      {msg && <Notice tone="bad">{msg}</Notice>}
      {mission.error && <Notice tone="bad">{mission.error}</Notice>}
      {mission.needs && (
        <Notice tone="warn">{NEEDS_LABEL[mission.needs.kind] || "需要你"}：{mission.needs.text}</Notice>
      )}
      {s === "draft" && (
        <Notice action={<Button size="sm" icon="new-task" onClick={() => void act(() => addCard(mission.id, { title: "新任务", goal: "" }))}>加一张</Button>}>
          {mission.plan_note || "拆好了。"}点卡片可以改内容、换人、调顺序；没问题就点「确认，开始」。预计调用约 {mission.estimate} 次。
        </Notice>
      )}

      {s === "planning" ? (
        <div className="bx-planning"><i className="bxs-dot info pulse" />正在把目标拆成任务卡…（一般 20～60 秒）</div>
      ) : tab === "board" ? (
        mission.cards.length ? (
          <div className="bx-board-wrap">
            <Board mission={mission} label={label} current={current} onOpen={open} />
            {card && (
              <CardDrawer mission={mission} card={card} roster={roster || []} events={events} label={label} act={act}
                onClose={() => open("")} />
            )}
          </div>
        ) : (
          <EmptyState icon="bots" compact title="白板是空的" desc={mission.error || "点「重新拆」再试一次。"} />
        )
      ) : tab === "report" ? (
        <ReportTab mission={mission} act={act} />
      ) : (
        <ul className="bx-events bx-events-all">
          {[...events].reverse().map((e) => {
            const c = e.card ? mission.cards.find((x) => x.id === e.card) : null;
            return (
              <li key={e.seq}>
                <time>{new Date(e.ts * 1000).toLocaleString()}</time>
                {c && <button type="button" className="bx-link" onClick={() => { setTab("board"); open(c.id); }}>{c.title}</button>}
                <span>{e.text}</span>
              </li>
            );
          })}
          {!events.length && <li className="bx-muted"><Icon name="history" size={13} />还没有动态</li>}
        </ul>
      )}
    </div>
  );
}
