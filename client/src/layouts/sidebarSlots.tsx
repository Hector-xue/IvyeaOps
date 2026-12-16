/**
 * 哪些路径进去之后侧边栏整条换掉（见 lib/sidebarSlot）。MainLayout 只调 {@link sidebarSlotFor}，
 * 不认识任何具体页面；加一个新的插槽 = 这里加一行。
 */
import type { ComponentType } from "react";
import { lazyRetry } from "../lib/lazyRetry";
import type { SidebarSlotProps } from "../lib/sidebarSlot";

type Slot = { prefix: string; Component: ComponentType<SidebarSlotProps> };

const SLOTS: Slot[] = [
  { prefix: "/bots", Component: lazyRetry(() => import("../pages/bots/BotSidebar")) },
];

export function sidebarSlotFor(pathname: string): Slot | null {
  return SLOTS.find((s) => pathname === s.prefix || pathname.startsWith(s.prefix + "/")) || null;
}
