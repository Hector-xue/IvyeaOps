// 各板块顶部的色调（v4.1d，ADR-0054）：内容区顶部铺一层很淡的渐变，颜色按板块固定。
// 只给常春藤主题用（refine.css 的 .content[data-tone]）；其余主题不读这个属性。
//
// 颜色取自图表的四个家族色，按板块的主要内容分配：
//   数据看板：经营分析 = 绿（销售）、市场看板 = 蓝（流量 / 搜索）、我的店铺 = 紫（首屏是广告）
//   研究与打法：市场调研 = 蓝、打法推荐 = 橙
//   内容与工具：Listing = 紫、图片翻译 = 蓝、分析工具 = 橙
// 其余页面（任务台、收件箱、系统页……）用品牌绿，浓度低一档（data-tone="brand"）。
// 终端、外部智能体这类整页铺满的界面不铺。

const TONES: Record<string, string> = {
  "/bi": "sales",
  "/dashboard": "traffic",
  "/store": "ads",
  "/market": "traffic",
  "/shopping": "traffic",
  "/playbook": "refund",
  "/keywords": "refund",
  "/listing": "ads",
  "/image-translate": "traffic",
  "/tools": "refund",
  "/brain": "sales",
};

const NONE = new Set(["/terminal", "/agents"]);

/** 返回 data-tone 的值；空串表示这一页不铺。 */
export function pageTone(pathname: string): string {
  if (NONE.has(pathname)) return "";
  if (pathname.startsWith("/asin/")) return "traffic";
  return TONES[pathname] || "brand";
}
