import FieldSelect, { siteOptions } from "../../../components/ds/FieldSelect";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Calculator, ChevronRight, RefreshCw, Rocket, ShieldCheck } from "lucide-react";
import { adAction, adOptions, adPreview, publishOptions } from "../../../api/commerce";
import type { AdOptions, LaunchDraft, LaunchOrder, LaunchPreview } from "../../../api/commerce";
import { messageOf } from "../../../api/listing";
import { useLingXing } from "../home/lingxingContext";
import { OrderReview, stateName } from "./OrderReview";
import AdRules from "./AdRules";

const initial: LaunchDraft = {sid:"", site:"US", shop:"", node_id:"", sku:"", brand:"", price:"",
  daily:"", target_acos_pct:"", conversion_pct:"", keywords:[]};
const names = ["自动投放", "手动精准", "手动词组", "品牌防御"];
const fmt = (n: number) => n.toLocaleString(undefined, {maximumFractionDigits:2, minimumFractionDigits:2});

export default function AdLaunch({lead, onOpenConfig}: {lead: ReactNode; onOpenConfig: () => void}) {
  const [params] = useSearchParams();
  const { sellers, storeSid } = useLingXing();
  const [panel, setPanel] = useState(params.get("view") === "rules" ? "rules" : "launch");
  const [opts, setOpts] = useState<AdOptions>();
  const [d, update] = useState<LaunchDraft>({...initial, sid:params.get("sid") || storeSid});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [preview, setPreview] = useState<LaunchPreview>();
  const [order, setOrder] = useState<LaunchOrder>();
  const [imported, setImported] = useState(false);
  const [boundShop, setBoundShop] = useState(false);
  const [words,setWords] = useState("");
  const [history,setHistory] = useState<LaunchOrder[]>([]);
  const [version,setVersion] = useState(0);
  const review = useRef<HTMLDivElement>(null);
  const result = useRef<HTMLDivElement>(null);
  const project = params.get("project") || "";
  const oid = params.get("order") || "";
  const sid = d.sid.trim();
  const flow = params.get("flow") || "";
  const locked = /^m[a-f0-9]{10}$/.test(flow);
  const fromSid = params.get("sid") || "";
  useEffect(() => {
    let ignore = false;
    setOpts(undefined); setHistory([]); setPreview(undefined); setOrder(undefined);
    setImported(false); setBoundShop(false); setWords(""); setError("");
    void (async () => {
      let seed: Partial<LaunchDraft> = {};
      let keepShop = false;
      let issue = locked ? "未找到可核对的刊登工单，请返回新品工作单确认商品状态。" : "";
      if (project && oid) {
        try {
          const source = (await publishOptions(project,oid)).history.find(x => x.id === oid);
          if (!source || !(source.status === "verified" ||
              (source.status === "reconciled" && source.receipt.manual_visibility))) {
            issue = "未找到可核对的刊登工单，请先确认商品状态。";
          } else {
            const {draft, site} = source.payload;
            const sourceSid = draft.sid || source.receipt.manual_visibility?.sid;
            if (locked && (!sourceSid || (fromSid && fromSid!==sourceSid) || !draft.price || !draft.brand || !draft.sku)) {
              issue = "店铺或商品资料与工作单不一致，请回到原刊登核对。";
            } else {
              issue = "";
              keepShop = locked && !draft.sid;
              seed = {project, listing_order:locked ? oid : undefined, site, sid:sourceSid || fromSid,
                sku:draft.sku, brand:draft.brand, price:draft.price || "", shop:draft.shop, node_id:draft.node_id};
            }
          }
        } catch (e) { issue = messageOf(e); }
      }
      if (ignore) return;
      if (locked && issue) { setError(issue); return; }
      const options = await adOptions(seed.sid || fromSid,seed.listing_order);
      if (ignore) return;
      const saved = locked && options.history.find(v=>v.payload.draft.listing_order===oid)?.payload.draft;
      if (saved) {
        seed = {...saved,...seed, node_id:saved.node_id, shop:keepShop ? seed.shop : saved.shop};
        setWords(saved.keywords.join("\n"));
      }
      setBoundShop(keepShop);
      if (locked) setHistory(options.history);
      setOpts(options); setError(issue); setImported(!!seed.project);
      update(prev => {
        const id = seed.sid || prev.sid || options.markets[0]?.sid || options.scope[0] || "";
        return {...initial, site:options.markets.find(m=>m.sid===id)?.country || "US", ...seed, sid:id};
      });
    })().catch(e=>{if (!ignore) setError(messageOf(e));});
    return () => { ignore = true; };
  }, [project, oid, fromSid, locked]);
  const loaded = !!opts;
  useEffect(() => {
    if (!loaded || !sid) { setHistory([]); return; }
    let ignore = false;
    const timer = setTimeout(() => {
      void adOptions(sid,locked?oid:undefined).then(data => {
        if (!ignore) {
          setHistory(locked ? data.history.filter(row=>row.payload.draft.listing_order===oid) : data.history);
          setOpts(old=>old ? data : old);
          setOrder(old => data.history.find(x=>x.id===old?.id) || old);
        }
      }).catch(e=>{if (!ignore) setError(messageOf(e));});
    },300);
    return () => { ignore = true; clearTimeout(timer); };
  },[sid,version,locked,oid,loaded]);
  function change(v: Partial<LaunchDraft>) {
    const detached = !locked && ["site","sid","sku","brand","price"].some(k=>k in v);
    update(prev=>({...prev,...v,...(detached ? {project:undefined,listing_order:undefined} : {})}));
    setPreview(undefined); setOrder(undefined); setError("");
    if (detached) setImported(false);
    if (v.sid !== undefined) setHistory([]);
  }
  function pick(o: LaunchOrder) {
    setOrder(o);
    requestAnimationFrame(()=>review.current?.scrollIntoView({block:"start"}));
  }
  async function calculate() {
    setError(""); setBusy("计算中"); setOrder(undefined);
    try {
      const data = await adPreview({...d, sid, keywords:words.split(/[\n,，]/).map(x=>x.trim()).filter(Boolean)});
      setPreview(data); setVersion(v=>v+1);
      requestAnimationFrame(()=>result.current?.scrollIntoView({block:"start"}));
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(""); }
  }
  async function act(action: "submit" | "reconcile", confirmation: string, note = "") {
    if (!order || busy) return;
    setError(""); setBusy("等待回执");
    try {
      const saved = await adAction(order.payload.draft.sid,order.id,action,confirmation,note);
      setOrder(saved);
      if (locked && !["failed","incomplete"].includes(saved.status))
        setHistory(rows=>[saved,...rows.filter(row=>row.id!==saved.id)]);
      setPreview(prev=>prev && {...prev,orders:prev.orders.map(o=>o.id===saved.id ? saved : o)});
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(""); setVersion(v=>v+1); }
  }
  if (!opts) return <div className="cmx"><section className="cmx-box">{lead}
    {locked && <Link className="cmx-link bw-staff-back" to={"/bots/"+flow}>返回新品工作单</Link>}
    {error || "读取店铺与通道…"}</section></div>;
  const frozen = locked && history.length>0;
  const market = opts.markets.find(m=>m.sid === sid);
  const official = !!market && !market.reason && market.country === d.site;
  const stores = new Map<string,string>();
  opts.scope.forEach(id=>stores.set(id, id));
  sellers.forEach(s=>stores.set(String(s.sid), s.name || String(s.sid)));
  opts.markets.forEach(s=>stores.set(s.sid,s.name || s.sid));
  const nodes = opts.nodes.filter(n=>n.apps.includes("ads_console") && n.types.includes("desk.form"));
  const values = [["price","商品售价","19.99"],["daily","每日总预算","30"],
    ["target_acos_pct","目标 ACOS / %","25"],["conversion_pct","预估转化率 / %","10"]] as const;
  return <div className="cmx cmx-launch">
    {locked && <div className="cmx-row"><Link className="cmx-link bw-staff-back" to={"/bots/"+flow}>返回新品工作单</Link>
      {imported && <small>已锁定原刊登的商品与店铺</small>}</div>}
    <div className="cmx-row cmx-nav">{lead}
      <div className="cmx-row cmx-refresh">
        <button className="dsx-btn sm" aria-pressed={panel==="launch"} disabled={!!busy} onClick={()=>setPanel("launch")}>
          <Rocket size={15}/>新品起步</button>
        <button className="dsx-btn sm cmx-to-rules" aria-pressed={panel==="rules"} disabled={!!busy} onClick={()=>setPanel("rules")}>
          <ShieldCheck size={15}/>规则与周报</button>
      </div>
    </div>
    <section className="cmx-box">
      <div className="cmx-row">
        <label className="cmx-grow">店铺 SID
          <FieldSelect editable title="店铺 SID" className="cmx-ad-sid" value={d.sid} maxLength={100}
            disabled={!!busy || locked} placeholder="选择店铺或输入 SID"
            options={[...stores].map(([id,name])=>({value:id,label:name,sub:id}))}
            onChange={sid=>change({sid,shop:"",node_id:"",project:undefined,listing_order:undefined,
              site:opts.markets.find(m=>m.sid===sid)?.country || d.site})}/>
        </label>
        <span className="cmx-tag">{stores.get(sid) || "未选择"} · {opts.active && opts.scope.includes(sid) ? "允许提请写入" : "只读"}</span>
        <button className="dsx-btn sm" onClick={onOpenConfig}>配置写入范围</button>
        <Link to="/store?tab=tickets&source=api" className="cmx-link">操作工单</Link>
      </div>
      {(!opts.active || !opts.scope.includes(sid)) && <small>可先测算。执行前还需把 SID 加入白名单，开启数据总开关与工单写入开关。</small>}
    </section>
    {panel === "rules" ? (/^[1-9]\d*$/.test(sid) ? <AdRules sid={sid} key={sid} onOpenConfig={onOpenConfig}/>
      : <section className="cmx-box">请填写领星店铺的数字 SID，用于读取日报和核对执行结果。</section>) : <>
    <section className="cmx-box">
      <div className="cmx-row"><Rocket size={18}/><h3>新品广告起步</h3>
        <span className="cmx-tag">{official ? "广告 API" : d.node_id ? "电脑填表" : "待连接"}</span></div>
      <p className="cmx-sub">{imported && "已带入刊登工单。"}按站点货币填写。四个活动逐项确认，创建后均保持暂停。</p>
      {frozen && <small>已恢复这份工单的预算和关键词。再次预览只为尚未提交的活动生成新工单。</small>}
      <fieldset disabled={!!busy || (locked && !imported)}>
        <div className="cmx-grid cmx-ad-fields">
          <label>站点<FieldSelect title="站点" disabled={!!busy || locked} value={d.site} options={siteOptions(opts.sites)}
            onChange={site=>change({site})}/></label>
          <label>在售 SKU<input className="cmx-ad-sku" readOnly={locked} value={d.sku} maxLength={40} onChange={e=>change({sku:e.target.value})}/></label>
          <label>品牌词<input className="cmx-ad-brand" readOnly={locked} value={d.brand} maxLength={80} onChange={e=>change({brand:e.target.value})}/></label>
          {values.map(([key,label,placeholder])=><label key={key}>{label}<input className={"cmx-ad-"+key} inputMode="decimal" readOnly={frozen || (locked && key==="price")} value={d[key]}
            onChange={e=>change({[key]:e.target.value})} placeholder={"如 "+placeholder}/></label>)}
          <label className="cmx-full">非品牌关键词<textarea className="cmx-ad-terms" readOnly={frozen} rows={2} value={words}
            onChange={e=>{setWords(e.target.value);change({});}} placeholder="每行一个，或用逗号分隔。自动去重。"/></label>
        </div>
        {!official && <>
          <div className="cmx-sub">{market?.reason || "所选店铺与站点尚无可用广告档案。"} 可以在授权电脑上打开对应的广告创建页面。
            {" "}<Link className="cmx-link" to="/hub-settings#desk">配置电脑</Link></div>
          <div className="cmx-grid">
            <label>配对电脑<FieldSelect title="配对电脑" value={d.node_id} onChange={node_id=>change({node_id})}
              options={[{value:"",label:"仅测算"}, ...nodes.map(n=>({value:n.id,label:n.name,sub:n.online?"在线":"离线"}))]}/></label>
            <label>网页显示的店铺名<input readOnly={boundShop} value={d.shop} onChange={e=>change({shop:e.target.value})}/></label>
          </div>
        </>}
        <div className="cmx-row"><button className="dsx-btn primary cmx-ad-plan" onClick={()=>void calculate()}
          disabled={!sid || !d.sku.trim() || !d.brand.trim() || !words.trim() || values.some(([k])=>!(Number(d[k])>0))}>
          <Calculator size={16}/>{busy || "测算并预览"}</button><small>出价 = 售价 × 目标 ACOS × 预估转化率</small></div>
      </fieldset>
    </section>
    {error && <div role="alert" className="cmx-error">{error}</div>}
    <div ref={result} className="cmx-anchor">{preview && <section className="cmx-box cmx-plan">
      <div className="cmx-row"><h3>{preview.currency} {fmt(preview.daily)} / 天</h3>
        <span className="cmx-tag">起始出价 {fmt(preview.bid)}</span></div>
      <small>{d.price} × {d.target_acos_pct}% × {d.conversion_pct}% = {Number(preview.raw_bid.toPrecision(6))}，按货币最小单位向下取整。预算余数归自动投放。</small>
      <div className="cmx-split-bar" aria-hidden>{preview.campaigns.map(c=><span key={c.name} style={{flex:c.allocation}}/>)}</div>
      <div className="cmx-campaigns">{preview.orders.map((o,i)=><button className="cmx-campaign" key={o.id} disabled={!!busy}
        aria-pressed={order?.id===o.id} onClick={()=>pick(o)}>
        <span>{names[i]} · {o.payload.params.allocation}%</span>
        <strong>{fmt(o.payload.params.budget)}</strong>
        <span>{stateName(o.status)} <ChevronRight size={14}/></span>
      </button>)}</div>
      <small>选择活动查看关键词、执行通道和确认条件。预览在 15 分钟后过期。</small>
    </section>}</div>
    <div ref={review} className="cmx-anchor">
      {order && <OrderReview key={order.id} order={order} busy={!!busy}
        canSubmit={!!preview?.orders.some(o=>o.id===order.id)} submitLabel="确认创建暂停活动"
        onSubmit={s=>void act("submit",s)} onReconcile={(s,n)=>void act("reconcile",s,n)}>
        <dl className="cmx-kv">
          <div><dt>店铺与商品</dt><dd>{order.payload.draft.sid} · {order.payload.site} · {order.payload.params.sku}</dd></div>
          <div><dt>投放</dt><dd>{order.payload.params.match} · 暂停</dd></div>
          <div><dt>日预算 / 竞价</dt><dd>{fmt(order.payload.params.budget)} / {fmt(order.payload.params.bid)}</dd></div>
          <div><dt>关键词</dt><dd>{order.payload.params.keywords.join(" · ") || "自动匹配"}</dd></div>
        </dl>
      </OrderReview>}
    </div>
    {history.length>0 && <section className="cmx-box"><div className="cmx-row"><h3>活动工单</h3>
      <button className="dsx-btn sm cmx-refresh" disabled={!!busy} onClick={()=>setVersion(v=>v+1)}><RefreshCw size={14}/>刷新回执</button></div>
      {history.map(o=><div className="cmx-row" key={o.id}>
        <span className="cmx-grow">{o.payload.title} · {stateName(o.status)}</span>
        <small>{new Date(o.created*1000).toLocaleString()}</small><button className="dsx-btn sm" disabled={!!busy} onClick={()=>pick(o)}>核对</button>
      </div>)}
    </section>}
    </>}
  </div>;
}
