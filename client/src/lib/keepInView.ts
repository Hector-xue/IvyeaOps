/**
 * 下拉菜单默认从按钮左边缘往右展开。按钮靠右（页头右上角的站点、数据源选择）时，
 * 菜单会伸出窗口、右边被裁掉一截。挂到菜单的 ref 上：打开时量一次，伸出去了就改成
 * 和按钮右边对齐。getBoundingClientRect 拿到的是屏幕坐标，和 clientWidth 同一坐标系，
 * 界面放大（#root 的 zoom）时也成立。
 */
export function keepInView(el: HTMLElement | null): void {
  if (!el) return;
  requestAnimationFrame(() => {
    if (!el.isConnected) return;
    const vw = document.documentElement.clientWidth;
    const r = el.getBoundingClientRect();
    if (r.right > vw - 8) {
      el.style.left = "auto";
      el.style.right = "0";
    }
  });
}
