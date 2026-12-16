/**
 * Bot 中控台总览：说一句目标开新工作单（可附视频 / 文档、可指定代码仓库）· 每家 Bot 此刻在干什么（监控墙）·
 * 全部工作单 · 自动触发（定时 / Webhook / 飞书）。
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Button, Card, EmptyState, MetaItem, Notice, PageHeader, Pill, Switch } from "../../components/ds";
import Icon from "../../components/Icon";
import { createMission, type Attachment, type Bot, type MissionSummary } from "../../api/bots";
import { fmtClock, isVideoFile, uploadVideo, waitVideo } from "../../api/media";
import { ivyeaSessionFile } from "../../api/ivyeaKnowledge";
import { useAuth } from "../../App";
import { errText } from "../../lib/errText";
import TriggersPanel from "./TriggersPanel";
import { MISSION_STATUS, ago, isActive } from "./labels";
import { announceBots, useBotsOverview } from "./useBots";

const EXAMPLES = [
  "调研美国站露营椅市场：拉类目数据、挑 5 个竞品拆卖点，最后给我一页进场建议",
  "把上周广告数据过一遍，找出浪费最多的词和该加价的词，整理成表",
  "给新品「折叠收纳箱」写一套 Listing：标题、五点、后台关键词，并检查合规",
];

type Mat = { key: string; name: string; kind: "video" | "doc"; status: "running" | "done"; step: string;
             note?: string; text?: string; video?: string };

function Composer() {
  const [params, setParams] = useSearchParams();
  const [goal, setGoal] = useState("");
  const [auto, setAuto] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [mats, setMats] = useState<Mat[]>([]);
  const [workspace, setWorkspace] = useState("");
  const [showWs, setShowWs] = useState(false);
  const { role } = useAuth();
  const fileRef = useRef<HTMLInputElement>(null);
  const ref = useRef<HTMLTextAreaElement>(null);
  const pending = mats.some((m) => m.status !== "done");

  const addFiles = (files: FileList | null) => {
    for (const f of Array.from(files || []).slice(0, 6 - mats.length)) {
      const key = `${f.name}-${f.size}-${Date.now()}`;
      const patch = (p: Partial<Mat>) => setMats((xs) => xs.map((x) => (x.key === key ? { ...x, ...p } : x)));
      const drop = (e: unknown, why: string) => { setMats((xs) => xs.filter((x) => x.key !== key)); setErr(errText(e, why)); };
      if (isVideoFile(f)) {
        setMats((xs) => [...xs, { key, name: f.name, kind: "video", status: "running", step: "上传中" }]);
        uploadVideo(f, (pct) => patch({ step: pct < 100 ? `上传中 ${pct}%` : "上传完了，开始看" }))
          .then((job) => waitVideo(job.id, (j) => patch({ step: j.step, video: j.id,
            note: j.status === "done" ? `${fmtClock(j.duration)} · 看了 ${j.frames.length} 帧${j.transcript_chars ? ` · 转写 ${j.transcript_chars} 字` : " · 没有转写"}` : "" })))
          .then((j) => (j.status === "done" ? patch({ status: "done" }) : drop(j.error, "视频没看成")))
          .catch((e) => drop(e, "视频没传上去"));
      } else {
        setMats((xs) => [...xs, { key, name: f.name, kind: "doc", status: "running", step: "读取中" }]);
        ivyeaSessionFile(f)
          .then((d) => patch({ status: "done", text: d.text, note: `${d.chars} 字${d.truncated ? "（截断）" : ""}` }))
          .catch((e) => drop(e, "这份文件读不出文字"));
      }
    }
  };
  const nav = useNavigate();
  const wantNew = params.get("new") === "1";
  useEffect(() => {
    if (wantNew) ref.current?.focus();
  }, [wantNew]);

  const submit = async () => {
    if (busy || pending || goal.trim().length < 4) return;
    setBusy(true);
    setErr("");
    try {
      const attachments: Attachment[] = mats.map((m) => (m.kind === "video"
        ? { kind: "video", name: m.name, video: m.video } : { kind: "doc", name: m.name, text: m.text }));
      const m = await createMission(goal.trim(), auto, { attachments, workspace: workspace.trim() });
      announceBots();
      if (wantNew) setParams({}, { replace: true });
      nav(`/bots/${m.id}`);
    } catch (e) {
      setErr(errText(e, "开工作单失败"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="bx-composer" title="说一个目标" desc="中控会把它拆成任务白板，按能力派给各家智能体和 ops 程序；每张卡做完由另一家验收，全部做完给你汇报。">
      <textarea
        ref={ref}
        className="bx-goal"
        value={goal}
        rows={3}
        maxLength={6000}
        placeholder="比如：调研美国站露营椅市场，挑 5 个竞品拆卖点，给我一页进场建议"
        onChange={(e) => setGoal(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) void submit();
        }}
      />
      <div className="bx-examples">
        {EXAMPLES.map((x) => (
          <button key={x} type="button" className="bx-chip" onClick={() => setGoal(x)} title={x}>{x}</button>
        ))}
      </div>
      {mats.length > 0 && (
        <div className="cc-docs bx-mats">
          {mats.map((m) => (
            <span key={m.key} className={"cc-doc" + (m.status === "done" ? "" : " busy")} title={m.note || m.step}>
              <Icon name={m.kind === "video" ? "video" : "file"} size={13} />
              <em className="cc-doc-name">{m.name}</em>
              <span className="cc-doc-size">{m.status === "done" ? m.note : <><span className="spin" />{m.step}</>}</span>
              <button type="button" title="不带这份了" onClick={() => setMats((xs) => xs.filter((x) => x.key !== m.key))}><Icon name="x" size={12} /></button>
            </span>
          ))}
        </div>
      )}
      {showWs && (
        <label className="bx-field bx-ws">
          <span>代码仓库（这台机器上的 git 仓库路径）：要改代码的卡会在独立副本里做，做完你看改动再决定合不合并</span>
          <input value={workspace} onChange={(e) => setWorkspace(e.target.value)} placeholder="/root/my-project" maxLength={500} />
        </label>
      )}
      {err && <Notice tone="bad">{err}</Notice>}
      <div className="bx-composer-foot">
        <input ref={fileRef} type="file" multiple hidden onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
        <Button kind="ghost" size="sm" icon="attach" disabled={mats.length >= 6} title="视频会被抽帧、看画面、转写成文字；文档抽出正文。拆任务和每张卡都带着"
          onClick={() => fileRef.current?.click()}>附材料</Button>
        {role === "admin" && !showWs && <Button kind="ghost" size="sm" icon="branch" onClick={() => setShowWs(true)}>指定代码仓库</Button>}
        <label className="bx-auto">
          <Switch checked={auto} onChange={setAuto} />
          <span>拆完直接开始（不用我先看白板）</span>
        </label>
        <Button kind="primary" icon="bots" disabled={busy || pending || goal.trim().length < 4} onClick={() => void submit()}
          title={pending ? "材料还在处理，等它好了再开" : ""}>
          {busy ? "正在开…" : "拆任务"}
        </Button>
      </div>
    </Card>
  );
}

function BotWall({ roster }: { roster: Bot[] }) {
  const nav = useNavigate();
  return (
    <div className="bx-wall">
      {roster.map((b) => {
        const state = !b.enabled ? "off" : !b.ready ? "bad" : b.busy ? "busy" : "idle";
        return (
          <article key={b.id} className={"bx-bot " + state}>
            <div className="bx-bot-hd">
              <i className={"bxs-dot " + (state === "busy" ? "info pulse" : state === "idle" ? "good" : state === "bad" ? "bad" : "neutral")} />
              <b>{b.label}</b>
              {b.primary && <Pill tone="brand">全局</Pill>}
              {b.kind === "program" && <Pill>程序</Pill>}
            </div>
            <div className="bx-bot-role">{b.role || (b.kind === "agent" ? "没设角色：按能力自动派" : "")}</div>
            <div className="bx-bot-now">
              {state === "off" ? "已停用" : state === "bad" ? (b.problem || "现在用不了")
                : b.doing.length ? b.doing.map((d) => (
                  <button key={d.card} type="button" className="bx-bot-task" onClick={() => nav(`/bots/${d.mission}?card=${d.card}`)}>
                    <Icon name="console" size={12} />{d.card_title}<em>{d.mission_title}</em>
                  </button>
                ))
                : b.busy ? `在做 ${b.busy} 张（别人的工作单）` : "空闲"}
            </div>
          </article>
        );
      })}
    </div>
  );
}

function MissionList({ items }: { items: MissionSummary[] }) {
  const nav = useNavigate();
  if (!items.length) {
    return (
      <EmptyState icon="bots" title="还没有工作单"
        desc="在上面说一个目标。拆好的白板你可以先改，确认后它们会自己挨个做完，卡住了会叫你。" compact />
    );
  }
  return (
    <ul className="bx-missions">
      {items.map((m) => {
        const st = MISSION_STATUS[m.status];
        const p = m.progress;
        const done = (p.done || 0) + (p.skipped || 0) + (p.failed || 0);
        const pct = p.total ? Math.round((done / p.total) * 100) : 0;
        return (
          <li key={m.id}>
            <button type="button" className="bx-mission" onClick={() => nav(`/bots/${m.id}`)}>
              <div className="bx-mission-hd">
                <b className="bx-mission-title">{m.title}</b>
                <Pill tone={st.tone} dot={isActive(m.status)}>{st.label}</Pill>
                {m.needs > 0 && <Pill tone="warn">{m.needs} 件等你</Pill>}
              </div>
              <div className="bx-mission-goal">{m.goal}</div>
              <div className="bx-mission-foot">
                <span className="bx-bar" aria-hidden><i style={{ width: `${pct}%` }} /></span>
                <span>{p.total ? `${done}/${p.total} 张` : m.status === "planning" ? "拆任务中" : m.error || "—"}</span>
                <span className="bx-muted">{ago(m.updated_at)}</span>
              </div>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

export default function BotsHome() {
  const { missions, roster, err } = useBotsOverview(5000);
  const stats = useMemo(() => {
    const ms = missions || [];
    return {
      active: ms.filter((m) => isActive(m.status)).length,
      needs: ms.reduce((n, m) => n + m.needs, 0),
      ready: (roster || []).filter((b) => b.kind === "agent" && b.ready && b.enabled).length,
    };
  }, [missions, roster]);

  return (
    <div className="bx-page dsx-enter">
      <PageHeader
        title="Bot 中控台"
        meta={missions && roster && (
          <>
            <MetaItem tone={stats.active ? "good" : "idle"}>{stats.active} 个在跑</MetaItem>
            <MetaItem tone={stats.needs ? "warn" : "idle"}>{stats.needs} 件等你</MetaItem>
            <MetaItem tone={stats.ready ? "good" : "bad"}>{stats.ready} 家智能体可用</MetaItem>
          </>
        )}
      />
      {err && <Notice tone="bad">{err}</Notice>}
      <div className="bx-home">
        <div className="bx-home-main">
          <Composer />
          <Card title="工作单" flush>
            {missions ? <MissionList items={missions} /> : <div className="bx-loading">读取中…</div>}
          </Card>
          <TriggersPanel />
        </div>
        <Card className="bx-home-side" title="此刻" desc="每家 Bot 在干什么。角色在「能力市场 → 智能体」里设。">
          {roster ? <BotWall roster={roster} /> : <div className="bx-loading">读取中…</div>}
        </Card>
      </div>
    </div>
  );
}
