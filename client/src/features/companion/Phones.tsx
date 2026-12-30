import { useEffect, useRef, useState } from "react";
import { BellRing, Check, Copy, Plus, RefreshCw, ShieldCheck, Smartphone } from "lucide-react";
import { api } from "../../api/client";
import { errText } from "../../lib/errText";
import "./phone.css";

type Phone={id:string;name:string;last_seen:number;created_at:number;expires_at:number};
type State={devices:Phone[];pair_expires_at?:number};
type Key={code:string;expires_at:number};
const date=(n:number)=>new Date(n*1000).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit",hour12:false});

export function Phones({visible,local}:{visible:boolean;local:boolean}){
  const [data,setData]=useState<State>();
  const [pair,setPair]=useState<Key>();
  const [note,setNote]=useState("");
  const [error,setError]=useState("");
  const [pending,setPending]=useState(false);
  const [now,setNow]=useState(()=>Date.now()/1000);
  const [confirm,setConfirm]=useState("");
  const seq=useRef(0);
  const writing=useRef(false);
  const reading=useRef(0);
  const previous=useRef<string[]>([]);
  const issued=useRef(0);
  const seconds=Math.ceil((data?.pair_expires_at||0)-now);
  const active=seconds>0;
  async function reload() {
    if(!visible || writing.current || reading.current || document.hidden) return;
    const id=++seq.current;
    reading.current=id;
    try {
      const d=(await api.get<State>("/companion/devices",{timeout:9000})).data;
      if(seq.current!==id)return;
      if(!Array.isArray(d.devices))throw new Error("请先更新这台电脑上的 IvyeaOps");
      if(issued.current && d.pair_expires_at!==issued.current){
        const added=d.devices.find(p=>!previous.current.includes(p.id));
        setNote(added?"已连接 · "+added.name:"配对码已失效，请核对已连接的手机。");
        setPair(undefined); issued.current=0;
      }
      setData(d);setError("");setNow(Date.now()/1000);
    }catch(e){
      if(id===seq.current)setError(errText(e,"暂时不能读取手机列表，请刷新"));
    }finally{
      if(reading.current===id)reading.current=0;
    }
  }
  useEffect(()=>{
    if(!visible)return;
    setNow(Date.now()/1000);
    void reload();
    document.addEventListener("visibilitychange",reload);
    window.addEventListener("online",reload);
    return ()=>{
      if(!writing.current){++seq.current;reading.current=0;}
      setConfirm("");
      document.removeEventListener("visibilitychange",reload);
      window.removeEventListener("online",reload);
    };
  },[visible]);
  useEffect(()=>{
    if(!active || !visible)return;
    const tick=window.setInterval(()=>setNow(Date.now()/1000),1000);
    const poll=window.setInterval(()=>void reload(),5000);
    return ()=>{window.clearInterval(tick);window.clearInterval(poll);};
  },[active,visible]);
  useEffect(()=>{
    if(!active && pair){ setPair(undefined);void reload(); }
  },[active,pair]);

  const update=async (action:"issue"|"cancel"|"remove",phone?:Phone)=>{
    if(writing.current)return;
    writing.current=true;reading.current=0;
    const id=++seq.current;
    setPending(true);setError("");setNote("");setConfirm("");
    try{
      if(action==="issue"){
        const key=(await api.post<Key>("/companion/pair",{}, {timeout:10000})).data;
        if(seq.current!==id)return;
        if(!/^[A-Z2-9]{12}$/.test(key.code) || !Number.isFinite(key.expires_at))throw new Error("未取得有效的配对码");
        previous.current=(data?.devices||[]).map(t=>t.id);
        issued.current=key.expires_at;setPair(key);setNow(Date.now()/1000);
        setData(d=>({devices:d?.devices||[],pair_expires_at:key.expires_at}));
      }else{
        await api.delete(phone?"/companion/devices/"+encodeURIComponent(phone.id):"/companion/pair");
        if(seq.current!==id)return;
        if(!phone){
          setPair(undefined);issued.current=0;setNote("已取消配对");
          setData(d=>d && {devices:d.devices});
        }else {
          setNote("已撤销 · "+phone.name);
          setData(d=>d && {...d,devices:d.devices.filter(item=>item.id!==phone.id)});
        }
      }
    }catch(e){if(id===seq.current)setError(errText(e,"连接中断，请重新核对手机列表"));}
    finally{
      writing.current=false;
      if(seq.current===id){setPending(false);if(action!=="issue")void reload();}
    }
  };

  if(!visible)return null;
  return <div className="ivp">
    <div className="ivp-intro">
      <span className="ivc-symbol"><BellRing size={19}/></span>
      <div><strong>锁屏后也能跟进任务</strong>
        <p>电脑要保持在线。后台检查可能延迟，等审批时请在手机消息中心开启「限时跟进」。</p>
      </div>
    </div>
    <div className="ivp-panel">
      <small>当前工作台</small><strong>{location.host}</strong>
      <p>{local?"此地址不能直接用于手机。请在手机上添加能访问此工作台的 HTTPS 网址，再点「连接任务提醒」。":"手机先添加此工作台，再从电脑菜单打开「连接任务提醒」，输入下方的配对码。"}</p>
      {active && pair && pair.expires_at>Date.now()/1000 && <div className="ivp-key">
        <output aria-label="一次性配对码">{pair.code.match(/.{4}/g)?.join(" ")}</output>
        <div className="ivc-heading">
          <span>{Math.floor(seconds/60)} 分 {String(seconds%60).padStart(2,"0")} 秒后失效</span>
          <button className="ivc-link" onClick={()=>!navigator.clipboard?.writeText?setNote("长按选中上方配对码后复制"):void navigator.clipboard.writeText(pair.code)
            .then(()=>setNote("已复制配对码，请勿转发")).catch(()=>setNote("请手动输入配对码"))}><Copy/>复制</button>
        </div>
      </div>}
      {active && !pair && <p>已有配对码待使用。重新生成会立即作废旧码。</p>}
      <div className="ivc-row">
        {active && <button className="ivc-btn" disabled={pending} onClick={()=>void update("cancel")}>取消配对</button>}
        {(!pair || !active) && <button className="ivc-btn primary" disabled={pending || !data || !!error} onClick={()=>void update("issue")}><Plus/>{pending?"处理中…":active?"重新生成":"生成配对码"}</button>}
      </div>
    </div>
    <small><ShieldCheck size={18}/>只能读取任务状态，不能批准操作。配对最长 7 天，退出签发时的账号后失效。</small>
    {note && <div role="status"><Check size={16}/>{note}</div>}
    {error && <p role="alert">{error} <button className="ivc-link" onClick={()=>void reload()}>重新核对</button></p>}
    <div className="ivc-heading"><h4>已连接手机 {data?.devices.length??""}</h4>
      <button className="ivc-link" disabled={pending} onClick={()=>void reload()}><RefreshCw/>刷新</button>
    </div>
    {!data && !error && <p>正在读取…</p>}
    {data && !data.devices.length && <p>还没有连接手机。配对完成后，手机会显示在这里。</p>}
    {data?.devices.map(d=><div className="ivp-device" key={d.id}>
      <Smartphone size={19}/><div><b>{d.name}</b>
        <small>{d.last_seen?"最近同步 "+date(d.last_seen):"尚未同步"} · {date(d.expires_at)} 到期</small>
        {confirm===d.id && <><p>撤销后这台手机将停止收到新动态，工作台登录不受影响。</p>
          <div className="ivc-row">
            <button className="ivc-btn" onClick={()=>setConfirm("")}>取消</button>
            <button className="ivc-btn primary" disabled={pending} onClick={()=>void update("remove",d)}>确认撤销</button>
          </div></>}
      </div>
      {confirm!==d.id && <button className="ivc-link" disabled={pending} onClick={()=>setConfirm(d.id)}>撤销</button>}
    </div>)}
  </div>;
}
