import { Link } from "react-router-dom";
import FieldSelect from "../../../components/ds/FieldSelect";
import { useConfirm } from "../../../components/ConfirmDialog";
import { Suspense, useCallback, useState } from "react";
import { ArrowRight, ChartNoAxesCombined, CheckCircle, Search, Store } from "lucide-react";
import { oauthLogout, SOURCE_PRESETS, setupBridge, setupMember, setMemberCap, type MemberSource, type MemberState,
  type ShopBridge, type GatewayCatalog } from "../../../api/dataSources";
import { errText } from "../../../lib/errText";
import { lazyRetry } from "../../../lib/lazyRetry";
import { CopyBlock } from "./WarehouseHelp";
import { HeliumLogin, WarehouseLogin, type Saved } from "./WarehouseLogin";

const CustomDataSources = lazyRetry(() => import("./CustomDataSources"));
function Paired({row,nodes,onSave}:{row:MemberSource;nodes:MemberState["nodes"];onSave:Saved}) {
  const [node,setNode] = useState(row.node);
  const [limit,setLimit] = useState(String(row.cap));
  const [approved,setApproved] = useState(false);
  const [demand,setDemand] = useState(row.on_demand);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const provider = row.source.split(":")[1];
  const store = provider==="lingxing";
  const eligible = nodes.filter(n=>n.types.includes(row.task_type) && n.member_scopes?.some(s=>s.startsWith(provider+":")));
  const selected = eligible.find(n=>n.id===node);
  const scopes = selected?.member_scopes?.filter(v=>v.startsWith(provider+":"));
  const ok = approved && !!selected && Number.isInteger(+limit) && +limit>=1 && +limit<=40;
  async function change(enabled:boolean) {
    setBusy(true);setError("");
    try {
      await setupMember(row.source,{enabled,approved:enabled && approved,node,cap:enabled?Number(limit):row.cap,
        on_demand:enabled && !store && demand});
      setApproved(false);
      await onSave(row.source,enabled);
    } catch(e) { setError(errText(e,"无法保存授权")); }
    finally { setBusy(false); }
  }
  if (!eligible.length) return null;
  return <details className="gw-paired">
    <summary>用已配对的电脑查询</summary>
    <fieldset disabled={busy}>
      <div className="cmx-grid">
        <label>已配对电脑<FieldSelect title="已配对电脑" className="gw-node" value={selected?node:""}
          disabled={busy} onChange={id=>{setNode(id);setApproved(false);}}
          options={eligible.map(n=>({value:n.id,label:n.name,sub:n.locked?"已锁屏":n.online?"在线":"离线"}))}/></label>
        <label>工作台每日上限（1 至 40 次）<input inputMode="numeric" value={limit} maxLength={2}
          onChange={e=>setLimit(e.target.value.replace(/\D/g,""))}/></label>
      </div>
      {!!scopes?.length && <span className="cmx-row"><CheckCircle size={16}/>已登记 {scopes.map(s=>s.split(":")[2]+(s.includes(":asin:")?" ASIN":" 关键词")).join("、")}</span>}
      {!store && <label className="cmx-checkbox"><input className="gw-demand" type="checkbox" checked={demand} onChange={e=>setDemand(e.target.checked)}/>
        允许看板、调研和打法推荐在我手动查单条且仓内缺数据时唤起电脑。关闭时这些页面仅读库。</label>}
      <label className="cmx-checkbox"><input className="gw-consent" type="checkbox" checked={approved} onChange={e=>setApproved(e.target.checked)}/>
        我已取得网站的自动访问许可，了解账号风险，允许这台电脑进行只读查询。</label>
      {row.enabled && <small>重新保存会更新授权并隔离原记录，请确认需要调整后再操作。</small>}
      <div className="cmx-row"><button type="button" className="dsx-btn primary gw-grant" disabled={!ok} onClick={()=>void change(true)}>
        {row.enabled?"更新授权":"授权这台电脑"}</button>
        <small>同一来源两次派发间隔 20 至 40 秒。每日按 UTC 计算，派发失败也计入。</small></div>
    </fieldset>
    {error && <p className="cmx-error" role="alert">{error}</p>}
  </details>;
}

function Bridge({state,onSave}:{state:ShopBridge;onSave:Saved}) {
  const confirm=useConfirm();
  const [endpoint,setEndpoint]=useState(state.endpoint);
  const [token,setToken]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const local = /^http:\/\/(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?\//i.test(endpoint);
  async function save(enabled:boolean) {
    if (!enabled && !await confirm({title:"移除领星自建接口？",message:"保存的令牌将被删除，这个接口的旧记录会停止显示。",
      confirmText:"移除接口",danger:true})) return;
    setBusy(true); setError("");
    try {
      await setupBridge(enabled ? {enabled,endpoint:endpoint.trim(),token:token.trim()} : {enabled});
      setToken("");
      await onSave("rest:lingxing",enabled);
    } catch (e) { setError(errText(e,"保存接口失败")); }
    finally { setBusy(false); }
  }
  return <section className="cmx-box gw-bridge">
    <div className="cmx-row"><h3>领星自建 API</h3><span className="cmx-tag">{state.enabled?"已登记":"未登记"}</span></div>
    <p>适合已有只读商品接口的用户。没有接口时可以直接选「领星网页」。保存仅登记地址，查商品时才会发请求。</p>
    <fieldset disabled={busy}>
      <label>单品查询地址<input className="gw-endpoint" type="url" placeholder="https://api.example.com/v1/item" maxLength={1024}
        value={endpoint} onChange={e=>{setEndpoint(e.target.value);setToken("");}} autoComplete="off"/></label>
      <label>接口签发的只读令牌（Bearer）<input className="gw-token" type="password" value={token} autoComplete="new-password"
        placeholder={state.has_token ? "已加密保存。重新登记需要再填" : "不要填网站密码或 Cookie"} onChange={e=>setToken(e.target.value)}/></label>
      <small>工作台服务器连接此地址。只允许 HTTPS，同机回环地址可用 HTTP。127.0.0.1 指运行工作台的机器。重新登记后旧缓存失效。</small>
      <div className="cmx-row"><button className="dsx-btn primary gw-bind" type="button" disabled={!endpoint.trim() || (!local && !token.trim())}
        onClick={()=>void save(true)}>保存只读接口</button>
        {state.enabled && <button className="dsx-btn" type="button" onClick={()=>void save(false)}>移除接口</button>}</div>
    </fieldset>
    {error && <p className="cmx-error" role="alert">{error}</p>}
    <details><summary>给接口开发者的请求与返回示例</summary>
      <p>填完整路径。工作台附加 shop、site、asin 三个查询参数。返回同一家店、站点和 ASIN 的一个对象，MSKU 必填。至少提供一项指标。缺失项请省略，库存 0 可保留。</p>
      <CopyBlock text={"GET /v1/item?shop=Demo-US&site=US&asin=B0TESTA123"}/>
      <CopyBlock text={JSON.stringify({data:{shop:"Demo-US",site:"US",asin:"B0TESTA123",msku:"BAG-01",fba_available:0,units_30d:13,price:19.99}},null,2)}/>
    </details>
  </section>;
}

const accounts:Record<string,[string,typeof Search,string]>={
  "web:sellersprite":["卖家精灵",Search,"查商品销量、关键词搜索量"],
  "web:helium10":["Helium 10",ChartNoAxesCombined,"查竞品销量和关键词热度"],
  "web:lingxing":["领星 ERP",Store,"查库存、近 30 天销量和售价"],
};
function LocalLimit({row,refresh}:{row:MemberSource;refresh:()=>Promise<void>}) {
  const [cap,setCap]=useState(String(row.cap));
  const [saving,setSaving]=useState(false);
  const [message,setMessage]=useState("");
  async function save(){
    if(!row.rev)return;
    setSaving(true);
    try {await setMemberCap(row.source,row.rev,+cap);await refresh();setMessage("已保存，原授权和记录不变。");}
    catch(e){setMessage(errText(e,"未能调整工作台上限"));}
    finally{setSaving(false);}
  }
  return <div className="cmx-row">
    <label>工作台每日访问上限（1 至 40 次）
      <input type="number" min={1} max={40} value={cap} disabled={saving} onChange={e=>{setCap(e.target.value);setMessage("");}}/>
    </label>
    <button className="dsx-btn sm" disabled={saving||+cap===row.cap||!Number.isInteger(+cap)||+cap<1||+cap>40}
      type="button" onClick={()=>void save()}>保存上限</button>
    {message&&<small role="status">{message}</small>}
  </div>;
}
type Props={state:MemberState;config:GatewayCatalog;onSave:Saved;initial?:string;shop?:boolean;compact?:boolean;reload?:()=>Promise<void>};
export function WarehouseSources({state,config,onSave,initial,shop,compact,reload}:Props){
  const confirm=useConfirm();
  const [login,setLogin]=useState<MemberSource>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [extra,setExtra]=useState(initial==="rest:lingxing"||initial==="custom"?initial:"");
  const close=useCallback(()=>setLogin(undefined),[]);
  const official=config.sources.some(s=>s.id==="helium10");
  const channels=state.channels.filter(r=>!compact||!!shop===(r.source==="web:lingxing"))
    .sort((a,b)=>Number(b.source===initial)-Number(a.source===initial));
  async function revoke(row:MemberSource,oauth=false){
    const name=oauth?"Helium 10 官方授权":row.label;
    if(!await confirm({title:"断开"+name+"？",message:"工作台将无法再用这条连接查询或查看对应的旧记录。",
      confirmText:"断开连接",danger:true}))return;
    setBusy(true);setError("");
    try{
      if(oauth)await oauthLogout(SOURCE_PRESETS.find(p=>p.id==="helium10")!.url);
      else await setupMember(row.source,{enabled:false,node:row.node,cap:row.cap,approved:false,on_demand:false});
      await onSave(oauth?"helium10":row.source,false);
    } catch(e){setError(errText(e,"未能断开连接，请重试。"));}
    finally{setBusy(false);}
  }
  return <>
    <section className="cmx-box gw-accounts">
      <div><h3>{compact?"连接账号查新数据":"我的账号"}</h3>
        <p className="cmx-sub">{compact?"选一家登录，确认授权后就能用。":"登录并授权后，点「去查询」选用这个账号。"}</p></div>
      {channels.map(row=>{
        const [name,Icon,desc]=accounts[row.source];
        const h10=row.source==="web:helium10";
        const connected=row.enabled || (h10 && official);
        const current=row.enabled?row.source:"helium10";
        return <div className="gw-account" key={row.source} data-account={row.source}>
          <div className="gw-account-row">
            <span className="gw-symbol"><Icon size={20}/></span>
            <div className="gw-account-name"><h4>{name}{connected && <span className="gw-connected"><CheckCircle size={13}/>已连接</span>}</h4>
              <p className="cmx-sub">{desc}</p></div>
            {connected ? <button className="dsx-btn sm gw-use" type="button" onClick={()=>void onSave(current,true)}>去查询<ArrowRight size={14}/></button> :
              h10 ? <HeliumLogin onSave={onSave}/> :
              <button className="dsx-btn sm gw-signin" type="button" onClick={()=>setLogin(row)}>{row.reason?"重新登录":"登录"}</button>}
          </div>
          {connected && row.source==="web:lingxing" && <Link className="gw-text" to="/store?source=web">
            在我的店铺查看库存和销量<ArrowRight size={14}/></Link>}
          {row.reason && !connected && <small className="cmx-warn">{row.reason}</small>}
          {!compact && (connected || h10 || state.nodes.some(n=>n.types.includes(row.task_type) &&
            n.member_scopes?.some(s=>s.startsWith(row.source.split(":")[1]+":")))) && <details className="gw-manage"><summary>{connected?"管理账号":h10?"使用网页会员":"其他登录方式"}</summary>
            {h10 && connected && <div className="cmx-row"><b>官方授权</b>
              {official?<><button className="gw-text" onClick={()=>void onSave("helium10",true)}>使用官方接口</button>
                <button className="gw-text" disabled={busy} onClick={()=>void revoke(row,true)}>断开官方授权</button></>:<HeliumLogin onSave={onSave}/>}</div>}
            {row.enabled && <p className="cmx-sub">{row.builtin?"工作台浏览器":"已配对电脑"} · 今日已发起 {row.today} 次，工作台每日上限 {row.cap} 次 · 本月成功 {row.monthly} 次，复用 {row.reused} 次</p>}
            {row.enabled && row.builtin && row.rev && reload && <LocalLimit key={row.rev} row={row} refresh={reload}/>}
            {row.enabled && row.source!=="web:lingxing" && <p className="cmx-sub">{row.source==="web:sellersprite" && row.builtin?
              "看板、选品和报告可以直接取数。每日刷新在看板中设置。":row.on_demand?"看板和报告可手动补查单条":"看板和报告仅读取已保存的数据"}</p>}
            <div className="cmx-row">
              {(row.enabled||h10)&&<button className="gw-text gw-alt-login" onClick={()=>setLogin(row)}>{row.enabled?"重新登录并授权":"网页登录"}</button>}
              {row.enabled && <button className="gw-text gw-disable" disabled={busy} onClick={()=>void revoke(row)}>断开网页连接</button>}
            </div>
            <Paired row={row} nodes={state.nodes} onSave={onSave}/>
          </details>}
        </div>;
      })}
      {error && <p className="cmx-error" role="alert">{error}</p>}
    </section>
    {login && <WarehouseLogin row={login} onSave={onSave} close={close}/>}
    {!compact && <>
      <section className="cmx-box gw-more">
        <h3>其他数据来源</h3>
        {config.sources.filter(c=>c.id!=="helium10" && !c.id.startsWith("custom:") && c.id!=="rest:lingxing").map(s=>
          <div className="cmx-row" key={s.id}><CheckCircle size={16}/><b>{s.name}</b><small>接口已连接</small>
            <button className="gw-text cmx-refresh" onClick={()=>void onSave(s.id,true)}>去查询</button></div>)}
        <div className="cmx-row">
          <button className="dsx-btn sm gw-bridge-tab" aria-expanded={extra==="rest:lingxing"} onClick={()=>setExtra(extra==="rest:lingxing"?"":"rest:lingxing")}>
            领星自建 API{state.bridge.enabled?" · 已连接":""}</button>
          <button className="dsx-btn sm" aria-expanded={extra==="custom"} onClick={()=>setExtra(extra==="custom"?"":"custom")}>其他市场接口</button>
        </div>
      </section>
      {extra==="rest:lingxing" && <Bridge state={state.bridge} onSave={onSave}/>}
      {extra==="custom" && <Suspense fallback={<p role="status">正在加载…</p>}><CustomDataSources/></Suspense>}
    </>}
  </>;
}
