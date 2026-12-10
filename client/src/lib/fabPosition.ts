/**
 * 悬浮球的位置（左上角，视口像素）—— 唯一一份。悬浮球（layouts/IvyeaAgentDock）和挂在它旁边的
 * 小标（lib/fabAccessories）都读这里、都能拖：拖哪个都是挪整组。
 *
 * 以前位置是悬浮球组件自己的 state：球不挂的页面（任务台 / 外部智能体）小标就回到默认位置，
 * 而且小标自己拖不动 —— 2026-12-10 用户在手机终端页「没有对话标且拖不动」。
 *
 * null = 没拖过，停在默认的右下角（样式里的 right / bottom 决定）。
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
/** 悬浮球把自己的元素登记进来（ref 回调）。这里只量尺寸和位置，不认它的类名。 */
export function registerFabElement(el: HTMLElement | null): void { ballEl = el; }

/** 球的实际尺寸（样式在不同宽度下不一样），球不在页面上时用兜底值。 */
export function fabSize(): number {
  return ballEl?.offsetWidth || FALLBACK_SIZE;
}

/** 夹在视口里。用 clientWidth（不含竖向滚动条），不然会被推到滚动条底下。纯函数（视口尺寸可传入）。 */
export function clampFabPos(p: FabPos, size = fabSize(),
  vw = typeof document === "undefined" ? 1280 : document.documentElement.clientWidth,
  vh = typeof document === "undefined" ? 800 : document.documentElement.clientHeight): FabPos {
  const maxX = Math.max(MARGIN, vw - size - MARGIN);
  const maxY = Math.max(MARGIN, vh - size - MARGIN);
  return { x: Math.min(Math.max(MARGIN, p.x), maxX), y: Math.min(Math.max(MARGIN, p.y), maxY) };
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
 * 按下之后在 window 上听移动 / 松开，不用 setPointerCapture：
 *   · 捕获要等超过阈值才做的话，第一下移动就可能已经离开了球，事件不再发给它（球不跟手）；
 *   · 一按下就捕获的话，没拖只是点一下，click 会落到捕获的外框上、点不到里面的按钮（额度小标打不开）。
 * 拖过之后紧跟的那次 click 要吞掉（onClickCapture），不然松手就打开了。
 */
export function fabDragHandlers() {
  let swallowClick = false;
  return {
    onPointerDown(e: ReactPointerEvent<HTMLElement>) {
      if (e.button !== 0) return;
      const id = e.pointerId;
      const sx = e.clientX, sy = e.clientY;
      const o = currentPos();
      let moved = false;
      swallowClick = false;
      const move = (ev: PointerEvent) => {
        if (ev.pointerId !== id) return;
        const dx = ev.clientX - sx, dy = ev.clientY - sy;
        if (!moved && Math.abs(dx) + Math.abs(dy) < DRAG_THRESHOLD) return;
        moved = true;
        setFabPos(clampFabPos({ x: o.x + dx, y: o.y + dy }));
      };
      const up = (ev: PointerEvent) => {
        if (ev.pointerId !== id) return;
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        window.removeEventListener("pointercancel", up);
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
