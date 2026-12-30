import { Link } from "react-router-dom";
import type { AsinPulse, PulseDelta } from "../../../api/home";
import { amazonDp } from "../../../lib/marketplaces";
import { symOfMarketplace } from "../lingxingCurrency";
import Icon from "../../../components/Icon";
import { Button, CopyCode, Pill, Thumb } from "../../../components/ds";

/**
 * 竞品 / 自有 ASIN：一行一个商品的表格（原来是一格一张的大卡片）。
 *
 * 为什么改成表：监控的 ASIN 一多，卡片两三排就翻不到底，而且同一个指标散在每张卡的不同位置，
 * 比不了。表格每一列是同一个指标，竖着一扫就知道谁贵、谁卖得多、谁排名掉了；商品图放在第一列，
 * 认商品靠图比靠 ASIN 快得多。
 */

export type AsinState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ok"; pulse: AsinPulse; delta: PulseDelta; ts: number; cached?: boolean }
  | { kind: "err"; msg: string };

export interface AsinRowData {
  id: string | number;
  asin: string;
  label?: string;
  state: AsinState;
}

function fmtVol(v: number | null | undefined): string {
  if (v == null) return "—";
  if (v >= 1_000_000) return (v / 1_000_000).toFixed(1) + "M";
  if (v >= 10_000) return (v / 1_000).toFixed(1) + "K";
  return Math.round(v).toLocaleString("en-US");
}

/** 价格 0 = 数据源没取到在售价（无购物车 / 缺货 / 下架），不是"免费"，显示成 — 。符号跟站点走。 */
function fmtPrice(v: number | null | undefined, marketplace: string): string {
  if (v == null || v <= 0) return "—";
  const sym = symOfMarketplace(marketplace);
  return sym + (sym === "¥" ? Math.round(v).toLocaleString("en-US") : v.toFixed(2));
}

function fmtWhen(ts: number): string {
  const d = new Date(ts);
  const sameDay = d.toDateString() === new Date().toDateString();
  return sameDay
    ? d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false })
    : d.toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
}

/** 环比：排名数字变大是坏事；月销、评论涨是好事；价格只说方向不判好坏（涨价对竞品和自己意义相反）。 */
function Change({ v, kind }: { v?: number; kind: "price" | "rank" | "count" }) {
  if (v == null || v === 0) return null;
  const up = v > 0;
  const mag = kind === "price" ? Math.abs(v).toFixed(2) : fmtVol(Math.abs(v));
  const tone = kind === "price" ? "flat" : kind === "rank" ? (up ? "bad" : "good") : (up ? "good" : "bad");
  return <span className={"amx-chg " + tone}><Icon name={up ? "trend-up" : "trend-down"} size={12} strokeWidth={2} />{mag}</span>;
}

/** data-label：手机上表头藏起来，每个数字前面靠它写「价格」「月销」。 */
function Num({ label, children, change }: { label: string; children: React.ReactNode; change?: React.ReactNode }) {
  return <td className="amx-num" data-label={label}><span className="dsx-num">{children}</span>{change}</td>;
}

export default function AsinTable({ rows, marketplace, onRefresh, onRemove, warehouse, historyOnly }: {
  warehouse?: boolean;
  historyOnly?: boolean;
  rows: AsinRowData[];
  marketplace: string;
  onRefresh: (asin: string) => void;
  onRemove: (row: AsinRowData) => void;
}) {
  return (
    <div className="dsx-table-wrap amx-wrap">
      <table className="dsx-table amx">
        <thead>
          <tr>
            <th className="amx-prod">商品</th>
            <th className="amx-num">价格</th>
            <th className="amx-num">类目排名</th>
            <th className="amx-num">月销</th>
            <th className="amx-num">评分</th>
            <th className="amx-num">评论</th>
            <th className="amx-num">变体</th>
            <th className="amx-when">更新</th>
            {!historyOnly && <th className="amx-act" aria-label="操作" />}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const st = r.state;
            const pulse = st.kind === "ok" ? st.pulse ?? null : null;
            const delta = (st.kind === "ok" ? st.delta : null) ?? {};
            const title = pulse?.title || r.label || r.asin;
            const busy = st.kind === "loading";
            const ok = st.kind === "ok" && pulse && !pulse.error;
            const err = st.kind === "err" ? st.msg : st.kind === "ok" && pulse?.error ? pulse.error : "";
            return (
              <tr key={r.id} className={busy ? "busy" : ""}>
                <td className="amx-prod">
                  <div className="amx-prod-in">
                    <Thumb image={pulse?.image} size={44} label={title} />
                    <div className="amx-id">
                      {/* 标题点进 ASIN 详情（走势、变化、我的库存利润、相关 Listing 都在那一页） */}
                      {historyOnly ? <span className="amx-title">{title}</span> : <Link className="amx-title" title={title}
                        to={`/asin/${encodeURIComponent(r.asin)}?marketplace=${encodeURIComponent(marketplace)}`}>{title}</Link>}
                      <span className="amx-sub">
                        <CopyCode text={r.asin} />
                        {pulse?.brand && <span className="amx-brand">{pulse.brand}</span>}
                        {pulse?.coupon ? <Pill tone="brand">Coupon</Pill> : null}
                        {pulse?.deal ? <Pill tone="warn">活动中</Pill> : null}
                        <a href={amazonDp(r.asin, marketplace)} target="_blank" rel="noreferrer" className="amx-amz"
                          title="在亚马逊打开">亚马逊 ↗</a>
                      </span>
                    </div>
                  </div>
                </td>
                {ok ? (
                  <>
                    <Num label="价格" change={<Change v={delta.price} kind="price" />}>{fmtPrice(pulse!.price, marketplace)}</Num>
                    <td className="amx-num amx-rank" data-label="类目排名" title={pulse!.bsr_category || undefined}>
                      <span className="dsx-num">{pulse!.bsr != null ? "#" + fmtVol(pulse!.bsr) : "—"}</span>
                      <Change v={delta.bsr} kind="rank" />
                      {pulse!.bsr_category && <small>{pulse!.bsr_category}</small>}
                      {/* 同时有大类和子类排名时（卖家精灵、或 Sorftime 两级都给排名）子类也要看得到 */}
                      {pulse!.sub_rank != null && (
                        <small title={pulse!.sub_category || undefined}>
                          子类 #{fmtVol(pulse!.sub_rank)}{pulse!.sub_category ? ` · ${pulse!.sub_category}` : ""}
                        </small>
                      )}
                    </td>
                    <Num label="月销" change={<Change v={delta.est_sales} kind="count" />}>
                      {pulse!.parent_units_30d != null ? <>父体 {fmtVol(pulse!.parent_units_30d)}</> : fmtVol(pulse!.est_sales)}
                      {pulse!.est_sales_min != null ? <small>子体 ≥ {fmtVol(pulse!.est_sales_min)}</small> :
                        pulse!.parent_units_30d != null && pulse!.est_sales != null && <small>子体 {fmtVol(pulse!.est_sales)}</small>}
                    </Num>
                    <Num label="评分">{pulse!.rating != null ? <>{pulse!.rating.toFixed(1)}<span className="amx-star"><Icon name="star" size={11} strokeWidth={0} /></span></> : "—"}</Num>
                    <Num label="评论" change={<Change v={delta.review_count} kind="count" />}>{fmtVol(pulse!.review_count)}</Num>
                    <Num label="变体">{pulse!.variations != null ? pulse!.variations : "—"}</Num>
                    <td className="amx-when" data-label="更新">
                      <span className={"amx-dot " + (st.kind === "ok" && st.cached ? "cached" : "live")} />
                      {st.kind === "ok" ? historyOnly ? new Date(st.ts).toLocaleDateString() : fmtWhen(st.ts) : ""}
                    </td>
                  </>
                ) : (
                  <td colSpan={7} className="amx-state">
                    {busy ? <span className="amx-loading">正在拉取…</span>
                      : err ? <span className="amx-err">{err}</span>
                      : historyOnly ? <span className="amx-idle">本机暂无记录</span>
                      : (
                        <span className="amx-idle">
                          还没拉过这个 ASIN 的数据
                          <Button size="sm" icon="regenerate" onClick={() => onRefresh(r.asin)}>{warehouse ? "查这一条" : "拉取（1 次调用）"}</Button>
                        </span>
                      )}
                  </td>
                )}
                {!historyOnly && <td className="amx-act">
                  <button className="amx-icon" onClick={() => onRefresh(r.asin)} disabled={busy}
                    title={warehouse ? "按所选网页来源的授权查询这一条" : "实时刷新（消耗 1 次数据源调用）"} aria-label="刷新">
                    <Icon name="regenerate" size={15} className={busy ? "ac-spin" : undefined} />
                  </button>
                  <button className="amx-icon" onClick={() => onRemove(r)} title="移除" aria-label="移除">
                    <Icon name="close" size={15} />
                  </button>
                </td>}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
