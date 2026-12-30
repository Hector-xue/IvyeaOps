/**
 * 进了 Bot 中控台，整条侧边栏换成这一套：回工作台 / 新工作单 / 总览，
 * 工作单按「需要你 / 在跑 / 待确认 / 完成」分组（每行：进度环 + 标题 + 此刻在做的那一步）。
 *
 * 以前下面还有一份「Bot 名册」（名字 + 空闲 / 在做哪步），和总览右栏「此刻」是同一份数据的缩略版，
 * 而且只能看不能点：删了，侧栏只管在工作单之间跳。各家 Bot 在干什么看总览的「此刻」。
 *
 * 通过 layouts/sidebarSlots 挂上去：MainLayout 不认识这个页面，只按路径前缀从登记表里取。
 * 外观沿用主侧栏的 .ni 导航项，换侧栏不换手感。
 */
import { useMemo, useState } from "react";
import { ChevronDown, Search, X } from "lucide-react";
import { active, attention, matches } from "./studioModel";
import "./bot-sidebar.css";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import Icon from "../../components/Icon";
import { lastWorkbenchPath, type SidebarSlotProps } from "../../lib/sidebarSlot";
import Ring from "./Ring";
import { summaryStatus } from "./labels";
import { useBotsOverview } from "./useBots";
import type { MissionSummary } from "../../api/bots";

const GROUPS = ["需要你", "进行中", "对话", "待确认 / 暂停", "已结束"];

/** 侧栏里工作单的排法：等你的 → 在跑的 → 待确认 → 其余（各自按更新时间） */
function rank(m: MissionSummary): number {
  if (attention(m)) return 0;
  if (active(m)) return 1;
  if (m.manager_discussion) return 2;
  if (m.status === "draft" || m.status === "paused") return 3;
  return 4;
}

export default function BotSidebar({ collapsed, onNavigate }: SidebarSlotProps) {
  const { missions, err, reload } = useBotsOverview(6000);
  const nav = useNavigate();
  const loc = useLocation();
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(30);
  const query = collapsed ? "" : search.trim();
  const curId = /^\/bots\/([^/?]+)/.exec(loc.pathname)?.[1] || "";
  const results = useMemo(() => (missions || []).filter(m => !query || matches(m, query))
    .sort((a, b) => rank(a) - rank(b) || b.updated_at - a.updated_at), [missions, query]);
  const current = missions?.find(m => m.id === curId);
  const page = results.slice(0, limit);
  const pinned = current && !page.includes(current);
  const list = pinned && current ? [current, ...page] : page;
  const counts = GROUPS.map((_, i) => results.filter(m => rank(m) === i).length);
  const change = (text: string) => { setSearch(text); setLimit(30); };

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
        {!collapsed && <label className="bxs-search">
          <Search size={14} aria-hidden/>
          <input type="text" inputMode="search" value={search} aria-label="搜索工作单" placeholder="搜索工作单、仓库或编号"
            onChange={e => change(e.target.value)} onKeyDown={e => {
              if (e.nativeEvent.isComposing) return;
              if (e.key === "Escape" && search) { e.stopPropagation(); change(""); }
              if (e.key === "Enter" && query && results[0]) {
                e.preventDefault();
                nav("/bots/" + results[0].id);
                onNavigate();
              }
            }}/>
          {search && <button type="button" onClick={() => change("")} aria-label="清空搜索"><X size={14}/></button>}
        </label>}
      </div>
      <div className="sb-nav-scroll scroll-thin">
        <NavLink to="/bots" end className={({ isActive: a }) => "ni" + (a ? " active" : "")}
          title={collapsed ? "工作台总览" : undefined} onClick={onNavigate}>
          <i className="ic"><Icon name="bots" /></i>
          <span className="ni-label">工作台总览</span>
        </NavLink>

        {err && !collapsed && <div className="bxs-empty">{missions ? "更新失败，保留上次结果" : "读取失败"}
          <button type="button" className="bxs-retry" onClick={() => void reload()}>重试</button>
        </div>}
        {query && missions && <div className="bxs-search-count" role="status">
          {results.length ? "找到 " + results.length + " 个工作单" : "没有匹配的工作单"}
        </div>}
        {missions && !query && list.length === 0 && !collapsed && <div className="bxs-empty">还没有工作单</div>}
        {list.map((m, i) => {
          const st = summaryStatus(m);
          const p = m.progress;
          const done = p.done || 0;
          const detail = [p.failed && p.failed + " 项失败", p.skipped && p.skipped + " 项跳过"].filter(Boolean).join(" · ");
          const g = rank(m);
          const keep = pinned && i === 0;
          const head = i === 0 || (pinned && i === 1) || rank(list[i - 1]) !== g;
          const tone = (p.failed || m.status === "failed") ? "bad" : g === 0 ? "warn" : "";
          return (
            <div key={m.id} className="bxs-grp">
              {head && !collapsed && <div className="bxs-sec">{keep ? "当前工作单" : <>{GROUPS[g]}<em>{counts[g]}</em></>}</div>}
              <NavLink to={`/bots/${m.id}`} onClick={onNavigate}
                className={"ni bxs-mission" + (curId === m.id ? " active" : "") + (tone ? " " + tone : "")}
                title={[collapsed ? m.title : m.goal, m.workspace, m.id, st.label, detail].filter(Boolean).join(" · ")}>
                <i className="ic bxs-ring" aria-hidden><Ring done={done} total={p.total} size={16} tone={tone || ""} /></i>
                <span className="ni-label bxs-m-text">
                  <span className="bxs-m-title">{m.title}</span>
                  {!collapsed && (m.now || detail || m.workspace) && <code className="bxs-m-now">{m.now || detail || m.workspace}</code>}
                </span>
                {!collapsed && (m.needs > 0
                  ? <span className="ni-badge bxs-need" aria-label={`${m.needs} 件等你`}>{m.needs}</span>
                  : p.total > 0 && <span className="bxs-prog" aria-label={"完成 " + done + "/" + p.total}>{done}/{p.total}</span>)}
              </NavLink>
            </div>
          );
        })}

        {results.length > limit && <button type="button" className="bxs-more" title="显示更多工作单" aria-label="显示更多工作单"
          onClick={() => setLimit(previous => previous + 30)}>
          <ChevronDown size={15}/>{!collapsed && <>显示更多 · 还有 {results.length - limit} 个</>}
        </button>}
        {!collapsed && list.some((m) => m.status === "running") && (
          <div className="bxs-foot">工作单在服务器上跑，关掉页面也不会停</div>
        )}
      </div>
    </div>
  );
}
