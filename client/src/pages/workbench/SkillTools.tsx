import { Card, EmptyState, Segmented, Select as DsSelect } from "../../components/ds";
import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import {
  listTools, runTool, pinTool, listRuns, getRun, deleteRun, repairTool, enrichTool,
  type SkillToolMeta, type SkillInput, type SseEvent, type SkillRunSummary, type RepairResult,
} from "../../api/skillTools";
import SheetSelect from "../../components/SheetSelect";
import { deleteSkill, updateSkill } from "../../api/skill";
import { useConfirm } from "../../components/ConfirmDialog";
import { errText } from "../../lib/errText";
import { saveText } from "../../lib/saveBlob";
import Icon from "../../components/Icon";
import { revealTop, scrollParent } from "../../lib/scrollParent";

// ── Design tokens re-used below ──────────────────────────────────────────────
const S = {
  // accent border on left edge of headings
  // 区块标题不再带彩色竖条（界面规范 v2：颜色只表达状态）。键留着，老引用不用改。
  accentBar: {} as React.CSSProperties,
  // thin section divider
  divider: { height: 1, background: "var(--b)", margin: "12px 0" } as React.CSSProperties,
  // section label (like .sl in CSS but without extra top margin here)
  sectionLabel: { fontSize: "var(--fs-9)", color: "var(--t3)", letterSpacing: ".10em", textTransform: "uppercase" as const, marginBottom: 6 },
};

// ── Kind badge (uses the existing .tag colour variants) ──────────────────────
const KIND_META: Record<string, { label: string; cls: string }> = {
  report:    { label: "报告",  cls: "tg"    },   // green
  transform: { label: "转换",  cls: "tb-tag" },   // blue
  lookup:    { label: "查询",  cls: "tc"    },   // cyan
  workflow:  { label: "流程",  cls: "ta"    },   // amber
};
const RUNTIME_META: Record<string, { label: string; cls: string }> = {
  mcp:       { label: "需数据", cls: "tr"    },   // red/warn
  "llm-only":{ label: "纯AI",  cls: "tp"    },   // purple
};

// 有声明式参数表单的是「参数化工具」；其余（文档型 skill）由 Agent 按文档执行。
function isParamTool(t: SkillToolMeta): boolean {
  return t.has_execution && (t.inputs.length > 0 || !!t.kind);
}

function KindBadge({ tool }: { tool: SkillToolMeta }) {
  const km = tool.kind ? KIND_META[tool.kind] : null;
  const rm = tool.runtime ? RUNTIME_META[tool.runtime] : null;
  const agent = !km && !rm && !isParamTool(tool);
  if (!km && !rm && !agent) return null;
  return (
    <span className="skx-badges">
      {km && <span className="dsx-pill">{km.label}</span>}
      {rm && <span className="dsx-pill">{rm.label}</span>}
      {agent && <span className="dsx-pill brand">Agent</span>}
    </span>
  );
}

// ── Small icon box (like .agent-ico) ─────────────────────────────────────────
function IconBox({ children, size = 28 }: { children: React.ReactNode; size?: number }) {
  return (
    <span style={{
      width: size, height: size, borderRadius: 4, flexShrink: 0,
      display: "flex", alignItems: "center", justifyContent: "center",
      fontSize: size * 0.55,
      background: "color-mix(in srgb, var(--acc) 10%, transparent)",
      border: "1px solid color-mix(in srgb, var(--acc) 22%, transparent)",
    }}>
      {children}
    </span>
  );
}

const SCOPE_KEY = "ivyea-ops.skill-tools.scope";

/** 跟运营有关的技能：亚马逊分类、用户自己建的（custom）、固定到侧栏的。 */
const OPS_CATEGORIES = new Set(["amazon", "custom", "ecommerce", "marketing"]);
function isOpsSkill(t: SkillToolMeta): boolean {
  if (t.pinned) return true;
  const cat = (t.category || "").toLowerCase();
  const top = cat.split("/")[0];
  if (OPS_CATEGORIES.has(top)) return true;
  return /amazon|listing|asin|亚马逊|广告|选品|运营/i.test(`${t.name} ${t.description_zh || ""}`);
}

/** 分类名是目录名（英文、连字符）；常见的给个中文，认不出来的原样显示。 */
const CAT_ZH: Record<string, string> = {
  amazon: "亚马逊", custom: "自建", creative: "创意", "software-development": "软件开发",
  productivity: "效率", media: "媒体", devops: "运维", mlops: "机器学习", research: "研究",
  "autonomous-ai-agents": "智能体", gaming: "游戏", github: "GitHub", "social-media": "社交媒体",
  "data-science": "数据科学", email: "邮件", mcp: "MCP", "note-taking": "笔记", "red-teaming": "安全测试",
};
function catLabel(cat: string): string {
  const [top, ...rest] = cat.split("/");
  const zh = CAT_ZH[top];
  return zh ? [zh, ...rest].join(" / ") : cat;
}

// ── List page ─────────────────────────────────────────────────────────────────
export default function SkillTools({ embedded }: { embedded?: boolean } = {}) {
  const [tools, setTools]       = useState<SkillToolMeta[]>([]);
  const [categories, setCategories] = useState<Record<string, number>>({});
  const [filterCat, setFilterCat]   = useState<string>("");
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch]         = useState("");
  const [loading, setLoading]       = useState(true);
  const [activeTool, setActiveTool] = useState<SkillToolMeta | null>(null);
  const [collapsedCats, setCollapsedCats] = useState<Record<string, boolean>>({});
  // 默认只看运营相关的。技能库里大半是早年随 Hermes 一起导进来的通用技能（论文写作、
  // arxiv、Teams、Linear、地图…），跟亚马逊运营无关，却占了列表的四分之三。文件一个
  // 不删 —— 只是默认收起来，点「显示全部」随时能看到。
  const [scope, setScopeRaw] = useState<"ops" | "all">(() =>
    localStorage.getItem(SCOPE_KEY) === "all" ? "all" : "ops");
  const setScope = (v: "ops" | "all") => {
    setScopeRaw(v);
    try { localStorage.setItem(SCOPE_KEY, v); } catch { /* 隐私模式：本次有效即可 */ }
  };
  const routerLoc = useLocation();
  const confirm   = useConfirm();

  // 点开一个技能：面板顶端拉到眼前；返回：回到点开前列表滚到的位置（面板比列表短时浏览器自己记不住）。
  const wrapRef = useRef<HTMLDivElement>(null);
  const listScroll = useRef<number | null>(null);
  const openTool = (t: SkillToolMeta) => {
    listScroll.current = scrollParent(wrapRef.current).scrollTop;
    setActiveTool(t);
  };
  useEffect(() => {
    const id = requestAnimationFrame(() => {
      if (activeTool) { revealTop(wrapRef.current); return; }
      if (listScroll.current != null) {
        scrollParent(wrapRef.current).scrollTop = listScroll.current;
        listScroll.current = null;
      }
    });
    return () => cancelAnimationFrame(id);
  }, [activeTool]);

  // Debounce search → each keystroke used to trigger a full backend rescan
  // (list = 90 × SKILL.md read+parse per request).
  useEffect(() => {
    const t = window.setTimeout(() => setSearch(searchInput), 300);
    return () => window.clearTimeout(t);
  }, [searchInput]);

  const [catalogError, setCatalogError] = useState("");
  const catalogRequest = useRef(0);
  const handleDelete = useCallback(async (tool: SkillToolMeta, e?: React.MouseEvent) => {
    e?.stopPropagation();
    const ok = await confirm({
      title: "删除工具",
      message: `确定删除「${tool.description_zh || tool.name.split("/").pop()}」？\n该 Skill 会移入回收站，7 天内可在 Skill 管理中恢复。`,
      confirmText: "删除",
      danger: true,
    });
    if (!ok) return;
    try {
      setCatalogError("");
      // Pinned is part of the skill file. Moving it to trash also removes its sidebar entry.
      const receipt = await deleteSkill(tool.name);
      if (!receipt?.id || receipt.original_name !== tool.name) throw new Error("删除回执不匹配，请核对回收站");
      setTools(cur => cur.filter(t => t.name !== tool.name));
      window.dispatchEvent(new CustomEvent("ivyea-ops:pinned-changed"));
      if (activeTool?.name === tool.name) setActiveTool(null);
      await loadTools();
    } catch (error) { setCatalogError(errText(error, "删除工具失败")); }
  }, [confirm, activeTool, filterCat, search]);

  const loadTools = useCallback(async () => {
    const request = ++catalogRequest.current;
    setLoading(true);
    setCatalogError("");
    try {
      const res = await listTools(filterCat || undefined, search || undefined);
      if (request !== catalogRequest.current) return;
      setTools(res.tools);
      setCategories(res.categories);
      const want = new URLSearchParams(window.location.search).get("tool");
      if (want && !activeTool) {
        const hit = res.tools.find((t) => t.name === want);
        if (hit) setActiveTool(hit);
      }
    } catch (error) {
      if (request === catalogRequest.current) setCatalogError(errText(error, "工具列表刷新失败"));
    }
    setLoading(false);
  }, [filterCat, search]);

  useEffect(() => { loadTools(); }, [loadTools]);

  useEffect(() => {
    const want = new URLSearchParams(routerLoc.search).get("tool");
    if (!want) { setActiveTool(null); return; }
    setTools((cur) => {
      const hit = cur.find((t) => t.name === want);
      if (hit) setActiveTool(hit);
      return cur;
    });
  }, [routerLoc.search]);

  // After 工具化/repair rewrites a skill, refresh the list and the open panel
  // so the new parameter form shows up immediately.
  const refreshActiveTool = useCallback(async () => {
    try {
      const res = await listTools(filterCat || undefined, search || undefined);
      setTools(res.tools);
      setCategories(res.categories);
      setActiveTool((cur) => (cur ? res.tools.find((t) => t.name === cur.name) ?? cur : cur));
    } catch (error) { setCatalogError(errText(error, "已更新，工具列表刷新失败")); }
  }, [filterCat, search]);

  const notice = catalogError && <div role="alert" style={{color: "var(--red)"}}>{catalogError}</div>;
  // ── Active tool: panel view ──
  if (activeTool) {
    return (
      <div ref={wrapRef}>
        {/* Topbar row */}
        <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 14 }}>
          <button className="tbtn" onClick={() => setActiveTool(null)}>← 返回</button>
          <span style={{ fontSize: "var(--fs-10)", color: "var(--t3)", flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            运营商店 / <span style={{ color: "var(--t2)" }}>{activeTool.name.split("/").pop()}</span>
          </span>
          <button
            className="tbtn"
            style={{ color: "var(--red)", borderColor: "rgba(248,113,113,.35)" }}
            onClick={() => handleDelete(activeTool)}
          >
            删除工具
          </button>
        </div>
        {notice}
        <ToolPanel
          key={activeTool.name + ":" + activeTool.inputs.length}
          tool={activeTool}
          onPinChange={updated => {
            setTools(cur => cur.map(t => t.name === updated.name ? updated : t));
            setActiveTool(cur => cur?.name === updated.name ? updated : cur);
          }}
          onToolChanged={refreshActiveTool}
        />
      </div>
    );
  }

  // ── List view ──
  // 参数化工具（有表单，开箱即用）置顶；文档型技能按分类分组，由 Agent 执行。
  // 按分类筛选或搜索时，用户已经在明确找东西了 —— 不再替他收起任何一项。
  const scoped = scope === "all" || filterCat || search ? tools : tools.filter(isOpsSkill);
  const hiddenCount = tools.length - scoped.length;
  const paramTools = scoped.filter(isParamTool);
  const agentSkills = scoped.filter((t) => !isParamTool(t));
  const grouped: Record<string, SkillToolMeta[]> = {};
  for (const t of agentSkills) {
    const cat = t.category || "(未分类)";
    if (!grouped[cat]) grouped[cat] = [];
    grouped[cat].push(t);
  }

  const cats = Object.keys(grouped);
  const allCollapsed = cats.length > 0 && cats.every((c) => collapsedCats[c]);
  const toggleAll = () => setCollapsedCats(allCollapsed ? {} : Object.fromEntries(cats.map((c) => [c, true])));

  return (
    <div ref={wrapRef}>
      {notice}
      {!embedded && <div className="ptitle">运营商店</div>}

      <div className="skx-toolbar">
        <div className="dsx-toolbar-start">
          <Segmented<string> size="sm" value={scope} onChange={(v) => setScope(v as typeof scope)} options={[
            { value: "ops", label: "运营相关" }, { value: "all", label: "全部", count: tools.length },
          ]} />
          {scope === "ops" && hiddenCount > 0 && !filterCat && !search && (
            <span className="ads-asof">另有 {hiddenCount} 个通用技能已收起</span>
          )}
        </div>
        <div className="dsx-toolbar-end">
          <span className="dsx-search">
            <Icon name="search" size={14} />
            <input className="dsx-input" value={searchInput} onChange={(e) => setSearchInput(e.target.value)} placeholder="搜索技能名称或描述" />
          </span>
          <DsSelect<string> value={filterCat} onChange={setFilterCat}
            options={[
              { value: "", label: `全部分类 (${tools.length})` },
              ...Object.entries(categories).map(([cat, count]) => ({ value: cat, label: `${cat} (${count})` })),
            ]} />
        </div>
      </div>

      {loading && (
        <div aria-busy="true" aria-live="polite" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: 10, paddingTop: 6 }}>
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="card" style={{ padding: 12 }}>
              <div className="skeleton line md" />
              <div className="skeleton line lg" />
              <div className="skeleton line sm" />
            </div>
          ))}
        </div>
      )}

      {!catalogError && !loading && scoped.length === 0 && (
        <Card><EmptyState icon="skill" title="还没有技能" desc="在「创建」里用一句话生成一个，会自动出现在这里。" /></Card>
      )}

      {/* ── 参数化工具（有表单，开箱即用）── */}
      {!loading && paramTools.length > 0 && (
        <div className="skx-group">
          <div className="dsx-section-label">填参数就能跑<span className="skx-n">{paramTools.length}</span></div>
          <div className="skx-grid">
            {paramTools.map((t) => (
              <ToolCard key={t.name} tool={t} onOpen={() => openTool(t)} onDelete={(e) => handleDelete(t, e)} />
            ))}
          </div>
        </div>
      )}

      {/* ── Agent 技能（文档型，描述任务交给 Agent 执行）── */}
      {!loading && agentSkills.length > 0 && (
        <div className="skx-groups-title">
          说需求让 Agent 执行
          {cats.length > 1 && (
            <button type="button" className="dsx-btn sm ghost skx-fold-all" onClick={toggleAll} aria-pressed={allCollapsed}>
              <Icon name={allCollapsed ? "chev-down" : "chev-up"} size={13} />{allCollapsed ? "全部展开" : "全部收起"}
            </button>
          )}
        </div>
      )}
      {!loading && Object.entries(grouped).map(([cat, items]) => {
        const collapsed = !!collapsedCats[cat];
        return (
          <div key={cat} className="skx-group">
            <button className="skx-cat" onClick={() => setCollapsedCats((m) => ({ ...m, [cat]: !m[cat] }))} aria-expanded={!collapsed}>
              <Icon name={collapsed ? "chev-down" : "chev-up"} size={13} />
              <span>{catLabel(cat)}</span>
              <span className="skx-n">{items.length}</span>
            </button>

            {!collapsed && (
              <div className="skx-grid">
                {items.map((t) => (
                  <ToolCard key={t.name} tool={t} onOpen={() => openTool(t)} onDelete={(e) => handleDelete(t, e)} />
                ))}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

// ── Tool card ─────────────────────────────────────────────────────────────────
function ToolCard({ tool: t, onOpen, onDelete }: {
  tool: SkillToolMeta;
  onOpen: () => void;
  onDelete: (e: React.MouseEvent) => void;
}) {
  return (
    <div className="skx-card" role="button" tabIndex={0} onClick={onOpen}
         onKeyDown={(e) => { if (e.key === "Enter") onOpen(); }}>
      <div className="skx-hd">
        <i className="capx-ic"><Icon name={isParamTool(t) ? "tool-shell" : "skill"} size={15} /></i>
        <div className="skx-titles">
          <div className="skx-name">
            {t.pinned && <span className="skx-pin" title="已固定到侧边栏">★</span>}
            {t.name.split("/").pop()}
          </div>
          <KindBadge tool={t} />
        </div>
        <button className="ac-icon skx-del" title="删除工具" aria-label="删除工具" onClick={onDelete}>
          <Icon name="close" size={14} />
        </button>
      </div>
      <div className="skx-desc">{t.description_zh || t.description || "—"}</div>
      <div className="skx-foot">
        <span>{t.inputs.length > 0 ? `${t.inputs.length} 个参数` : "说需求就能跑"}</span>
        <span className="skx-go">打开 <Icon name="chev-down" size={12} /></span>
      </div>
    </div>
  );
}

// ── Tool execution panel ──────────────────────────────────────────────────────
function ToolPanel({ tool, onPinChange, onToolChanged }: { tool: SkillToolMeta; onPinChange: (tool: SkillToolMeta) => void; onToolChanged?: () => Promise<void> | void }) {
  const [params, setParams] = useState<Record<string, string>>(() => {
    const init: Record<string, string> = {};
    for (const inp of tool.inputs) init[inp.name] = inp.default || "";
    return init;
  });
  // 文档型技能的通用任务输入（无声明式参数表单时显示）。
  const [task, setTask] = useState("");
  const needsTask = tool.inputs.length === 0 && !tool.has_execution;
  const [loading, setLoading]   = useState(false);
  const [error, setError]       = useState("");
  const [output, setOutput]     = useState("");
  const [provider, setProvider] = useState("");
  const abortRef = useRef<AbortController | null>(null);

  const [runs, setRuns]               = useState<SkillRunSummary[]>([]);
  const [showHistory, setShowHistory] = useState(false);
  const [repair, setRepair]           = useState<RepairResult | null>(null);
  const [repairing, setRepairing]     = useState(false);
  const [applying, setApplying]       = useState(false);
  const [enrich, setEnrich]           = useState<RepairResult | null>(null);
  const [enriching, setEnriching]     = useState(false);
  const [applyingEnrich, setApplyingEnrich] = useState(false);
  const pinned = !!tool.pinned;
  const [pinning, setPinning]         = useState(false);

  const [historyError, setHistoryError] = useState("");
  const [actionError, setActionError] = useState("");
  const [incomplete, setIncomplete] = useState("");
  const historyRequest = useRef(0);
  const viewRequest = useRef(0);
  const loadHistory = useCallback(async () => {
    const request = ++historyRequest.current;
    try {
      const next = await listRuns(tool.name);
      if (historyRequest.current !== request) return;
      setRuns(next);
      setHistoryError("");
    } catch (error) {
      if (historyRequest.current === request) setHistoryError(errText(error, "历史刷新失败"));
    }
  }, [tool.name]);
  useEffect(() => { loadHistory(); }, [loadHistory]);

  const setParam = (name: string, v: string) =>
    setParams((prev) => ({ ...prev, [name]: v }));

  const sample    = tool.sample_params || {};
  const hasSample = Object.keys(sample).length > 0;
  const fillSample = () =>
    setParams((prev) => {
      const next = { ...prev };
      for (const [k, v] of Object.entries(sample)) next[k] = String(v ?? "");
      return next;
    });

  const toBase64 = (file: File): Promise<string> =>
    new Promise((res, rej) => {
      const r = new FileReader();
      r.onload = () => res(r.result as string);
      r.onerror = rej;
      r.readAsDataURL(file);
    });

  const renderControl = (inp: SkillInput) => {
    const val = params[inp.name] || "";
    const set = (v: string) => setParam(inp.name, v);

    if (inp.type === "file") return (
      <div>
        <label style={{
          display: "flex", alignItems: "center", gap: 8, cursor: "pointer",
          padding: "7px 10px", background: "var(--bg2)", border: "1px solid var(--b)",
          borderRadius: "var(--r)", fontSize: "var(--fs-11)", color: "var(--t2)", transition: "border-color .1s",
        }}
          onMouseEnter={(e) => (e.currentTarget.style.borderColor = "var(--b2)")}
          onMouseLeave={(e) => (e.currentTarget.style.borderColor = "var(--b)")}
        >
          <span style={{ fontSize: "var(--fs-14)" }}>📎</span>
          <span>{val ? "已选择图片 ✓" : (inp.placeholder || "点击选择图片…")}</span>
          <input type="file" accept="image/*,application/pdf" style={{ display: "none" }}
            onChange={async (e) => {
              const file = e.target.files?.[0];
              if (!file) return;
              e.target.value = "";
              try { set(await toBase64(file)); } catch { set(""); setActionError("文件读取失败，请重新选择"); }
            }} />
        </label>
        {val && (
          <div style={{ display: "flex", gap: 8, marginTop: 4, alignItems: "center" }}>
            {val.startsWith("data:image/") && (
              <img src={val} alt="" style={{ height: 48, borderRadius: 3, border: "1px solid var(--b)", objectFit: "cover" }} />
            )}
            <button className="tbtn" style={{ fontSize: "var(--fs-9)" }} onClick={() => set("")}>移除</button>
          </div>
        )}
      </div>
    );

    if (inp.type === "select" && inp.options?.length) return (
      <SheetSelect className="inp" value={val} onChange={set} title={inp.label || "请选择"}
        options={[
          { value: "", label: inp.placeholder || "请选择…" },
          ...inp.options.map((o) => ({ value: o, label: o })),
        ]} />
    );
    if (inp.type === "textarea") return (
      <textarea className="inp" rows={3} value={val} onChange={(e) => set(e.target.value)}
        placeholder={inp.placeholder} style={{ resize: "vertical", fontFamily: "inherit" }} />
    );
    if (inp.type === "boolean") return (
      <label style={{ fontSize: "var(--fs-11)", color: "var(--t2)", display: "flex", alignItems: "center", gap: 7, cursor: "pointer" }}>
        <input type="checkbox" checked={val === "true"} onChange={(e) => set(e.target.checked ? "true" : "false")} /> 是
      </label>
    );
    if (inp.type === "number") return (
      <input type="number" className="inp" value={val} onChange={(e) => set(e.target.value)} placeholder={inp.placeholder} />
    );
    if (inp.type === "date") return (
      <input type="date" className="inp" value={val} onChange={(e) => set(e.target.value)} />
    );
    return <input className="inp" value={val} onChange={(e) => set(e.target.value)} placeholder={inp.placeholder || inp.label} />;
  };

  const run = useCallback(async (override?: Record<string, string>) => {
    if (abortRef.current) return;
    viewRequest.current++;
    let effective = override || params;
    if (override) setParams(override);
    for (const inp of tool.inputs) {
      if (inp.required && !effective[inp.name]?.trim()) {
        setError(`请填写必填参数：${inp.label}`);
        return;
      }
    }
    if (!override && tool.inputs.length === 0) {
      if (needsTask && !task.trim()) {
        setError("请先描述你的任务，Agent 会按该技能的文档执行");
        return;
      }
      if (task.trim()) effective = { ...effective, task: task.trim() };
    }
    setLoading(true); setError(""); setOutput(""); setProvider(""); setRepair(null);
    setActionError(""); setIncomplete("");
    let done = false, failed = false, hasText = false;
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      await runTool(tool.name, effective, (evt: SseEvent) => {
        if (evt.type === "token") {
          if (evt.text?.trim()) hasText = true;
          setOutput(p => p + evt.text); setProvider(evt.provider);
        } else if (evt.type === "error") {
          failed = true;
          setError(evt.detail || "执行失败");
        } else if (evt.type === "done") done = true;
      }, ctrl.signal);
      if (failed) setIncomplete("执行失败，结果不完整");
      else if (!done) setIncomplete("未收到完成回执，请先核对历史记录");
      else if (!hasText) setIncomplete("执行结束，未返回内容");
    } catch (e: any) {
      setIncomplete(e.name === "AbortError" ? "已停止接收，任务状态请查历史记录" : errText(e, "执行中断，请核对历史记录"));
    } finally {
      setLoading(false); abortRef.current = null; loadHistory();
    }
  }, [tool, params, task, needsTask, loadHistory]);

  const doEnrich = useCallback(async () => {
    setEnriching(true);
    setError("");
    try { setEnrich(await enrichTool(tool.name)); }
    catch (e: any) { setError(errText(e, "AI 工具化失败")); }
    finally { setEnriching(false); }
  }, [tool.name]);

  const applyEnrich = useCallback(async () => {
    if (!enrich) return;
    setApplyingEnrich(true);
    try {
      await updateSkill(tool.name, enrich.frontmatter, enrich.body);
      setEnrich(null);
      await onToolChanged?.();   // parent remounts the panel with the new form
    } catch (e: any) {
      setError(errText(e, "应用失败"));
    } finally { setApplyingEnrich(false); }
  }, [enrich, tool.name, onToolChanged]);

  const doRepair = useCallback(async () => {
    setRepairing(true);
    try { setRepair(await repairTool(tool.name, error)); }
    catch (e: any) { setError(errText(e, "AI 修复失败")); }
    finally { setRepairing(false); }
  }, [tool.name, error]);

  const applyRepair = useCallback(async () => {
    if (!repair) return;
    setApplying(true);
    try { await updateSkill(tool.name, repair.frontmatter, repair.body); setRepair(null); await run(); }
    catch (e: any) { setError(errText(e, "应用修复失败")); }
    finally { setApplying(false); }
  }, [repair, tool.name, run]);

  const viewRun = useCallback(async (id: string) => {
    const request = ++viewRequest.current;
    setActionError("");
    try {
      const f = await getRun(tool.name, id);
      if (request !== viewRequest.current) return;
      setOutput(f.output); setProvider(f.provider); setError(f.error || "");
      setIncomplete(f.status === "done" && !f.error && f.output?.trim() ? "" : "记录没有完整结果");
    } catch (error) {
      if (request === viewRequest.current) setActionError(errText(error, "读取记录失败"));
    }
  }, [tool.name]);

  const removeRun = useCallback(async (id: string) => {
    setActionError("");
    try {
      await deleteRun(tool.name, id);
      setRuns(cur => cur.filter(row => row.id !== id));
      await loadHistory();
    } catch (error) { setActionError(errText(error, "删除记录失败")); }
  }, [tool.name, loadHistory]);

  const togglePin = useCallback(async () => {
    setActionError(""); setPinning(true);
    try {
      const next = !pinned;
      const updated = await pinTool(tool.name, next);
      if (updated?.name !== tool.name || updated.pinned !== next) throw new Error("未确认固定状态，请刷新核对");
      onPinChange(updated);
      window.dispatchEvent(new CustomEvent("ivyea-ops:pinned-changed"));
    } catch (error) { setActionError(errText(error, "固定状态更新失败")); } finally { setPinning(false); }
  }, [pinned, tool.name, onPinChange]);

  const copyOut = async () => {
    setActionError("");
    try { await navigator.clipboard.writeText(output); }
    catch { setActionError("复制失败，请手动复制"); }
  };
  const exportOut = () => {
    saveText(output, `${tool.name.split("/").pop()}.md`, "text/markdown;charset=utf-8");
  };

  return (
    <div>
      {/* ── Panel header ── */}
      <div className="card" style={{ marginBottom: 14, background: "var(--bg2)" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <IconBox size={34}>{tool.icon}</IconBox>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontSize: "var(--fs-13)", fontWeight: 600, color: "var(--t)", marginBottom: 3 }}>
              {tool.name.split("/").pop()}
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
              <KindBadge tool={tool} />
              {tool.category && (
                <span style={{ fontSize: "var(--fs-9)", color: "var(--t3)" }}>{tool.category}</span>
              )}
            </div>
          </div>
          <button
            className="tbtn"
            onClick={togglePin}
            disabled={pinning}
            style={{ fontSize: "var(--fs-10)", color: pinned ? "var(--acc)" : "var(--t3)", borderColor: pinned ? "color-mix(in srgb, var(--acc) 40%, transparent)" : "var(--b)", background: pinned ? "color-mix(in srgb, var(--acc) 6%, transparent)" : "transparent" }}
            title={pinned ? "从侧边栏移除" : "固定到侧边栏"}
          >
            {pinned ? "★ 已固定" : "☆ 固定"}
          </button>
        </div>

        {(tool.description_zh || tool.description) && (
          <>
            <div style={S.divider} />
            <div style={{ fontSize: "var(--fs-10)", color: "var(--t2)", lineHeight: 1.65 }}>
              {tool.description_zh || tool.description}
            </div>
          </>
        )}
      </div>

      {/* ── Agent-execution notice for doc-style skills ── */}
      {needsTask && (
        <div style={{ fontSize: "var(--fs-10)", color: "var(--t2)", background: "color-mix(in srgb, var(--blue) 6%, transparent)", border: "1px solid color-mix(in srgb, var(--blue) 22%, transparent)", borderLeft: "3px solid var(--blue)", borderRadius: "var(--r)", padding: "10px 12px", marginBottom: 14, lineHeight: 1.7 }}>
          🤖 这是一个文档型技能，没有参数表单——在下面描述你的任务，Agent 会按该技能的文档来执行。
          需要固定参数表单的话，可在「管理」中编辑该 Skill 补充 inputs。
        </div>
      )}

      {/* ── Form ── */}
      {tool.inputs.length > 0 && (
        <div style={{ marginBottom: 14 }}>
          <div style={{ ...S.sectionLabel, ...S.accentBar, marginBottom: 10 }}>参数</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {tool.inputs.map((inp: SkillInput) => (
              <div key={inp.name}>
                <label style={{ fontSize: "var(--fs-10)", color: "var(--t2)", display: "flex", alignItems: "center", gap: 4, marginBottom: 4 }}>
                  {inp.label}
                  {inp.required && <span style={{ color: "var(--red)", fontSize: "var(--fs-10)" }}>*</span>}
                  {inp.placeholder && inp.type !== "select" && (
                    <span style={{ color: "var(--t3)", fontSize: "var(--fs-9)", fontWeight: 400, marginLeft: 2 }}>— {inp.placeholder}</span>
                  )}
                </label>
                {renderControl(inp)}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* ── Universal task input for skills without a declared form ── */}
      {tool.inputs.length === 0 && (
        <div style={{ marginBottom: 14 }}>
          <div style={{ display: "flex", alignItems: "center", marginBottom: 10 }}>
            <div style={{ ...S.sectionLabel, ...S.accentBar, marginBottom: 0, flex: 1 }}>
              任务描述{needsTask ? "" : "（可选）"}
            </div>
            {!enrich && (
              <button
                className="tbtn"
                onClick={doEnrich}
                disabled={enriching || loading}
                title="让 AI 分析该技能文档，生成固定参数表单（审核后应用），把它变成填参数即用的可视化工具"
                style={{ fontSize: "var(--fs-9)", color: "var(--acc)", borderColor: "color-mix(in srgb, var(--acc) 35%, transparent)" }}
              >
                {enriching ? <><span className="spin" style={{ marginRight: 4 }} />分析中…</> : "⚡ AI 工具化（生成参数表单）"}
              </button>
            )}
          </div>
          <textarea
            className="inp"
            rows={3}
            value={task}
            onChange={(e) => setTask(e.target.value)}
            placeholder={needsTask
              ? "描述你要完成的任务，例如：帮我用这个技能处理…"
              : "可补充具体要求；留空则按技能默认流程执行"}
            style={{ resize: "vertical", fontFamily: "inherit", width: "100%" }}
            disabled={loading}
          />
        </div>
      )}

      {/* ── Execute row ── */}
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 4 }}>
        <button
          className="btn-acc"
          onClick={() => run()}
          disabled={loading || (needsTask && !task.trim())}
          style={{ fontSize: "var(--fs-11)", padding: "6px 16px", display: "flex", alignItems: "center", gap: 6 }}
        >
          {loading ? <><span className="spin" />执行中…</> : needsTask ? "▷ 交给 Agent 执行" : "▷ 执行"}
        </button>
        {hasSample && !loading && (
          <button className="tbtn" onClick={fillSample} style={{ fontSize: "var(--fs-10)" }}>填充示例</button>
        )}
        {loading && (
          <button className="tbtn" onClick={() => abortRef.current?.abort()} style={{ fontSize: "var(--fs-10)", color: "var(--red)", borderColor: "rgba(248,113,113,.35)" }}>
            停止
          </button>
        )}
      </div>

      {incomplete && <div role="alert" style={{color:"var(--amber)"}}>{incomplete}</div>}
      {actionError && <div role="alert" style={{color:"var(--red)"}}>{actionError}</div>}
      {historyError && <div role="alert" style={{color:"var(--red)"}}>{historyError}</div>}
      {/* ── Error + repair ── */}
      {error && (
        <div style={{ marginTop: 12 }}>
          <div style={{ fontSize: "var(--fs-10)", color: "var(--red)", background: "rgba(248,113,113,.07)", border: "1px solid rgba(248,113,113,.25)", borderLeft: "3px solid var(--red)", borderRadius: "var(--r)", padding: "8px 12px", lineHeight: 1.65 }}>
            {error}
          </div>
          {!repair && (
            <button className="tbtn" onClick={doRepair} disabled={repairing}
              style={{ fontSize: "var(--fs-10)", marginTop: 6, color: "var(--amber)", borderColor: "rgba(251,191,36,.35)" }}>
              {repairing ? <><span className="spin" style={{ marginRight: 5 }} />AI 分析中…</> : "🛠 让 AI 修复此工具"}
            </button>
          )}
        </div>
      )}

      {/* ── 工具化 proposal ── */}
      {enrich && (
        <div style={{ marginTop: 12, background: "var(--bg2)", border: "1px solid color-mix(in srgb, var(--acc) 30%, transparent)", borderLeft: "3px solid var(--acc)", borderRadius: "var(--r)", padding: "10px 12px" }}>
          <div style={{ fontSize: "var(--fs-10)", fontWeight: 600, color: "var(--acc)", marginBottom: 4 }}>
            ⚡ AI 提议的参数表单（审核后应用）
          </div>
          <div style={{ fontSize: "var(--fs-9)", color: "var(--t3)", marginBottom: 8 }}>
            提炼出 {(enrich.frontmatter as any)?.inputs?.length ?? 0} 个参数
            {(enrich.frontmatter as any)?.tool?.kind ? ` · 类型 ${(enrich.frontmatter as any).tool.kind}` : ""}
            {(enrich.frontmatter as any)?.tool?.runtime ? ` · 运行时 ${(enrich.frontmatter as any).tool.runtime}` : ""}
            ；应用后该技能变为填参数即用的可视化工具，原文档内容保留。
          </div>
          {!enrich.validation.ok && (
            <div style={{ fontSize: "var(--fs-9)", color: "var(--red)", marginBottom: 8 }}>
              仍有问题：{enrich.validation.errors.join("；")}
            </div>
          )}
          <pre style={{ fontSize: "var(--fs-10)", lineHeight: 1.6, maxHeight: 260, overflow: "auto", padding: 10, background: "var(--bg1)", borderRadius: "var(--r)", whiteSpace: "pre-wrap", wordBreak: "break-word", border: "1px solid var(--b)" }}>
            {enrich.preview}
          </pre>
          <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
            <button className="btn-acc" onClick={applyEnrich} disabled={applyingEnrich || !enrich.validation.ok}
              style={{ fontSize: "var(--fs-10)", padding: "5px 12px" }}>
              {applyingEnrich ? "应用中…" : "✓ 应用，变成参数化工具"}
            </button>
            <button className="tbtn" onClick={() => setEnrich(null)} style={{ fontSize: "var(--fs-10)" }}>取消</button>
          </div>
        </div>
      )}

      {/* ── Repair proposal ── */}
      {repair && (
        <div style={{ marginTop: 12, background: "var(--bg2)", border: "1px solid rgba(251,191,36,.30)", borderLeft: "3px solid var(--amber)", borderRadius: "var(--r)", padding: "10px 12px" }}>
          <div style={{ fontSize: "var(--fs-10)", fontWeight: 600, color: "var(--amber)", marginBottom: 8 }}>AI 提议的修复（审核后应用）</div>
          {!repair.validation.ok && (
            <div style={{ fontSize: "var(--fs-9)", color: "var(--red)", marginBottom: 8 }}>
              仍有问题：{repair.validation.errors.join("；")}
            </div>
          )}
          <pre style={{ fontSize: "var(--fs-10)", lineHeight: 1.6, maxHeight: 260, overflow: "auto", padding: 10, background: "var(--bg1)", borderRadius: "var(--r)", whiteSpace: "pre-wrap", wordBreak: "break-word", border: "1px solid var(--b)" }}>
            {repair.preview}
          </pre>
          <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
            <button className="btn-acc" onClick={applyRepair} disabled={applying}
              style={{ fontSize: "var(--fs-10)", padding: "5px 12px" }}>
              {applying ? "应用中…" : "✓ 应用并重试"}
            </button>
            <button className="tbtn" onClick={() => setRepair(null)} style={{ fontSize: "var(--fs-10)" }}>取消</button>
          </div>
        </div>
      )}

      {/* ── Output ── */}
      {(output || loading) && (
        <div style={{ marginTop: 14 }}>
          {/* Output header */}
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6, ...S.accentBar }}>
            <span style={{ fontSize: "var(--fs-9)", color: "var(--t3)", letterSpacing: ".10em", textTransform: "uppercase", flex: 1 }}>
              {loading ? <><span className="spin" style={{ marginRight: 4 }} />生成中…</> : incomplete ? "非完整输出" : "输出结果"}
            </span>
            {provider && <span style={{ fontSize: "var(--fs-9)", color: "var(--t3)" }}>via {provider}</span>}
            {!loading && !incomplete && output && (
              <span style={{ display: "flex", gap: 6 }}>
                <button className="tbtn" onClick={copyOut} style={{ fontSize: "var(--fs-9)" }}>复制</button>
                <button className="tbtn" onClick={exportOut} style={{ fontSize: "var(--fs-9)" }}>导出 .md</button>
              </span>
            )}
          </div>
          {/* Output body */}
          <div
            style={{ background: "var(--bg1)", border: "1px solid var(--b)", borderRadius: "var(--r)", padding: "12px 14px", fontSize: "var(--fs-11)", lineHeight: 1.8, color: "var(--t2)", overflowX: "auto" }}
            dangerouslySetInnerHTML={{ __html: renderMarkdown(output) }}
          />
        </div>
      )}

      {/* ── Execution history ── */}
      {runs.length > 0 && (
        <div style={{ marginTop: 18 }}>
          <div style={S.divider} />
          <button
            onClick={() => setShowHistory((v) => !v)}
            style={{ background: "transparent", border: "none", cursor: "pointer", padding: 0, display: "flex", alignItems: "center", gap: 6 }}
          >
            <span style={{ fontSize: "var(--fs-9)", color: "var(--t3)", letterSpacing: ".10em", textTransform: "uppercase" }}>
              历史记录
            </span>
            <span style={{ fontSize: "var(--fs-9)", color: "var(--t3)" }}>({runs.length})</span>
            <span style={{ fontSize: "var(--fs-8)", color: "var(--t3)", transform: showHistory ? "none" : "rotate(-90deg)", transition: "transform .14s", display: "inline-block" }}>▼</span>
          </button>

          {showHistory && (
            <div style={{ marginTop: 8 }}>
              <table className="tbl" style={{ width: "100%" }}>
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>状态</th>
                    <th>provider</th>
                    <th style={{ textAlign: "right" }}>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map((r) => (
                    <tr key={r.id}>
                      <td style={{ color: "var(--t3)", fontSize: "var(--fs-10)" }}>{r.started_at}</td>
                      <td>
                        <span style={{ fontSize: "var(--fs-10)", color: r.status === "done" ? "var(--acc)" : "var(--red)" }}>
                          {r.status === "done" ? "✓ 完成" : r.status === "error" ? "✕ 失败" : r.status === "empty" ? "无输出" : "未确认"}
                        </span>
                        {r.elapsed_s > 0 && <span style={{ fontSize: "var(--fs-9)", color: "var(--t3)", marginLeft: 4 }}>{r.elapsed_s}s</span>}
                      </td>
                      <td style={{ fontSize: "var(--fs-10)", color: "var(--t3)" }}>{r.provider}</td>
                      <td style={{ textAlign: "right" }}>
                        <span style={{ display: "flex", gap: 4, justifyContent: "flex-end" }}>
                          <button className="tbtn" style={{ fontSize: "var(--fs-9)" }} disabled={loading} onClick={() => viewRun(r.id)}>查看</button>
                          <button className="tbtn" style={{ fontSize: "var(--fs-9)" }} disabled={loading} onClick={() => run(Object.fromEntries(Object.entries(r.params).map(([k, v]) => [k, String(v)])))}>重跑</button>
                          <button className="tbtn" style={{ fontSize: "var(--fs-9)" }} onClick={() => removeRun(r.id)}>删</button>
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ── Markdown renderer (table-aware) ──────────────────────────────────────────
function renderMarkdown(md: string): string {
  const esc = (s: string) =>
    s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  const inlineFormat = (s: string) =>
    esc(s)
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\*(.+?)\*/g, "<em>$1</em>")
      .replace(/`([^`]+)`/g, '<code style="background:var(--bg3);padding:1px 5px;border-radius:2px;font-size:10px">$1</code>');

  const lines = md.split("\n");
  const out: string[] = [];
  let inTable = false;

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];

    // heading
    if (/^### /.test(line)) { if (inTable) { out.push("</table>"); inTable = false; } out.push(`<div style="font-size:12px;font-weight:700;color:var(--t);margin:12px 0 5px">${inlineFormat(line.slice(4))}</div>`); continue; }
    if (/^## /.test(line))  { if (inTable) { out.push("</table>"); inTable = false; } out.push(`<div style="font-size:13px;font-weight:700;color:var(--t);margin:14px 0 6px">${inlineFormat(line.slice(3))}</div>`); continue; }
    if (/^# /.test(line))   { if (inTable) { out.push("</table>"); inTable = false; } out.push(`<div style="font-size:14px;font-weight:700;color:var(--t);margin:16px 0 7px">${inlineFormat(line.slice(2))}</div>`); continue; }

    // hr
    if (/^---+$/.test(line.trim())) { if (inTable) { out.push("</table>"); inTable = false; } out.push('<hr style="border:none;border-top:1px solid var(--b);margin:10px 0">'); continue; }

    // table
    if (line.startsWith("|")) {
      const cells = line.split("|").filter((_, i2, a) => i2 > 0 && i2 < a.length - 1);
      const isSep = cells.every((c) => /^[-: ]+$/.test(c));
      if (isSep) { /* skip separator row */ continue; }
      if (!inTable) {
        out.push(`<table style="width:100%;border-collapse:collapse;font-size:10px;margin:8px 0">`);
        inTable = true;
      }
      const tag = (!inTable || out[out.length - 1]?.includes("<table")) ? "th" : "td";
      const tdStyle = tag === "th"
        ? `style="text-align:left;padding:5px 8px;border-bottom:1px solid var(--b);color:var(--t3);letter-spacing:.05em;font-weight:400"`
        : `style="padding:6px 8px;border-bottom:1px solid var(--b);color:var(--t2)"`;
      out.push(`<tr>${cells.map((c) => `<${tag} ${tdStyle}>${inlineFormat(c.trim())}</${tag}>`).join("")}</tr>`);
      continue;
    }

    // end table
    if (inTable) { out.push("</table>"); inTable = false; }

    // list item
    if (/^[*-] /.test(line)) { out.push(`<div style="padding:1px 0 1px 14px;color:var(--t2);font-size:11px">· ${inlineFormat(line.slice(2))}</div>`); continue; }
    if (/^\d+\. /.test(line)) { out.push(`<div style="padding:1px 0 1px 14px;color:var(--t2);font-size:11px">${inlineFormat(line)}</div>`); continue; }

    // blank line
    if (!line.trim()) { out.push('<div style="height:6px"></div>'); continue; }

    // paragraph
    out.push(`<div style="color:var(--t2);margin-bottom:2px">${inlineFormat(line)}</div>`);
  }
  if (inTable) out.push("</table>");
  return out.join("");
}
