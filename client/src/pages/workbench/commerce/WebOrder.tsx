import {useEffect,useRef,useState} from "react";
import {createPortal} from "react-dom";
import {Button, Notice} from "../../../components/ds";
import AppDialog from "../../../components/AppDialog";
import {errText} from "../../../lib/errText";
import {receipt,taskWeb,webHistory,windowAction,type Frame,type WebOrder} from "../../../api/warehouseOps";
import type {LoginEvent} from "../../../api/dataSources";
import {LoginScreen} from "../settings/WarehouseLogin";
import "../settings/warehouse.css";
import "./web-order.css";

const states:Record<string,string>={preview:"待核对",sending:"操作中",expired:"预览过期",uncertain:"待核实结果",blocked:"未打开",cancelled:"未提交",recorded:"人工已登记",superseded:"已有新预览"};
const fields:Record<string,string>={sku:"卖家 SKU",product_type:"商品类型",brand:"品牌",item_name:"标题",product_description:"商品描述",generic_keyword:"搜索词",price:"价格",stock:"自配送库存",condition:"成色",gtin:"商品编码",exemption:"编码豁免"};
function name(o:WebOrder){
  const p=o.payload;
  return [p.campaign?.name||p.action||(p.intent==="create"?"新刊登":"修改 Listing"),p.shop,p.asin,p.msku].filter(Boolean).join(" · ");
}

function Materials({order,insert,image}:{order:WebOrder;insert?:(v:string)=>void;image?:(i:number)=>void}){
  const p=order.payload,c=p.campaign;
  const entries=Object.entries(p.fields||{});
  const value=(label:string,v:unknown)=>v!=null&&v!==""&&<div className="wop-line" key={label}><small>{label}</small>
    {insert?<button type="button" title="填入当前选中的表单框" onClick={()=>insert(String(v))}>{String(v)}</button>:<b>{String(v)}</b>}</div>;
  const grouped=c?[...new Set(c.targets.map(t=>t.match))]:[];
  return <div className="wop-info">
    <b>{p.shop} · {p.site} · {p.currency}</b>
    {value("ASIN",p.asin)}{value("MSKU",p.msku)}
    {c&&<>{value("活动",c.name)}{value("广告组",c.group)}{value("日预算",c.budget)}{value("FBA 可售",p.stock)}
      {p.stock===0&&<Notice tone="warn">FBA 暂无可售库存，请确认配送方式与在售状态。</Notice>}
      {grouped.map(m=><div key={m}><strong>{m} · {c.targets.filter(t=>t.match===m).length} 项</strong>
        {insert&&<Button size="sm" onClick={()=>insert(c.targets.filter(t=>t.match===m).map(t=>t.word).join("\n"))}>整组填词</Button>}
        {c.targets.filter(t=>t.match===m).map((t,i)=><div className="wop-line" key={i}>
          {insert?<><button onClick={()=>insert(t.word)}>{t.word}</button>{t.bid!=null&&<button onClick={()=>insert(String(t.bid))}>{t.bid}</button>}</>:<><span>{t.word}</span><b>{t.bid}</b></>}
        </div>)}</div>)}</>}
    {p.row&&<>{value("建议",p.action)}{value("活动",p.row.campaign)}{value("广告组",p.row.group)}{value("投放",p.row.target)}
      {value("投放 ID",p.row.id)}{value("词",p.row.word)}{value("匹配",p.row.match)}{value("原值",p.plan?.before)}{value("建议值",p.plan?.after)}</>}
    {p.before?.price!=null&&value("仓内原价",p.before.price)}
    {entries.map(([k,v])=>value(fields[k]||k.replace("bullet_","卖点 "),v))}
    {p.image_count>0&&<div>已核对图片 {p.image_count} 张。点击领星的选图按钮后可逐张上传。
      {image&&Array.from({length:p.image_count},(_,i)=><Button key={i} size="sm" onClick={()=>image(i)}>上传第 {i+1} 张</Button>)}</div>}
  </div>;
}

export function WebReview({initial,onUpdate}:{initial:WebOrder;onUpdate?:(order:WebOrder)=>void}){
  const [order,setOrder]=useState(initial);
  const [confirmation,confirm]=useState("");
  const [authorize,allow]=useState(false);
  const [note,write]=useState("");
  const [error,fail]=useState("");
  const [frame,setFrame]=useState<Frame>();
  const [busy,working]=useState(false);
  const last=useRef<Frame>();
  const lock=useRef(false);
  const queued=useRef<LoginEvent[]>([]);
  const mounted=useRef(true);
  const p=order.payload;
  const id=order.id;
  const update=(next:WebOrder)=>{setOrder(next);onUpdate?.(next)};
  useEffect(()=>{
    mounted.current=true;
    return ()=>{
      mounted.current=false;
      const f=last.current;
      if(f&&!lock.current)void windowAction(id,{key:f.key,seq:f.seq,action:"close"}).catch(()=>undefined);
    };
  },[id]);
  async function send(action:"open"|"view"|"close",extra:{insert?:string;image?:number}={}){
    if(lock.current)return;
    const f=last.current;
    if(action!=="open"&&!f)return;
    lock.current=true;
    if(action!=="view")working(true);
    fail("");
    try{
      const r=await windowAction(id,action==="open"?{action,revision:p.revision,confirmation,authorize}:
        {action,key:f!.key,seq:f!.seq,events:action==="view"?queued.current.splice(0,50):[],...extra});
      if(!mounted.current){
        if(!r.closed)void windowAction(id,{key:r.key,seq:r.seq,action:"close"}).catch(()=>undefined);
        return;
      }
      if(r.closed){
        last.current=undefined;setFrame(undefined);
        if(r.order)update(r.order);
        queued.current=[];
      }else{
        const next={...f,...r,image:r.image||f?.image};
        last.current=next;setFrame(next);
        if(r.warning)fail(r.warning);
      }
    }catch(e){
      fail(errText(e,"请先核实领星页面与工单状态，操作不会自动重试"));
      last.current=undefined;setFrame(undefined);queued.current=[];
    }finally{lock.current=false;working(false)}
  }
  useEffect(()=>{
    if(!frame)return;
    const t=window.setInterval(()=>{if(queued.current.length)void send("view")},140);
    return ()=>clearInterval(t);
  },[frame]);
  async function record(done:boolean){
    working(true);fail("");
    try{update(await receipt(id,p.revision,done,note))}catch(e){fail(errText(e,"记录回执失败"))}finally{working(false)}
  }
  return <section className="wop">
    <div className="wop-head"><strong>{states[order.status]||order.status} · {name(order)}</strong><small>{order.id}</small></div>
    <Materials order={order}/>
    {order.receipt.note&&<p>{order.receipt.note}</p>}
    {order.status==="preview"&&!frame&&<>
      <Notice tone="warn">授权仅用于本次人工操作。领星页面内的点击可能直接生效{p.op==="listing"?"，请核实店铺、商品及原字段":"并产生费用，请检查站点、预算、开始日期和投放状态"}。关闭窗口不会撤回已提交的操作。</Notice>
      <label className="wop-check"><input type="checkbox" checked={authorize} onChange={e=>allow(e.target.checked)}/>我已核对上述内容，授权本次在领星网页操作</label>
      <label>输入「{p.confirm_text}」确认<input className="dsx-input" value={confirmation} onChange={e=>confirm(e.target.value)} autoComplete="off"/></label>
      <div><Button kind="primary" disabled={busy||!authorize||confirmation!==p.confirm_text} onClick={()=>void send("open")}>{busy?"正在核对领星页面…":"打开领星并核对"}</Button></div>
    </>}
    {order.status==="uncertain"&&<>
      <input className="dsx-input" placeholder="核对实际操作结果，填写领星编号或未提交原因" value={note} maxLength={500} onChange={e=>write(e.target.value)}/>
      <div className="wop-head"><Button disabled={!note.trim()||busy} onClick={()=>void record(false)}>确认未提交</Button>
        <Button disabled={!note.trim()||busy} onClick={()=>void record(true)}>已在领星核实提交</Button></div>
    </>}
    {error&&!frame&&<Notice tone="bad">{error}</Notice>}
    {frame&&createPortal(<AppDialog title="核对领星原页面" width={1440} fitKeyboard dismissible={!busy} onClose={()=>void send("close")}>
      <div className="wop wop-session">
        <div className="wop-head"><span>{frame.hint}</span><Button disabled={busy} onClick={()=>void send("close")}>关闭并登记结果</Button></div>
        {error&&<Notice tone="warn">{error}</Notice>}
        <div className="wop-screen"><div>
          <LoginScreen operation frame={frame} push={e=>{queued.current.push(e)}}/>
          <div className="wop-head">
            <Button onClick={()=>void send("view")}>更新画面</Button>
            <Button onClick={()=>queued.current.push(["scroll",-470])}>上滚</Button>
            <Button onClick={()=>queued.current.push(["scroll",470])}>下滚</Button>
            {frame.upload&&<b>请从工单选择成图</b>}
          </div></div>
          <div><small>在领星选中输入框，再点击相应资料填入。提交请在领星页面确认。</small>
            <Materials order={order} insert={insert=>void send("view",{insert})} image={image=>void send("view",{image})}/></div>
        </div>
      </div>
    </AppDialog>,document.body)}
  </section>;
}

export function TaskWindow({tid,revision,onUpdated,negative}:{tid:string;revision:string;negative:boolean;onUpdated:()=>void}){
  const [order,set]=useState<WebOrder>();
  const [choice,choose]=useState("否定精准");
  const [error,fail]=useState("");
  const [busy,lock]=useState(false);
  async function start(){
    lock(true);fail("");
    try{set(await taskWeb(tid,revision,negative?choice:""))}catch(e){fail(errText(e,"准备调整失败"))}finally{lock(false)}
  }
  return order?<WebReview key={order.id} initial={order} onUpdate={r=>{if(r.status==="recorded")onUpdated()}}/>:
    <>{negative&&<label>匹配方式<select value={choice} onChange={e=>choose(e.target.value)}><option>否定精准</option><option>否定词组</option></select>{choice==="否定词组"&&<small>可能拦截所有包含此词的搜索，先核对已有转化词。</small>}</label>}<Button disabled={busy} onClick={()=>void start()}>领星网页处理</Button>{error&&<Notice tone="warn">{error}</Notice>}</>;
}

export function WebHistory({revision,version}:{revision:string;version:number}){
  const [items,set]=useState<WebOrder[]>([]);
  const [error,fail]=useState("");
  const [loading,setLoading]=useState(true);
  const [selected,show]=useState("");
  useEffect(()=>{
    let live=true;
    fail("");setLoading(true);
    webHistory(revision).then(r=>{if(live)set(r.items)})
      .catch(e=>{if(live){set([]);fail(errText(e,"读取工单失败"))}})
      .finally(()=>{if(live)setLoading(false)});
    return ()=>{live=false};
  },[revision,version]);
  return <section className="wop"><div className="wop-head"><strong>领星网页操作{!error && (loading?" · 读取中…":" · "+items.length)}</strong></div>
    {error&&<Notice tone="bad">{error}</Notice>}
    {!items.length&&!error&&!loading&&<small>由关键词策略、Listing、任务台或 Bot 准备的网页操作会显示在这里。</small>}
    {items.map(o=><div key={o.id}><button className="wop-history" onClick={()=>show(selected===o.id?"":o.id)}>{states[o.status]||o.status} · {name(o)} · {new Date(o.created*1000).toLocaleString("zh-CN")}</button>
      {selected===o.id&&<WebReview initial={o} onUpdate={r=>set(xs=>xs.map(x=>x.id===r.id?r:x))}/>}</div>)}
  </section>;
}
