// 两个来源沿用同一预警天数。网页只知道可售量，API 还可计算在途库存。
export const WARN_KEY = "ivyea-ops.inventory.warn-days";

export function inventoryWarningDays() {
  const n = Number(localStorage.getItem(WARN_KEY));
  return Number.isFinite(n) && n > 0 ? n : 21;
}
