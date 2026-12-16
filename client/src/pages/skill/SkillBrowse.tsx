import Icon from "../../components/Icon";
import { EmptyState, Notice } from "../../components/ds";
import { useCallback, useEffect, useMemo, useRef, useState, Suspense } from "react";
import { lazyRetry } from "../../lib/lazyRetry";
import { useSearchParams } from "react-router-dom";
import { listSkills, SkillMeta } from "../../api/skill";
import SheetSelect from "../../components/SheetSelect";
// SkillBrowse owns the sks-* styles. Import them here (not only in SkillStudio) so
// the component is styled wherever it's mounted — e.g. embedded in the Skill 中心
// (/skill-hub → SkillManage), where SkillStudio never mounts. Without this the
// 管理 tab rendered completely unstyled ("没 UI"). CSS imports dedupe, so this is
// safe even when SkillStudio also imports the same file.
import "../../styles/skill-studio.css";
import { errText } from "../../lib/errText";
import { revealTop } from "../../lib/scrollParent";

// SkillEditor brings in CodeMirror (~240KB gzip) — keep it off the list page.
const SkillEditor = lazyRetry(() => import("./SkillEditor"));

function fmtDate(iso: string): string {
  try {
    const d = new Date(iso);
    return d.toLocaleString("zh-CN", {
      month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
    });
  } catch { return iso; }
}

export default function SkillBrowse() {
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const category = params.get("category") ?? "";
  const selected = params.get("name") ?? "";

  const [skills, setSkills] = useState<SkillMeta[]>([]);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  // Bumped whenever a mutation (delete, create) should refetch the list.
  const [refreshKey, setRefreshKey] = useState(0);

  // Local debounce for the search input so we don't thrash the URL bar / API.
  const [qInput, setQInput] = useState(q);
  useEffect(() => setQInput(q), [q]);
  useEffect(() => {
    if (qInput === q) return;
    const t = setTimeout(() => {
      const next = new URLSearchParams(params);
      if (qInput) next.set("q", qInput);
      else next.delete("q");
      setParams(next, { replace: true });
    }, 250);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qInput]);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setErr(null);
    listSkills({ q: q || undefined, category: category || undefined })
      .then((r) => { if (alive) setSkills(r.skills); })
      .catch((e) => { if (alive) setErr(errText(e, "加载失败")); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [q, category, refreshKey]);

  const categories = useMemo(() => {
    const seen = new Set<string>();
    skills.forEach((s) => s.category && seen.add(s.category));
    return Array.from(seen).sort();
  }, [skills]);

  // Group skills by category for the blocked layout. Skills with no category fall
  // under "未分类", which sorts last; everything else is alphabetical.
  const grouped = useMemo(() => {
    const map = new Map<string, SkillMeta[]>();
    for (const s of skills) {
      const key = s.category || "未分类";
      const arr = map.get(key);
      if (arr) arr.push(s);
      else map.set(key, [s]);
    }
    return Array.from(map.entries()).sort(([a], [b]) => {
      if (a === "未分类") return 1;
      if (b === "未分类") return -1;
      return a.localeCompare(b);
    });
  }, [skills]);

  // Collapsed categories (persisted nowhere — session-local is fine).
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const toggleCat = (cat: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      next.has(cat) ? next.delete(cat) : next.add(cat);
      return next;
    });

  const allCollapsed = grouped.length > 0 && grouped.every(([cat]) => collapsed.has(cat));
  const toggleAll = () => setCollapsed(allCollapsed ? new Set() : new Set(grouped.map(([cat]) => cat)));

  // 选中一个技能后：两栏各自滚（样式里 .has-sel），把整块拉到可视区顶部，再把左栏滚到选中的那一行。
  // 以前列表跟着整页滚、编辑器在分栏顶上 —— 列表滚到第 40 行点开，编辑器在屏幕上方三千多像素外，
  // 看起来像什么都没发生（2026-12-16）。
  const splitRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!selected) return;
    const narrow = window.matchMedia("(max-width: 899px)").matches;
    // 手机上选中后列表收起、只剩编辑器，等于换了一页：总是顶到页头下面
    const reveal = () => revealTop(splitRef.current, 88, narrow);
    const id = requestAnimationFrame(() => {
      reveal();
      const list = listRef.current;
      const row = list?.querySelector<HTMLElement>(".sks-list-row.active");
      if (list && row && list.scrollHeight > list.clientHeight) {
        const r = row.getBoundingClientRect(), l = list.getBoundingClientRect();
        if (r.top < l.top || r.bottom > l.bottom) list.scrollTop += r.top - l.top - list.clientHeight / 3;
      }
    });
    // 编辑器是懒加载的：「加载中」时页面还短，滚不到位；它长出来后再对齐一次。用户自己动了就不再管
    const until = Date.now() + 3000;
    let touched = false;
    const stop = () => { touched = true; };
    window.addEventListener("wheel", stop, { passive: true });
    window.addEventListener("touchstart", stop, { passive: true });
    const ro = new ResizeObserver(() => { if (!touched && Date.now() < until) reveal(); });
    if (splitRef.current) ro.observe(splitRef.current);
    return () => {
      cancelAnimationFrame(id);
      ro.disconnect();
      window.removeEventListener("wheel", stop);
      window.removeEventListener("touchstart", stop);
    };
  }, [selected]);

  const pickSkill = (name: string) => {
    const next = new URLSearchParams(params);
    next.set("name", name);
    setParams(next, { replace: true });
  };

  const clearSelection = () => {
    const next = new URLSearchParams(params);
    next.delete("name");
    setParams(next, { replace: true });
  };

  return (
    <div className="sks-browse">
      {/* Toolbar */}
      <div className="sks-list-toolbar">
        <span className="dsx-search sksx-search">
          <Icon name="search" size={14} />
          <input
            className="dsx-input"
            placeholder="搜技能名或说明"
            value={qInput}
            onChange={(e) => setQInput(e.target.value)}
          />
        </span>
        <SheetSelect
          className="sks-input"
          style={{ flex: "0 0 auto", minWidth: 140 }}
          value={category}
          title="选择分类"
          onChange={(v) => {
            const next = new URLSearchParams(params);
            if (v) next.set("category", v);
            else next.delete("category");
            setParams(next, { replace: true });
          }}
          options={[
            { value: "", label: "全部分类" },
            ...categories.map((c) => ({ value: c, label: c || "(顶层)" })),
          ]}
        />
        {grouped.length > 1 && (
          <button type="button" className="dsx-btn sm ghost sks-fold-all" onClick={toggleAll} aria-pressed={allCollapsed}>
            <Icon name={allCollapsed ? "chev-down" : "chev-up"} size={13} />{allCollapsed ? "全部展开" : "全部收起"}
          </button>
        )}
        <span className="sksx-count">{loading ? "加载中…" : <>共 <b className="dsx-num">{skills.length}</b> 个</>}</span>
      </div>

      {err && <Notice tone="bad">{err}</Notice>}

      {/* Two-column layout: list + detail */}
      <div ref={splitRef} className={"sks-browse-split" + (selected ? " has-sel" : "")}>
        <div ref={listRef} className="sks-list sks-list--grouped">
          {!loading && skills.length === 0 ? (
            <EmptyState compact icon="skill" title="没有符合条件的技能" desc="换个关键词，或者清掉分类筛选。" />
          ) : (
            grouped.map(([cat, items]) => {
              const isCollapsed = collapsed.has(cat);
              return (
                <section key={cat} className="sks-cat-group">
                  <button
                    type="button"
                    className="sks-cat-head"
                    onClick={() => toggleCat(cat)}
                    aria-expanded={!isCollapsed}
                  >
                    <span className={"sks-cat-caret" + (isCollapsed ? " collapsed" : "")}><Icon name="chev-down" size={13} /></span>
                    <span className="sks-cat-name">{cat}</span>
                    <span className="sks-cat-count">{items.length}</span>
                  </button>
                  {!isCollapsed && items.map((s) => (
                    <div
                      key={s.name}
                      className={"sks-list-row" + (s.name === selected ? " active" : "")}
                      onClick={() => pickSkill(s.name)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && pickSkill(s.name)}
                    >
                      <div>
                        <div className="title">
                          {s.name}
                          {s.pinned && <span className="dsx-pill brand">已固定</span>}
                        </div>
                        {(s.description_zh || s.description) && (
                          <div className="desc">{s.description_zh || s.description}</div>
                        )}
                      </div>
                      <div className="date">{fmtDate(s.updated_at)}</div>
                    </div>
                  ))}
                </section>
              );
            })
          )}
        </div>

        {selected && (
          <Suspense fallback={<aside className="sks-detail"><div className="sks-loading">编辑器加载中…</div></aside>}>
            <SkillEditor
              name={selected}
              onClose={clearSelection}
              onDeleted={() => setRefreshKey((k) => k + 1)}
            />
          </Suspense>
        )}
      </div>
    </div>
  );
}
