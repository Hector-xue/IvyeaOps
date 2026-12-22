/**
 * 领星写操作里给人看的名字。
 *
 * 后端的护栏检查项、匹配方式都是英文代号（store_scope、negativeExact），
 * 工单详情和调预算抽屉原样显示过，读的人得自己猜是什么意思。
 */

export const CHECK_LABEL: Record<string, string> = {
  group_present: "广告组", delivery: "执行通道", change_known: "变更字段",
  store_scope: "店铺在可写范围",
  op_type_known: "操作类型",
  keyword_present: "关键词",
  campaign_present: "广告活动",
  match_type_valid: "匹配方式",
  change_magnitude: "改动幅度",
  launch_budget: "新品起步预算与暂停状态",
  value_positive: "新数值",
  state_valid: "状态",
  bid_bounds: "竞价上下限",
  cooldown: "冷却期",
};

export const MATCH_LABEL: Record<string, string> = {
  EXACT: "精确",
  PHRASE: "词组",
  BROAD: "广泛",
  negativeExact: "否定精确",
  negativePhrase: "否定词组",
};

export const checkLabel = (name: string) => CHECK_LABEL[name] || name;
export const matchLabel = (mt?: string | null) => (mt ? MATCH_LABEL[mt] || mt : "");
/** 否定匹配：加的是「不要这个词」，界面上用红色系标出来，和加词区分开。 */
export const isNegativeMatch = (mt?: string | null) => !!mt && /^negative/i.test(mt);

/** 复核人给的风险分 → 色调。阈值和后端 _RISK_THRESHOLD 无关，只决定颜色深浅。 */
export function riskTone(score: number | null | undefined): "good" | "warn" | "bad" {
  const s = typeof score === "number" ? score : 1;
  if (s <= 0.3) return "good";
  if (s <= 0.6) return "warn";
  return "bad";
}

export const STATE_LABEL: Record<string, string> = { enabled: "启用", paused: "暂停", archived: "归档" };
/** 下拉选项的显示名：匹配方式 / 状态翻成中文，空值是「不改」。 */
export const optionLabel = (v: string) => (v ? MATCH_LABEL[v] || STATE_LABEL[v] || v : "不改");
