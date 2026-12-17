/**
 * 进了 Bot 中控台，整条侧边栏换成这一套：回工作台 / 新工作单 / 总览，
 * 工作单按「需要你 / 在跑 / 待确认 / 完成」分组（每行：进度环 + 标题 + 此刻在做的那一步），Bot 名册（分身缩进挂在引擎下）。
 *
 * 通过 layouts/sidebarSlots 挂上去：MainLayout 不认识这个页面，只按路径前缀从登记表里取。
 * 外观沿用主侧栏的 .ni 导航项，换侧栏不换手感。
 */
import { useMemo } from "react";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import Icon from "../../components/Icon";
import { lastWorkbenchPath, type SidebarSlotProps } from "../../lib/sidebarSlot";
import BotMark from "./BotMark";
import Ring from "./Ring";
import { MISSION_STATUS, isActive } from "./labels";
import { botState, rosterTree } from "./rosterOrder";
import { useBotsOverview } from "./useBots";
import type { MissionSummary } from "../../api/bots";

const GROUPS = ["需要你", "在跑", "待确认", "完成"];

/** 侧栏里工作单的排法：等你的 → 在跑的 → 待确认 → 其余（各自按更新时间） */
function rank(m: MissionSummary): number {
  if (m.needs > 0 || m.status === "needs_you") return 0;
  if (isActive(m.status)) return 1;
  if (m.status === "draft" || m.status === "paused") return 2;
  return 3;
}

export default function BotSidebar({ collapsed, onNavigate }: SidebarSlotProps) {
  const { missions, roster } = useBotsOverview(6000);
  const nav = useNavigate();
  const loc = useLocation();
  const list = useMemo(
    () => [...(missions || [])].sort((a, b) => rank(a) - rank(b) || b.updated_at - a.updated_at).slice(0, 30),
    [missions],
  );
  const curId = /^\/bots\/([^/?]+)/.exec(loc.pathname)?.[1] || "";

  return (
    <div className="bxs">
      <div className="sb-nav-top">
        <button type="button" className="ni bxs-back" title={collapsed ? "回工作台" : undefined}
          onClick={() => { nav(lastWorkbenchPath()); onNavigate(); }}>
          <i className="ic"><Icon name="arrow-left" /></i>
          <span className="ni-label">回工作台</span>
        </button>
        <button type="button" className="ni ni-action" title={collapsed ? "新工作单" : undefined}
          onClick={() => { nav("/bots?new=1"); onNavigate(); }}>
          <i className="ic"><Icon name="new-task" /></i>
          <span className="ni-label">新工作单</span>
        </button>
      </div>
      <div className="sb-nav-scroll scroll-thin">
        <NavLink to="/bots" end className={({ isActive: a }) => "ni" + (a ? " active" : "")}
          title={collapsed ? "中控台总览" : undefined} onClick={onNavigate}>
          <i className="ic"><Icon name="bots" /></i>
          <span className="ni-label">中控台总览</span>
        </NavLink>

        {missions && list.length === 0 && !collapsed && <div className="bxs-empty">还没有工作单</div>}
        {list.map((m, i) => {
          const st = MISSION_STATUS[m.status];
          const p = m.progress;
          const done = (p.done || 0) + (p.skipped || 0) + (p.failed || 0);
          const g = rank(m);
          const head = i === 0 || rank(list[i - 1]) !== g;
          const tone = g === 0 ? "warn" : m.status === "failed" ? "bad" : "";
          return (
            <div key={m.id} className="bxs-grp">
              {head && !collapsed && <div className="bxs-sec">{GROUPS[g]}<em>{list.filter((x) => rank(x) === g).length}</em></div>}
              <NavLink to={`/bots/${m.id}`} onClick={onNavigate}
                className={"ni bxs-mission" + (curId === m.id ? " active" : "") + (tone ? " " + tone : "")}
                title={collapsed ? `${m.title} · ${st.label}` : m.goal}>
                <i className="ic bxs-ring" aria-hidden><Ring done={done} total={p.total} size={16} tone={tone || ""} /></i>
                <span className="ni-label bxs-m-text">
                  <span className="bxs-m-title">{m.title}</span>
                  {!collapsed && m.now && <code className="bxs-m-now">{m.now}</code>}
                </span>
                {!collapsed && (m.needs > 0
                  ? <span className="ni-badge bxs-need" aria-label={`${m.needs} 件等你`}>{m.needs}</span>
                  : p.total > 0 && <span className="bxs-prog">{done}/{p.total}</span>)}
              </NavLink>
            </div>
          );
        })}

        {!collapsed && <div className="bxs-sec">Bot 名册</div>}
        {rosterTree(roster || []).map(({ bot: b, depth }) => {
          const state = botState(b);
          const text = state === "off" ? "已停用" : state === "bad" ? (b.problem || "用不了") : state === "busy" ? (b.doing[0]?.step || `在做 ${b.busy} 张`) : "空闲";
          return (
            <div key={b.id} className={"ni bxs-bot " + state + (depth ? " sub" : "")}
              title={`${b.label} · ${text}${b.role ? `\n角色：${b.role}` : ""}${b.persona ? `\n分身，跑在 ${b.persona.engine_label}` : ""}`}>
              <i className="ic bxs-bot-mark" aria-hidden>
                <BotMark bot={b} id={b.id} size={18} />
                <span className={"bxs-bot-dot " + state} />
              </i>
              <span className="ni-label">{b.label}</span>
              {!collapsed && <span className="bxs-state">{text}</span>}
            </div>
          );
        })}
        {!collapsed && list.some((m) => m.status === "running") && (
          <div className="bxs-foot">工作单在服务器上跑，关掉页面也不会停</div>
        )}
      </div>
    </div>
  );
}
