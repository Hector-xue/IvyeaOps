import type { AsinPulse, PulseDelta } from "../../../api/home";
import { amazonDp } from "../../../lib/marketplaces";
import { symOfMarketplace } from "../lingxingCurrency";
import { Link } from "react-router-dom";
import Icon from "../../../components/Icon";
import { Button, CopyCode, Delta as DsDelta, Notice, Pill, Skeleton, Thumb } from "../../../components/ds";

export type AsinState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ok"; pulse: AsinPulse; delta: PulseDelta; ts: number; cached?: boolean }
  | { kind: "err"; msg: string };

function fmtVol(v: number | null | undefined): string {
  if (v == null) return "—";
  if (v >= 1_000_000) return (v / 1_000_000).toFixed(1) + "M";
  if (v >= 1_000) return (v / 1_000).toFixed(1) + "K";
  return String(Math.round(v));
}

/** 价格 0 = 数据源没取到在售价（无购物车 / 缺货 / 下架），不是"免费"，显示成 — 。
 *  符号跟站点走：日本站不该显示 $。 */
function fmtPrice(v: number | null | undefined, marketplace: string): string {
  if (v == null || v <= 0) return "—";
  const sym = symOfMarketplace(marketplace);
  return sym + (sym === "¥" ? Math.round(v).toLocaleString("en-US") : v.toFixed(2));
}

function fmtWhen(ts: number): string {
  const d = new Date(ts);
  const today = new Date();
  const sameDay = d.toDateString() === today.toDateString();
  return sameDay
    ? d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
}

/** 环比：排名数字变大是坏事；月销、评论涨是好事；价格只说方向不判好坏（涨价对竞品和自己意义相反）。 */
function Delta({ v, kind }: { v?: number; kind?: "price" | "bsr" | "count" }) {
  if (v == null || v === 0) return null;
  const up = v > 0;
  const mag = kind === "price" ? Math.abs(v).toFixed(2) : fmtVol(Math.abs(v));
  const tone = kind === "price" ? "flat" : kind === "bsr" ? (up ? "bad" : "good") : (up ? "good" : "bad");
  return <DsDelta text={mag} up={up} tone={tone} />;
}

export default function AsinCard({ asin, label, marketplace, state, onRemove, onRefresh }: {
  asin: string;
  label?: string;
  marketplace: string;
  state: AsinState;
  onRemove: () => void;
  onRefresh?: () => void;
}) {
  // 后端总会给 current / delta，但缓存里的老记录可能缺字段：缺了就当没有，不能让整页白屏。
  const pulse = state.kind === "ok" ? state.pulse ?? null : null;
  const delta = (state.kind === "ok" ? state.delta : null) ?? {};
  const title = pulse?.title || label || asin;
  const busy = state.kind === "loading";

  return (
    <article className="dsx-card ac">
      <div className="ac-hd">
        <Thumb image={pulse?.image} size={52} label={title} />
        <div className="ac-id">
          {/* 标题点进 ASIN 详情（走势、变化、我的库存利润、相关 Listing 都在那一页）。 */}
          <Link className="ac-title" title={title}
                to={`/asin/${encodeURIComponent(asin)}?marketplace=${encodeURIComponent(marketplace)}`}>{title}</Link>
          <span className="ac-sub">
            <CopyCode text={asin} />
            {pulse?.brand && <span>· {pulse.brand}</span>}
            <a href={amazonDp(asin, marketplace)} target="_blank" rel="noreferrer" className="cw-amz">亚马逊</a>
          </span>
        </div>
        <div className="ac-actions">
          {onRefresh && state.kind !== "idle" && (
            <button className="ac-icon" onClick={onRefresh} disabled={busy} title="实时刷新（消耗 1 次数据源调用）" aria-label="刷新">
              <Icon name="regenerate" size={15} className={busy ? "ac-spin" : undefined} />
            </button>
          )}
          <button className="ac-icon" onClick={onRemove} title="移除" aria-label="移除"><Icon name="close" size={15} /></button>
        </div>
      </div>

      {state.kind === "idle" && (
        <div className="ac-idle">
          <span>还没拉过这个 ASIN 的数据</span>
          <Button size="sm" icon="regenerate" onClick={onRefresh}>拉取（1 次调用）</Button>
        </div>
      )}
      {state.kind === "loading" && <Skeleton rows={3} height={18} />}
      {state.kind === "err" && <Notice tone="bad">{state.msg}</Notice>}
      {state.kind === "ok" && pulse?.error && <Notice tone="bad">{pulse.error}</Notice>}

      {state.kind === "ok" && pulse && !pulse.error && (
        <>
          <dl className="ac-metrics">
            <div><dt>价格</dt><dd><span className="dsx-num">{fmtPrice(pulse!.price, marketplace)}</span><Delta v={delta.price} kind="price" /></dd></div>
            <div>
              <dt title={pulse!.bsr_category || undefined}>{pulse!.bsr_category ? `BSR · ${pulse!.bsr_category}` : "BSR 排名"}</dt>
              <dd><span className="dsx-num">{pulse!.bsr != null ? "#" + fmtVol(pulse!.bsr) : "—"}</span><Delta v={delta.bsr} kind="bsr" /></dd>
              {pulse!.sub_rank != null && <small className="dsx-num">子类 #{fmtVol(pulse!.sub_rank)}</small>}
            </div>
            <div><dt>估算月销</dt><dd><span className="dsx-num">{fmtVol(pulse!.est_sales)}</span><Delta v={delta.est_sales} kind="count" /></dd></div>
            <div><dt>评分</dt><dd><span className="dsx-num">{pulse!.rating != null ? pulse!.rating.toFixed(1) : "—"}</span>{pulse!.rating != null && <span className="ac-star">★</span>}</dd></div>
            <div><dt>评论数</dt><dd><span className="dsx-num">{fmtVol(pulse!.review_count)}</span><Delta v={delta.review_count} kind="count" /></dd></div>
            <div><dt>变体</dt><dd><span className="dsx-num">{pulse!.variations != null ? pulse!.variations : "—"}</span></dd></div>
          </dl>

          <div className="ac-foot">
            <span className="ac-badges">
              {pulse!.coupon ? <Pill tone="brand">Coupon</Pill> : null}
              {pulse!.deal ? <Pill tone="warn">活动中</Pill> : null}
            </span>
            <span className="ac-when"><i className={"dsx-dot " + (state.cached ? "idle" : "good")} />{state.cached ? `缓存 · ${fmtWhen(state.ts)}` : `${fmtWhen(state.ts)} 实时`}</span>
          </div>
        </>
      )}
    </article>
  );
}
