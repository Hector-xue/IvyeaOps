/**
 * 自动化：按业务线看 AI 在替你干哪些活、干到哪、哪里卡在人身上。
 *
 * 原来的「定时任务」页升级而来（导航项数不变）。每个「环节」是一样已经存在的自动化能力
 * ——定时任务模板、内置后台循环、作业、常驻监控——收到同一张图上，卡片只写四件事：
 * 状态 · 完成多少 · 待人工几条 · 最近几点跑的。
 *
 * 状态五个词：正常 / 试运行 / 未启用 / 已停用 / 异常。只读的环节启用即「正常」；会改真实
 * 数据的环节（目前只有否词周清理）新启用一律「试运行」，由你手动升到「正常」。
 */
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  enableStep, getAutomation, getStep, runStep, setStepMode,
  type AutoOverview, type AutoStep, type StepState,
} from "../../api/automation";
import { getConnections, type ConnItem } from "../../api/connections";
import { openSettings } from "../../components/SettingsDialog";
import { errText } from "../../lib/errText";
import { Button, Card, MetaItem, Notice, PageHeader, Pill, Segmented, Skeleton } from "../../components/ds";

const Schedules = lazy(() => import("./Schedules"));

const RUNNABLE = new Set(["schedule", "neg", "custom"]);
const RUNNABLE_FLAGS = new Set(["lx_advisory", "mail_sync", "bi_sync", "cockpit_sync"]);

function hhmm(ts: number): string {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  const today = new Date().toDateString() === d.toDateString();
  return today ? `${p(d.getHours())}:${p(d.getMinutes())}` : `${d.getMonth() + 1}/${d.getDate()} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function StateTag({ state, word }: { state: StepState; word: string }) {
  return <span className={"aut-state is-" + state}><i />{word}</span>;
}

/** 卡片上那一行：未启用写它是干什么的，异常写原因，其余写数字。 */
function stepLine(s: AutoStep): string {
  if (s.state === "error") return s.error || "最近一次运行失败";
  if (s.state === "off" || s.state === "stopped") return s.blocked || s.desc;
  const parts: string[] = [];
  if (s.done !== null && s.done !== undefined) parts.push(`完成 ${s.done}`);
  parts.push(`待人工 ${s.pending}`);
  if (s.last_at) parts.push(`最近 ${hhmm(s.last_at)}`);
  return parts.join(" · ");
}

function canRun(s: AutoStep): boolean {
  if (s.kind === "flag") return RUNNABLE_FLAGS.has(s.id) && s.state !== "off" && s.state !== "stopped";
  if (s.kind === "schedule") return !!s.task_id;
  return RUNNABLE.has(s.kind) && s.state !== "off";
}

export default function Automation() {
  const [data, setData] = useState<AutoOverview | null>(null);
  const [conns, setConns] = useState<ConnItem[]>([]);
  const [err, setErr] = useState("");
  const [params, setParams] = useSearchParams();
  const open = params.get("step") || "";
  const [showRunning, setShowRunning] = useState(false);
  const [showSync, setShowSync] = useState(false);
  const [showCustom, setShowCustom] = useState(false);

  const load = useCallback(async (force = false) => {
    try {
      setData(await getAutomation(force));
      setErr("");
    } catch (e) {
      setErr(errText(e, "读不到自动化状态"));
    }
  }, []);

  useEffect(() => {
    void load();
    getConnections().then((r) => setConns(r.items)).catch(() => setConns([]));
    const t = window.setInterval(() => { if (document.visibilityState === "visible") void load(); }, 30000);
    return () => window.clearInterval(t);
  }, [load]);

  const setOpen = (id: string) => {
    const next = new URLSearchParams(params);
    if (id) next.set("step", id); else next.delete("step");
    setParams(next, { replace: true });
  };

  // 深链进来的环节在「数据同步」或「自定义任务」里时，把那一组也展开
  useEffect(() => {
    const s = data?.steps.find((x) => x.id === open);
    if (s?.lane === "sync") setShowSync(true);
  }, [open, data]);

  const lanes = useMemo(() => {
    const by: Record<string, AutoStep[]> = {};
    for (const s of data?.steps || []) (by[s.lane] ||= []).push(s);
    return by;
  }, [data]);

  if (!data) {
    return (
      <div className="aut dsx-enter">
        <PageHeader title="自动化" />
        {err ? <Notice tone="bad">{err}</Notice> : <Card><Skeleton rows={6} height={20} /></Card>}
      </div>
    );
  }

  const h = data.header;
  const templateNames = data.steps.filter((s) => s.kind === "schedule").map((s) => s.name);

  return (
    <div className="aut dsx-enter">
      <PageHeader title="自动化"
        meta={<>
          <button type="button" className={"aut-num" + (h.running_count ? " live" : "")} onClick={() => setShowRunning((v) => !v)}>
            正在跑 <b>{h.running_count}</b>
          </button>
          <MetaItem>今日完成 <b className="aut-b">{h.done_today}</b></MetaItem>
          <Link className="aut-num" to={h.pending_by?.mail && !h.pending_by?.approvals && !h.pending_by?.tickets ? "/inbox" : "/approvals"}>
            待人工 <b className={h.pending ? "warn" : ""}>{h.pending}</b>
          </Link>
        </>}
        actions={
          <div className="aut-conns" aria-label="连接状态">
            {conns.map((c) => (
              <button type="button" key={c.id} className={"aut-conn is-" + c.state}
                title={`${c.name}：${c.state === "ok" ? c.summary || "已连接" : c.state === "error" ? `${c.kind_label}，${c.next}` : c.state === "off" ? "未连接" : "检查中"}`}
                onClick={() => openSettings("conn:" + c.id)}>
                <i />{c.name}
              </button>
            ))}
          </div>
        } />

      {showRunning && (
        <Card title="正在跑" desc={h.running.length ? undefined : "现在没有在跑的"}>
          <ul className="aut-running">
            {h.running.map((r) => <li key={r.label}><Link to={r.link}>{r.label}</Link></li>)}
          </ul>
        </Card>
      )}

      {err && <Notice tone="warn">{err}</Notice>}

      {data.lanes.filter((l) => l.id !== "sync" && l.id !== "custom").map((lane) => (
        <Lane key={lane.id} lane={lane} steps={lanes[lane.id] || []} funnel={data.funnels[lane.id]}
          open={open} setOpen={setOpen} reload={() => load(true)} />
      ))}

      <section className="aut-lane">
        <div className="aut-lane-hd">
          <h3>自定义任务</h3>
          <span className="aut-lane-sub">自己写的定时任务</span>
          <button type="button" className="aut-more" onClick={() => setShowCustom((v) => !v)}>
            {showCustom ? "收起管理" : "新建 / 编辑"}
          </button>
        </div>
        {(lanes.custom || []).length > 0 && (
          <StepGrid steps={lanes.custom || []} open={open} setOpen={setOpen} reload={() => load(true)} />
        )}
        {showCustom && (
          <Suspense fallback={<Card><Skeleton rows={3} /></Card>}>
            <Schedules embedded exclude={templateNames} onChanged={() => void load(true)} />
          </Suspense>
        )}
        {!(lanes.custom || []).length && !showCustom && (
          <div className="aut-empty">还没有。想让 Agent 按你的话定时跑，点「新建 / 编辑」。</div>
        )}
      </section>

      <section className="aut-lane">
        <div className="aut-lane-hd">
          <h3>数据同步</h3>
          <span className="aut-lane-sub">后台取数，打开就有数</span>
          <button type="button" className="aut-more" onClick={() => setShowSync((v) => !v)}>
            {showSync ? "收起" : "展开"}
          </button>
        </div>
        {showSync && <StepGrid steps={lanes.sync || []} open={open} setOpen={setOpen} reload={() => load(true)} />}
      </section>
    </div>
  );
}

function Lane({ lane, steps, funnel, open, setOpen, reload }: {
  lane: { id: string; name: string }; steps: AutoStep[];
  funnel?: { label: string; value: number }[];
  open: string; setOpen: (id: string) => void; reload: () => Promise<void>;
}) {
  return (
    <section className="aut-lane">
      <div className="aut-lane-hd">
        <h3>{lane.name}</h3>
        {funnel && (
          <span className="aut-funnel" title="近 7 天">
            {funnel.map((f, i) => (
              <span key={f.label}>{i > 0 && <em>→</em>}{f.label} <b>{f.value}</b></span>
            ))}
          </span>
        )}
      </div>
      {lane.id === "supply" ? (
        <div className="aut-grid">
          <div className="aut-card is-off aut-card-static">
            <span className="aut-card-top"><span className="aut-name">采购发货</span><StateTag state="off" word="未接入" /></span>
            <span className="aut-line">1688 下单、付款、货件、发货单——要接新的外部系统，范围待定。</span>
          </div>
        </div>
      ) : (
        <StepGrid steps={steps} open={open} setOpen={setOpen} reload={reload} />
      )}
    </section>
  );
}

function StepGrid({ steps, open, setOpen, reload }: {
  steps: AutoStep[]; open: string; setOpen: (id: string) => void; reload: () => Promise<void>;
}) {
  const sel = steps.find((s) => s.id === open);
  return (
    <>
      <div className="aut-grid">
        {steps.map((s) => (
          <button key={s.id} type="button" className={"aut-card is-" + s.state + (open === s.id ? " sel" : "")}
            aria-expanded={open === s.id} onClick={() => setOpen(open === s.id ? "" : s.id)}>
            <span className="aut-card-top">
              <span className="aut-name">{s.name}</span>
              <StateTag state={s.state} word={s.state_word} />
            </span>
            <span className="aut-line">{stepLine(s)}</span>
            <span className="aut-foot">
              <span>{s.running ? "正在跑…" : s.when}</span>
              {s.state === "off" && s.toggle && <span className="aut-act">启用</span>}
            </span>
          </button>
        ))}
      </div>
      {sel && <StepPanel key={sel.id} base={sel} onClose={() => setOpen("")} reload={reload} />}
    </>
  );
}

function StepPanel({ base, onClose, reload }: { base: AutoStep; onClose: () => void; reload: () => Promise<void> }) {
  const [s, setS] = useState<AutoStep>(base);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [openRun, setOpenRun] = useState(-1);
  const ref = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();

  useEffect(() => {
    ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    getStep(base.id).then(setS).catch(() => undefined);
  }, [base.id]);

  const act = async (name: string, fn: () => Promise<AutoStep | void>, ok?: string) => {
    setBusy(name); setMsg(null);
    try {
      const r = await fn();
      if (r) setS(r);
      if (ok) setMsg({ ok: true, text: ok });
      await reload();
    } catch (e) {
      setMsg({ ok: false, text: errText(e, "操作失败") });
    } finally { setBusy(""); }
  };

  const enabled = s.state !== "off" && s.state !== "stopped";
  const showMode = s.writes && enabled;

  return (
    <div className="aut-panel" ref={ref}>
      <div className="aut-panel-hd">
        <div>
          <h4>{s.name}</h4>
          <p>{s.desc}{s.when ? ` · ${s.when}` : ""}</p>
        </div>
        <Button kind="ghost" size="sm" onClick={onClose}>收起</Button>
      </div>

      {s.blocked && !enabled && (
        <Notice tone="warn" action={<Button size="sm" onClick={() => openSettings()}>去系统配置</Button>}>
          {s.blocked}，这一项才能启用。
        </Notice>
      )}
      {s.state === "error" && s.error && <Notice tone="bad">{s.error}</Notice>}
      {s.note && <Notice tone="neutral">{s.note}</Notice>}

      <div className="aut-actions">
        {s.toggle && (enabled ? (
          <Button disabled={!!busy} onClick={() => act("toggle", () => enableStep(s.id, false), "已停用")}>停用</Button>
        ) : (
          <Button kind="primary" disabled={!!busy || !!s.blocked}
            onClick={() => act("toggle", () => enableStep(s.id, true), s.writes ? "已启用，先试运行：改动都会停在「待确认」" : "已启用")}>
            {busy === "toggle" ? "启用中…" : "启用"}
          </Button>
        ))}
        {canRun(s) && (
          <Button icon="send" disabled={!!busy}
            onClick={() => act("run", async () => { await runStep(s.id); }, "已开始跑，完成后结果会出现在下面和收件箱里")}>
            {busy === "run" ? "启动中…" : "立即跑一次"}
          </Button>
        )}
        {s.link && <Button kind="ghost" onClick={() => navigate(s.link)}>去看 →</Button>}
        {msg && <span className={"aut-msg " + (msg.ok ? "ok" : "err")}>{msg.text}</span>}
      </div>

      {showMode && (
        <div className="aut-mode">
          <Segmented<"trial" | "normal"> value={s.mode || "trial"}
            onChange={(m) => void act("mode", () => setStepMode(s.id, m), m === "normal" ? "已升到正常" : "已回到试运行")}
            options={[{ value: "trial", label: "试运行" }, { value: "normal", label: "正常" }]} />
          <span>
            {s.mode === "normal"
              ? "正常：改动过完护栏和复核后自动确认（仍受领星执行档位约束）。"
              : "试运行：改动都停在「待确认」，你点了才执行。跑一段时间没问题再升到正常。"}
          </span>
        </div>
      )}

      {s.pending_items && s.pending_items.length > 0 && (
        <div className="aut-sub">
          <div className="aut-sub-hd">等你处理（{s.pending_items.length}）</div>
          <ul className="aut-list">
            {s.pending_items.map((p, i) => (
              <li key={i}><Link to={p.link}>{p.title}</Link><span>{hhmm(p.at)}</span></li>
            ))}
          </ul>
        </div>
      )}

      {s.prompt && (
        <div className="aut-sub">
          <div className="aut-sub-hd">让 Agent 做什么</div>
          <div className="aut-prompt">{s.prompt}</div>
        </div>
      )}

      <div className="aut-sub">
        <div className="aut-sub-hd">最近运行</div>
        {s.runs.length === 0 ? <div className="aut-empty">还没有运行记录。</div> : (
          <ul className="aut-runs">
            {s.runs.map((r, i) => (
              <li key={i} className={openRun === i ? "open" : ""}>
                <button type="button" onClick={() => setOpenRun(openRun === i ? -1 : i)}>
                  <Pill tone={r.status === "done" ? "good" : r.status === "error" ? "bad" : "warn"} dot>
                    {r.status === "done" ? "完成" : r.status === "error" ? "失败" : "在跑"}
                  </Pill>
                  <span className="aut-run-time dsx-num">{hhmm(r.at)}</span>
                  <span className="aut-run-sum">{(r.summary || "").replace(/[#*>`]/g, "").slice(0, 90)}</span>
                </button>
                {openRun === i && <div className="aut-run-body">{r.summary || "（无输出）"}</div>}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
