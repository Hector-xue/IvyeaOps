import { useEffect, useRef, useState } from "react";
import {
  listWatch, addWatch, deleteWatch, pulseAsin, fetchWatchSnapshots,
  type WatchItem, type WatchKind, type AsinPulse,
} from "../../../api/home";
import Icon from "../../../components/Icon";
import { Button, Card, EmptyState, InfoTip } from "../../../components/ds";
import AsinTable, { type AsinState } from "./AsinTable";
import { dataSourceMeta, workbenchCard, type DataSourceId } from "../../../lib/dataSource";
import { runPool } from "../../../lib/pool";
import { useToast } from "../../../components/toast";
import { useAutoRecord } from "./useAutoRecord";
import WarehouseRefresh from "./WarehouseRefresh";

const ASIN_RE = /^[A-Z0-9]{10}$/;

function metricsToPulse(asin: string, marketplace: string, m: Record<string, any>): AsinPulse {
  return {
    asin, marketplace, error: null,
    title: m.title ?? null, brand: m.brand ?? null, image: m.image ?? null,
    price: m.price ?? null, bsr: m.bsr ?? null, bsr_category: m.bsr_category ?? null,
    sub_rank: m.sub_rank ?? null, sub_category: m.sub_category ?? null,
    est_sales: m.est_sales ?? null, rating: m.rating ?? null, review_count: m.review_count ?? null,
    parent_units_30d: m.parent_units_30d, est_sales_min: m.est_sales_min,
    variations: m.variations ?? null, coupon: m.coupon ?? null, deal: m.deal ?? null,
    inventory: m.inventory ?? null,
  };
}

export default function AsinMonitor({ kind, marketplace, dataSource, onChanged }: {
  kind: WatchKind;
  marketplace: string;
  dataSource: DataSourceId;
  onChanged?: () => void;
}) {
  const [items, setItems] = useState<WatchItem[]>([]);
  const [states, setStates] = useState<Record<string, AsinState>>({});
  const [input, setInput] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const notify = useToast();
  const autoRecord = useAutoRecord();

  // 自定义源也要写对名字（以前只认两家，其它一律写成 Sorftime）
  const sourceName = dataSourceMeta(dataSource).name;
  const web = dataSource.startsWith("web:");
  const { direct, historyOnly } = dataSourceMeta(dataSource);

  // Cache-first load: source-isolated snapshots, no provider call.
  const request = useRef(0);
  const [watchVersion, setWatchVersion] = useState(0);
  const loadCache = async () => {
    const seq = ++request.current;
    try {
      const [all, snaps] = await Promise.all([listWatch(dataSource), fetchWatchSnapshots(dataSource)]);
      if (seq !== request.current) return;
      const mine = all.filter(w => w.kind === kind && w.marketplace === marketplace);
      setItems(mine);
      const snapByAsin = new Map(
        snaps.filter(s => s.kind === kind && s.marketplace === marketplace).map(s => [s.asin, s]),
      );
      const next: Record<string, AsinState> = {};
      for (const it of mine) {
        const sn = snapByAsin.get(it.asin);
        if (sn && sn.ts && sn.metrics && Object.keys(sn.metrics).length > 0) {
          next[it.asin] = { kind: "ok", pulse: metricsToPulse(it.asin, marketplace, sn.metrics), delta: {}, ts: sn.ts, cached: true };
        } else {
          next[it.asin] = { kind: "idle" };
        }
      }
      setStates(next);
      setWatchVersion(v => v || 1);
    } catch { if (seq === request.current) notify("error", "无法读取商品监控记录，请刷新重试"); }
  };

  useEffect(() => { loadCache(); /* eslint-disable-next-line */ }, [kind, marketplace, dataSource]);

  // Live pulse one ASIN (spends quota) — explicit user action only.
  const fetchOne = async (asin: string, batch = false, force=false) => {
    setStates(p => ({ ...p, [asin]: { kind: "loading" } }));
    try {
      const card = await workbenchCard(dataSource, "asin", asin, marketplace, {batch,force});
      if (card) {
        setStates(p => ({ ...p, [asin]: { kind: "ok", pulse: card.data as AsinPulse, delta: {},
          ts: Date.parse(card.fetched_at), cached: card.cached } }));
        return;
      }
      const res = await pulseAsin(asin, marketplace, dataSource);
      setStates(p => ({ ...p, [asin]: { kind: "ok", pulse: res.current, delta: res.delta, ts: Date.now(), cached: false } }));
    } catch (e: any) {
      setStates(p => ({ ...p, [asin]: { kind: "err", msg: e?.message || "请求失败" } }));
    }
  };

  const refreshAll = async () => {
    if (items.length === 0) return;
    setRefreshing(true);
    await runPool(items, it => fetchOne(it.asin, true));
    setRefreshing(false);
    onChanged?.();
  };

  const handleAdd = async () => {
    const asin = input.trim().toUpperCase();
    if (!ASIN_RE.test(asin)) return;
    if (items.some(it => it.asin === asin)) { setInput(""); return; }
    try {
      const created = await addWatch({ asin, marketplace, data_source: dataSource, kind });
      setItems(p => [...p, { id: created.id, asin, marketplace, data_source: dataSource, kind, label: "", ts: Date.now() }]);
      setInput("");
      inputRef.current?.focus();
      if (direct) setWatchVersion(v => v+1);
      else void fetchOne(asin);
    } catch (e: any) {
      notify("error", `添加 ${asin} 失败：${e?.message || "请求失败"}`);
    }
  };

  const handleRemove = async (item: WatchItem) => {
    await deleteWatch(item.id).catch(() => notify("warn", `${item.asin} 服务端删除失败，刷新后可能回来`));
    setItems(p => p.filter(i => i.id !== item.id));
    setStates(p => { const n = { ...p }; delete n[item.asin]; return n; });
  };

  const placeholder = kind === "own" ? "添加自有 ASIN，回车" : "添加竞品 ASIN，回车";
  const emptyTitle = kind === "own" ? "自有 ASIN 健康监控" : "竞品 ASIN 监控";
  const emptySub = web ? dataSourceMeta(dataSource).note : kind === "own"
    ? "添加你自己的 listing，跟踪价格 / BSR / 评分 / 评论增速，与竞品并排观察"
    : "添加目标竞品 ASIN，自动拉取价格 / BSR / 估算月销 / 评分 / 评论 / 变体，并显示自上次的变动";

  const valid = ASIN_RE.test(input.trim().toUpperCase());
  const addBox = (
    <span className="mt-add am-add">
      <Icon name="plus" size={14} />
      <input ref={inputRef} className="dsx-input" value={input} onChange={e => setInput(e.target.value)}
             onKeyDown={e => e.key === "Enter" && handleAdd()} placeholder={placeholder} aria-label={placeholder} />
    </span>
  );

  return (
    <div className="dsx-stack">
      {direct && watchVersion > 0 && <WarehouseRefresh key={watchVersion} scope={kind} site={marketplace} reload={loadCache}/>}
      {items.length === 0 ? (
        <Card>
          <EmptyState icon={kind === "own" ? "store" : "goal"} title={emptyTitle} desc={historyOnly ? "本站暂无监控商品" : emptySub}
            action={!historyOnly && <div className="mt-onboard-add">{addBox}<Button kind="primary" onClick={handleAdd} disabled={!valid}>添加</Button></div>} />
        </Card>
      ) : (
        <>
          {!historyOnly && <div className="ads-toolbar">
            <div className="dsx-toolbar-start">
              {addBox}
              <Button onClick={handleAdd} disabled={!valid}>添加</Button>
              <span className="ads-asof">{items.length} 个</span>
            </div>
            <div className="dsx-toolbar-end">
              {web ? <span className="ads-asof">{dataSourceMeta(dataSource).note}</span> : <span className="ads-asof am-hint">
                {autoRecord === null ? "打开页面看的是缓存" : autoRecord ? "后台每天自动记一次" : "自动记录已关，只在手动刷新时拉"}
                <InfoTip>
                  打开页面只读缓存，不花调用；点「全部刷新」或卡片上的刷新才实时拉取，每个 ASIN 1 次 {sourceName} 调用。
                  {autoRecord === false ? "后台每日自动记录已关，要打开在上方「异动」栏右边。"
                    : "后台每天还会给每个 ASIN 自动记一笔（同样每个 1 次调用），不需要时在上方「异动」栏右边关掉。"}
                </InfoTip>
              </span>}
              {!direct && <Button icon="regenerate" onClick={refreshAll} disabled={refreshing || items.length === 0}>{refreshing ? "刷新中…" : web ? "全部仅读库" : "全部刷新"}</Button>}
            </div>
          </div>}
          <section className="dsx-card amx-card">
            <AsinTable
              warehouse={web} historyOnly={historyOnly}
              rows={items.map((it) => ({ id: it.id, asin: it.asin, label: it.label, state: states[it.asin] ?? { kind: "idle" } }))}
              marketplace={marketplace}
              onRefresh={(asin) => void fetchOne(asin,false,true)}
              onRemove={(row) => { const it = items.find((x) => x.id === row.id); if (it) void handleRemove(it); }}
            />
          </section>
        </>
      )}
    </div>
  );
}
