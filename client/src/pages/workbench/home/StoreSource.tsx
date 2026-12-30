import { useCurrentEntry } from "../../../lib/useCurrentEntry";
import { useEffect, useState } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import { storePreference, currentStorePreference } from "../../../api/dataSources";
import { useAuth } from "../../../App";
import { Segmented } from "../../../components/ds";

const prefKey = (user:string) => "ivyea-ops-store-source:"+user;
type Source = "api" | "web";
function rememberStoreSource(source: Source,storage:string) {
  try { localStorage.setItem(storage, source); } catch { /* 禁用持久存储时仍可同步当前页。 */ }
  window.dispatchEvent(new CustomEvent("store-preference",{detail:{storage,source}}));
}

// 每次进入以工作台里当前用户保存的设置为准。深链只改变当前视图，不改巡视和其它设备。
export function useStoreSource(enabled = true) {
  const storage=prefKey(useAuth().username);
  const [params, setParams] = useSearchParams();
  const {pathname}=useLocation();
  const value = params.get("source");
  const explicit = enabled && (value === "web" || value === "api") ? value : "";
  const panel = ["config", "browse", "audit"].includes(params.get("panel") || "");
  // 历史页可在当前链接中指定数据源。刷新时继续读同一仓，不改账号偏好或巡视来源。
  const pinned = !!explicit && !panel && pathname==="/bi";
  const [choice,choose]=useState<{storage:string;source:Source|null}>();
  const saved=choice?.storage===storage?choice.source:undefined;
  const source = !enabled || panel ? "api" : explicit || saved;

  useEffect(() => {
    if (panel || !explicit) return;
    choose({storage,source:explicit});
    if (pinned) return;
    const next = new URLSearchParams(params);
    next.delete("source");
    setParams(next, {replace:true});
  }, [panel, explicit, pinned, params, setParams,storage]);

  useEffect(() => {
    function follow(event: StorageEvent) {
      if (event.key === storage && (event.newValue === "web" || event.newValue === "api")) {
        choose({storage,source:event.newValue});
        if(pinned && event.newValue!==explicit){
          const next=new URLSearchParams(params);
          next.delete("source");
          setParams(next,{replace:true});
        }
      }
    }
    function local(event:Event) {
      const detail=(event as CustomEvent).detail;
      if(detail?.storage===storage)choose(detail);
    }
    window.addEventListener("storage", follow);
    window.addEventListener("store-preference",local);
    return () => {
      window.removeEventListener("storage", follow);
      window.removeEventListener("store-preference",local);
    };
  }, [storage, pinned, explicit, params, setParams]);

  useEffect(() => {
    if(source!==undefined)return;
    let live=true;
    currentStorePreference().then(v=>{if(live)choose({storage,source:v});},
      ()=>{if(live)choose({storage,source:null});});
    return ()=>{live=false;};
  }, [source,storage]);
  return {loading:source===undefined,web:source==="web",failed:source===null,
    retry:()=>choose(undefined)};
}

export function StoreSourceError({retry}:{retry:()=>void}) {
  return <div role="alert" className="cmx-box">未能核实店铺来源，已暂停读取。
    <button type="button" className="dsx-btn sm" onClick={retry}>重试</button>
  </div>;
}

export default function StoreSource({web = false}: {web?:boolean}) {
  const storage=prefKey(useAuth().username);
  const [params, setParams] = useSearchParams();
  const [err,setErr]=useState("");
  const [saving,setSaving]=useState(false);
  const isCurrent = useCurrentEntry();
  return <div className="stp-source" title="手动选择会同步到本人经营工具和跟随店铺的巡视" role="group" aria-label="店铺数据来源">
    <Segmented<Source> value={web ? "web" : "api"} options={[
      {value:"web",label:"本机账号"}, {value:"api",label:"领星 API"},
    ]} onChange={async source => {
      if(saving)return;
      setSaving(true);setErr("");
      try{await storePreference(source);}
      catch{setErr("未保存到工作台，请重试。仍使用原来的店铺来源。");return;}
      finally{setSaving(false);}
      rememberStoreSource(source,storage);
      if (isCurrent() && (source === "web") !== web) {
        const next = new URLSearchParams(params);
        next.delete("panel");
        next.delete("focus");
        next.delete("source");
        setParams(next, {replace:true});
      }
    }}/>
    {err&&<small role="alert">{err}</small>}
  </div>;
}
