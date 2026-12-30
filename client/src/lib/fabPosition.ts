/**
 * 悬浮球的位置（左上角，视口像素）—— 唯一一份。悬浮球（layouts/IvyeaAgentDock）和挂在它旁边的
 * 小标（lib/fabAccessories）都读这里、都能拖：拖哪个都是挪整组。
 *
 * 以前位置是悬浮球组件自己的 state：球不挂的页面（任务台 / 外部智能体）小标就回到默认位置，
 * 而且小标自己拖不动 —— 2026-12-10 用户在手机终端页「没有对话标且拖不动」。
 *
 * null = 没拖过，停在默认的右下角（样式里的 right / bottom 决定）。
 *
 * **预留空间**（setFabReserve）：挂在球上 / 下方的小标要占一条高度。球贴顶时小标在球上面、贴底时在球下面，
 * 都由小标挨着屏幕边 —— 所以球自己离顶 / 底边要多空出这么多（拖动夹边、默认位置都算上）。这里只认「要空多少像素」，
 * 不认是什么小标。默认位置通过 CSS 变量 --fab-reserve 交给样式（球的 bottom 加上它）。
 */
import { useMemo, useSyncExternalStore, type PointerEvent as ReactPointerEvent } from "react";

export type FabPos = { x: number; y: number };

const KEY = "ivyea-agent-fab-pos";
const MARGIN = 8;
/** 没拖过时球离右下角的距离（和 ivyea-agent-dock.css 的 right / bottom 一致，只用来算拖动起点）。 */
const DEFAULT_INSET = 20;
const FALLBACK_SIZE = 44;
/** 移动超过这么多像素才算拖（不然就是点）。 */
const DRAG_THRESHOLD = 4;

let ballEl: HTMLElement | null = null;
/** 球离顶 / 底边要额外空出的高度（小标那一条 + 间距）。 */
let reserve = 0;
/** 悬浮球把自己的元素登记进来（ref 回调）。这里只量尺寸和位置，不认它的类名。 */
export function registerFabElement(el: HTMLElement | null): void { ballEl = el; }

/** 球的实际尺寸（样式在不同宽度下不一样），球不在页面上时用兜底值。 */
export function fabSize(): number {
  return ballEl?.offsetWidth || FALLBACK_SIZE;
}

/** 夹在视口里，顶 / 底各多留 room（小标的位置）。用 clientWidth（不含竖向滚动条），不然会被推到滚动条底下。
 *  纯函数（视口尺寸、预留都可传入）。 */
export function clampFabPos(p: FabPos, size = fabSize(),
  vw = typeof document === "undefined" ? 1280 : document.documentElement.clientWidth,
  vh = typeof document === "undefined" ? 800 : document.documentElement.clientHeight,
  room = reserve): FabPos {
  const maxX = Math.max(MARGIN, vw - size - MARGIN);
  const minY = MARGIN + room;
  const maxY = Math.max(minY, vh - size - MARGIN - room);
  return { x: Math.min(Math.max(MARGIN, p.x), maxX), y: Math.min(Math.max(minY, p.y), maxY) };
}

function load(): FabPos | null {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (!raw) return null;
    const p = JSON.parse(raw) as Partial<FabPos>;
    return Number.isFinite(p.x) && Number.isFinite(p.y) ? clampFabPos({ x: Number(p.x), y: Number(p.y) }) : null;
  } catch {
    return null;
  }
}

let pos: FabPos | null = typeof window === "undefined" ? null : load();
const listeners = new Set<() => void>();

export function setFabPos(next: FabPos | null, persist = false): void {
  if (pos?.x === next?.x && pos?.y === next?.y) return;
  pos = next;
  if (persist) {
    try { window.localStorage.setItem(KEY, JSON.stringify(next)); } catch { /* 隐私模式写不了，只影响下次打开 */ }
  }
  listeners.forEach((l) => l());
}

/** 小标外壳报告要空出的高度（0 = 没有小标挂在球上下）。已经停在边上的球随之让开，但不写回本地（那是用户拖到的位置）。 */
export function setFabReserve(px: number): void {
  const next = Math.max(0, Math.round(px));
  if (next === reserve) return;
  reserve = next;
  if (typeof document !== "undefined") document.documentElement.style.setProperty("--fab-reserve", `${next}px`);
  if (pos) setFabPos(clampFabPos(pos));
  else listeners.forEach((l) => l());
}

function onResize() {
  if (pos) setFabPos(clampFabPos(pos), true);
}

function subscribe(l: () => void) {
  if (!listeners.size && typeof window !== "undefined") window.addEventListener("resize", onResize);
  listeners.add(l);
  return () => {
    listeners.delete(l);
    if (!listeners.size && typeof window !== "undefined") window.removeEventListener("resize", onResize);
  };
}

export function useFabPos(): FabPos | null {
  return useSyncExternalStore(subscribe, () => pos, () => null);
}

/** 现在球在哪（没拖过 = 默认右下角）—— 拖动的起点。 */
function currentPos(): FabPos {
  if (pos) return pos;
  // 球在页面上就以它实际渲染的位置为准（默认位置会因为底部工具条上让，见 fab-accessories.css）
  if (ballEl) { const r = ballEl.getBoundingClientRect(); return { x: r.left, y: r.top }; }
  const size = fabSize();
  return { x: document.documentElement.clientWidth - size - DEFAULT_INSET,
           y: document.documentElement.clientHeight - size - DEFAULT_INSET };
}

/**
 * 拖动手柄：把返回的回调挂到要能拖的元素上（球本身、小标的外框都行），拖的都是同一份位置。
 * 从实际按钮捕获指针。跨过终端的 iframe 也能收到松手，点按小标时 click 仍落在小标按钮上。
 * 拖过之后紧跟的那次 click 要吞掉（onClickCapture），不然松手就打开了。
 */
export function fabDragHandlers() {
  let swallowClick = false;
  return {
    onPointerDown(e: ReactPointerEvent<HTMLElement>) {
      if (e.button !== 0) return;
      const id = e.pointerId;
      const sx = e.clientX, sy = e.clientY;
      // 临时停靠时从可见位置开始拖，原存储坐标只在用户确实移动后更新。
      const target = e.currentTarget;
      const button = e.target instanceof Element ? e.target.closest("button") : null;
      (button ?? target).setPointerCapture(id);
      const rect = target.getBoundingClientRect();
      const docked = document.body.hasAttribute("data-fab-header");
      const o = docked ? { x: rect.right - fabSize(), y: rect.top + (target === ballEl ? 0 : reserve) } : currentPos();
      let moved = false;
      swallowClick = false;
      const move = (ev: PointerEvent) => {
        if (ev.pointerId !== id) return;
        const dx = ev.clientX - sx, dy = ev.clientY - sy;
        if (!moved && Math.abs(dx) + Math.abs(dy) < DRAG_THRESHOLD) return;
        if (!moved) {
          document.body.setAttribute("data-fab-drag", "");
          document.body.removeAttribute("data-fab-header");
        }
        moved = true;
        setFabPos(clampFabPos({ x: o.x + dx, y: o.y + dy }));
      };
      const up = (ev: PointerEvent) => {
        if (ev.pointerId !== id) return;
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        window.removeEventListener("pointercancel", up);
        document.body.removeAttribute("data-fab-drag");
        if (moved && pos) {
          // 松手那一下的 click 紧跟着同步派发；松在元素外面就根本没有 click —— 下一轮就清掉，
          // 免得把用户下一次真点吞了
          swallowClick = true;
          setTimeout(() => { swallowClick = false; }, 0);
          setFabPos(clampFabPos(pos));
          try { window.localStorage.setItem(KEY, JSON.stringify(pos)); } catch { /* 隐私模式写不了 */ }
        }
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
      window.addEventListener("pointercancel", up);
    },
    onClickCapture(e: { stopPropagation(): void; preventDefault(): void }) {
      if (!swallowClick) return;
      swallowClick = false;
      e.stopPropagation();
      e.preventDefault();
    },
  };
}

/** 组件里用这个：同一个元素的几次渲染共用一份拖动状态。 */
export function useFabDrag() {
  return useMemo(fabDragHandlers, []);
}
