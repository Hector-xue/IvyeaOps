import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { useNavigate } from "react-router-dom";
import { lockBodyScroll } from "../lib/scrollLock";
import Icon from "./Icon";
import Pop from "./Pop";
import { boardPath, toolSections, type BoardEntry, type NavSection } from "../lib/navRegistry";
import { getPinnedBoards, getRecentBoards, toggleBoardPin } from "../lib/boardPrefs";
import { listKeywords, listWatch } from "../api/home";
import { consoleSessions } from "../api/ivyeaAgent";
import { listTools } from "../api/skillTools";
import { listProjects } from "../pages/workbench/listing/api";

/**
 * 全局搜索结果（板块以外的东西）。2026-11 起 ⌘K 不只搜板块：输入 ASIN、关键词、
 * 会话标题、技能名都能直接跳过去。
 *
 * 数据来源：监控的 ASIN / 关键词、Listing 项目这三样打开浮层时取一次（量小、本地库）；
 * 会话和技能按输入防抖去服务端搜（量大、各自有搜索接口）。每一路失败都只是少一组结果。
 */
type Hit = { key: string; group: string; icon: string; label: string; sub?: string; to: string };

const ASIN_RE = /^B0[A-Z0-9]{8}$/;

/**
 * 板块目录。两种开法、同一份内容：
 *   * 侧栏收起时点「全部工具」—— 贴着那个图标开，像一段展开的侧栏，不遮整页；
 *   * ⌘K —— 居中的命令面板，输入就搜板块、ASIN、关键词、会话、技能。
 *
 * 18 项的目录不适合塞进 52px 的窄栏，也不该待在设置里：设置回答「怎么改配置」，它回答「去哪儿」。
 */

export type ToolsOverlayProps = {
  open: boolean;
  onClose: () => void;
  /** 给了就贴着它开（收起的侧栏）；没给就是居中的命令面板。 */
  anchor?: RefObject<HTMLElement | null> | null;
  visibility: { isAdmin: boolean; permissions: string[] };
};

export default function ToolsOverlay({ open, onClose, anchor, visibility }: ToolsOverlayProps) {
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [cursor, setCursor] = useState(0);
  // pin 状态存在 localStorage 里，改完要重渲染 —— 用一个计数器当触发器，
  // 比把整张列表复制进 state 简单，也不会和 localStorage 失去同步。
  const [pinTick, setPinTick] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const sections: NavSection[] = useMemo(() => toolSections(visibility), [visibility]);
  // 本地小表：打开时取一次
  const [local, setLocal] = useState<Hit[]>([]);
  // 远端结果：防抖 + 序号，只认最后一次输入的结果
  const [remote, setRemote] = useState<Hit[]>([]);
  const remoteSeq = useRef(0);
  const allBoards = useMemo(() => sections.flatMap((s) => s.items), [sections]);

  // 打开时重置到干净状态并聚焦搜索框 —— 上一次搜过的词留着是纯干扰。
  useEffect(() => {
    if (!open) return;
    setQ("");
    setCursor(0);
    setPinTick((n) => n + 1);
    setRemote([]);
    let alive = true;
    void Promise.allSettled([listWatch(), listKeywords(), listProjects()]).then(([w, k, l]) => {
      if (!alive) return;
      const hits: Hit[] = [];
      const seen = new Set<string>();
      if (w.status === "fulfilled") for (const x of w.value) {
        const key = `asin:${x.asin}:${x.marketplace}`;
        if (seen.has(key)) continue;
        seen.add(key);
        hits.push({ key, group: "ASIN", icon: "market", label: x.label || x.asin,
          sub: `${x.asin} · ${x.marketplace} · ${x.kind === "own" ? "自有" : "竞品"}`,
          to: `/asin/${x.asin}?marketplace=${x.marketplace}` });
      }
      if (k.status === "fulfilled") for (const x of k.value) {
        hits.push({ key: `kw:${x.id}`, group: "关键词", icon: "analysis", label: x.keyword,
          sub: `监控中 · ${x.marketplace}`, to: "/dashboard?tab=keyword" });
      }
      if (l.status === "fulfilled") for (const x of l.value) {
        hits.push({ key: `lp:${x.id}`, group: "Listing 项目", icon: "listing", label: x.title || x.asin,
          sub: `${x.asin} · ${x.marketplace}`, to: `/listing?project=${encodeURIComponent(x.id)}` });
      }
      setLocal(hits);
    });
    const t = window.setTimeout(() => inputRef.current?.focus(), 20);
    const release = anchor ? () => undefined : lockBodyScroll();
    return () => { alive = false; window.clearTimeout(t); release(); };
  }, [open, anchor]);

  // 会话 / 技能：输入停 250ms 再搜。少于 2 个字不搜 —— 一个字能命中几百条，没意义。
  useEffect(() => {
    if (!open) return;
    const kw = q.trim();
    const my = ++remoteSeq.current;
    if (kw.length < 2) { setRemote([]); return; }
    const t = window.setTimeout(() => {
      void Promise.allSettled([consoleSessions("", 6, "", kw), listTools(undefined, kw)]).then(([ss, tl]) => {
        if (my !== remoteSeq.current) return;
        const hits: Hit[] = [];
        if (ss.status === "fulfilled") for (const x of (ss.value.sessions || []).slice(0, 6)) {
          hits.push({ key: `s:${x.id}`, group: "会话", icon: "console", label: x.title || x.preview || "未命名会话",
            sub: x.workspace || undefined, to: `/console?session=${encodeURIComponent(x.id)}` });
        }
        if (tl.status === "fulfilled") for (const x of (tl.value.tools || []).slice(0, 6)) {
          hits.push({ key: `t:${x.name}`, group: "技能", icon: "capability", label: x.name.split("/").pop() || x.name,
            sub: x.description_zh || x.description || undefined,
            to: `/capabilities?tab=skills&seg=run&tool=${encodeURIComponent(x.name)}` });
        }
        setRemote(hits);
      });
    }, 250);
    return () => window.clearTimeout(t);
  }, [q, open]);

  /** 搜索时板块之外的命中，按组排好。ASIN 形状的输入先给一条「打开 ASIN 详情」。 */
  const hits: Hit[] = useMemo(() => {
    const kw = q.trim().toLowerCase();
    if (!kw) return [];
    const out: Hit[] = [];
    const up = q.trim().toUpperCase();
    if (ASIN_RE.test(up) && !local.some((h) => h.key.startsWith(`asin:${up}:`))) {
      out.push({ key: `asin-open:${up}`, group: "ASIN", icon: "market", label: `打开 ${up}`, sub: "ASIN 详情", to: `/asin/${up}` });
    }
    const match = (h: Hit) => `${h.label} ${h.sub || ""}`.toLowerCase().includes(kw);
    out.push(...local.filter(match).slice(0, 12));
    out.push(...remote);
    return out;
  }, [q, local, remote]);

  const recent = useMemo(() => {
    if (!open) return [];
    const order = getRecentBoards();
    return order
      .map((to) => allBoards.find((b) => b.to === to))
      .filter((b): b is BoardEntry => !!b);
    // pinTick 不参与：最近列表由路由变化写入，浮层每次打开重算即可
  }, [open, allBoards]);

  // 一次读、一个 Set —— 逐张卡片调 isBoardPinned 会在每次渲染里跑 18 次
  // localStorage 读 + JSON.parse。
  const pinnedSet = useMemo(() => new Set(getPinnedBoards()), [pinTick]);
  const pinned = useMemo(
    () => getPinnedBoards()
      .map((to) => allBoards.find((b) => b.to === to))
      .filter((b): b is BoardEntry => !!b),
    [allBoards, pinTick],
  );

  /** 当前该显示哪些板块。没搜的时候：最近用过的（命令面板里才有）+ 按组的全部。 */
  const shown: NavSection[] = useMemo(() => {
    const kw = q.trim().toLowerCase();
    if (kw) {
      const hit = allBoards.filter((b) => `${b.label} ${b.desc || ""} ${b.to}`.toLowerCase().includes(kw));
      return hit.length ? [{ title: "板块", items: hit }] : [];
    }
    const head = pinned.length ? [{ title: "钉住的", items: pinned }] : !anchor && recent.length ? [{ title: "最近", items: recent.slice(0, 4) }] : [];
    return [...head, ...sections];
  }, [q, sections, allBoards, recent, pinned, anchor]);

  // 键盘导航走的是**拍平后的可见项**，和眼睛看到的顺序一致。
  const flat = useMemo(() => [
    ...shown.flatMap((s) => s.items).map((b) => ({ kind: "board" as const, b })),
    ...hits.map((h) => ({ kind: "hit" as const, h })),
  ], [shown, hits]);
  useEffect(() => { setCursor(0); }, [q]);

  const go = (b: BoardEntry) => {
    onClose();
    navigate(b.to);
  };
  const goTo = (to: string) => {
    onClose();
    navigate(to);
  };

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); onClose(); return; }
      if (e.key === "ArrowDown") { e.preventDefault(); setCursor((c) => Math.min(c + 1, flat.length - 1)); }
      else if (e.key === "ArrowUp") { e.preventDefault(); setCursor((c) => Math.max(c - 1, 0)); }
      else if (e.key === "Enter") {
        const t = flat[cursor];
        if (t) { e.preventDefault(); if (t.kind === "board") go(t.b); else goTo(t.h.to); }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, flat, cursor]);

  // 键盘移动时把选中项滚进视野，否则往下按几次人就跟丢了。
  useEffect(() => {
    if (!open) return;
    listRef.current?.querySelector<HTMLElement>(".cursor")
      ?.scrollIntoView({ block: "nearest" });
  }, [cursor, open]);

  if (!open) return null;
  let idx = -1;   // 拍平序号，用来对上 cursor

  const body = (
    <>
      <div className="pop-search">
        <Icon name="search" size={15} />
        <input ref={inputRef} value={q} onChange={(e) => setQ(e.target.value)} spellCheck={false}
               placeholder={anchor ? "搜板块、ASIN、会话" : "搜板块、ASIN、关键词、会话、技能"} aria-label="全局搜索" />
        {!anchor && <kbd>Esc</kbd>}
      </div>
      <div className="dir-list" ref={listRef}>
        {shown.length === 0 && hits.length === 0 && <div className="pop-note">没有匹配的，换个词试试</div>}
        {shown.map((sec) => (
          <section key={sec.title}>
            <div className="pop-hd"><span>{sec.title}</span></div>
            <div className="dir-grid">
              {sec.items.map((b) => {
                idx += 1;
                const mine = idx;
                const on = pinnedSet.has(b.to);
                return (
                  <div key={sec.title + b.to} className={"dir-cell" + (mine === cursor ? " cursor" : "")} onMouseEnter={() => setCursor(mine)}>
                    <button type="button" className="dir-go" onClick={() => go(b)} title={boardPath(b)}>
                      <span className="pop-ic"><Icon name={b.icon} size={17} /></span>
                      <span className="pop-tx"><b>{b.label}</b>{b.desc && <small>{b.desc}</small>}</span>
                    </button>
                    <button type="button" className={"dir-pin" + (on ? " on" : "")} tabIndex={-1} aria-pressed={on}
                            aria-label={on ? "取消钉住" : "钉到侧栏"} title={on ? "取消钉住" : "钉到侧栏"}
                            onClick={() => { toggleBoardPin(b.to); setPinTick((n) => n + 1); }}>
                      <Icon name="pin" size={14} />
                    </button>
                  </div>
                );
              })}
            </div>
          </section>
        ))}
        {/* 板块以外的命中：按组成段，一行一条 */}
        {[...new Set(hits.map((h) => h.group))].map((g) => (
          <section key={g}>
            <div className="pop-hd"><span>{g}</span></div>
            {hits.filter((h) => h.group === g).map((h) => {
              idx += 1;
              const mine = idx;
              return (
                <button key={h.key} type="button" className={"pop-row" + (mine === cursor ? " cursor" : "")}
                        onClick={() => goTo(h.to)} onMouseEnter={() => setCursor(mine)}>
                  <span className="pop-ic plain"><Icon name={h.icon} size={15} /></span>
                  <span className="pop-tx line"><b>{h.label}</b>{h.sub && <small>{h.sub}</small>}</span>
                </button>
              );
            })}
          </section>
        ))}
      </div>
    </>
  );

  if (anchor) {
    return (
      <Pop anchor={anchor} open onClose={onClose} side="right" width={464} maxHeight={640} label="全部工具" className="pop-dir">{body}</Pop>
    );
  }
  return (
    <div className="dir-back" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="pop pop-dir is-center" role="dialog" aria-modal="true" aria-label="全部工具">{body}</div>
    </div>
  );
}
