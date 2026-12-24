import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CheckCircle, ExternalLink, LockKeyhole } from "lucide-react";
import AppDialog from "../../../components/AppDialog";
import { oauthStart, registerHelium, SOURCE_PRESETS, websiteLogin,
  type LoginEvent, type LoginView, type MemberSource } from "../../../api/dataSources";
import { errText } from "../../../lib/errText";
import { queryTerms } from "./WarehouseHelp";

export type Saved = (source:string, active:boolean, revision?:string)=>Promise<void>;

export function HeliumLogin({onSave}:{onSave:Saved}) {
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const cancel=useRef<()=>void>();
  useEffect(()=>()=>cancel.current?.(),[]);
  async function begin(){
    const win=window.open("about:blank","_blank","width=560,height=740");
    setError("");
    if(!win) {setError("请允许打开 Helium 10 登录窗口后重试。");return;}
    setBusy(true);
    let active=true;
    const cleanup=()=>{
      active=false;
      clearInterval(timer);window.removeEventListener("message",finish);
      cancel.current=undefined;
    };
    const fail=(message:string)=>{cleanup();setError(message);setBusy(false);};
    async function finish(e:MessageEvent){
      if(!active || e.origin!==location.origin || e.source!==win || e.data?.type!=="ivyea-mcp-oauth")return;
      if(!e.data.ok){fail("没有获得 Helium 10 授权，请核对账号和套餐后重试。");return;}
      cleanup();
      try {await registerHelium();await onSave("helium10",true);}
      catch(e){setError(errText(e,"连接未完成，请重新登录。"));}
      finally {setBusy(false);}
    }
    const started=Date.now();
    const timer=window.setInterval(()=>{
      if (active && (win.closed || Date.now()-started>900000)) fail("登录未完成，可以重新登录。");
    },1000);
    cancel.current=()=>{cleanup();win.close();};
    window.addEventListener("message",finish);
    try {
      const {authorize_url}=await oauthStart(SOURCE_PRESETS.find(p=>p.id==="helium10")!.url);
      if (active) win.location.replace(authorize_url);
    } catch(e){if(active){win.close();fail(errText(e,"无法打开授权页，请稍后重试。"));}}
  }
  return <div className="gw-login-action">
    <button className="dsx-btn sm gw-oauth" type="button" disabled={busy} onClick={()=>void begin()}>
      {busy?"等待授权…":"登录授权"}<ExternalLink size={14}/></button>
    {error && <span className="cmx-error" role="alert">{error}</span>}
  </div>;
}

// 服务器部署显示本次打开的站点登录窗口。仅在窗口聚焦时转发操作，页面没有账号、密码表单。
function LoginScreen({frame,push}:{frame:LoginView;push:(event:LoginEvent)=>void}) {
  const keyboard=useRef<HTMLInputElement>(null);
  const origin=useRef<[number,number]>();
  const dragging=useRef(false);
  const at=(e:React.PointerEvent<HTMLImageElement>):[number,number]=>{
    const img=e.currentTarget,r=img.getBoundingClientRect();
    return [Math.max(0,Math.min(img.naturalWidth-1,Math.floor((e.clientX-r.left)*img.naturalWidth/r.width))),
      Math.max(0,Math.min(img.naturalHeight-1,Math.floor((e.clientY-r.top)*img.naturalHeight/r.height)))];
  };
  return <div className="gw-screen" onKeyDown={e=>{
      if(e.nativeEvent.isComposing || e.key==="Escape")return;
      if((e.ctrlKey||e.metaKey) && e.key==="a") { e.preventDefault(); push(["key","Control+a"]);return; }
      if(["Tab","Backspace","Delete","Enter","ArrowLeft","ArrowRight","ArrowUp","ArrowDown","Home","End"].includes(e.key)){
        e.preventDefault();push(["key",e.key==="Tab" && e.shiftKey ? "Shift+Tab" : e.key]);
      }
    }}>
    <img alt={frame.domain+" 登录窗口"} draggable={false} src={"data:image/jpeg;base64,"+frame.image}
      onPointerDown={e=>{
        if(e.button!==0 || !e.isPrimary)return;
        origin.current=at(e);dragging.current=false;
        e.currentTarget.setPointerCapture(e.pointerId);
      }}
      onPointerMove={e=>{
        if(!origin.current || !e.isPrimary)return;
        const here=at(e);
        if(!dragging.current){
          if(Math.hypot(here[0]-origin.current[0],here[1]-origin.current[1])<5)return;
          dragging.current=true;push(["down",origin.current]);
        }
        push(["move",here]);
      }}
      onPointerUp={e=>{
        if(!origin.current || !e.isPrimary)return;
        push([dragging.current?"up":"click",at(e)]);
        if(!dragging.current)keyboard.current?.focus({preventScroll:true});
        origin.current=undefined;
      }}
      onPointerCancel={e=>{
        if(origin.current && dragging.current)push(["up",at(e)]);
        origin.current=undefined;
      }}
      onWheel={e=>push(["scroll",Math.max(-1200,Math.min(1200,Math.round(e.deltaY)))])}/>
    <input ref={keyboard} type="password" aria-label="输入到网站当前选中位置" autoComplete="new-password" autoCapitalize="off"
      spellCheck={false} autoCorrect="off" inputMode="text"
      onInput={e=>{
        if((e.nativeEvent as InputEvent).isComposing)return;
        const v=e.currentTarget.value;
        if(v)push(["text",v.slice(0,256)]);
        e.currentTarget.value="";
      }} onCompositionEnd={e=>{
        if(e.data)push(["text",e.data.slice(0,256)]);e.currentTarget.value="";
      }}/>
  </div>;
}

export function WarehouseLogin({row,onSave,close,readListing}:{readListing?:boolean;row:MemberSource;onSave:Saved;close:()=>void}) {
  const [frame,setFrame]=useState<LoginView>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [cap,setCap]=useState(String(row.cap));
  const [demand,setDemand]=useState(row.on_demand);
  const [attempt,retry]=useState(0);
  const [resuming,setResuming]=useState(false);
  const queue=useRef<LoginEvent[]>([]);
  const pump=useRef<()=>void>();
  const finished=useRef(false);
  const store=row.source==="web:lingxing";
  const name=store?"领星 ERP":row.label.replace(/\s*网页$/,"");
  const cancel=useCallback(()=>{if(!busy)close();},[busy,close]);
  useEffect(()=>{
    let alive=true,id="",waiting=false;
    let timer=0, missed=0;
    queue.current=[];
    setError(""); setFrame(undefined);setResuming(false);
    async function poll(){
      if(!alive||waiting)return;
      clearTimeout(timer);waiting=true;
      try {
        const data=await websiteLogin(row.source,id
          ? {action:"view",id,events:queue.current.splice(0,50)}
          : {action:"start",mobile:window.innerWidth<620});
        if(!alive){
          if(!id)void websiteLogin(row.source,{action:"cancel",id:data.id}).catch(()=>{});
          return;
        }
        id=data.id;
        missed=0;
        if(data.pending||data.ready)queue.current=[];
        setFrame(data);
        if(!data.ready)timer=window.setTimeout(poll,queue.current.length?20:data.native?900:680);
      } catch(e){
        if(!alive)return;
        const status=(e as {response?:{status?:number}})?.response?.status;
        // 仅恢复画面。发送过的输入、开始登录和确认授权均不自动重发。
        if(id && (!status || status===502 || status===503) && ++missed<=2){
          queue.current=[];
          setFrame(last=>last && {...last,image:undefined,pending:true});
          timer=window.setTimeout(poll,1000);
          return;
        }
        pump.current=undefined;
        queue.current=[];
        setFrame(undefined);
        setError(status?errText(e,"网站登录中断，请重试。"):"未能连接工作台，请检查网络后重新登录。");
      } finally {waiting=false;}
    }
    pump.current=()=>{if(!waiting){clearTimeout(timer);timer=window.setTimeout(poll,35);}};
    // 允许严格模式卸载首个 effect，避免重复打开网页登录窗口。
    timer=window.setTimeout(poll,0);
    return ()=>{
      alive=false;pump.current=undefined;clearTimeout(timer);queue.current=[];
      if(id&&!finished.current)void websiteLogin(row.source,{action:"cancel",id}).catch(()=>{});
    };
  },[row.source,attempt]);
  async function grant(){
    if(!frame?.ready||busy)return;
    setBusy(true);
    try {
      const grant=await websiteLogin(row.source,{id:frame.id,action:"approve",cap:+cap,on_demand:demand,approved:true});
      if(!grant.revision)throw new Error("未能确认授权。");
      finished.current=true;await onSave(row.source,true,grant.revision);close();
    } catch(e){
      const response=(e as {response?:{status?:number;data?:{resume?:boolean}}})?.response;
      if(!finished.current && response?.status===409 && response.data?.resume===true && pump.current){
        queue.current=[];
        setResuming(true);
        setFrame({...frame,ready:false,pending:true,image:undefined});
        pump.current();
        return;
      }
      setError(errText(e,"未能保存授权。"));setFrame(undefined);
    }
    finally {setBusy(false);}
  }
  return createPortal(<AppDialog title={(frame?.ready?"授权":"登录")+name} onClose={cancel} dismissible={!busy} fitKeyboard
    width={480} icon={<LockKeyhole size={18}/>}>
    <div className="cmx gw-login">
      {error ? <><p className="cmx-error" role="alert">{error}</p>
        <button className="dsx-btn" onClick={()=>retry(n=>n+1)}>重新登录</button></> :
      !frame ? <p role="status">正在打开{name}登录页…</p> :
      frame.ready ? <>
        <div className="cmx-row"><CheckCircle size={18}/><h3>{resuming?"已确认登录，请再次授权":"网站登录成功"}</h3></div>
        <p>允许工作台管理员用这个账号{store?"查店铺商品和库存":"查商品和关键词"}。登录状态加密保存在工作台，可随时断开。</p>
        <p className="cmx-sub">{readListing?"这次会读取商品列表当前页，最多 100 行，计 1 次。":store?"仅在你手动查询时访问网站。":
          <>缺少记录时才访问网站。{queryTerms(row.source)}。</>}工作台每天最多发起 {cap || "—"} 次查询。</p>
        <details><summary>调整使用范围</summary>
          <label>工作台每日上限（1 至 40 次）<input value={cap} maxLength={2} inputMode="numeric" onChange={e=>setCap(e.target.value.replace(/\D/g,""))}/></label>
          <small>按 UTC 日期统计，发起后失败也计入。复用本机记录不计入。</small>
          {row.source==="web:sellersprite" && <small>选择本机数据仓后，可在看板、选品和报告中手动查网页。每日刷新需单独开启。</small>}
          {!store && row.source!=="web:sellersprite" && <label className="cmx-checkbox"><input type="checkbox" checked={demand} onChange={e=>setDemand(e.target.checked)}/>
            允许看板和报告在我手动查询单条时补数据</label>}
        </details>
        <small>请确认网站允许自动查询，违规可能导致停用。{row.enabled && "更换账号后将隔离旧记录。"}</small>
        <div className="cmx-row"><button type="button" className="dsx-btn" onClick={cancel} disabled={busy}>取消</button>
          <button className="dsx-btn primary gw-approve" type="button" disabled={busy||+cap<1||+cap>40} onClick={()=>void grant()}>
            {busy?"连接中…":readListing?"同意授权并读取":"同意授权"}</button></div>
      </> : frame.pending ? <p role="status">{resuming?"正在原窗口核对登录状态，请稍候。":
        "正在刷新"+name+"登录页，请稍候。无需重复提交。"}</p> :
      frame.native ? <p role="status">请在新打开的 {frame.domain} 窗口登录。完成后回到这里确认授权，请先保留登录窗口。</p> :
      <>
        <p><b>{frame.domain}</b> · 输入会经过工作台服务器，请只在信任的工作台上登录。</p>
        {frame.image && <LoginScreen frame={frame} push={ev=>{const events=queue.current;
          if(ev[0]==="move" && events.length>=12 && events.at(-1)?.[0]==="move")events.pop();
          events.push(ev);pump.current?.();}}/>}
        <small>{resuming?"已保留原窗口，请按网站提示继续验证。":"请在网站内完成登录和验证。窗口保留 5 分钟。"}</small>
      </>}
    </div>
  </AppDialog>,document.body);
}
