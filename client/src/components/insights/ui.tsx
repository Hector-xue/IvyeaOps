// 利润 / 库存 / ASIN 详情 / 收件箱共用的小件。样式在 styles/overhaul.css 的「ov-」段。
import { Link } from "react-router-dom";

/** 金额按店铺自己的币种显示 —— 不同币种永远不在同一个数里相加。 */
export function fmtMoney(v: number | null | undefined, currency = ""): string {
  if (v == null || !Number.isFinite(v)) return "—";
  if (currency) {
    try {
      return new Intl.NumberFormat("zh-CN", {
        style: "currency", currency, maximumFractionDigits: currency === "JPY" ? 0 : 2,
      }).format(v);
    } catch {
      /* 认不出的币种代码：退回纯数字 + 代码 */
    }
  }
  return `${v.toLocaleString("zh-CN", { maximumFractionDigits: 2 })}${currency ? " " + currency : ""}`;
}

export function fmtPct(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}

export function fmtNum(v: number | null | undefined, digits = 0): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return v.toLocaleString("zh-CN", { maximumFractionDigits: digits });
}

/** ISO 时间 / 秒 / 毫秒 → 「11-12 15:51」，今年省略年份。 */
export function fmtWhen(v: string | number | null | undefined): string {
  if (v == null || v === "") return "";
  const d = typeof v === "number" ? new Date(v > 1e12 ? v : v * 1000) : new Date(v);
  if (Number.isNaN(d.getTime())) return String(v);
  const p = (n: number) => String(n).padStart(2, "0");
  const md = `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  return d.getFullYear() === new Date().getFullYear() ? md : `${d.getFullYear()}-${md}`;
}

/**
 * 连不上数据源时的说明条。**旧数据不能冒充新数据**：日期和失败原因都要写出来，
 * 并给一个去修的入口。
 */
export function StaleBanner({ reason, syncedAt, fixLink }: { reason: string; syncedAt?: string; fixLink?: string }) {
  if (!reason) return null;
  return (
    <div className="ov-stale" role="status">
      <b>领星暂时连不上</b>
      <span>{syncedAt ? `下面是 ${fmtWhen(syncedAt)} 的数据。` : "下面是最近一次拉到的数据。"}</span>
      <span className="ov-stale-why" title={reason}>{reason}</span>
      {fixLink && <Link to={fixLink} className="ov-stale-fix">怎么修</Link>}
    </div>
  );
}

export function Kpi({ label, value, tone, hint }: { label: string; value: string | number; tone?: "bad" | "warn" | "good"; hint?: string }) {
  return (
    <div className={"ov-kpi" + (tone ? " " + tone : "")} title={hint}>
      <div className="ov-kpi-v">{value}</div>
      <div className="ov-kpi-l">{label}</div>
    </div>
  );
}

export function AsinLink({ asin, marketplace }: { asin: string; marketplace?: string }) {
  if (!asin) return <span className="ov-muted">—</span>;
  const q = marketplace ? `?marketplace=${encodeURIComponent(marketplace)}` : "";
  return <Link className="ov-asin" to={`/asin/${encodeURIComponent(asin)}${q}`}>{asin}</Link>;
}

export function Chips<T extends string>({ value, onChange, options }: {
  value: T; onChange: (v: T) => void; options: { value: T; label: string; count?: number }[];
}) {
  return (
    <div className="ov-chips" role="tablist">
      {options.map((o) => (
        <button key={o.value} role="tab" aria-selected={value === o.value}
                className={"ov-chip" + (value === o.value ? " active" : "")}
                onClick={() => onChange(o.value)}>
          {o.label}{o.count != null && <span className="ov-chip-n">{o.count}</span>}
        </button>
      ))}
    </div>
  );
}

/**
 * 没拉到数据的店铺。同一个原因（凭证失效时 9 个店都是同一个 2001013）只说一次，
 * 而不是把同一句报错重复九遍。
 */
export function FailedStores({ stores }: { stores: { store: string; error?: string }[] }) {
  const failed = stores.filter((x) => x.error);
  if (!failed.length) return null;
  const byErr = new Map<string, string[]>();
  for (const x of failed) byErr.set(x.error || "", [...(byErr.get(x.error || "") || []), x.store]);
  return (
    <div className="ov-muted ov-more">
      {[...byErr.entries()].map(([e, names]) => (
        <div key={e}>{names.length > 3 ? `${names.slice(0, 3).join("、")} 等 ${names.length} 个店铺` : names.join("、")}没有可用数据：{e}</div>
      ))}
    </div>
  );
}
