import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchInventory, type InventoryResult, type InventoryRow, type InventoryStatus } from "../../../api/insights";
import { errText } from "../../../lib/errText";
import { AsinLink, Chips, Kpi, StaleBanner, fmtMoney, fmtNum, fmtWhen } from "../../../components/insights/ui";

/**
 * 我的店铺 · 库存。
 *
 * 一句话：**哪些 SKU 快断了、该补多少、哪些压着在交仓储费。**
 * 补货量是估算（日均 = 可售 ÷ 亚马逊给的可售天数），表头悬浮提示里写明算法；
 * 推不出日均的 SKU 不给建议，宁缺毋滥。
 */

type Filter = "all" | InventoryStatus | "restock";

const STATUS_ZH: Record<InventoryStatus, string> = { out: "断货", low: "快断货", excess: "冗余", ok: "正常" };
const TARGET_KEY = "ivyea-ops.inventory.target-days";
const WARN_KEY = "ivyea-ops.inventory.warn-days";

function readInt(key: string, dflt: number): number {
  const v = Number(localStorage.getItem(key));
  return Number.isFinite(v) && v > 0 ? v : dflt;
}

export default function InventoryBoard() {
  const [data, setData] = useState<InventoryResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [store, setStore] = useState<string>("");
  const [q, setQ] = useState("");
  const [showDormant, setShowDormant] = useState(false);
  const [targetDays, setTargetDays] = useState(() => readInt(TARGET_KEY, 60));
  const [warnDays, setWarnDays] = useState(() => readInt(WARN_KEY, 21));
  const seq = useRef(0);

  // 事件驱动 + 序号防串：参数连改几次时，只认最后一次请求的结果。
  const load = useCallback(async (force = false) => {
    const my = ++seq.current;
    setLoading(true);
    setErr("");
    try {
      const d = await fetchInventory({ targetDays, warnDays, force });
      if (my === seq.current) setData(d);
    } catch (e) {
      if (my === seq.current) setErr(errText(e, "读取库存失败"));
    } finally {
      if (my === seq.current) setLoading(false);
    }
  }, [targetDays, warnDays]);

  useEffect(() => { void load(false); }, [load]);

  const commitDays = (kind: "target" | "warn", raw: string) => {
    const n = Math.round(Number(raw));
    if (!Number.isFinite(n) || n <= 0) return;
    if (kind === "target") { setTargetDays(n); localStorage.setItem(TARGET_KEY, String(n)); }
    else { setWarnDays(n); localStorage.setItem(WARN_KEY, String(n)); }
  };

  const rows = useMemo(() => {
    const all = data?.rows || [];
    const needle = q.trim().toLowerCase();
    return all.filter((r) => {
      if (r.dormant && !showDormant) return false;
      if (store && String(r.sid) !== store) return false;
      if (filter === "restock" ? !r.restock : filter !== "all" && r.status !== filter) return false;
      if (needle && !`${r.asin} ${r.msku} ${r.name}`.toLowerCase().includes(needle)) return false;
      return true;
    });
  }, [data, filter, store, q, showDormant]);

  const s = data?.summary;
  const stores = (data?.stores || []).filter((x) => !x.error);
  const failedStores = (data?.stores || []).filter((x) => x.error);

  return (
    <div className="ov-board">
      <div className="ov-toolbar">
        <label className="ov-inline-field" title="建议补货量 = 日均销量 × 这么多天 − (可售 + 在途)">
          补到能撑
          <input className="inp" type="number" min={7} max={365} defaultValue={targetDays}
                 onBlur={(e) => commitDays("target", e.target.value)}
                 onKeyDown={(e) => e.key === "Enter" && commitDays("target", (e.target as HTMLInputElement).value)} />
          天
        </label>
        <label className="ov-inline-field" title="可撑天数低于这个值标为「快断货」">
          低于
          <input className="inp" type="number" min={1} max={180} defaultValue={warnDays}
                 onBlur={(e) => commitDays("warn", e.target.value)}
                 onKeyDown={(e) => e.key === "Enter" && commitDays("warn", (e.target as HTMLInputElement).value)} />
          天预警
        </label>
        <span className="ov-spacer" />
        {data?.synced_at && !data.stale && <span className="ov-muted">更新于 {fmtWhen(data.synced_at)}</span>}
        <button className="cp-btn" onClick={() => void load(true)} disabled={loading}>{loading ? "读取中…" : "刷新"}</button>
      </div>

      <StaleBanner reason={data?.stale || ""} syncedAt={data?.synced_at} fixLink="/store?panel=config" />
      {err && <div className="ov-error">{err}</div>}

      {loading && !data ? (
        <div className="ov-skel">{[0, 1, 2, 3].map((i) => <div key={i} className="skeleton line lg" />)}</div>
      ) : data && (
        <>
          <div className="ov-kpis">
            <Kpi label="在售 SKU" value={fmtNum(s?.skus)} />
            <Kpi label="断货" value={fmtNum(s?.out)} tone={s?.out ? "bad" : undefined} />
            <Kpi label="快断货" value={fmtNum(s?.low)} tone={s?.low ? "warn" : undefined} hint={`可撑天数低于 ${data.params.warn_days} 天`} />
            <Kpi label="冗余 / 长库龄" value={fmtNum(s?.excess)} tone={s?.excess ? "warn" : undefined} />
            <Kpi label="建议补货" value={fmtNum(s?.restock_skus)} hint={`按补到能撑 ${data.params.target_days} 天估算`} />
          </div>

          {stores.some((x) => x.storage_next_month != null) && (
            <div className="ov-store-line">
              下月预估仓储费：
              {stores.filter((x) => x.storage_next_month != null).map((x) => (
                <span key={x.sid}>{x.store} {fmtMoney(x.storage_next_month as number, x.currency)}</span>
              ))}
            </div>
          )}

          <div className="ov-filters">
            <Chips<Filter> value={filter} onChange={setFilter} options={[
              { value: "all", label: "全部" },
              { value: "out", label: "断货", count: s?.out },
              { value: "low", label: "快断货", count: s?.low },
              { value: "excess", label: "冗余", count: s?.excess },
              { value: "restock", label: "需补货", count: s?.restock_skus },
            ]} />
            <span className="ov-spacer" />
            {stores.length > 1 && (
              <select className="inp ov-select" value={store} onChange={(e) => setStore(e.target.value)} aria-label="店铺">
                <option value="">全部店铺</option>
                {stores.map((x) => <option key={x.sid} value={String(x.sid)}>{x.store}</option>)}
              </select>
            )}
            <input className="inp ov-search" placeholder="ASIN / SKU / 品名" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>

          {rows.length === 0 ? (
            <div className="ov-empty">
              {(s?.skus || 0) === 0
                ? "没有在售库存。领星里没有 FBA 库存记录，或者这些 SKU 都已经清空。"
                : "没有符合条件的 SKU。"}
            </div>
          ) : (
            <div className="ov-table-wrap">
              <table className="ov-table">
                <thead>
                  <tr>
                    <th>商品</th>
                    <th className="num">可售</th>
                    <th className="num">在途</th>
                    <th className="num" title="可售 ÷ 亚马逊给的历史可售天数">日均</th>
                    <th className="num" title="(可售 + 在途) ÷ 日均">可撑天数</th>
                    <th className="num" title={`日均 × ${data.params.target_days} 天 − (可售 + 在途)，估算`}>建议补货</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.slice(0, 500).map((r) => <InvRow key={`${r.sid}:${r.msku}`} r={r} />)}
                </tbody>
              </table>
              {rows.length > 500 && <div className="ov-muted ov-more">只显示前 500 条，用上面的筛选缩小范围。</div>}
            </div>
          )}

          {(s?.dormant || 0) > 0 && (
            <button className="ov-link-btn" onClick={() => setShowDormant((v) => !v)}>
              {showDormant ? "隐藏" : "显示"} {s?.dormant} 个没库存也没销量的老 SKU
            </button>
          )}
          {failedStores.length > 0 && (
            <div className="ov-muted ov-more">
              {failedStores.map((x) => `${x.store}：${x.error}`).join("；")}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function InvRow({ r }: { r: InventoryRow }) {
  return (
    <tr className={r.dormant ? "ov-dim" : undefined}>
      <td>
        <div className="ov-prod">
          {r.image && <img src={r.image} alt="" loading="lazy" />}
          <div>
            <div className="ov-prod-name" title={r.name}>{r.name || r.msku}</div>
            <div className="ov-prod-sub"><AsinLink asin={r.asin} /> · {r.msku} · {r.store}</div>
          </div>
        </div>
      </td>
      <td className="num">{fmtNum(r.fulfillable)}</td>
      <td className="num">{r.inbound ? fmtNum(r.inbound) : <span className="ov-muted">—</span>}</td>
      <td className="num">{fmtNum(r.daily_sales, 1)}</td>
      <td className="num">{r.cover_days != null ? `${fmtNum(r.cover_days)} 天` : "—"}</td>
      <td className="num">{r.restock ? <b>{fmtNum(r.restock)}</b> : r.restock === 0 ? <span className="ov-muted">够用</span> : "—"}</td>
      <td>
        <span className={"ov-status " + r.status}>{STATUS_ZH[r.status]}</span>
        {r.recommended_action && <span className="ov-muted ov-action" title="亚马逊的建议">{r.recommended_action}</span>}
      </td>
    </tr>
  );
}
