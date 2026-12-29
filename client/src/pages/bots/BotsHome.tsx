/**
 * Bot 中控台总览：说一句目标开新工作单（可附视频 / 文档、可指定代码仓库、可 @ 点名谁来做）·
 * 全部工作单（卡片：进度环、此刻在做的那一步、等你几件）· 右边「此刻」每家 Bot 在干什么（分身挂在它的引擎下面）·
 * 自动触发（定时 / Webhook / 飞书）。各家额度不在这页放：右下角的额度浮标全站都有，点开就是完整的那份。
 * 右栏「此刻」钉在页头下面、自己滚（useStickySide），不跟着中间一起滚出一片空白。
 * 经营建单与外部派单在自动化管理，原入口跳转到相应规则。
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { Button, Card, EmptyState, MetaItem, Notice, PageHeader, Pill, Switch } from "../../components/ds";
import Icon from "../../components/Icon";
import ImageAction from "../../components/ImageAction";
import EffortPicker from "../../components/console/EffortPicker";
import { createMission, type Attachment, type Bot, type MissionSummary } from "../../api/bots";
import { botHomeUrl, openBotHome } from "../../api/botsExtras";
import { fmtClock, isVideoFile, uploadVideo, waitVideo } from "../../api/media";
import { ivyeaSessionFile } from "../../api/ivyeaKnowledge";
import { useAuth } from "../../App";
import { errText } from "../../lib/errText";
import BotMark from "./BotMark";
import MentionInput, { type MentionInputHandle } from "./MentionInput";
import Employees from "./Employees";
import DiscussPanel from "./DiscussPanel";
import MemoryDialog from "./MemoryDialog";
import PatrolPanel from "./PatrolPanel";
import PersonaDialog from "./PersonaDialog";
import Ring from "./Ring";
import TriggersPanel from "./TriggersPanel";
import { MISSION_STATUS, ago, duration, isActive } from "./labels";
import { botState, rosterTree } from "./rosterOrder";
import { announceBots, useBotsOverview } from "./useBots";
import { useStickySide } from "./useStickySide";

/** 举例：只给一个短名字，点了才把整句填进去（整句摆出来会抢掉输入框的视觉重心） */
const EXAMPLES = [
  { name: "露营椅进场调研", goal: "调研美国站露营椅市场：拉类目数据、挑 5 个竞品拆卖点，最后给我一页进场建议" },
  { name: "广告浪费词排查", goal: "把上周广告数据过一遍，找出浪费最多的词和该加价的词，整理成表" },
  { name: "新品 Listing 一套", goal: "给新品「折叠收纳箱」写一套 Listing：标题、五点、后台关键词，并检查合规" },
];

type Mat = { key: string; name: string; kind: "video" | "doc"; status: "running" | "done"; step: string;
             note?: string; text?: string; video?: string };

function Composer({ roster }: { roster: Bot[] }) {
  const [params, setParams] = useSearchParams();
  const [goal, setGoal] = useState("");
  const [effort, setEffort] = useState("adaptive");
  const [auto, setAuto] = useState(false);
  const [confirmPrompts, setConfirmPrompts] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [mats, setMats] = useState<Mat[]>([]);
  const [workspace, setWorkspace] = useState("");
  const [showWs, setShowWs] = useState(false);
  const { role } = useAuth();
  const fileRef = useRef<HTMLInputElement>(null);
  const ref = useRef<MentionInputHandle>(null);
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
      const m = await createMission(goal.trim(), auto, { attachments, workspace: workspace.trim(), confirm_prompts: confirmPrompts, reasoning_effort: effort });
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
    <Card className="bx-composer" title="说一个目标" actions={<ImageAction prompt={goal}/>} desc="拆成任务卡，派给各家智能体和程序。打 @ 点名谁来做，单独出图可用 AI 作图。">
      <MentionInput
        ref={ref}
        className="bw-goal"
        value={goal}
        onChange={setGoal}
        roster={roster}
        rows={3}
        maxLength={6000}
        placeholder="比如：调研美国站露营椅市场，挑 5 个竞品拆卖点，给我一页进场建议"
        onSubmit={() => void submit()}
        ariaLabel="目标"
      />
      {!goal.trim() && (
        <div className="bx-examples">
          <span>试试</span>
          {EXAMPLES.map((x) => (
            <button key={x.name} type="button" className="bx-ex" onClick={() => { setGoal(x.goal); ref.current?.focus(); }} title={x.goal}>{x.name}</button>
          ))}
        </div>
      )}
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
        <EffortPicker value={effort} onChange={setEffort}/>
        <label className="bx-auto" title="跳过白板确认，拆完立即开始执行">
          <Switch checked={auto} onChange={setAuto} />
          <span>拆完直接开始</span>
        </label>
        <label className="bx-auto" title="每张交给智能体的卡，派出去之前先停下给你看要发的那段话，可以改了再发">
          <Switch checked={confirmPrompts} onChange={setConfirmPrompts} />
          <span>派活前先给我看</span>
        </label>
        <Button kind="primary" icon="bots" disabled={busy || pending || goal.trim().length < 4} onClick={() => void submit()}
          title={pending ? "材料还在处理，等它好了再开" : ""}>
          {busy ? "正在开…" : "拆任务"}
        </Button>
      </div>
    </Card>
  );
}

/** 「此刻」：每家 Bot 一行 —— 头像、名字、在做哪张卡的哪一步、做了多久；分身缩进挂在引擎下面 */
function BotWall({ roster, isAdmin, onPersona, onMemory }: {
  roster: Bot[]; isAdmin: boolean; onPersona: (b: Bot | null) => void; onMemory: (b: Bot) => void;
}) {
  const nav = useNavigate();
  const [homeErr, setHomeErr] = useState("");
  const chat = async (b: Bot) => {
    setHomeErr("");
    try {
      const h = await openBotHome(b.id);
      nav(botHomeUrl(h.session_id));
    } catch (e) {
      setHomeErr(errText(e, "开不了对话"));
    }
  };
  const agents = roster.filter((b) => b.kind === "agent" && !b.persona && b.enabled && b.ready);
  return (
    <div className="bw-wall">
      {rosterTree(roster).map(({ bot: b, depth }) => {
        const state = botState(b);
        const d = b.doing[0];
        return (
          <article key={b.id} className={"bw-who-row " + state + (depth ? " sub" : "")}>
            <BotMark bot={b} id={b.id} size={depth ? 24 : 28} />
            <div className="bw-who-main">
              <div className="bw-who-hd">
                <b>{b.label}</b>
                {b.primary && <Pill tone="brand">全局</Pill>}
                {b.persona?.auto && <Pill title={`${b.persona.created_by === "you" ? "你" : "中控"}建的`}>自建</Pill>}
                {isAdmin && b.persona && (
                  <button type="button" className="bw-icon-btn" aria-label={`改分身 ${b.label}`} onClick={() => onPersona(b)}>
                    <Icon name="edit" size={12} />
                  </button>
                )}
                {b.kind === "agent" && (
                  <span className="bxe-who-acts">
                    <button type="button" className="bw-icon-btn" aria-label={`${b.label} 记下的`} title={`记下的（${b.memory || 0} 条）`}
                      onClick={() => onMemory(b)}><Icon name="brain" size={12} />{b.memory ? <em>{b.memory}</em> : null}</button>
                    {b.ready && b.enabled && (
                      <button type="button" className="bw-icon-btn" aria-label={`和 ${b.label} 对话`} title="和它对话（任务台里你和它的固定会话）"
                        onClick={() => void chat(b)}><Icon name="comment" size={12} /></button>
                    )}
                  </span>
                )}
                <span className={"bw-who-st " + state}>
                  {state === "busy" ? <i className="bxs-dot info pulse" /> : <i className={"bxs-dot " + (state === "idle" ? "good" : state === "bad" ? "bad" : "neutral")} />}
                  {state === "off" ? "停用" : state === "bad" ? "用不了" : state === "busy" ? (d?.since ? duration(d.since) : `${b.busy} 张`) : "空闲"}
                </span>
              </div>
              {d ? (
                <button type="button" className="bw-who-now" onClick={() => nav(`/bots/${d.mission}?card=${d.card}`)} title={`${d.mission_title} · ${d.card_title}`}>
                  <code>{d.step || (d.status === "review" ? "验收中" : "开始了…")}</code>
                  <span>{d.card_title}<em> · {d.mission_title}</em></span>
                  {b.doing.length > 1 && <em className="bw-who-more">另 {b.doing.length - 1} 张</em>}
                </button>
              ) : (() => {
                const sub = state === "bad" ? (b.problem || "现在用不了") : b.busy ? `在做 ${b.busy} 张（别人的工作单）`
                  : b.role || (b.persona ? b.persona.engine_note || `跑在 ${b.persona.engine_label}` : b.model || "");
                return sub ? <div className="bw-who-role">{sub}</div> : null;
              })()}
            </div>
          </article>
        );
      })}
      {homeErr && <Notice tone="bad">{homeErr}</Notice>}
      {agents.length < 2 && (
        <p className="bw-wall-note">
          {agents.length === 1 ? `只有 ${agents[0].label} 一家能用：拆任务时它会按需建分身分工，验收换个角色、新开上下文做，不算另一家独立验收。`
            : "现在没有能用的智能体，只有程序卡能跑。"}
        </p>
      )}
      {isAdmin && (
        <button type="button" className="bw-add-persona" onClick={() => onPersona(null)}>
          <Icon name="plus" size={14} />建分身
        </button>
      )}
    </div>
  );
}

function MissionGrid({ items }: { items: MissionSummary[] }) {
  const nav = useNavigate();
  if (!items.length) {
    return (
      <EmptyState icon="bots" title="还没有工作单"
        desc="在上面说一个目标。拆好的白板你可以先改，确认后它们会自己挨个做完，卡住了会叫你。" compact />
    );
  }
  return (
    <ul className="bw-mgrid">
      {items.map((m) => {
        const st = MISSION_STATUS[m.status];
        const p = m.progress;
        const done = (p.done || 0) + (p.skipped || 0) + (p.failed || 0);
        const tone = m.needs > 0 ? "warn" : m.status === "failed" ? "bad" : "";
        return (
          <li key={m.id}>
            <button type="button" className={"bw-mcard" + (tone ? " " + tone : "")} onClick={() => nav(`/bots/${m.id}`)}>
              <div className="bw-mcard-hd">
                <Ring done={done} total={p.total} size={20} tone={tone || ""} />
                <b>{m.title}</b>
                <Pill tone={st.tone} dot={isActive(m.status)}>{st.label}</Pill>
              </div>
              {m.now ? <code className="bw-mcard-now">{m.now}</code> : <p className="bw-mcard-goal">{m.goal}</p>}
              <div className="bw-mcard-ft">
                {m.needs > 0 && <span className="bw-tag warn">{m.needs} 件等你</span>}
                {(m.running || 0) > 0 && <span className="bw-tag info">{m.running} 个在干活</span>}
                {m.workspace && <span className="bw-tag" title="代码仓库"><Icon name="branch" size={11} />{m.workspace}</span>}
                <span className="bw-grow" />
                <span>{p.total ? `${done}/${p.total}` : m.status === "planning" ? "拆任务中" : m.error ? "出错" : "—"}</span>
                <span>{ago(m.updated_at)}</span>
              </div>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

type HomeTab = "employees" | "work" | "patrol" | "sources" | "discuss";
const TAB_OF: Record<string, HomeTab> = { employees: "employees", patrol: "patrol", sources: "sources", discuss: "discuss", auto: "work", work: "work" };

export default function BotsHome() {
  const { missions, roster, err } = useBotsOverview(5000);
  const { role } = useAuth();
  const side = useStickySide();
  const [persona, setPersona] = useState<Bot | null | undefined>(undefined);
  const [memBot, setMemBot] = useState<Bot | null>(null);
  const [params, setParams] = useSearchParams();
  const key = params.get("tab") || "";
  const tab: HomeTab = key === "employees" && role !== "admin" ? "work" : TAB_OF[key] || "work";
  const [participants, setParticipants] = useState<string[]>([]);
  const home = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // 手机横向标签条里，从团队快捷入口跳转时，选中的「群聊讨论」可能在屏幕外。
    const current = home.current?.querySelector<HTMLElement>('.dsx-tabs [aria-selected="true"]');
    const tabs = current?.parentElement;
    if (tabs && current && tabs.scrollWidth > tabs.clientWidth) {
      const bounds = current.getBoundingClientRect();
      const view = tabs.getBoundingClientRect();
      if (bounds.left < view.left || bounds.right > view.right) {
        tabs.scrollLeft += bounds.left - view.left - (view.width - bounds.width) / 2;
      }
    }
  }, [tab]);
  const setTab = (t: HomeTab, team: string[] = []) => {
    home.current?.closest(".content")?.scrollTo({ top: 0, behavior: "instant" });
    setParticipants(team);
    setParams(t === "work" ? {} : { tab: t }, { replace: true });
  };
  useEffect(() => {
    if (params.get("tab") === "auto") document.getElementById("bot-triggers")?.scrollIntoView({ block: "start" });
  }, [params, missions]);
  const stats = useMemo(() => {
    const ms = missions || [];
    return {
      // 「在跑」= 状态在跑，或者还有卡在干活（等你的单子往往别的卡还在跑）
      active: ms.filter((m) => isActive(m.status) || (m.running || 0) > 0).length,
      needs: ms.reduce((n, m) => n + m.needs, 0),
      working: (roster || []).filter((b) => b.busy > 0).length,
      ready: (roster || []).filter((b) => b.kind === "agent" && !b.persona && b.ready && b.enabled).length,
    };
  }, [missions, roster]);

  if (tab === "sources") return <Navigate to="/automation?tab=rules" replace />;
  return (
    <div className="bx-page dsx-enter bw-home-page" ref={home}>
      <PageHeader
        title="Bot 中控台"
        meta={missions && roster && (
          <>
            <MetaItem tone={stats.active ? "good" : "idle"}>{stats.active} 个工作单在跑</MetaItem>
            {stats.working > 0 && <MetaItem tone="good">{stats.working} 个 Bot 在干活</MetaItem>}
            <MetaItem tone={stats.needs ? "warn" : "idle"}>{stats.needs} 件等你</MetaItem>
            <MetaItem tone={stats.ready ? "good" : "bad"}>{stats.ready} 家智能体可用</MetaItem>
          </>
        )}
        tabs={[
          { key: "work", label: "工作单", badge: stats.needs || undefined },
          ...(role === "admin" ? [{ key: "employees" as const, label: "数字员工" }] : []),
          { key: "patrol", label: "巡视" },
          { key: "discuss", label: "群聊讨论" },
        ]}
        tab={tab}
        onTab={setTab}
      />
      {err && <Notice tone="bad">{err}</Notice>}
      <div className="bx-home">
        <div className="bx-home-main">
          {tab === "work" && (
            <>
              <Composer roster={roster || []} />
              <Card title="工作单" flush actions={<Link className="bx-link" to="/automation?tab=rules">自动建单 ↗</Link>}>
                {missions ? <MissionGrid items={missions} /> : err ? null : <div className="bx-loading">读取中…</div>}
              </Card>
              <div id="bot-triggers"><TriggersPanel /></div>
            </>
          )}
          {tab === "employees" && <Employees report={params.get("report") || ""} items={missions || []}
            roster={roster} onDiscuss={ids => setTab("discuss", ids)} onWork={() => setTab("work")} />}
          {tab === "patrol" && <PatrolPanel roster={roster || []} focus={params.get("s") || ""} />}
          {tab === "discuss" && <DiscussPanel roster={roster || []} participants={participants} />}
        </div>
        <aside ref={side} className="bx-home-side">
          <Card title="此刻" desc="点正在进行的任务，查看进度">
            {roster ? <BotWall roster={roster} isAdmin={role === "admin"} onPersona={setPersona} onMemory={setMemBot} /> : err ? null : <div className="bx-loading">读取中…</div>}
          </Card>
        </aside>
      </div>
      {persona !== undefined && roster && <PersonaDialog bot={persona} roster={roster} onClose={() => setPersona(undefined)} />}
      {memBot && <MemoryDialog bot={memBot} onClose={() => setMemBot(null)} />}
    </div>
  );
}
