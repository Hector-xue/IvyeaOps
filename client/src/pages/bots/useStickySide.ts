/**
 * 两栏页面的右栏「钉住」：吸顶页头下面停住、自己有滚动条，不再跟着中间一起滚。
 *
 * 为什么要量：右栏如果跟着整页滚，中间长了右边就是一片空白，右边长了中间就是一片空白。
 * 钉住 + 自己滚之后，页面长度只由中间决定；右栏高度封顶在「页头以下的可视区」。
 * 页头高度各主题不同（朱墨的页头外面还包一圈白卡），所以不写死，按真实页头量：
 * 写到 --bx-stick（sticky 的 top，相对滚动容器的内容框）和 --bx-side-h（右栏最大高度）。
 * 窄屏右栏落到下面、不钉，CSS 里自己不读这两个变量。
 *
 * 返回回调 ref：右栏常常等数据到了才渲染（工作单页先显示「读取中」），对象 ref 在挂载那一刻还是空的。
 */
import { useCallback, useRef } from "react";

const GAP = 14;

export function useStickySide() {
  const stop = useRef<(() => void) | null>(null);
  return useCallback((el: HTMLElement | null) => {
    stop.current?.();
    stop.current = null;
    const box = el?.closest<HTMLElement>(".content");
    if (!el || !box) return;
    const measure = () => {
      const head = box.querySelector<HTMLElement>(".dsx-head");
      const pad = parseFloat(getComputedStyle(box).paddingTop) || 0;
      const hs = head ? getComputedStyle(head) : null;
      // 页头吸住时停在它自己的 top（从滚动容器的内容框算，一般是负的 padding，各主题不一样）；右栏停在它下沿再往下 GAP
      const stick = hs?.position === "sticky" ? (parseFloat(hs.top) || 0) + head!.offsetHeight + GAP : 0;
      el.style.setProperty("--bx-stick", `${Math.round(stick)}px`);
      // 首屏网格常比吸顶后的页头多一段间距，按正常文档流预留。CSS zoom 下统一用布局像素。
      const grid = el.parentElement;
      const scale = box.getBoundingClientRect().width / box.offsetWidth || 1;
      const start = grid ? (grid.getBoundingClientRect().top - box.getBoundingClientRect().top) / scale + box.scrollTop : 0;
      const room = box.clientHeight - Math.max(pad + stick, start) - GAP;
      el.style.setProperty("--bx-side-h", `${Math.max(142, Math.floor(room))}px`);
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(box);
    if (el.parentElement) ro.observe(el.parentElement);
    const head = box.querySelector<HTMLElement>(".dsx-head");
    if (head) ro.observe(head);
    stop.current = () => ro.disconnect();
  }, []);
}
