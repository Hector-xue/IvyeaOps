import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { drawImage, imageRef, imageRefUrl, imageResult } from "../api/assistant";
import { errText } from "../lib/errText";
import { useAuth } from "../App";
import { ImageNotice, useImageStatus } from "./ImageSource";
import ImageHistory, { validImage as valid } from "./ImageHistory";
import AppDialog from "./AppDialog";
import Icon from "./Icon";
import { Button, Notice } from "./ds";

const sizes=[["1024x1024","方图 1:1"],["1536x1024","横图 3:2"],["1024x1536","竖图 2:3"]];


function fileData(file:File):Promise<string>{
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(String(reader.result));
    reader.onerror=()=>reject(new Error("图片读取失败"));
    reader.readAsDataURL(file);
  })
}

export default function ImageAction({prompt="",images=[],compact=false}:{prompt?:string;images?:string[];compact?:boolean}){
  const {username}=useAuth();
  const key="ivyea.image.latest."+username;
  const [history,setHistory]=useState(false);
  const [open,setOpen]=useState(false);
  const [text,write]=useState("");
  const [size,resize]=useState(sizes[0][0]);
  const [ref,attach]=useState("");
  const [task,track]=useState("");
  const [unconfirmed,hold]=useState(false);
  const [result,show]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,fail]=useState("");
  const source=useImageStatus(open&&!history);
  const close=useCallback(()=>setOpen(false),[]);

  function begin(viewHistory=false){
    setHistory(viewHistory);
    setOpen(true);
    if(!busy&&!task&&!result){
      write(prompt);attach(images[0]||"");
      try{track(sessionStorage.getItem(key)||"")}catch{/* 无存储时仍可在当前面板生成 */}
    }
  }
  function clearTask(){
    try{sessionStorage.removeItem(key)}catch{/* 使用内存中的结果 */}
    track("");hold(false);
  }
  useEffect(()=>{
    if(!task||unconfirmed)return;
    let active=true;
    let timer=0;
    let retries=0;
    async function poll(){
      try{
        const data=await imageResult(task);
        if(!active)return;
        if(["completed","failed","error","cancelled","canceled","partial"].includes(data.status)){
          const image=data.images?.[0];
          if(image&&valid(image))show(image);
          if(data.status!=="completed"||!image||!valid(image))fail(data.error||"没有取得完整图片");
          clearTask();return;
        }
        if(!["queued","pending","processing","running","submitted","in_progress","waiting"].includes(data.status)){
          fail(data.error||"作图结果尚未确认，请核对服务商记录，避免重复提交。");
          hold(true);return;
        }
        retries=0;
      }catch(e){
        if(!active)return;
        if(++retries>=3){fail(errText(e,"进度读取失败，请重新查询。"));hold(true);return}
      }
      if(active)timer=window.setTimeout(poll,3500);
    }
    void poll();
    return ()=>{active=false;window.clearTimeout(timer)};
  },[task,key,unconfirmed]);

  async function submit(){
    if(!text.trim()||!source.info?.image_ready||busy||task)return;
    setBusy(true);fail("");
    try{
      const input=ref.startsWith("data:")?(await imageRef(ref)).ref:ref;
      const id=await drawImage(text.trim(),size,input?[input]:[],source.info.image_source);
      if(!id)throw new Error("未收到任务编号，请检查作图来源");
      show("");track(id);
      try{sessionStorage.setItem(key,id)}catch{/* 当前面板继续等待 */}
    }catch(e){
      const status=(e as {response?:{status?:number}})?.response?.status;
      fail(!status||status>=500?"作图结果尚未确认，请先核对服务商记录，避免重复提交。":errText(e,"提交失败，请检查作图设置"));
    }
    finally{setBusy(false)}
  }
  const locked=busy||!!task;
  return <>
    {compact?<button className="cc-chip cc-chip-icon" title="AI 作图" aria-label="AI 作图" type="button" onClick={()=>begin()}>
      <Icon name="image" size={15}/></button>:<Button size="sm" icon="image" onClick={()=>begin()}>AI 作图</Button>}
    {!compact && <Button size="sm" kind="ghost" className="imgsrc-link" onClick={()=>begin(true)}>生图历史</Button>}
    {open && createPortal(<AppDialog title={history?"生图历史":"AI 作图"} width={560} onClose={close} fitKeyboard
      headerAction={<Button size="sm" onClick={()=>setHistory(!history)}>{history?"返回作图":"生图历史"}</Button>}>
      {history?<ImageHistory locked={locked} onEdit={url=>{attach(url);show("");fail("");setHistory(false)}}/>:
      <div className="imgsrc-studio">
        <ImageNotice {...source}/>
        <label>画面要求<textarea className="dsx-input" rows={4} value={text} disabled={locked}
          onChange={e=>write(e.target.value)} placeholder="描述商品、背景和构图，或说明要修改参考图的哪些细节"/></label>
        <div className="imgsrc-row">
          {sizes.map(([v,label])=><button type="button" key={v} aria-pressed={size===v} disabled={locked} onClick={()=>resize(v)}>{label}</button>)}
        </div>
        <div className="imgsrc-row">
          {ref&&<><img className="imgsrc-thumb" src={imageRefUrl(ref)} alt="参考图"/><Button disabled={locked} size="sm" onClick={()=>attach("")}>移除</Button></>}
          <label className="imgsrc-file">{ref?"更换参考图":"＋ 添加参考图"}<input type="file" accept="image/jpeg,image/png,image/webp" disabled={locked}
            onChange={async e=>{
              const file=e.target.files?.[0];e.target.value="";
              if(!file)return;
              if(file.size>12*1024*1024){fail("请选择 12 MB 以内的图片");return}
              try{attach(await fileData(file));fail("")}catch{fail("读图失败")}
            }}/></label>
        </div>
        {error&&<Notice tone="bad">{error}</Notice>}
        {unconfirmed?<div className="imgsrc-row">
          <Button kind="primary" onClick={()=>{fail("");hold(false)}}>重新查询进度</Button>
          <Button onClick={()=>{clearTask();fail("已结束本机等待，服务商仍可能在处理，请先核对再提交。")}}>结束本机等待</Button>
        </div>:<Button kind="primary" disabled={locked||!text.trim()||!source.info?.image_ready} onClick={()=>void submit()}>
          {busy?"正在提交…":task?"正在生成，请勿重复提交…":ref?"使用参考图生成 1 张":"生成 1 张"}</Button>}
        {result&&<>
          <img className="imgsrc-result" src={result} alt="生成的图片"
            onLoad={e=>e.currentTarget.nextElementSibling?.scrollIntoView({block:"nearest"})}/>
          <div className="imgsrc-row"><a href={result} download="Ivyea-image.png" target="_blank" rel="noreferrer">查看或下载原图</a>
            <Button size="sm" onClick={()=>{attach(result);write("");show("")}}>以此图继续修改</Button></div>
        </>}
      </div>}
    </AppDialog>,document.body)}
  </>;
}
