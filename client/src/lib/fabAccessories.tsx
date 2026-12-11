/**
 * 悬浮球旁边的「小标」挂位：随悬浮球一起被拖到哪儿就跟到哪儿，点开各自弹自己的东西。
 *
 * 三方互不认识：
 *   · 悬浮球（layouts/IvyeaAgentDock）只发布自己的位置 —— publishFabAnchor()，不知道上面挂了什么；
 *   · 小标（如 components/quota/QuotaFab）只登记自己 —— registerFabAccessory()，在 src/widgets 里集中登记；
 *   · 外壳（MainLayout）只渲染 <FabAccessoryHost />，不知道有哪些小标。
 * 加一个小标 = 写组件 + 在 widgets/index.ts 登记一行；悬浮球和外壳都不用改。
 *
 * 悬浮球在任务台 / 外部智能体这两页不显示（它们本身就是对话页），小标照样在、站到球的位置上 —— 看额度不该挑页面。
 * 小标和球一样能拖，挪的是同一份位置（lib/fabPosition）。
 * 和悬浮球一样挂到 body：放在 #root 里会被外观设置的 zoom 缩放，fixed 定位跟着错位。
 */
import { Suspense, useEffect, useState, useSyncExternalStore, type ComponentType, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { fabSize, setFabReserve, useFabDrag, useFabPos, type FabPos } from "./fabPosition";
import "../styles/fab-accessories.css";

export interface FabContext { isAdmin: boolean; permissions?: unknown }

export interface FabAccessory {
  id: string;
  order: number;
  /** 不给 = 谁都能看 */
  visible?: (ctx: FabContext) => boolean;
  Component: ComponentType;
}

const registry: FabAccessory[] = [];

export function registerFabAccessory(a: FabAccessory): void {
  if (registry.some((x) => x.id === a.id)) return;     // 热更新 / 重复 import 不重复登记
  registry.push(a);
  registry.sort((x, y) => x.order - y.order);
}

export function fabAccessories(ctx: FabContext): FabAccessory[] {
  return registry.filter((a) => !a.visible || a.visible(ctx));
}

// ── 悬浮球在不在、开没开（位置在 lib/fabPosition，球和小标共用一份）────────────────

export const FAB_SIZE = 44;
const GAP = 8;

interface Anchor { present: boolean; hidden: boolean }
let anchor: Anchor = { present: false, hidden: false };
const listeners = new Set<() => void>();

/** 悬浮球挂上 / 卸下 / 打开面板时调。hidden = 面板开着，小标一起让开。 */
export function publishFabAnchor(present: boolean, hidden: boolean): void {
  if (anchor.present === present && anchor.hidden === hidden) return;
  anchor = { present, hidden };
  listeners.forEach((l) => l());
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

export interface HostPlacement { className: string; style: CSSProperties }

/**
 * 小标摆在哪。纯函数，方便单测。
 *
 * - **永远和球上下叠，小标在靠屏幕边的那一侧**：球在上半屏 → 小标在球上方；下半屏（含没拖过的默认右下角）→ 在球下方。
 *   贴顶时小标挨着顶边、贴底时挨着底边 —— 用户要的是「贴顶贴底时依旧上下并排，贴顶横条在上，贴底横条在下」
 *   （2026-12-10；上一版做成了贴边时横排在球旁，被否）。
 *   挨得到边靠的是 lib/fabPosition 的预留：外壳把小标的高度报上去（setFabReserve），球夹边时多空这么多。
 * - **球不在这页**（任务台 / 外部智能体本身就是对话页）：小标自己站到球的位置上。
 * 横向不居中：小标比球宽（「5h 83% | 周 56%」），居中会伸出屏幕边 —— 球在右半边 → 右缘和球对齐、往左长；左半边反过来。
 *
 * 没拖过时的默认位置交给 CSS（.fab-acc-host.is-default，见 fab-accessories.css）：球的大小和边距在手机上不一样，
 * 还要让开底部工具条和安全区，写死像素必然和球对不齐。
 */
export function hostPlacement(pos: FabPos | null, vw: number, vh: number, present = true,
                              size = FAB_SIZE): HostPlacement {
  if (!pos) return { className: present ? "is-default below" : "is-default solo", style: {} };
  const rightSide = pos.x + size / 2 > vw / 2;
  const h: CSSProperties = rightSide
    ? { right: Math.max(4, vw - pos.x - size), alignItems: "flex-end" }
    : { left: Math.max(4, pos.x), alignItems: "flex-start" };
  if (!present) return { className: "", style: { ...h, top: pos.y + size, transform: "translateY(-100%)" } };
  const upper = pos.y + size / 2 < vh / 2;
  return upper
    ? { className: "above", style: { ...h, top: pos.y - GAP, transform: "translateY(-100%)" } }
    : { className: "below", style: { ...h, top: pos.y + size + GAP } };
}

export function FabAccessoryHost({ ctx }: { ctx: FabContext }) {
  const a = useSyncExternalStore(subscribe, () => anchor);
  const pos = useFabPos();
  const drag = useFabDrag();          // 小标也能拖：拖它就是挪整组（球 + 小标）
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  const [vw, setVw] = useState(() => (typeof window === "undefined" ? 1280 : window.innerWidth));
  const [vh, setVh] = useState(() => (typeof window === "undefined" ? 800 : window.innerHeight));
  useEffect(() => {
    const on = () => { setVw(window.innerWidth); setVh(window.innerHeight); };
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  // 小标多高：报给 lib/fabPosition，球贴顶 / 贴底时多空出这么多，小标才挨得到屏幕边。
  // 只在球也在这页时预留（球不在时小标自己站在球的位置，不需要让）；面板打开时小标让开，也不预留。
  const [hostEl, setHostEl] = useState<HTMLDivElement | null>(null);
  const list = fabAccessories(ctx);
  const shown = mounted && list.length > 0 && !a.hidden;
  const reserving = shown && a.present;
  useEffect(() => {
    if (!reserving || !hostEl) { setFabReserve(0); return; }
    const report = () => setFabReserve(hostEl.offsetHeight + GAP);
    report();
    if (typeof ResizeObserver === "undefined") return () => setFabReserve(0);
    const ro = new ResizeObserver(report);
    ro.observe(hostEl);
    return () => { ro.disconnect(); setFabReserve(0); };
  }, [reserving, hostEl]);
  if (!shown) return null;
  const place = hostPlacement(pos, vw, vh, a.present, fabSize());
  return createPortal(
    <div ref={setHostEl} className={"fab-acc-host" + (place.className ? " " + place.className : "")} style={place.style}>
      {list.map(({ id, Component }) => (
        <div key={id} className="fab-acc-item" {...drag}>
          <Suspense fallback={null}><Component /></Suspense>
        </div>
      ))}
    </div>,
    document.body,
  );
}
