import { useEffect, useRef, useState } from "react";
import { StoreRefresh, useStoreReads } from "./home/storeData";
import { advice } from "./home/storeMetrics";
import { shopReport, type CampaignScope, type StoreReport } from "../../api/dataSources";
import * as lx from "../../api/lingxing";
import { sidCurrencyMap, fmtBudget, type Cur } from "./lingxingCurrency";
import { Button, Card, EmptyState, Meter, Notice, Pill, Select, Skeleton } from "../../components/ds";
import { useToast } from "../../components/toast";
import { fmtTs, humanErr, pct0 } from "./lingxingUi";

export default function LingXingOptimizer({ storeSid, onGoTickets, scope }: {
  scope:CampaignScope|"settlement";
  storeSid?: string; onGoTickets?: (firstId?: string) => void;
}) {
  const {warehouse}=useStoreReads();
  const [report,setReport]=useState<StoreReport>();
  const [goal,setGoal]=useState("30");
  const [shop,setShop]=useState("");
  const sid = warehouse ? "" : storeSid || "";   // store is driven by the page-level selector
  const [sellers, setSellers] = useState<any[]>([]);
  const [days, setDays] = useState(30);
  const [runs, setRuns] = useState<any[]>([]);
  const [runId, setRunId] = useState("");
  const [run, setRun] = useState<any>(null);        // detail incl. progress + result
  const [sel, setSel] = useState<Record<number, boolean>>({});
  const [done, setDone] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [campaigns, setCampaigns] = useState<any[]>([]);
  const [adgroups, setAdgroups] = useState<any[]>([]);
  const [hForm, setHForm] = useState<Record<number, any>>({});
  const toast = useToast();
  const stopRef = useRef(false);
  const setH = (i: number, k: string, v: any) => setHForm((f) => ({ ...f, [i]: { ...f[i], [k]: v } }));
  const cur: Cur | undefined = sidCurrencyMap(sellers)[sid];

  useEffect(() => {
    if (warehouse) {
      let ignore=false;
      setErr("");
      shopReport(scope,warehouse.revision).then(r=>{if(!ignore)setReport(r);})
        .catch(e=>{if(!ignore){setReport(undefined);setErr(humanErr(e));}});
      return ()=>{ignore=true;};
    }
    lx.listSellers()
      .then(setSellers).catch(() => { /* */ });
  }, [warehouse?.revision,warehouse?.version,scope]);

  /* 店铺切换：拉该店历史运行，默认打开最近一次（结果持久化，刷新不丢） */
  useEffect(() => {
    setRun(null); setRunId(""); setSel({}); setDone({}); setErr("");
    if (!sid) return;
    lx.listOptimizerRuns(sid, 10).then((list) => {
      setRuns(list);
      if (list[0]) setRunId(list[0].id);
    }).catch(() => setRuns([]));
  }, [sid]);

  /* 追踪当前 run：running 时轮询进度，done 后拿到结果 */
  useEffect(() => {
    setRun(null); setSel({}); setDone({});
    if (!runId) return;
    stopRef.current = false;
    async function tick() {
      try {
        const r = await lx.getOptimizerRun(runId);
        if (stopRef.current) return;
        setRun(r);
        if (r.status === "running") { setTimeout(tick, 2000); return; }
        if (r.status === "done" && (r.result?.candidates || []).some((c: any) => c.harvest)) void loadDest();
      } catch (e: any) { if (!stopRef.current) setErr(humanErr(e)); }
    }
    void tick();
    return () => { stopRef.current = true; };
  }, [runId]);

  async function start() {
    if (!sid) return;
    setBusy(true); setErr("");
    try {
      const r = await lx.startOptimizerRun(sid, days);
      toast("info", "优化引擎已在后台运行，可随时切走");
      setRuns((l) => [r, ...l]);
      setRunId(r.id);
    } catch (e: any) { toast("error", humanErr(e)); }
    finally { setBusy(false); }
  }

  async function loadDest() {
    try {
      const [cp, ag] = await Promise.all([
        lx.readDataset("sp_campaigns", { sid: Number(sid), length: 300 }),
        lx.readDataset("sp_adgroups", { sid: Number(sid), length: 300 }),
      ]);
      setCampaigns((cp.rows || []).filter((c: any) => c.targeting_type === "manual"));
      setAdgroups(ag.rows || []);
    } catch { /* */ }
  }

  const shops=[...new Set((report?.rows || []).map(r=>String(r.shop||"")).filter(Boolean))];
  const suggestions=(report?.rows||[]).flatMap(r=>{
    if (shop && shop!==r.shop) return [];
    const rule=Number(goal)>0 ? advice(r,Number(goal)) : undefined;
    if(!rule)return [];
    return [{lever:"复核投放",target_name:[r.shop,r.site,r.campaign,r.msku,r.asin].filter(Boolean).join(" · "),rule,
      metrics:{spend:r.ads_cost,sales:r.ads_sales,orders:r.ads_orders,acos:r.acos},
      currency:r.currency?{code:r.currency,sym:r.currency+" "}:undefined}];
  });
  const cands: any[] = warehouse ? suggestions : run?.status === "done" ? (run.result?.candidates || []) : [];
  const batchable = (i: number) => !!cands[i]?.payload && !done[i];
  const selected = Object.keys(sel).filter((k) => sel[Number(k)] && batchable(Number(k))).map(Number);
  const allBatchable = cands.map((_, i) => i).filter(batchable);

  async function makeBatch() {
    if (!selected.length) return;
    setBusy(true);
    try {
      const r = await lx.createTickets(selected.map((i) => cands[i].payload));
      const ids: string[] = r.tickets || [];
      setDone((d) => { const n = { ...d }; selected.forEach((i, j) => { if (ids[j]) n[i] = ids[j]; }); return n; });
      setSel({});
      for (const e of r.errors || []) toast("warn", `「${e.target || "?"}」创建失败：${e.error}`);
      if (ids.length) {
        toast("success", `已创建 ${ids.length} 张工单，三重复核后台进行中`);
        onGoTickets?.(ids[0]);
      }
    } catch (e: any) { toast("error", humanErr(e)); }
    finally { setBusy(false); }
  }

  async function makeOne(c: any, i: number) {
    try {
      const r = await lx.createManualTicket(c.payload);
      setDone((d) => ({ ...d, [i]: r.id }));
      toast("success", `工单 ${r.id} 已进入后台复核`);
    } catch (e: any) { toast("error", humanErr(e)); }
  }
  async function makeHarvest(c: any, i: number) {
    const h = hForm[i] || {};
    if (!h.campaign_id || !h.ad_group_id) return;
    try {
      const r = await lx.createManualTicket({
        op_type: "add_keyword", sid: Number(sid), campaign_id: h.campaign_id, ad_group_id: h.ad_group_id,
        keyword_text: c.harvest.query, match_type: "EXACT", bid: Number(h.bid ?? c.harvest.suggested_bid),
        rationale: `收割：搜索词「${c.harvest.query}」已 ${c.metrics?.orders} 单，加入精准活动，建议bid ${c.harvest.suggested_bid}`,
        opt: { lever: "收割", rule: c.rule, significance: c.significance, metrics: c.metrics, target_acos: c.opt_target, breakeven_acos: c.opt_breakeven },
      });
      setDone((d) => ({ ...d, [i]: r.id }));
      toast("success", `收割工单 ${r.id} 已进入后台复核`);
    } catch (e: any) { toast("error", humanErr(e)); }
  }

  const running = run?.status === "running";
  const data = warehouse ? report?.fetched ? {note:(scope==="settlement"?"结算期 ":"广告活动 ")+(report.period?.join(" 至 ")||"未标注"),count:cands.length} : null : run?.status === "done" ? run.result : null;

  const storeName = sellers.find((x) => String(x.sid) === sid)?.name || sid;
  const runOptions = runs.map((r) => ({
    value: String(r.id),
    label: fmtTs(r.started_at),
    sub: r.status === "done" ? (r.summary?.split("·")[0] || "完成") : r.status === "failed" ? "失败" : "运行中",
  }));
  const pctDone = run?.total ? (run.done || 0) / run.total : 0;

  return (
    <Card title="规则引擎" desc="确定性规则算出的候选：每条都写明依据，可审计，不经过大模型"
      actions={warehouse ? <>
          {shops.length>1 && <Select<string> icon="store" value={shop} onChange={setShop} options={[
            {value:"",label:"全部店铺"},...shops.map(value=>({value,label:value})),
          ]}/>}
          <label>目标 ACOS <input type="number" min="0.01" step="any" value={goal} style={{width:70}} className="dsx-input"
            onChange={e=>setGoal(e.target.value)}/> %</label>
          <StoreRefresh scope={scope}>{null}</StoreRefresh>
        </> :
        <>
          <Select<string> value={String(days)} onChange={(v) => setDays(Number(v))}
            options={[14, 30, 60].map((d) => ({ value: String(d), label: `近 ${d} 天` }))} />
          {runs.length > 0 && (
            <Select<string> icon="history" value={runId} onChange={setRunId} options={runOptions}
                            label={runId ? `${fmtTs(runs.find((r) => String(r.id) === runId)?.started_at)} 的结果` : "历史运行"} />
          )}
          {(runs.length > 0 || running) && (
            <Button kind="primary" icon="step-plan" onClick={start} disabled={busy || running || !sid}>
              {running ? "运行中…" : "再运行一次"}
            </Button>
          )}
        </>
      }>
      <div className="lxo">
        {err && <Notice tone="bad">{err}</Notice>}
        {warehouse && !err && !report && <Skeleton rows={3}/>}
        {warehouse && report && !report.fetched && <EmptyState compact icon="ad-waste" title="该时段暂无报表" desc="正在核对本机记录，也可手动刷新。"/>}
        {!warehouse && !sid && <EmptyState icon="store" title="先在右上角选一家店" desc="优化引擎按单店运行。" />}

        {sid && !run && runs.length === 0 && (
          <EmptyState icon="step-plan" title={`还没在 ${storeName} 上跑过`}
            desc={`按近 ${days} 天的数据算一遍四类杠杆：否词、调 bid、加预算、收割搜索词。数据不够的不出建议；生成工单后还要过三重复核才会真的改线上。`}
            action={<Button kind="primary" onClick={start} disabled={busy}>运行优化引擎</Button>} />
        )}

        {running && (
          <div className="lxo-running">
            <div className="lxo-running-hd">
              <span>{run.phase || "正在计算"}</span>
              <span className="dsx-num">{run.total ? `${run.done}/${run.total}` : ""}</span>
            </div>
            <Meter value={pctDone} label={`${Math.round(pctDone * 100)}%`} />
            <Skeleton rows={4} />
          </div>
        )}

        {run?.status === "failed" && <Notice tone="bad">运行失败：{run.error}</Notice>}

        {data && (
          <div className="lxo-summary">
            <span><b>{data.note}</b> · 候选 <b className="dsx-num">{data.count}</b> 条{!warehouse && <> · 窗口 {data.window_days} 天（已剔除最近 2 天）</>}</span>
            {allBatchable.length > 0 && (
              <span className="lxo-summary-actions">
                <label className="lxo-check">
                  <input type="checkbox" checked={allBatchable.length > 0 && selected.length === allBatchable.length}
                    onChange={(e) => { const n: Record<number, boolean> = {}; if (e.target.checked) allBatchable.forEach((i) => { n[i] = true; }); setSel(n); }} />
                  全选（收割除外）
                </label>
                <Button kind="primary" size="sm" onClick={makeBatch} disabled={busy || !selected.length}>生成所选工单（{selected.length}）</Button>
              </span>
            )}
          </div>
        )}

        {data && cands.length === 0 && (
          <EmptyState compact icon="step-ok" title="窗口内没有达到阈值的候选" desc="数据不足，或者表现平稳，不需要动。" />
        )}

        {data && cands.length > 0 && (
          <ul className="lxo-list">
            {cands.map((c: any, i: number) => (
              <li key={i} className={"lxo-item" + (sel[i] ? " on" : "")}>
                <div className="lxo-item-check">
                  {batchable(i) && (
                    <input type="checkbox" checked={!!sel[i]} onChange={(e) => setSel((x) => ({ ...x, [i]: e.target.checked }))} title="加入批量生成" />
                  )}
                </div>
                <div className="lxo-item-main">
                  <div className="lxo-item-hd">
                    <Pill tone={LEVER_TONE[c.lever] || "neutral"}>{c.lever}</Pill>
                    <span className="lxo-target" title={c.target_name}>{c.target_name}</span>
                    {c.current && c.proposed && (
                      <span className="lxo-change dsx-num">
                        {fmtVal(c.current, cur)} <span className="lxo-arrow">→</span> <b>{fmtVal(c.proposed, cur)}</b>
                        {c.change_pct != null && <span className="lxo-pct"> {c.change_pct > 0 ? "+" : ""}{c.change_pct}%</span>}
                      </span>
                    )}
                  </div>
                  <div className="lxo-rule">{c.rule}</div>
                  <div className="lxo-metrics">
                    {!warehouse && <span>显著性 {c.significance}</span>}
                    <span>花费 {fmtBudget(c.metrics?.spend, c.currency||cur)}</span>
                    <span>销售 {fmtBudget(c.metrics?.sales, c.currency||cur)}</span>
                    <span>ACOS {pct0(c.metrics?.acos)}</span>
                    <span>订单 {c.metrics?.orders??"—"}</span>
                    <span>点击 {c.metrics?.clicks}</span>
                  </div>
                  {c.harvest && !done[i] && (
                    <div className="lxo-harvest">
                      <Select<string> value={String(hForm[i]?.campaign_id || "")} onChange={(v) => setH(i, "campaign_id", v)}
                        label={campaigns.find((cp) => String(cp.campaign_id) === String(hForm[i]?.campaign_id))?.name || "目标活动（手动）"}
                        options={campaigns.map((cp) => ({ value: String(cp.campaign_id), label: String(cp.name || cp.campaign_id) }))} />
                      <Select<string> value={String(hForm[i]?.ad_group_id || "")} onChange={(v) => setH(i, "ad_group_id", v)}
                        label={adgroups.find((a) => String(a.ad_group_id) === String(hForm[i]?.ad_group_id))?.name || "广告组"}
                        options={adgroups.filter((a) => String(a.campaign_id) === String(hForm[i]?.campaign_id)).map((a) => ({ value: String(a.ad_group_id), label: String(a.name || a.ad_group_id) }))} />
                      <label className="lxo-bid">bid<input className="dsx-input" value={hForm[i]?.bid ?? c.harvest.suggested_bid} onChange={(e) => setH(i, "bid", e.target.value)} /></label>
                    </div>
                  )}
                </div>
                <div className="lxo-item-act">
                  {warehouse ? null : done[i]
                    ? <Pill tone="good" dot>工单 {done[i]}</Pill>
                    : c.harvest
                      ? <Button size="sm" onClick={() => makeHarvest(c, i)} disabled={!hForm[i]?.campaign_id || !hForm[i]?.ad_group_id}>生成工单</Button>
                      : <Button size="sm" onClick={() => makeOne(c, i)}>生成工单</Button>}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}

const LEVER_TONE: Record<string, "bad" | "warn" | "good" | "info" | "brand"> = {
  "否词": "bad", "降bid": "warn", "加bid": "good", "加预算": "info", "收割": "brand",
};

function fmtVal(o: any, cur?: Cur) {
  if (o?.bid != null) return fmtBudget(o.bid, cur);
  if (o?.daily_budget != null) return fmtBudget(o.daily_budget, cur);
  if (o?.defaultBid != null) return fmtBudget(o.defaultBid, cur);
  return "—";
}
