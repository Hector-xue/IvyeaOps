// 两个来源沿用同一预警天数。商品列表按近 30 天销量估算。独立的 FBA 明细会核对在途库存。
export const WARN_KEY = "ivyea-ops.inventory.warn-days";

export function inventoryWarningDays() {
  const n = Number(localStorage.getItem(WARN_KEY));
  return Number.isFinite(n) && n > 0 ? n : 21;
}
