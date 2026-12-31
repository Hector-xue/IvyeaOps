import { useState } from "react";
import { Link } from "react-router-dom";
import { shopping, frequencyLabels, type Task, type Settings } from "../../../api/shopping";
import AppDialog from "../../../components/AppDialog";
import { Button, Notice, Pill } from "../../../components/ds";
import FieldSelect, { siteOptions } from "../../../components/ds/FieldSelect";
import { COUNTRY_NAME } from "../../../lib/marketplaces";
import { errText } from "../../../lib/errText";
import { detail, market, stamp } from "./format";
import { draft } from "./Editor";

export const siteName = (site:string) => COUNTRY_NAME[site] ? COUNTRY_NAME[site]+"站" : site;
export const countProducts = (tasks:Task[]) => new Set(tasks.map(t=>t.site+"-"+t.asin)).size;

export function Products({tasks,task,active,choose,create,reuse,close}:{
  tasks:Task[];task?:Task;active?:string;choose:(t:Task)=>void;create:()=>void;reuse:(t:Task)=>void;close:()=>void;
}){
  const [term,search]=useState("");
  const [site,filter]=useState("");
  const [history,show]=useState(!!task?.archived || tasks.every(t=>t.archived));
  const sites=[...new Set(tasks.map(t=>t.site))];
  const rows=tasks.filter(t=>!!t.archived===history && (!site||site===t.site)
    && [t.name,t.brand,t.asin].join(" ").toLowerCase().includes(term.trim().toLowerCase()));
  const archived=tasks.filter(t=>t.archived).length;
  return <AppDialog title="监测商品" width={680} fitKeyboard onClose={close}>
    <div className="shp-panel shp-stack">
      <div className="shp-row">
        <b>{countProducts(rows)} 件商品 · {rows.length} 个任务</b>
        <Button className="shp-end" icon="plus" kind="primary" onClick={create}>添加 ASIN</Button>
      </div>
      <small>不同商品分开看结果。同一站点可沿用已有问题，一次添加多件同类商品。</small>
      <div className="shp-row">
        <input type="search" aria-label="搜索监测商品" className="shp-grow" value={term} onChange={e=>search(e.target.value)} placeholder="搜索 ASIN、品牌或任务"/>
        {sites.length>1 && <FieldSelect title="监测站点" value={site} options={[{value:"",label:"全部站点"},...siteOptions(sites)]} onChange={filter}/>}
        {archived>0 && <label className="shp-check"><input type="checkbox" checked={history} onChange={e=>show(e.target.checked)}/>已归档 ({archived})</label>}
      </div>
      {!rows.length&&<small>没有匹配的商品，请调整筛选。</small>}
      <div>{rows.map(t=><div className="shp-choice" key={t.id} data-current={task?.id===t.id}>
        <button className="shp-pick" type="button" onClick={()=>choose(t)} aria-current={task?.id===t.id}>
          <strong>{t.name}</strong>
          <small>{siteName(t.site)}　{t.asin} · {t.brand}</small>
          <small>{t.questions.length} 题 × {t.repeats} 次　{t.id===active?"采集中":t.archived?"已归档":t.frequency==="off"?"手动采集":frequencyLabels[t.frequency]+"采集"}</small>
          {task?.id===t.id&&<Pill tone="brand">当前</Pill>}
        </button>
        <Button className="shp-use" icon="copy" size="sm" onClick={()=>reuse(t)}>沿用问题</Button>
      </div>)}</div>
    </div>
  </AppDialog>;
}

const productToken=/(?:^|[^a-z0-9])(?=[a-z0-9]{10}(?:$|[^a-z0-9]))[a-z0-9]*\d/i;
// 有明确商品身份的问题不得自动换到另一商品。指定商品问答中的隐式上下文由后端按新 ASIN 传入。
export function Reuse({source,tasks,settings,close,done,refresh}:{
  source:Task;tasks:Task[];settings?:Settings;close:()=>void;done:(saved:Task[])=>void;refresh:()=>void;
}){
  const [text,setText]=useState("");
  const [brand,setBrand]=useState(source.brand);
  const [saving,wait]=useState(false);
  const [error,fail]=useState("");
  const [saved,keep]=useState<Task[]>([]);
  const [step,preview]=useState(false);
  const values=[...new Set(text.trim().toUpperCase().split(/[\s,，、;；]+/).filter(Boolean))];
  const invalid=values.filter(v=>!/^[A-Z0-9]{10}$/.test(v));
  const known=(t:Task)=>t.site===source.site;
  const ids=new Set([...tasks,...saved].filter(known).map(t=>t.asin));
  const targets=values.filter(v=>!ids.has(v)&&!invalid.includes(v));
  const skipped=values.filter(v=>ids.has(v));
  const questions=source.questions.filter(q=>{
    const prompt=q.prompt.toLowerCase();
    return q.kind!=="compare"&&!productToken.test(prompt)&&![source.asin,source.brand,brand.trim(),...source.competitors]
      .some(key=>key&&prompt.includes(key.toLowerCase()));
  });
  async function save(){
    if(saving||!step||!targets.length||invalid.length||!brand.trim()||!questions.length)return;
    wait(true);fail("");
    const created=[...saved];
    try {
      const latest=(await shopping.tasks()).tasks;
      if(latest.find(t=>t.id===source.id)?.version!==source.version)throw new Error("原任务已改变，请返回重新选择。");
      const present=new Set(latest.filter(known).map(t=>t.asin));
      if(targets.some(id=>present.has(id)))throw new Error("商品列表有更新，请核对后重新预览。");
      for(const asin of targets){
        const item=await shopping.save({...draft(asin,source.site,brand.trim()),name:brand.trim()+" · "+asin,
          questions,repeats:source.repeats});
        created.push(item);keep([...created]);
      }
      done(created);
    } catch(e){
      refresh();preview(false);
      fail("已确认保存 "+created.length+" 件。已停止添加，请核对商品列表。"+errText(e));
    } finally {wait(false);}
  }
  return <AppDialog title="沿用问题，批量添加 ASIN" width={600} onClose={close} fitKeyboard dismissible={!saving}>
    <div className="shp-panel shp-stack">
      <b>{siteName(source.site)} · {source.name}</b>
      <small>每个 ASIN 会单独建任务。仅复制问题和采样次数，定时关闭，保存不扣积分。</small>
      {!step?<><label>新商品的品牌<input aria-label="新商品品牌" maxLength={80} value={brand} onChange={e=>setBrand(e.target.value)}/></label>
        <label>同品牌、同品类的 ASIN<textarea aria-label="批量 ASIN" rows={4} autoCapitalize="characters" value={text}
          onChange={e=>setText(e.target.value)} placeholder="可粘贴一列 ASIN，每行一个或用逗号分隔"/></label>
        {!!invalid.length&&<span role="alert" className="shp-err">请检查格式 · {invalid.join("、")}</span>}
        {!!skipped.length&&<small>已在列表或已归档，自动跳过 {skipped.join("、")}</small>}
      </>:<><b>将添加 {targets.length} 件 · {brand.trim()}</b><span>{targets.join("、")}</span>
        <small>每件 {questions.length} 题 × {source.repeats} 次{settings?"，将来全部各执行一轮预计 "+targets.length*questions.length*source.repeats*settings.unit_cost+" 积分":""}。请确认问题适用于这些商品。</small></>}
      {!!questions.length?<details key={String(step)} open={step}><summary>沿用 {questions.length} 道问题</summary>
        <ol>{questions.map((q,i)=><li dir="auto" key={i}>{q.prompt}</li>)}</ol></details>:<small>没有可沿用的问题。请单独添加 ASIN 并设置问题。</small>}
      {questions.length<source.questions.length&&<small>已排除 {source.questions.length-questions.length} 道竞品对比或点名商品、品牌的问题。</small>}
      {error&&<Notice tone="bad">{error}</Notice>}
      <div className="shp-row">
        <Button disabled={saving} onClick={()=>step?preview(false):close()}>{step?"上一步":"取消"}</Button>
        <Button kind="primary" className="shp-end shp-reuse-next" disabled={saving||!brand.trim()||!!invalid.length||!targets.length||!questions.length}
          onClick={()=>step?void save():preview(true)}>{saving?"正在保存…":step?"确认保存 "+targets.length+" 件":"预览问题和商品"}</Button>
      </div>
    </div>
  </AppDialog>;
}

export function TaskTools({task,close,reuse,archive,pending,refresh}:{
  task:Task;close:()=>void;reuse:()=>void;archive:()=>void;pending:boolean;refresh:()=>void;
}){
  const t=task;
  return <AppDialog title="任务与关联工具" width={500} onClose={close}>
    <div className="shp-panel shp-stack">
      <b>{t.name}</b>
      <small>{siteName(t.site)} · {t.asin} · 问题集 v{t.version} {t.next_run?" · 下次 "+stamp(t.next_run):""}</small>
      <Button icon="copy" onClick={reuse}>沿用这套问题，批量添加 ASIN</Button>
      <div className="shp-tools">
        <Link to={detail(t.asin,t.site)}>商品详情</Link>
        <Link to={"/listing?asin="+t.asin+"&site="+t.site}>Listing 工作台</Link>
        <a href={market(t.asin,t.site)} target="_blank" rel="noreferrer">市场调研 ↗</a>
        <Link to={"/bi?tab=detail&q="+t.asin}>经营分析</Link>
      </div>
      <div className="shp-row"><Button icon="regenerate" onClick={refresh}>刷新看板</Button>
        <Button className="shp-end" disabled={pending} kind="ghost" onClick={archive}>{t.archived?"恢复任务":"归档任务"}</Button></div>
    </div>
  </AppDialog>;
}
