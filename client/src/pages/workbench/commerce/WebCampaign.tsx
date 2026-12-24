import {useEffect,useRef,useState} from "react";
import {Link} from "react-router-dom";
import {Button,Card,Notice,Skeleton} from "../../../components/ds";
import {shopProducts,type ShopProducts} from "../../../api/dataSources";
import {destination,importPlan,previewWeb,type Keyword,type Plan,type Strategy,type WebOrder} from "../../../api/warehouseOps";
import {errText} from "../../../lib/errText";
import {currencyOf} from "../../../lib/marketplaces";
import {WebReview} from "./WebOrder";
import WarehouseRefresh from "../home/WarehouseRefresh";

const empty:Plan={name:"",group:"",targets:[{word:"",match:"Exact"}]};
const choices:Record<string,string>={Exact:"精准",Phrase:"词组",Broad:"广泛","商品定投":"商品定投","否定精准":"否定精准","否定词组":"否定词组"};
const blank={site:"",asin:"",campaigns:[empty],negatives:[]};
export default function WebCampaign({job,version=0}:{job?:string;version?:number}){
  const [data,set]=useState<ShopProducts>();
  const loaded=useRef<string>();
  const [source,read]=useState<Strategy>();
  const [index,pick]=useState("");
  const [plans,write]=useState<Plan[]>([]);
  const [active,choose]=useState(0);
  const [order,review]=useState<WebOrder>();
  const [busy,lock]=useState(false);
  const [error,fail]=useState("");
  const [batch,fill]=useState("");
  const [update,bump]=useState(0);
  useEffect(()=>{
    let alive=true;
    set(undefined);fail("");review(undefined);pick("");
    Promise.all([shopProducts(),job?importPlan(job):Promise.resolve(blank)]).then(([shop,report])=>{
      if(!alive)return;
      set(shop);
      const key=(job||"")+"|"+shop.account.rev;
      if(loaded.current===key)return;
      loaded.current=key;
      choose(0);fill("");read(report);
      write(report.campaigns.map(c=>({...c,strategy:job,targets:
        c.targets.some(t=>t.match==="商品定投")?c.targets:[...c.targets,...report.negatives]})));
    }).catch(e=>{if(alive)fail(errText(e,"读取广告资料失败"))});
    return ()=>{alive=false};
  },[job,version,update]);
  const plan=plans[active];
  const row=index===""?null:data?.rows[Number(index)];
  function edit(v:Partial<Plan>){
    review(undefined);
    write(old=>old.map((p,i)=>i===active?{...p,...v}:p));
  }
  function target(i:number,patch:Partial<Keyword>){
    edit({targets:plan.targets.map((t,j)=>j===i?{...t,...patch}:t)});
  }
  async function preview(){
    if(!row||!data)return;
    fail("");lock(true);review(undefined);
    try{
      review(await previewWeb({...destination(row),revision:data.account.rev,campaign:{
        ...plan,targets:plan.targets.map(t=>({...t,bid:t.match.startsWith("否定")?null:t.bid||null}))}}));
    }catch(e){fail(errText(e,"核对广告草稿失败"))}finally{lock(false)}
  }
  const currency=currencyOf(row?.site||source?.site||"US");
  const total=plans.reduce((v,p)=>v+Number(p.budget||0),0);
  const ready=plan&&plan.name.trim()&&plan.group.trim()&&Number(plan.budget)>0&&plan.targets.length>0&&
    plan.targets.every(t=>t.word.trim()&&(t.match.startsWith("否定")||Number(t.bid)>0));
  return <Card title="通过领星创建 SP 广告" desc="每组独立核对预算和投放商品。工单预览不会产生广告费用。">
    {error&&<Notice tone="bad">{error}</Notice>}
    {!data||!source||!plan?error?<Button onClick={()=>bump(x=>x+1)}>重试读取</Button>:<Skeleton rows={3}/>:
      !data.enabled||!data.account.enabled||!data.account.builtin?<p>请先<Link to="/warehouse?tab=connect&type=lingxing_item">在本机数据仓登录领星</Link>并授权查看店铺。</p>:
      <div className="wop">
        <div className="wop-head"><span>{source.site&&source.site+" 站 · "}{plans.length} 个活动 · 已填日预算 {total.toFixed(2)} {currency}</span>
          <span>待补预算 {plans.filter(p=>!Number(p.budget)).length} 个 · 报告否定词 {source.negatives.length} 条</span></div>
        <div className="wop-head">
          <WarehouseRefresh revision={data.account.rev} scope="listing" reload={()=>bump(x=>x+1)}/>
          <WarehouseRefresh revision={data.account.rev} scope="campaign_7d"/>
        </div>
        <fieldset className="wop-grid" disabled={busy}>
          <label className="wop-wide">投放商品 · 店铺 / 站点 / ASIN / MSKU
            <select className="dsx-input" value={index} onChange={e=>{pick(e.target.value);review(undefined)}}>
              <option value="">请选择实际投放商品</option>
              {data.rows.map((r,i)=>!source.site||source.site===r.site?<option key={i} value={i} title={[r.shop,r.site,r.asin,r.msku].join(" · ")}>{r.site} · {r.msku} · {r.shop}</option>:null)}
            </select>
            {row&&<small>{row.shop} · {row.site} · {row.asin} · {row.msku} · FBA {row.fba_available??"待核"}{source.asin===row.asin?" · 报告同款":""}</small>}
          </label>
          {source.asin&&row&&source.asin!==row.asin&&<div className="wop-wide"><Notice tone="warn">报告分析的是 {source.asin}，本次投放 {row.asin}。请核实关键词、品牌与产品相关性。</Notice></div>}
          {plans.length>1&&<div className="wop-head wop-wide">{plans.map((p,i)=><Button key={i} kind={active===i?"primary":undefined} size="sm"
            onClick={()=>{choose(i);review(undefined);fail("");fill("")}}>{p.group||"未命名"} · {p.targets.length}</Button>)}</div>}
          <label>广告活动名称<input className="dsx-input" value={plan.name} maxLength={128} onChange={e=>edit({name:e.target.value})}/></label>
          <label>广告组<input className="dsx-input" value={plan.group} maxLength={128} onChange={e=>edit({group:e.target.value})}/></label>
          <label>日预算 · {currency}<input className="dsx-input" type="number" min="0" step="0.01" value={plan.budget||""} onChange={e=>edit({budget:e.target.value})}/></label>
          <div className="wop-wide"><div className="wop-head"><b>逐词投放 · {plan.targets.length} 项</b>
            <span>输入缺少的出价，删除不想投放的词</span></div>
            <div className="wop-targets">{plan.targets.map((t,i)=><div key={i} className="wop-target">
              <input aria-label="关键词或目标 ASIN" className="dsx-input" placeholder="关键词或目标 ASIN" value={t.word} onChange={e=>target(i,{word:e.target.value})}/>
              <select aria-label="匹配方式" className="dsx-input" value={t.match} onChange={e=>target(i,{match:e.target.value})}>{Object.entries(choices).map(([v,l])=><option key={v} value={v}>{l}</option>)}</select>
              <input aria-label="竞价" type="number" className="dsx-input" min="0" step="0.01" placeholder={t.match.startsWith("否定")?"—":"竞价"} disabled={t.match.startsWith("否定")} value={t.match.startsWith("否定")?"":t.bid??""} onChange={e=>target(i,{bid:e.target.value})}/>
              <Button size="sm" onClick={()=>edit({targets:plan.targets.filter((_,j)=>i!==j)})}>移除</Button>
            </div>)}</div>
            <div className="wop-head"><Button size="sm" onClick={()=>edit({targets:[...plan.targets,{word:"",match:"Exact"}]})}>添加一项</Button>
              <label>统一补空缺竞价<input className="dsx-input" type="number" min="0" step="0.01" value={batch} onChange={e=>fill(e.target.value)}/></label>
              <Button size="sm" disabled={!(Number(batch)>0)} onClick={()=>edit({targets:plan.targets.map(t=>t.bid||t.match.startsWith("否定")?t:{...t,bid:batch})})}>填入</Button></div>
          </div>
        </fieldset>
        <div className="wop-head"><Button kind="primary" disabled={busy||!row||!ready} onClick={()=>void preview()}>{busy?"校验中…":"生成本组领星工单"}</Button>
          <small>手动投放 · 动态竞价只降低 · 创建后可能直接生效</small></div>
        {order&&<WebReview key={order.id} initial={order}/>}
      </div>}
  </Card>;
}
