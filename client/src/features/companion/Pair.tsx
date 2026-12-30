import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useAuth } from "../../App";
import { ArrowUpRight, Check, Copy, Download, Globe, QrCode, Share2, X } from "lucide-react";
import qr from "qrcode-generator";
import { Phones } from "./Phones";
import { clientKind, useInstall } from "./install";

export function Sheet({title, close, back=close, children}: {title:string;close:()=>void;back?:()=>void;children:ReactNode}) {
  const ref = useRef<HTMLDialogElement>(null);
  const {locked}=useAuth();
  const onBack = useRef(back);
  onBack.current = back;
  useEffect(() => {
    if (locked) return;
    const box = ref.current!;
    box.showModal();
    const handleBack=(event:Event)=>{
      if(!box.open || event.defaultPrevented)return;
      event.preventDefault();
      onBack.current();
    };
    window.addEventListener("ivyea:back",handleBack);
    return () => {window.removeEventListener("ivyea:back",handleBack);box.close();};
  }, [locked]);
  if (locked) return null;
  return <dialog className="ivc ivc-sheet" ref={ref} aria-label={title}
    onCancel={event=>{event.preventDefault();back();}}
    onClick={event=>{if(event.target===ref.current) close();}}>
    <div><header><h3>{title}</h3><button type="button" className="ivc-icon" onClick={close} aria-label="关闭面板"><X/></button></header>
      {children}
    </div></dialog>;
}

// Only the server address crosses devices. Never encode session parameters or a node credential.
export function phoneURL(value: string) {
  try {
    const url = new URL(value);
    const host = url.hostname.toLowerCase().replace(/\.$/, "");
    if (url.protocol !== "https:" || url.username || url.password || /^(?:localhost|.*\.localhost|\[::\]|\[::1\]|127\..*|0\.0\.0\.0)$/.test(host)) return "";
    if ((url.search && !(url.pathname === "/devices" && ["?pair=1","?pair=1&alerts=1"].includes(url.search))) || url.hash || !["/", "/devices", "/devices/"].includes(url.pathname)) return "";
    return url.origin + "/devices";
  } catch { return ""; }
}

function Code({url}: {url:string}) {
  const path = useMemo(() => {
    const code = qr(0,"Q");
    code.addData(url,"Byte");
    code.make();
    const n = code.getModuleCount();
    let d = "";
    for(let i=0;i<n;i++) for(let j=0;j<n;j++) if(code.isDark(i,j)) d += "M"+j+" "+i+"h1v1h-1z";
    return {n:n+8,d};
  },[url]);
  return <svg className="ivc-qr" viewBox={`-4 -4 ${path.n} ${path.n}`} shapeRendering="crispEdges" role="img" aria-label="工作台地址二维码">
    <path d={path.d} fill="#151719"/>
  </svg>;
}

export function Pair({close,phones=false}: {close:()=>void;phones?:boolean}) {
  const {role}=useAuth();
  const [manage,setManage]=useState(phones && role==="admin");
  const [visited,setVisited]=useState(manage);
  const kind=clientKind();
  const [address,setAddress] = useState(phoneURL(location.origin));
  const [message, setMessage] = useState("");
  const [custom, setCustom] = useState(!address);
  const install = useInstall();
  const installed = kind!=="browser";
  const target = phoneURL(address);
  const apple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform==="MacIntel" && navigator.maxTouchPoints>1);
  const share = async (copy: boolean)=>{
    try {
      if (!copy) { await navigator.share({url:target}); setMessage(""); }
      else { await navigator.clipboard.writeText(target); setMessage("已复制地址"); }
    } catch(e) {
      if ((e as Error).name !== "AbortError") setMessage("请长按地址复制");
    }
  };
  return <Sheet title="连接手机与电脑" close={close}>
    {role==="admin" && <div className="ivp-nav" role="group" aria-label="连接方式">
      <button aria-pressed={!manage} onClick={()=>setManage(false)}>扫码访问</button>
      <button aria-pressed={manage} onClick={()=>{setVisited(true);setManage(true);}}>Android 提醒</button>
    </div>}
    {visited && role==="admin" && <Phones visible={manage} local={!phoneURL(location.origin)}/>}
    {!manage && <div className="ivc-pair">
      {target ? <>
        <Code url={target}/>
        <strong>用另一台设备扫码打开</strong>
        <code>{target}</code>
        <p>扫码只分享地址。用同一账号登录可继续工作。Android 用户也可将地址分享给 IvyeaOps。</p>
        <div className="ivc-row">
          <button className="ivc-btn" onClick={()=>void share(true)}><Copy/>复制地址</button>
          {typeof navigator.share === "function" && <button className="ivc-btn" onClick={()=>void share(false)}><Share2/>分享</button>}
        </div>
      </> : <><Globe size={36}/><strong>需要手机能访问的 HTTPS 地址</strong>
        <p>手机上的 localhost 指向手机自己。请先在电脑上配置可信的 HTTPS 或专用网络，保持工作台运行。</p></>}
      {custom ? <label>工作台地址<input type="url" autoCapitalize="none" placeholder="https://ops.example.com" value={address}
        maxLength={300} onChange={e=>{setAddress(e.target.value);setMessage("");}}/></label>
        : <button className="ivc-link" onClick={()=>setCustom(true)}><QrCode/>使用其他地址</button>}
      {custom && address && !target && <p role="alert">请填写 HTTPS 根地址，不能包含账号、参数或回环地址。</p>}
      {custom && target && new URL(target).origin !== location.origin && <small>这是手动填写的其他站点。请确认你信任它，并在手机上检查是否可达。</small>}
      <div className="ivc-install"><Download/><div><strong>{kind==="android"?"Android 工作区":kind==="windows"?"Windows 工作区":installed?"已从主屏幕打开":"安装当前站点的网页版"}</strong>
        {!installed && <p>{apple ? "在 Safari 中点分享，选择「添加到主屏幕」。" : "在 Chrome 或 Edge 菜单里选择「安装应用」或「添加到主屏幕」。"}</p>}
        {!installed && install && <button className="ivc-link" onClick={()=>void install().then(state=>setMessage(state==="accepted"?"已接受安装":"已取消安装")).catch(()=>setMessage("请使用浏览器菜单安装"))}>立即安装<ArrowUpRight/></button>}
        {installed && <small><Check size={14}/>{kind==="android"?"回到应用首页即可添加其他工作台，或在电脑菜单连接提醒。":kind==="windows"?"在电脑列表添加工作台，可并排打开不同电脑。":"可从主屏幕直接打开此工作台。"}</small>}
      </div></div>
      {message && <div role="status">{message}</div>}
    </div>}
  </Sheet>;
}
