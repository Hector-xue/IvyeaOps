import { StoreRefresh, useStoreReads } from "./storeData";
import { useEffect, useMemo, useRef, useState } from "react";
import { type PromoBoard, type PromoItem, type PromoKind } from "../../../api/cockpit";
import { errText } from "../../../lib/errText";
import LingXingGate from "./LingXingGate";
import PromotionSales from "./PromotionSales";
import Icon from "../../../components/Icon";
import { Button, Card, EmptyState, Meter, Notice, Pill, ProductCell, Segmented, Skeleton, StatGroup, Switch } from "../../../components/ds";
import Flag from "../../../components/Flag";

/**
 * 促销日历 —— 已报活动与优惠券的结束倒计时。
 *
 * 倒计时**在前端跑秒**：服务端只给一次带时区的绝对结束时刻（`end_at`），
 * 这里每秒重算剩余量。反过来做（服务端每秒给剩余秒数）既费请求，又会因为
 * 网络延迟和页面挂起而越走越偏。
 */

// 线性图标（components/Icon）：字符字形在 Windows 默认中文字体里会变豆腐块，粗细也跟着字体乱跳。
const KIND_ICON: Record<PromoKind, string> = {
  coupon: "wallet", seckill: "goal", manage: "store", vip_discount: "users",
};
const KIND_LABEL: Record<PromoKind, string> = { coupon: "优惠券", seckill: "秒杀", manage: "管理促销", vip_discount: "会员折扣" };

const KIND_ORDER: PromoKind[] = ["coupon", "seckill", "manage", "vip_discount"];

/** 剩余秒数 → 「2天3小时」/「4小时12分」/「38分12秒」。
 *  最后一小时才显示秒 —— 平时秒位一直跳只会分散注意力。 */
function humanize(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (d > 0) return `${d}天${h}小时`;
  if (h > 0) return `${h}小时${m}分`;
  if (m > 0) return `${m}分${sec}秒`;
  return `${sec}秒`;
}

/** 紧急度分档，决定颜色。6 小时内是"今天必须处理"。 */
function urgency(seconds: number | null): "gone" | "now" | "soon" | "ok" {
  if (seconds == null) return "ok";
  if (seconds <= 0) return "gone";
  if (seconds <= 6 * 3600) return "now";
  if (seconds <= 24 * 3600) return "soon";
  return "ok";
}

function money(v: number | null, icon: string): string {
  if (v == null) return "—";
  return `${icon}${v.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
}

function Countdown({ item, now }: { item: PromoItem; now: number }) {
  const target = item.phase === "upcoming" ? item.start_at : item.end_at;
  if (!target && item.end_local) return <span className="pr-count unknown"><small>结束日期</small>{item.end_local}</span>;
  if (!target) return <span className="pr-count unknown"><small>时间未知</small></span>;
  const left = Math.floor((new Date(target).getTime() - now) / 1000);
  const level = urgency(left);
  const prefix = item.phase === "upcoming" ? "距开始" : "距结束";
  return (
    <span className={`pr-count ${level}`}>
      <small>{prefix}</small>
      <b className="dsx-num">{left <= 0 ? "已结束" : humanize(left)}</b>
    </span>
  );
}

function PromoCard({ item, now }: { item: PromoItem; now: number }) {
  const [open, setOpen] = useState(false);
  const left = item.end_at ? Math.floor((new Date(item.end_at).getTime() - now) / 1000) : null;
  const level = urgency(item.phase === "upcoming" ? null : left);
  const budgetPct = item.budget_used_pct;

  return (
    <article className={`dsx-card pr-card ${level}`}>
      <div className="pr-hd">
        <span className="pr-kind" title={item.kind_label}><Icon name={KIND_ICON[item.kind] ?? "flag"} size={16} /></span>
        <div className="pr-title">
          <span className="pr-name" title={item.name}>{item.name}</span>
          <span className="pr-sub">
            <Flag code={[item.marketplace, item.country, item.store]} />
            <span>{item.store}</span>
          </span>
        </div>
        <Countdown item={item} now={now} />
      </div>

      <div className="pr-meta">
        <Pill tone={item.phase === "running" ? "good" : item.phase === "upcoming" ? "info" : "neutral"} dot>{item.status_label}</Pill>
        {item.type_label && <Pill>{item.type_label}</Pill>}
        {item.discount && <Pill tone="brand">{item.discount}</Pill>}
        <span className="pr-window dsx-num" title={`站点时间（${item.tz}）`}>
          {item.start_local?.slice(5, 16)} → {item.end_local?.slice(5, 16)}
        </span>
      </div>

      {(item.sales_amount!=null||item.sales_volume!=null) && <div className="pr-results">
        <span>销售额 <b>{money(item.sales_amount,item.currency_icon)}</b></span>
        <span>销量 <b>{item.sales_volume??"—"}</b></span>
      </div>}
      {budgetPct != null && (
        <div className="pr-budget">
          <div className="pr-budget-hd">
            <span>预算</span>
            <span className="dsx-num">{money(item.cost, item.currency_icon)} / {money(item.budget, item.currency_icon)}</span>
          </div>
          <Meter value={budgetPct / 100} tone={budgetPct >= 80 ? "warn" : "brand"} label={`${budgetPct}%`} />
        </div>
      )}

      {item.asin_count > 0 && (
        <button className="pr-asin-toggle" onClick={() => setOpen(o => !o)} aria-expanded={open}>
          <Icon name={open ? "chev-up" : "chev-down"} size={14} />{item.asin_count} 个 ASIN
        </button>
      )}
      {open && (
        <ul className="pr-asins">
          {item.asins.map(a => (
            <li key={a.asin}>
              <ProductCell image={a.image} title={a.title || a.asin} asin={a.asin} size={32}
                           sub={a.stock != null ? `库存 ${a.stock}` : undefined} />
            </li>
          ))}
        </ul>
      )}
      {item.from_listing_only && (
        <div className="pr-note">只出现在商品维度数据里，活动列表还没同步到这一条</div>
      )}
    </article>
  );
}

export default function PromoCalendar() {
  const {reads, warehouse} = useStoreReads();
  const [board, setBoard] = useState<PromoBoard | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [kind, setKind] = useState<PromoKind | "all">("all");
  const [query,setQuery]=useState("");
  const [includeEnded, setIncludeEnded] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const timer = useRef<number | null>(null);

  const sequence = useRef(0);
  const load = (force = false) => {
    const ticket = ++sequence.current;
    setLoading(true);
    setError("");
    reads.fetchPromotions({ includeEnded, force })
      .then(b=>{if(ticket===sequence.current)setBoard(b);})
      .catch(e => {if (ticket===sequence.current) {setBoard(null);setError(errText(e, "加载失败"));}})
      .finally(() => {if(ticket===sequence.current)setLoading(false);});
  };

  useEffect(() => { load(); /* eslint-disable-next-line */ }, [reads, includeEnded]);

  // 每秒推进一次"现在"，倒计时就动了。页面隐藏时浏览器会自动降频，不用特殊处理。
  useEffect(() => {
    if(warehouse) return;
    timer.current = window.setInterval(() => setNow(Date.now()), 1000);
    return () => { if (timer.current) window.clearInterval(timer.current); };
  }, [!!warehouse]);

  const items = useMemo(() => {
    const list = (board?.items ?? []).filter(i=>[i.name,i.store,i.status_label,...i.asins.map(a=>a.asin)].join(" ").toLowerCase().includes(query.trim().toLowerCase()));
    return kind === "all" ? list : list.filter(i => i.kind === kind);
  }, [board, kind, query]);

  const counts = useMemo(() => {
    const map: Record<string, number> = { all: board?.items.length ?? 0 };
    for (const k of KIND_ORDER) map[k] = (board?.items ?? []).filter(i => i.kind === k).length;
    return map;
  }, [board]);

  const s = board?.summary;

  return (
    <div className="dsx-stack">
      {warehouse && board?.performance && <PromotionSales data={board.performance}/>}
      <div className="pr-search"><strong>活动日历</strong>
        <input type="search" className="dsx-input" placeholder="活动、状态、店铺或 ASIN" value={query} onChange={e=>setQuery(e.target.value)}/>
      </div>
      <div className="ads-toolbar">
        <div className="dsx-toolbar-start">
          <Segmented<PromoKind | "all"> value={kind} onChange={setKind} options={[
            { value: "all", label: "全部", count: counts.all },
            ...KIND_ORDER.map((k) => ({ value: k, label: KIND_LABEL[k], count: counts[k] ?? 0 })),
          ]} />
        </div>
        <div className="dsx-toolbar-end">
          <label className="pr-ended"><Switch checked={includeEnded} onChange={setIncludeEnded} />含已结束</label>
          {!warehouse && <StoreRefresh><Button icon="regenerate" onClick={() => load(true)} disabled={loading}>{loading ? "刷新中…" : "刷新"}</Button></StoreRefresh>}
        </div>
      </div>

      {warehouse && board && !board.freshness.known && <Card><EmptyState compact title="尚未导入活动日程" icon="flag"
        desc="需有领星「销售 → 促销活动 / 商品折扣」的查看权限。在下方导入活动报表后，可查看起止日、预算和参与商品。"/></Card>}
      {warehouse && board?.freshness.known && <StatGroup cols={3} items={[
        {key:"run",label:"进行中",value:String(s?.running??0),tone:"good"},
        {key:"up",label:"未开始",value:String(s?.upcoming??0)},
        {key:"stores",label:"涉及店铺",value:String(board.stores.length)}
      ]}/>}
      {board && !warehouse && (
        <StatGroup cols={5} items={[
          { key: "24", label: "24 小时内结束", value: warehouse?"—":String(s?.ending_24h ?? 0), tone: s?.ending_24h ? "bad" : undefined },
          { key: "72", label: "3 天内结束", value: warehouse?"—":String(s?.ending_72h ?? 0), tone: s?.ending_72h ? "warn" : undefined },
          { key: "run", label: "进行中", value: String(s?.running ?? 0), tone: s?.running ? "good" : undefined },
          { key: "up", label: "未开始", value: String(s?.upcoming ?? 0), tone: s?.upcoming ? "info" : undefined },
          { key: "risk", label: "预算快用完", value: warehouse?"—":String(s?.budget_risk ?? 0), hint: "已用掉预算的 80% 以上", tone: s?.budget_risk ? "warn" : undefined },
        ]} />
      )}

      {board?.freshness && (!warehouse||board.freshness.known) && (
        <Notice tone={board.freshness.stale ? "warn" : "neutral"} icon={board.freshness.stale ? undefined : "schedule"}>{board.freshness.hint}</Notice>
      )}

      {warehouse ? error && <Notice tone="bad">{error}</Notice> : <LingXingGate error={error} />}

      {loading && !board && <Card><Skeleton rows={4} height={20} /></Card>}

      {!loading && items.length === 0 && !error && (!warehouse || board?.freshness.known) && (
        <Card>
          <EmptyState icon="flag" title={query.trim()?"没有匹配的活动":kind === "all" ? "这段时间没有在跑的活动" : `没有在跑的${KIND_LABEL[kind as PromoKind]}`}
            desc={warehouse?"查看全部类型，或打开「含已结束」。":"促销数据由领星的「LINGXING 助手」浏览器插件同步。如果亚马逊后台确实有活动却没显示在这里，多半是助手没登录或已离线。"} />
        </Card>
      )}

      {items.length > 0 && (
        <div className="pr-grid">
          {items.map(item => <PromoCard key={item.id} item={item} now={now} />)}
        </div>
      )}

      {(board?.errors?.length ?? 0) > 0 && (
        <Notice tone="neutral">部分数据没取到：{board!.errors.map(e => `${e.source}（${e.error}）`).join("；")}</Notice>
      )}
    </div>
  );
}
