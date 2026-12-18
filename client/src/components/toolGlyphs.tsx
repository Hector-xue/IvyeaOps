/**
 * 分析工具的专用图标（2026-12-10）。
 *
 * 为什么自己画：分析工具页原来借用通用图标 —— 选品分析和竞品反查都是「地球」，ASIN 审计是一张普通
 * 文档，流量异动是「广告浪费」的下跌箭头，评论聚类是「助手」的问号气泡。形状和功能对不上，底色又按
 * 指标家族随机染成粉 / 灰 / 蓝，一页九个图标像九个来源拼起来的（用户：「都不是很搭，也不好看」）。
 *
 * 规则（每个图标都守）：
 * - 24 格、描边 = 调用方给的 strokeWidth（默认和 lucide 同为 1.75）、圆头圆角，和全站 lucide 图标同一笔触；
 * - 主体用 currentColor（底块给墨色），**每个图标只有一处**强调细节走 ``--ic-accent``（主题决定是品牌色
 *   还是中性灰），让一整页图标是一个家族；
 * - SVG 的 stroke / fill 属性不认 var()，强调色写在 CSS 类 ``.ivy-glyph-accent`` 上（见 ds-craft.css）。
 *
 * 这里只出形状；名字 → 组件的唯一映射仍在 Icon.tsx 的 ICONS 表里。
 */
import type { ComponentType } from "react";

export type GlyphProps = { size?: number; strokeWidth?: number; className?: string; "aria-hidden"?: boolean };

type Part =
  | { d: string; accent?: boolean; dot?: boolean }
  | { c: [number, number, number]; accent?: boolean; dot?: boolean }
  | { r: [number, number, number, number, number]; accent?: boolean };

function glyph(name: string, parts: Part[]): ComponentType<GlyphProps> {
  function Glyph({ size = 16, strokeWidth = 1.75, className, ...rest }: GlyphProps) {
    return (
      <svg xmlns="http://www.w3.org/2000/svg" width={size} height={size} viewBox="0 0 24 24" fill="none"
           stroke="currentColor" strokeWidth={strokeWidth} strokeLinecap="round" strokeLinejoin="round"
           className={"ivy-glyph" + (className ? " " + className : "")} aria-hidden={rest["aria-hidden"] ?? true}>
        {parts.map((p, i) => {
          const cls = [p.accent ? "ivy-glyph-accent" : "", "dot" in p && p.dot ? "ivy-glyph-dot" : ""].filter(Boolean).join(" ") || undefined;
          if ("d" in p) return <path key={i} d={p.d} className={cls} />;
          if ("c" in p) return <circle key={i} cx={p.c[0]} cy={p.c[1]} r={p.c[2]} className={cls} />;
          return <rect key={i} x={p.r[0]} y={p.r[1]} width={p.r[2]} height={p.r[3]} rx={p.r[4]} className={cls} />;
        })}
      </svg>
    );
  }
  Glyph.displayName = `Glyph(${name})`;
  return Glyph;
}

/** ASIN 深度审计：一页 Listing + 放大镜（逐项体检）。 */
export const AuditGlyph = glyph("audit", [
  { d: "M12 21H6.5A2.5 2.5 0 0 1 4 18.5v-13A2.5 2.5 0 0 1 6.5 3h6.6L18 7.9V10" },
  { d: "M13 3v4a1 1 0 0 0 1 1h4" },
  { d: "M7.5 10.5h5" },
  { d: "M7.5 14h2.5" },
  { c: [16.25, 16.25, 3.25], accent: true },
  { d: "m18.6 18.6 2.4 2.4", accent: true },
]);

/** 选品分析：漏斗（从海选到立项）+ 落下来的那一个。 */
export const SelectionGlyph = glyph("selection", [
  { d: "M3.5 4.5h17l-6.4 7.6v5.2L9.9 19.5v-7.4L3.5 4.5Z" },
  { c: [18.5, 18.5, 2], accent: true, dot: true },
]);

/** 广告搜索词诊断：一条输着字的搜索框（搜索词）+ 往下掉的那根线（烧钱不出单）。 */
export const AdTermsGlyph = glyph("adterms", [
  { r: [3, 2.5, 18, 8.5, 2.5] },
  { d: "M6.5 6.75h6" },
  { d: "M15.5 5v3.5" },
  { d: "M3.5 13.5 9 17l3.5-2.5 8 5", accent: true },
  { d: "M20.5 15.5v4h-4", accent: true },
]);

/** 关键词竞争：放大镜里一组高低不一的柱子（首页位置被谁占着）。 */
export const KeywordGlyph = glyph("keyword", [
  { c: [10.5, 10.5, 7] },
  { d: "m15.5 15.5 5 5" },
  { d: "M8 13v-1.5", accent: true },
  { d: "M10.5 13V8", accent: true },
  { d: "M13 13v-3", accent: true },
]);

/** 竞品反查：两个商品互相查（双向箭头）。 */
export const CompetitorGlyph = glyph("competitor", [
  { r: [3, 3, 8, 8, 2] },
  { r: [13, 13, 8, 8, 2] },
  { d: "M14.5 5H17a2 2 0 0 1 2 2v2.5", accent: true },
  { d: "m17 7.5 2 2 2-2", accent: true },
  { d: "M9.5 19H7a2 2 0 0 1-2-2v-2.5", accent: true },
  { d: "m7 16.5-2-2-2 2", accent: true },
]);

/** 流量异动诊断：一段心电图式的走势（异动）+ 右上角往下的箭头（掉量）。 */
export const TrafficGlyph = glyph("traffic", [
  { d: "M3 13.5h3.5L9 8.5l4 10 2.5-5H21" },
  { d: "M19 3.5v5", accent: true },
  { d: "m16.75 6.5 2.25 2.25 2.25-2.25", accent: true },
]);

/** 评论聚类：一个评论气泡里三团聚在一起的点。 */
export const ReviewsGlyph = glyph("reviews", [
  { d: "M20.5 11.5a8 8 0 0 1-11.6 7.1L3.5 20.5l1.8-5A8 8 0 1 1 20.5 11.5Z" },
  { c: [9, 12.5, 1.25], accent: true, dot: true },
  { c: [12.25, 9.25, 1.25], accent: true, dot: true },
  { c: [15, 12.75, 1.25], accent: true, dot: true },
]);

/** Listing 批量改写：叠着的两页 + 一支笔。 */
export const RewriteGlyph = glyph("rewrite", [
  { d: "M7 3.5h7.5A2.5 2.5 0 0 1 17 6v1" },
  { d: "M13 20.5H5.5A2.5 2.5 0 0 1 3 18V9.5A2.5 2.5 0 0 1 5.5 7h7A2.5 2.5 0 0 1 15 9.5v1" },
  { d: "M6.5 11.5h5" },
  { d: "M6.5 15h3" },
  { d: "m20.2 12.3-5.7 5.7-2.5.6.6-2.5 5.7-5.7a1.35 1.35 0 0 1 1.9 1.9Z", accent: true },
]);

/** 分析历史：逆时针的表盘。 */
export const HistoryGlyph = glyph("history", [
  { d: "M3.5 12a8.5 8.5 0 1 0 2.6-6.1L3.5 8.5" },
  { d: "M3.5 3.5v5h5" },
  { d: "M12 7.5V12l3 2", accent: true },
]);

/** 产品定义（规格级选品）：三根参数刻度，各定在一个位置；选中的那一档走强调色。 */
export const SpecGlyph = glyph("spec", [
  { d: "M4 6h2M10 6h10" },          // 刻度在旋钮处断开，空心旋钮里不穿线
  { d: "M4 12h9M17 12h3" },
  { d: "M4 18h5M13 18h7" },
  { c: [8, 6, 2] },
  { c: [15, 12, 2], accent: true },
  { c: [11, 18, 2] },
]);
