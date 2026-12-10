/**
 * 悬浮球旁边的「小标」挂位：随悬浮球一起被拖到哪儿就跟到哪儿，点开各自弹自己的东西。
 *
 * 三方互不认识：
 *   · 悬浮球（layouts/IvyeaAgentDock）只发布自己的位置 —— publishFabAnchor()，不知道上面挂了什么；
 *   · 小标（如 components/quota/QuotaFab）只登记自己 —— registerFabAccessory()，在 src/widgets 里集中登记；
 *   · 外壳（MainLayout）只渲染 <FabAccessoryHost />，不知道有哪些小标。
 * 加一个小标 = 写组件 + 在 widgets/index.ts 登记一行；悬浮球和外壳都不用改。
 *
 * 悬浮球在任务台 / 终端 / 智能体这几页不显示，小标照样在（停在悬浮球平时的位置）—— 看额度不该挑页面。
 * 和悬浮球一样挂到 body：放在 #root 里会被外观设置的 zoom 缩放，fixed 定位跟着错位。
 */
import { Suspense, useEffect, useState, useSyncExternalStore, type ComponentType, type CSSProperties } from "react";
import { createPortal } from "react-dom";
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

// ── 悬浮球位置（左上角坐标，视口像素；null = 默认停在右下角）──────────────────

export const FAB_SIZE = 52;
const FAB_MARGIN = 22;
const GAP = 8;

interface Anchor { pos: { x: number; y: number } | null; hidden: boolean }
let anchor: Anchor = { pos: null, hidden: false };
const listeners = new Set<() => void>();

export function publishFabAnchor(pos: { x: number; y: number } | null, hidden: boolean): void {
  if (anchor.pos?.x === pos?.x && anchor.pos?.y === pos?.y && anchor.hidden === hidden) return;
  anchor = { pos, hidden };
  listeners.forEach((l) => l());
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

/** 小标放在悬浮球正上方；悬浮球贴着顶边时放到下方。纯函数，方便单测。 */
export function hostStyle(pos: { x: number; y: number } | null): CSSProperties {
  if (!pos) return { right: FAB_MARGIN, bottom: FAB_MARGIN + FAB_SIZE + GAP, width: FAB_SIZE };
  const cx = pos.x + FAB_SIZE / 2;
  return pos.y < 64
    ? { left: cx, top: pos.y + FAB_SIZE + GAP, transform: "translateX(-50%)" }
    : { left: cx, top: pos.y - GAP, transform: "translate(-50%, -100%)" };
}

export function FabAccessoryHost({ ctx }: { ctx: FabContext }) {
  const a = useSyncExternalStore(subscribe, () => anchor);
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  const list = fabAccessories(ctx);
  if (!mounted || !list.length || a.hidden) return null;
  return createPortal(
    <div className="fab-acc-host" style={hostStyle(a.pos)}>
      {list.map(({ id, Component }) => <Suspense key={id} fallback={null}><Component /></Suspense>)}
    </div>,
    document.body,
  );
}
