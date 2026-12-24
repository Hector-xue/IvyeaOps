/**
 * 打开「系统配置」对话框的全局入口。
 *
 * 对话框本身挂在 layouts/SettingsDialog（它要懒加载整个设置页）；任何组件、页面想把用户带去
 * 填某项配置，只派发这里的事件，不 import 对话框 —— 否则通用组件就得依赖页面（ADR-0062）。
 */

/** 打开设置对话框。detail.section 可选，用来直接落到某个分区。 */
export const OPEN_SETTINGS_EVENT = "ivyea-ops:open-settings";

/** 对话框左栏点了某一项时派发：对应的折叠块要先展开，滚动才有目标。detail = 分区 id。 */
export const HS_FOLD_OPEN_EVENT = "ivyea-ops:hs-fold-open";

export function openSettings(section?: string) {
  window.dispatchEvent(new CustomEvent(OPEN_SETTINGS_EVENT, { detail: { section } }));
}

/** 在当前设置页或对话框内展开相邻分区，不重复打开另一层对话框。 */
export function showSettingsSection(id: string) {
  const blocks = document.querySelectorAll<HTMLElement>("#"+CSS.escape(id));
  const target = blocks.item(blocks.length - 1);
  if (!target) { openSettings(id); return; }
  window.dispatchEvent(new CustomEvent(HS_FOLD_OPEN_EVENT, {detail:id}));
  requestAnimationFrame(() => target.scrollIntoView({block:"start"}));
}
