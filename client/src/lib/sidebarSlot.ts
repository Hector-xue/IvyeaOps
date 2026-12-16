/**
 * 「侧边栏插槽」：某些板块进去之后整条侧边栏换成它自己的（Bot 中控台）。
 *
 * 这里只放约定和一个小状态：插槽组件拿到的 props、以及「回工作台」该回哪儿（进插槽之前最后待的页面）。
 * 哪个路径用哪个插槽登记在 layouts/sidebarSlots（那里可以懒加载页面；lib 不引用页面）。
 */
export type SidebarSlotProps = {
  /** 侧栏收成图标条了：只画图标 */
  collapsed: boolean;
  /** 点了侧栏里的链接（手机上要收起抽屉） */
  onNavigate: () => void;
};

const KEY = "ivyea-ops.sidebar.last-workbench";

/** 主侧栏那边每次换页记一下（插槽路径不记）。 */
export function rememberWorkbenchPath(path: string): void {
  try {
    sessionStorage.setItem(KEY, path);
  } catch {
    /* 无痕模式等：退回默认 */
  }
}

export function lastWorkbenchPath(): string {
  try {
    return sessionStorage.getItem(KEY) || "/console";
  } catch {
    return "/console";
  }
}
