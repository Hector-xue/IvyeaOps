import { useEffect, useState } from "react";
import { ChevronRight, ImageIcon } from "lucide-react";
import { imageHistory, imageResult, type ImageReceipt, type ImageResult } from "../api/assistant";
import { errText } from "../lib/errText";
import { Button, Notice } from "./ds";

const label = (status:string) => {
  if (status === "completed") return "已完成";
  if (status === "partial") return "部分完成";
  if (["failed","error"].includes(status)) return "生成失败";
  if (["canceled","cancelled"].includes(status)) return "已取消";
  if (["processing","running","queued","pending","waiting","in_progress"].includes(status)) return "生成中";
  return "待查询";
};
export const validImage = (u:string) => /^https?:\/\/|^\/api\/assistant\/session-image\/[\w.-]+$|^data:image\/(png|jpeg|webp);base64,/i.test(u);

function Picture({url,locked,onEdit}:{url:string;locked:boolean;onEdit:(url:string)=>void}){
  const [broken,setBroken] = useState(false);
  if(broken) return <Notice tone="warn">图片无法打开，原文件可能已清理或服务商链接已过期。</Notice>;
  return <>
    <img className="imgsrc-result" src={url} alt="历史生成图片" referrerPolicy="no-referrer" onError={()=>setBroken(true)}/>
    <div className="imgsrc-row">
      <a href={url} download="Ivyea-image.png" target="_blank" rel="noreferrer">查看或下载原图</a>
      <Button size="sm" disabled={locked} onClick={()=>onEdit(url)}>以此图继续修改</Button>
    </div>
  </>;
}

export default function ImageHistory({locked,onEdit}:{locked:boolean;onEdit:(url:string)=>void}){
  const [offset,page]=useState(0);
  const [attempt,refresh]=useState(0);
  const [data,list]=useState<Awaited<ReturnType<typeof imageHistory>>>();
  const [item,select]=useState<ImageReceipt>();
  const [result,show]=useState<ImageResult>();
  const [error,fail]=useState("");
  const reload=()=>refresh(n=>n+1);
  useEffect(()=>{
    let live=true;
    fail("");show(undefined);
    if(item){
      imageResult(item.task_id).then(r=>{if(live)show(r)})
        .catch(e=>{if(live)fail(errText(e,"无法读取原任务，请稍后再查"))});
    }else{
      list(undefined);
      imageHistory(offset).then(r=>{
        if(!live)return;
        if(!r.items.length && offset>0)page(0);
        else list(r);
      }).catch(e=>{if(live)fail(errText(e,"历史加载失败"))});
    }
    return ()=>{live=false};
  },[offset,item,attempt]);

  return <div className="imgsrc-studio imgsrc-history" key={item?.task_id || offset}>
    <div className="imgsrc-row">
      {item?<Button size="sm" onClick={()=>select(undefined)}>返回列表</Button>
        :<span>当前账号 · {data ? data.total+" 条记录" : "作图记录"}</span>}
      <Button size="sm" onClick={reload}>{item?"查询进度":"刷新"}</Button>
    </div>
    {error?<Notice tone="bad">{error}</Notice>:item?<><b>{item.prompt || "历史作图"}</b>
      {!result?<span role="status">正在查询原任务…</span>:<>
        <span role="status">{label(result.status)} · {new Date(item.ts*1000).toLocaleString()} {item.size}</span>
        {result.error && <Notice tone="warn">{result.error}</Notice>}
        {result.images?.filter(validImage).map((u,i)=><Picture key={i} url={u} locked={locked} onEdit={onEdit}/>)}
        {!result.error&&!result.images?.some(validImage)&&<span>尚未收到可用图片。查询进度不会重新提交作图。</span>}
      </>}
    </>:!data?<span role="status">正在读取历史…</span>:<>
      {!data.items.length&&<div className="imgsrc-empty">暂无可查看的图片。在「AI 作图」生成第一张后，回到这里查看。</div>}
      {data.items.map(r=><button className="imgsrc-record" type="button" key={r.task_id} onClick={()=>select(r)}>
        <span>{r.preview&&validImage(r.preview)?<img loading="lazy" src={r.preview} alt="" onError={e=>e.currentTarget.hidden=true}/>:<ImageIcon size={20}/>}</span>
        <span><b>{r.prompt || (r.task_id.startsWith("edit_")?"参考图修改":"图片生成")}</b>
          <small>{new Date(r.ts*1000).toLocaleString()} · {label(r.status)} {r.size} {r.count ? "· "+r.count+" 张":""}</small>
        </span><ChevronRight size={16}/>
      </button>)}
      {data.total>8&&<div className="imgsrc-row">
        <Button size="sm" disabled={!offset} onClick={()=>page(offset-8)}>上一页</Button>
        <span>{offset/8+1} / {Math.ceil(data.total/8)}</span>
        <Button size="sm" disabled={offset+8>=data.total} onClick={()=>page(offset+8)}>下一页</Button>
      </div>}
      <small>仅显示本工作台仍保留且归属明确的记录。服务商链接可能过期，请及时下载。打开远程任务时可能查询服务商。</small>
    </>}
  </div>;
}
