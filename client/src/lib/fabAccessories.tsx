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
import { useFabDrag, useFabPos, type FabPos } from "./fabPosition";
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
const FAB_INSET = 20;           // 没拖过时球离右下角的距离（和 ivyea-agent-dock.css 一致）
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

/**
 * 小标的位置。球在：放在球上方（球贴着顶边时放到下方）；球不在这页（任务台 / 外部智能体本身就是对话页）：
 * 小标自己站到球的位置上。横向不居中：小标可能比球宽（「5h 83% | 周 56%」），居中会伸出屏幕边 ——
 * 球在屏幕右半边 → 右缘对齐、往左长；左半边反过来。纯函数，方便单测。
 */
export function hostStyle(pos: FabPos | null, vw: number, present = true, size = FAB_SIZE): CSSProperties {
  if (!pos) {
    // --fab-lift：页面底部有工具条时整体上让（fab-accessories.css），和球的默认位置一起让
    const bottom = present ? FAB_INSET + size + GAP : FAB_INSET;
    return { right: FAB_INSET, bottom: `calc(${bottom}px + var(--fab-lift, 0px))`, alignItems: "flex-end" };
  }
  const rightSide = pos.x + size / 2 > vw / 2;
  const h: CSSProperties = rightSide
    ? { right: Math.max(4, vw - pos.x - size), alignItems: "flex-end" }
    : { left: Math.max(4, pos.x), alignItems: "flex-start" };
  if (!present) return { ...h, top: pos.y + size, transform: "translateY(-100%)" };
  return pos.y < 64
    ? { ...h, top: pos.y + size + GAP }
    : { ...h, top: pos.y - GAP, transform: "translateY(-100%)" };
}

export function FabAccessoryHost({ ctx }: { ctx: FabContext }) {
  const a = useSyncExternalStore(subscribe, () => anchor);
  const pos = useFabPos();
  const drag = useFabDrag();          // 小标也能拖：拖它就是挪整组（球 + 小标）
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  const [vw, setVw] = useState(() => (typeof window === "undefined" ? 1280 : window.innerWidth));
  useEffect(() => {
    const on = () => setVw(window.innerWidth);
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  const list = fabAccessories(ctx);
  if (!mounted || !list.length || a.hidden) return null;
  return createPortal(
    <div className="fab-acc-host" style={hostStyle(pos, vw, a.present)}>
      {list.map(({ id, Component }) => (
        <div key={id} className="fab-acc-item" {...drag}>
          <Suspense fallback={null}><Component /></Suspense>
        </div>
      ))}
    </div>,
    document.body,
  );
}
