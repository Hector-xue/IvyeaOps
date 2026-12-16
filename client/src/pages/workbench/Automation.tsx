/**
 * 自动化：左边一张卡片列着各环节（各自的结论 + 最近几次的小走势）；右边默认是「总览」，
 * 选了环节就是它的结论 / 走势 / 问题追踪 / 运行记录。
 *
 * 原来是一墙卡片，卡片上只有「完成 1 · 待人工 0」，结论要点开、再点开、还只有前 300 字；后来改成
 * 左清单右报告，但只看得到每个环节最近一次。2026-12-15 加了跨多次运行的那一层（ADR-0077）。
 */
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { lazyRetry } from "../../lib/lazyRetry";
import { Link, useSearchParams } from "react-router-dom";
import { getAutomation, type AutoOverview, type AutoStep } from "../../api/automation";
import { Button, Card, EmptyState, MetaItem, Notice, PageHeader, Skeleton } from "../../components/ds";
import Icon from "../../components/Icon";
import { ToastProvider } from "../../components/toast";
import { errText } from "../../lib/errText";
import { useAuth } from "../../App";
import StepPane, { ago } from "./automation/StepPane";
import Overview from "./automation/Overview";
import RunBars from "./automation/RunBars";

const Schedules = lazyRetry(() => import("./Schedules"));

const ON = (s: AutoStep) => s.state !== "off" && s.state !== "stopped";

/** 清单里那一行说什么：在跑说进度；跑过说结论；没启用说它是干什么的。 */
function line(s: AutoStep): string {
  if (s.running) return s.progress || "正在跑";
  if (s.blocked && !ON(s)) return s.blocked;
  if (s.last?.headline) return s.last.headline;
  return s.desc;
}

function Row({ s, on, onClick }: { s: AutoStep; on: boolean; onClick: () => void }) {
  const v = s.last?.verdict;
  const mark = s.running ? "run" : v || (ON(s) ? "idle" : "off");
  const said = !s.running && !!s.last?.headline;
  return (
    <button type="button" className={"auto-row" + (on ? " on" : "") + (ON(s) ? "" : " is-off")} aria-current={on} onClick={onClick}>
      <i className={"auto-dot is-" + mark} />
      <span className="auto-row-main">
        <span className="auto-row-hd">
          <b>{s.name}</b>
          <em>{said && !s.last?.live ? ago(s.last!.at) : ON(s) ? s.when : s.state === "stopped" ? "已停用" : ""}</em>
        </span>
        <span className={"auto-row-line" + (said ? " said" : "") + (v === "error" && !s.running ? " bad" : "")}>{line(s)}</span>
      </span>
      <span className="auto-row-end">
        {v === "act" && !s.running && !!s.last?.count && <span className="auto-n">{s.last.new || s.last.count}</span>}
        {(s.trend?.length || 0) >= 2 && <RunBars points={s.trend!} height={14} bar={3} />}
      </span>
    </button>
  );
}

function AutomationInner() {
  const { role } = useAuth();
  const isAdmin = role === "admin";
  const [data, setData] = useState<AutoOverview | null>(null);
  const [err, setErr] = useState("");
  const [params, setParams] = useSearchParams();
  const want = params.get("step") || "";
  const writing = params.get("new") === "1";
  /** 手机上清单和右边二选一：点了「总览」也算选了 */
  const home = params.get("home") === "1";
  const [refreshKey, setRefreshKey] = useState(0);

  const load = useCallback(async (force = false) => {
    try {
      const d = await getAutomation(force);
      setData(d); setErr("");
      if (force) setRefreshKey((k) => k + 1);
    } catch (e) { setErr(errText(e, "读不到自动化状态")); }
  }, []);

  const busy = !!data?.header.running_count;
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const t = window.setInterval(() => { if (document.visibilityState === "visible") void load(busy); }, busy ? 4000 : 30000);
    return () => window.clearInterval(t);
  }, [load, busy]);

  const set = (next: Record<string, string>) => {
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries(next)) if (v) p.set(k, v);
    setParams(p, { replace: true });
  };

  const lanes = useMemo(() => {
    const by: Record<string, AutoStep[]> = {};
    for (const s of data?.steps || []) (by[s.lane] ||= []).push(s);
    return by;
  }, [data]);

  if (!data) {
    return (
      <div className="auto dsx-enter">
        <PageHeader title="自动化" />
        {err ? <Notice tone="bad" action={<Button size="sm" onClick={() => void load()}>重试</Button>}>{err}</Notice> : <Card><Skeleton rows={6} height={20} /></Card>}
      </div>
    );
  }

  const h = data.header;
  const cur = want ? data.steps.find((s) => s.id === want) : undefined;
  const templateNames = data.steps.filter((s) => s.kind === "schedule").map((s) => s.name);
  const waiting = h.pending_by?.mail && !h.pending_by?.approvals && !h.pending_by?.tickets ? "/inbox" : h.pending_by?.tickets && !h.pending_by?.approvals ? "/store?tab=tickets" : "/approvals";

  return (
    <div className={"auto dsx-enter" + (want || writing || home ? " has-pick" : "")}>
      <PageHeader title="自动化"
        meta={<>
          <MetaItem>启用 {h.enabled} 项</MetaItem>
          {h.act > 0 && <MetaItem tone="warn">{h.act} 项有事要处理</MetaItem>}
          {h.running_count > 0 && <MetaItem tone="good">{h.running_count} 项正在跑</MetaItem>}
          {h.pending > 0 && <MetaItem><Link to={waiting}>等你点头 {h.pending}</Link></MetaItem>}
        </>}
        actions={<Button icon="plus" onClick={() => set({ new: "1" })}>自己写一个</Button>} />
      {err && <Notice tone="warn">{err}</Notice>}

      <div className="auto-split">
        <nav className="auto-list" aria-label="环节">
          <button type="button" className={"auto-row auto-home" + (!writing && !cur ? " on" : "")} aria-current={!writing && !cur}
                  onClick={() => set({ step: "" , home: "1" })}>
            <Icon name="gauge" size={16} />
            <span className="auto-row-main">
              <span className="auto-row-hd"><b>总览</b></span>
              <span className="auto-row-line said">{h.act ? `${h.act} 项有事要处理` : "要处理的、接下来什么时候跑、跑得稳不稳"}</span>
            </span>
          </button>
          {data.lanes.map((l) => {
            const rows = lanes[l.id] || [];
            if (!rows.length) return null;
            return (
              <section key={l.id}>
                <h3>{l.name}</h3>
                {rows.map((s) => <Row key={s.id} s={s} on={!writing && cur?.id === s.id} onClick={() => set({ step: s.id })} />)}
              </section>
            );
          })}
        </nav>
        <div className="auto-detail">
          {writing ? (
            <div className="auto-pane">
              <header className="auto-pane-hd">
                <button type="button" className="auto-back" onClick={() => set({})} aria-label="返回清单"><Icon name="chev-down" size={16} /></button>
                <div className="auto-pane-t"><h2>自己写的任务</h2><p>用一句话说要 Agent 定时做什么，到点它自己跑，结论出现在左边。</p></div>
              </header>
              <Suspense fallback={<Skeleton rows={4} />}>
                <Schedules exclude={templateNames} onChanged={() => void load(true)} />
              </Suspense>
            </div>
          ) : cur ? (
            <StepPane key={cur.id} base={cur} isAdmin={isAdmin} reload={() => load(true)} onBack={() => set({})} />
          ) : want ? <EmptyState title="没有这个环节" desc="它可能已经被删掉了。" />
            : <Overview open={(id) => set({ step: id })} refreshKey={refreshKey} onBack={() => set({})} />}
        </div>
      </div>
    </div>
  );
}

export default function Automation() {
  return <ToastProvider><AutomationInner /></ToastProvider>;
}
