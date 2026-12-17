/**
 * 小进度环：已到头的卡 / 总卡数。颜色写在 CSS 类里（SVG 的 stroke 属性不认 var()）。
 * 有卡等你时整环换成提醒色；全做完换成完成色。
 */
export default function Ring({ done, total, size = 18, tone = "" }: { done: number; total: number; size?: number; tone?: "" | "warn" | "good" | "bad" }) {
  const r = (size - 3) / 2;
  const c = 2 * Math.PI * r;
  const pct = total ? Math.min(1, done / total) : 0;
  const t = tone || (total && done >= total ? "good" : "");
  return (
    <svg className={"bw-ring" + (t ? " " + t : "")} width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden>
      <circle className="bw-ring-track" cx={size / 2} cy={size / 2} r={r} />
      <circle className="bw-ring-bar" cx={size / 2} cy={size / 2} r={r}
        style={{ strokeDasharray: `${c * pct} ${c}` }} transform={`rotate(-90 ${size / 2} ${size / 2})`} />
    </svg>
  );
}
