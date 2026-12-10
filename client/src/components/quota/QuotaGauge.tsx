/** 180° 分段仪表（参照 VibeBar）：一排短刻度，点亮的数量 = 已用比例（和各家官方页面一样看「用了多少」）。
 *  颜色走 style 不走 SVG 属性：SVG 的 stroke 属性不认 var()。 */
import type { Level } from "./format";

const TICKS = 31;

export default function QuotaGauge({ used, level, caption, sub }: {
  used: number | null; level: Level; caption: string; sub?: string;
}) {
  const on = used == null ? 0 : Math.round((Math.max(0, Math.min(100, used)) / 100) * TICKS);
  const cx = 120, cy = 118, r1 = 84, r2 = 104;
  return (
    <div className={"qg qg-" + level}>
      <svg viewBox="0 0 240 132" role="img" aria-label={`已用 ${used ?? "—"}%`}>
        {Array.from({ length: TICKS }, (_, i) => {
          const a = Math.PI - (i / (TICKS - 1)) * Math.PI;
          const cos = Math.cos(a), sin = Math.sin(a);
          return (
            <line key={i} x1={cx + r1 * cos} y1={cy - r1 * sin} x2={cx + r2 * cos} y2={cy - r2 * sin}
                  className={i < on ? "qg-tick on" : "qg-tick"} />
          );
        })}
      </svg>
      <div className="qg-center">
        <b className="qg-num">{used == null ? "—" : Math.round(used)}<small>%</small></b>
        <span className="qg-cap">{caption}</span>
      </div>
      {sub && <span className="qg-sub">{sub}</span>}
    </div>
  );
}
