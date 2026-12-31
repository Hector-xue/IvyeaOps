import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { kindLabels, modeLabels, shopping, statusLabels, type Board, type Query, type Run, type Sample } from "../../../api/shopping";
import AppDialog from "../../../components/AppDialog";
import { Button, Card, EmptyState, Notice, Pill, Skeleton } from "../../../components/ds";
import { errText } from "../../../lib/errText";
import { saveText } from "../../../lib/saveBlob";
import { detail, market, price, stamp } from "./format";

function Outcome({s}:{s:Sample}){
  return <div className="shp-row">
    <Pill>{modeLabels[s.mode]} · {kindLabels[s.kind]}</Pill>
    {!s.ok ? <Pill tone="bad">无效回答</Pill> : <>
      {s.mode!=="asin"&&<Pill tone={s.position?"good":"neutral"}>{s.position?"商品卡第 "+s.position+" 位":"商品卡未命中"}</Pill>}
      <Pill tone={s.mention?"info":"neutral"}>{s.mention?"正文提及品牌":"正文未提及品牌"}</Pill>
    </>}
    <small>v{s.version} · {stamp(s.created)} · {s.cost} 积分</small>
  </div>;
}

export function Answers({board:b,query,filter,inspect,retry,locked}:{
  board:Board; query:Omit<Query,"task_id">; filter:(q:Omit<Query,"task_id">)=>void;
  inspect:(id:string)=>void; retry:(r:Run)=>void; locked:boolean;
}) {
  const page=query.page||1;
  return <>
    {!query.prompt&&<Card title="执行批次" desc="按整个任务列出。选择批次会重置其他筛选。">
      <div className="shp-scroll">
        {b.runs.map(r=><div key={r.id} className="shp-run-row">
          <Button kind={query.run_id===r.id?"primary":"secondary"} size="sm" onClick={()=>filter({run_id:r.id})}>
            {stamp(r.created)} · v{r.version}
          </Button>
          <span>{statusLabels[r.status]} · {r.completed}/{r.total} 次 · 失败 {r.failed} · {r.spent} 积分</span>
          {r.error&&<span className="shp-err">{r.error}</span>}
          {r.failed>0&&<Button size="sm" disabled={locked} onClick={()=>retry(r)}>重试失败项</Button>}
        </div>)}
        {!b.runs.length&&<small>尚无执行批次</small>}
      </div>
    </Card>}
    <Card title={"回答明细 · "+b.total+" 次"} desc="采集时间为浏览器本地时间，日期筛选使用 UTC。">
      {b.samples.map(s=><div className="shp-answer" key={s.id}>
        <div className="shp-stack">
          <Outcome s={s}/>{!query.prompt&&<b>{s.prompt}</b>}
          <span className="shp-clamp">{s.ok?s.content:s.error}</span>
          {s.cards.length>0&&<small>商品卡 {s.cards.slice(0,5).map(c=>"#"+c.position+" "+c.asin).join(" · ")} {s.cards.length>5?"…":""}</small>}
        </div>
        <Button className="shp-inspect" onClick={()=>inspect(s.id)}>查看原文和商品卡</Button>
      </div>)}
      {!b.samples.length&&<EmptyState compact title="没有符合条件的回答"/>}
      {b.total>b.page_size&&<div className="shp-row">
        <Button disabled={page<=1} onClick={()=>filter({...query,page:page-1})}>上一页</Button>
        {page} / {Math.ceil(b.total/b.page_size)}
        <Button disabled={page*b.page_size>=b.total} onClick={()=>filter({...query,page:page+1})}>下一页</Button>
      </div>}
    </Card>
  </>;
}

function dataList(value:unknown) {
  return (Array.isArray(value)?value:value?[value]:[]).map(v=>typeof v==="string"?v:JSON.stringify(v));
}

export function AnswerDialog({id,close}:{id:string;close:()=>void}){
  const [s,set] = useState<Awaited<ReturnType<typeof shopping.sample>>>();
  const [error,fail]=useState("");
  useEffect(()=>{
    let current=true;
    shopping.sample(id).then(sample=>{if(current)set(sample);}).catch(e=>{if(current)fail(errText(e));});
    return ()=>{current=false;};
  },[id]);
  const raw=s?.raw as {data?:{json?:Array<{follow_up_questions?:unknown;sources?:unknown}>}}|undefined;
  const answer=raw?.data?.json?.[0];
  const follow=dataList(answer?.follow_up_questions);
  const sources=dataList(answer?.sources);
  const json=JSON.stringify(raw,null,2);
  return <AppDialog title="回答与推荐商品卡" onClose={close} width={860}>
    {error?<Notice tone="bad">{error}</Notice>:!s?<Skeleton/>:<div className="shp-detail shp-stack">
      <div><b>{s.asin} · {s.site}</b> <small>样本编号 {s.id}</small></div>
      <Outcome s={s}/>
      <small>请求前 {s.before??"—"} 积分 · 请求后 {s.after??"—"} 积分{s.held?" · 待核账 "+s.held+" 积分":""}</small>
      <h3>{s.prompt}</h3>
      {s.error&&<Notice tone="bad">{s.error}</Notice>}
      <div className="shp-copy">{s.content||"没有回答正文"}</div>
      <h3>推荐商品卡 · {s.cards.length}</h3>
      {s.cards.map(c=><article key={c.position} className="shp-product shp-stack" data-hit={c.asin===s.asin}>
        <div className="shp-row">
          <Pill tone={c.asin===s.asin?"good":"neutral"}>#{c.position} {c.asin===s.asin?"目标商品":""}</Pill>
          <Link className="shp-link" to={detail(c.asin,s.site)}>{c.asin}</Link>
          <span>{price(c.price,s.site)}</span><span>评分 {c.rating||"—"}</span><span>评价 {c.reviews||"—"}</span>
          <a className="shp-link" href={market(c.asin,s.site)} target="_blank" rel="noreferrer">市场调研</a>
        </div>
        <b>{c.title}</b><span>{c.reason||"未提供推荐理由"}</span>
      </article>)}
      {follow.length>0&&<><h3>建议追问</h3>{follow.map((v,i)=><div key={i}>{v}</div>)}</>}
      {sources.length>0&&<details><summary>引用来源 · {sources.length}</summary>{sources.map((v,i)=><p key={i}>{v}</p>)}</details>}
      <details className="shp-json"><summary>原始返回 JSON</summary>
        <Button icon="download" disabled={!json} onClick={()=>saveText(json,"shopping-"+s.id+".json","application/json")}>保存 JSON</Button>
        <pre>{json}</pre>
      </details>
    </div>}
  </AppDialog>;
}
