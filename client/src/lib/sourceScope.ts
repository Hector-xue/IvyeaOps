/**
 * 报告页「数据源」下拉的第一项「全部已接的」（2026-12-10，ADR-0072）。
 *
 * 选它 = 默认那家出报告，其余已接的每家按统一口径取一遍核心指标、程序比对（交叉验证）；
 * 选某一家 = 只用那一家。选品、市场调研、打法推荐、关键词策略四页同一个意思、同一句文案，都从这里取。
 * 后端对应：services/cross_source.ALL / is_all / all_ids。
 */
import type { InsightChoice } from "../api/insight";

export const ALL_SOURCES = "all";
export const ALL_SOURCES_LABEL = "全部已接的";

/** 「全部已接的」这一项：n = 能核对数字的已接数据源家数（含出报告那家）。凑不够两家就灰掉、写明原因。 */
export function allSourcesChoice(primaryLabel: string, n: number): InsightChoice {
  const ready = n >= 2;
  return {
    id: ALL_SOURCES, label: ALL_SOURCES_LABEL, ready,
    note: ready ? "" : `能核对数字的数据源只接了 ${n} 家，接两家以上才能交叉验证`,
    sub: ready ? `${primaryLabel || "默认那家"}出报告，${n} 家交叉验证核心数字` : undefined,
  };
}
