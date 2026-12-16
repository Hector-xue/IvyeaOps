/**
 * 一次运行一根柱：高度 = 这次报了几条，颜色 = 结论（要处理 / 没问题 / 没数据 / 没跑成）。
 * 清单那一行（小）、总览的「跑得稳不稳」（中）、走势页（大，带悬停说明）共用这一个。
 */
import type { Verdict } from "../../../api/automation";

export type Bar = { count: number; verdict: Verdict; title?: string };

export default function RunBars({ points, height = 18, bar = 4, gap = 2, label }: {
  points: Bar[]; height?: number; bar?: number; gap?: number; label?: string;
}) {
  if (!points.length) return null;
  const max = Math.max(1, ...points.map((p) => p.count));
  return (
    <span className="rb" style={{ height, gap }} role="img"
          aria-label={label || `最近 ${points.length} 次：${points.map((p) => p.count).join("、")} 条`}>
      {points.map((p, i) => {
        // 没跑成画满高的浅红（一眼看出哪次挂了）；没问题 / 没数据只画一道底线
        const h = p.verdict === "error" ? height : p.count ? Math.max(3, Math.round((p.count / max) * height)) : 2;
        return <i key={i} className={"rb-" + p.verdict} style={{ width: bar, height: h }} title={p.title} />;
      })}
    </span>
  );
}
