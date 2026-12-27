import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { imageAvailability, type ImageAvailability, type ImageSource } from "../api/assistant";
import { onAgentChanged } from "../lib/agentEvents";
import { useAuth } from "../App";
import "../styles/image-source.css";

export function useImageStatus(active=true){
  const [info,setInfo]=useState<ImageAvailability>();
  const [error,setError]=useState("");
  useEffect(()=>{
    if(!active) return;
    let ticket=0;
    const load=()=>{
      const id=++ticket;
      setError("");setInfo(undefined);
      imageAvailability().then(data=>{if(ticket===id)setInfo(data)})
        .catch(()=>{if(ticket===id)setError("无法读取作图来源，请刷新重试")});
    };
    load();
    const off=onAgentChanged(load);
    return ()=>{ticket++;off()};
  },[active]);
  return {info,error};
}

export function ImageChoices({value,onChange}:{value:ImageSource;onChange:(source:ImageSource)=>void}){
  const {info,error}=useImageStatus();
  return <div className="imgsrc-box">
    <div className="imgsrc-options" role="group" aria-label="作图来源">
      <button type="button" disabled={info?.agent_supported===false && value!=="agent"} aria-pressed={value==="agent"} onClick={()=>onChange("agent")}>
        <b>跟随全局智能体</b>
        <span>{info?.agent_label||"当前智能体"} · {!info ? "检测能力中" : info.agent_supported===false || info.agent_problem ? "内置生图不可用" : "使用内置生图额度"}</span>
      </button>
      <button type="button" aria-pressed={value==="api"} onClick={()=>onChange("api")}>
        <b>独立图片 API</b><span>按服务商计费，单独配置密钥</span>
      </button>
    </div>
    {value==="agent" && <small>{error || (info ? info.agent_problem || "内置生图已就绪。支持参考图，额度用完会停止，不会切换到 API。" : "正在检测登录与生图能力…")}</small>}
  </div>
}

export function ImageNotice({info,error,listing=false}:{info?:ImageAvailability;error?:string;listing?:boolean}){
  const {role}=useAuth();
  const agent=info?.image_source==="agent";
  return <div className="imgsrc-note">
    <span>{error||(!info?"正在读取作图来源…":info.image_label+" · "+(!info.image_ready?
      agent?info.agent_problem:"请先设置接口地址和密钥":
      agent?"使用智能体额度"+(listing?"，质检后由你决定是否重画":"，用完即停"):
      "按服务商计费"+(listing?"，质检未通过时可能再画一次":"")))}</span>
    {role==="admin" && <Link to="/hub-settings#image">作图设置</Link>}
  </div>;
}
