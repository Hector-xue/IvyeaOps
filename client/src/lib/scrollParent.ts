/**
 * 元素所在的滚动容器：最近一个 overflow-y 是 auto / scroll 的祖先，没有就是整页。
 * 工作台的主区（.content）自己滚，不是 window —— 直接 window.scrollTo 不会动，
 * 记 / 还原滚动位置都要先找对容器。
 */
export function scrollParent(el: Element | null): HTMLElement {
  for (let p = el?.parentElement; p; p = p.parentElement) {
    const oy = getComputedStyle(p).overflowY;
    if ((oy === "auto" || oy === "scroll") && p.scrollHeight > p.clientHeight) return p;
  }
  return (document.scrollingElement as HTMLElement) || document.documentElement;
}

/** 把元素顶端滚到容器可视区顶部（留 offset，躲开吸顶页头）；已经在上半屏就不动，force 时总是对齐。 */
export function revealTop(el: Element | null, offset = 88, force = false): void {
  if (!el) return;
  const sc = scrollParent(el);
  const top = el.getBoundingClientRect().top;
  const scTop = sc === document.scrollingElement ? 0 : sc.getBoundingClientRect().top;
  if (!force && top >= scTop + offset - 4 && top < scTop + sc.clientHeight * 0.5) return;
  sc.scrollTop += top - scTop - offset;
}
