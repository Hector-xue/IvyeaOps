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
import { fabSize, useFabDrag, useFabPos, type FabPos } from "./fabPosition";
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

/** 球离顶 / 底边不到这么多就算「贴边」。 */
const EDGE = 64;

export interface HostPlacement { className: string; style: CSSProperties }

/**
 * 小标摆在哪。纯函数，方便单测。
 *
 * - **球贴着顶边或底边**（包括没拖过的默认右下角）：小标放到球**旁边**，和球的顶边 / 底边对齐 —— 一起贴着边，
 *   不悬在半空里挡内容（2026-12-10 用户：「贴底和贴顶的时候让长条标挨着底和顶不是更好吗」）。
 *   旁边放不下（窄屏上球拖到了中间）才退回上下叠。
 * - **球在中间**：叠在球上方。
 * - **球不在这页**（任务台 / 外部智能体本身就是对话页）：小标自己站到球的位置上。
 * 横向不居中：小标比球宽（「5h 83% | 周 56%」），居中会伸出屏幕边 —— 球在右半边 → 右缘对齐、往左长；左半边反过来。
 *
 * 没拖过时的默认位置交给 CSS（.fab-acc-host.is-default，见 fab-accessories.css）：球的大小和边距在手机上不一样，
 * 还要让开底部工具条和安全区，写死像素必然和球对不齐。
 */
export function hostPlacement(pos: FabPos | null, vw: number, vh: number, present = true,
                              size = FAB_SIZE, width = 0): HostPlacement {
  if (!pos) return { className: present ? "is-default beside" : "is-default solo", style: {} };
  const rightSide = pos.x + size / 2 > vw / 2;
  const h: CSSProperties = rightSide
    ? { right: Math.max(4, vw - pos.x - size), alignItems: "flex-end" }
    : { left: Math.max(4, pos.x), alignItems: "flex-start" };
  if (!present) return { className: "", style: { ...h, top: pos.y + size, transform: "translateY(-100%)" } };

  const nearTop = pos.y < EDGE;
  const nearBottom = pos.y + size > vh - EDGE;
  if (nearTop || nearBottom) {
    const room = rightSide ? pos.x - GAP - 4 : vw - (pos.x + size + GAP) - 4;
    if (width <= room) {
      const side: CSSProperties = rightSide
        ? { right: vw - pos.x + GAP, alignItems: "flex-end" }
        : { left: pos.x + size + GAP, alignItems: "flex-start" };
      return nearTop
        ? { className: "beside", style: { ...side, top: pos.y } }
        : { className: "beside", style: { ...side, top: pos.y + size, transform: "translateY(-100%)" } };
    }
  }
  return nearTop
    ? { className: "", style: { ...h, top: pos.y + size + GAP } }
    : { className: "", style: { ...h, top: pos.y - GAP, transform: "translateY(-100%)" } };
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
  // 小标自己多宽：放不放得进球旁边要靠它判断（宽度随额度数字变，量出来的才准）
  const [width, setWidth] = useState(0);
  const [hostEl, setHostEl] = useState<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!hostEl || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => setWidth(hostEl.offsetWidth));
    ro.observe(hostEl);
    setWidth(hostEl.offsetWidth);
    return () => ro.disconnect();
  }, [hostEl]);
  const list = fabAccessories(ctx);
  if (!mounted || !list.length || a.hidden) return null;
  const place = hostPlacement(pos, vw, vh, a.present, fabSize(), width);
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
