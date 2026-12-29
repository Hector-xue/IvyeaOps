/** 规则读数必须带供应商报表币种。旧版响应没有单位，不能按站点猜。 */
export function ruleAmount(value: number | null, currency: string | null): string {
  if (!currency || !/^[A-Z]{3}$/.test(currency) || value == null || !Number.isFinite(value)) return "待核实";
  const unit = new Intl.NumberFormat("zh-CN", {style:"currency", currency, currencyDisplay:"code"});
  const digits = unit.resolvedOptions().minimumFractionDigits ?? 2;
  if (value > 0 && value < 10 ** -digits) return "< " + unit.format(10 ** -digits);
  return unit.format(value);
}

export function spendChange(saved: number | null, currency: string | null): string {
  if (saved == null || !currency || !Number.isFinite(saved)) return "币种缺失或不一致，无法汇总花费变化";
  if (saved === 0) return "花费持平 " + ruleAmount(0, currency);
  return (saved > 0 ? "花费减少 " : "花费增加 ") + ruleAmount(Math.abs(saved), currency);
}
