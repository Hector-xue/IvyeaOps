/**
 * 自动化：左边一列环节、直接写着各自的结论；右边是选中那个的完整报告。
 *
 * 原来是一墙卡片，卡片上只有「完成 1 · 待人工 0」，结论要点开、再点开、还只有前 300 字。
 * 现在打开就看得到每个环节这次说了什么，默认选中最该看的那个。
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
      {v === "act" && !s.running && !!s.last?.count && <span className="auto-n">{s.last.new || s.last.count}</span>}
    </button>
  );
}

function pick(steps: AutoStep[]): string {
  const rank = (s: AutoStep) => (s.running && s.lane !== "sync" ? 0 : s.last?.verdict === "act" ? 1 : s.state === "error" ? 2 : s.last ? 3 : ON(s) ? 4 : s.blocked ? 9 : 6);
  return [...steps].sort((a, b) => rank(a) - rank(b) || (b.last?.at || 0) - (a.last?.at || 0))[0]?.id || "";
}

function AutomationInner() {
  const { role } = useAuth();
  const isAdmin = role === "admin";
  const [data, setData] = useState<AutoOverview | null>(null);
  const [err, setErr] = useState("");
  const [params, setParams] = useSearchParams();
  const want = params.get("step") || "";
  const writing = params.get("new") === "1";
  const [auto, setAuto] = useState("");

  const load = useCallback(async (force = false) => {
    try {
      const d = await getAutomation(force);
      setData(d); setErr("");
      setAuto((x) => x || pick(d.steps));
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
  const cur = data.steps.find((s) => s.id === (want || auto));
  const templateNames = data.steps.filter((s) => s.kind === "schedule").map((s) => s.name);
  const waiting = h.pending_by?.mail && !h.pending_by?.approvals && !h.pending_by?.tickets ? "/inbox" : h.pending_by?.tickets && !h.pending_by?.approvals ? "/store?tab=tickets" : "/approvals";

  return (
    <div className={"auto dsx-enter" + (want || writing ? " has-pick" : "")}>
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
          ) : <EmptyState title="选一个环节" />}
        </div>
      </div>
    </div>
  );
}

export default function Automation() {
  return <ToastProvider><AutomationInner /></ToastProvider>;
}
