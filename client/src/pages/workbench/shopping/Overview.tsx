import { useState } from "react";
import { Link } from "react-router-dom";
import { kindLabels, type Board, type Product, type Question, type Task } from "../../../api/shopping";
import { Button, Card, EmptyState, Meter, Pill, StatGroup } from "../../../components/ds";
import FieldSelect from "../../../components/ds/FieldSelect";
import TrendChart from "../../../components/TrendChart";
import Icon from "../../../components/Icon";
import { detail, hits, market, price, rate } from "./format";

type Scene = Board["scenes"][number];
const modeTips = {
  natural:"模拟买家自由选购，查看 Alexa 是否推荐这件商品。",
  control:"按指定条件比较推荐结果，适合检查哪种需求更容易入选。",
  asin:"让 Alexa 针对商品详情作答，核对参数和配件。此组不计推荐率。",
};
const resultName = (s:Scene) => !s.valid?"无有效回答":s.mode==="asin"?s.valid+" 次问答":
  s.hits===0?"未推荐":s.hits===s.valid?"每次推荐":"部分推荐";

function History({board:b}:{board:Board}){
  const days=b.trend.filter(t=>t.valid);
  const series = [{name:"商品卡推荐",key:"hits" as const},{name:"排第一",key:"first" as const},{name:"提到品牌",key:"mentions" as const}]
    .map(({key,name})=>({name,fmt:(v:number)=>Number(v.toFixed(1))+"%",points:days.map(t=>({day:t.date,value:t[key]*100/t.valid}))}));
  if(!days.length)return null;
  return <details className="shp-trend" open={days.length>1}>
    <summary><Icon name="trend-up" size={16}/>推荐趋势 <small>{days.length===1?"已记录 1 天，展开看当日数据":days.length+" 个采样日 · UTC"}</small></summary>
    <TrendChart series={series} observedDays={days.map(t=>t.date)} singlePeriodBars height={168} axisFmt={n=>Number(n.toFixed(1))+"%"}/>
  </details>;
}

function Scenes({board:b,openScene,qa}:{board:Board;openScene:(s:Question)=>void;qa:boolean}){
  const [pick,choose]=useState("");
  const groups = [
    {id:"",label:"全部",match:()=>true},
    {id:"miss",label:"未推荐",match:(s:Scene)=>s.valid>0&&!s.hits},
    {id:"hit",label:"有推荐",match:(s:Scene)=>s.hits>0},
    {id:"new",label:"新增",match:(s:Scene)=>s.change==="new"},
    {id:"lost",label:"丢失",match:(s:Scene)=>s.change==="lost"},
  ].map(g=>({...g,count:b.scenes.filter(g.match).length}));
  const current=groups.find(g=>g.id===pick && g.count)||groups[0];
  const rows=b.scenes.filter(current.match).sort((a,z)=>(a.hits/(a.valid||1))-(z.hits/(z.valid||1)));
  return <Card className="shp-scenes" title={qa?"商品核查问题":"哪些问题会推荐我的商品？"}
    desc={qa?"点开问题，逐条核对 Alexa 的回答。":"优先列出推荐率低的问题。点开看回答和推荐顺序。"}>
    {!qa && <div className="shp-row shp-chips">{groups.map(g=>(g.count>0||!g.id) &&
      <button key={g.id} type="button" data-group={g.id} aria-pressed={current.id===g.id} onClick={()=>choose(g.id)}>
        {g.label} <b>{g.count}</b>
      </button>)}</div>}
    {!rows.length && <EmptyState compact title="这个范围内暂无回答" desc="试试切换问题分组或清除筛选。"/>}
    {rows.map((r,i)=><button type="button" key={i} className="shp-scene" onClick={()=>openScene(r)}>
      <span className="shp-stack">
        <span className="shp-row">
          {!qa && <Pill tone={!r.valid?"neutral":!r.hits?"warn":"good"}>{resultName(r)}</Pill>}
          <small>{kindLabels[r.kind]}</small>
          {r.change==="new"&&<Pill tone="good">新增推荐</Pill>}
          {r.change==="lost"&&<Pill tone="warn">丢失推荐</Pill>}
          {r.failed>0&&<small>排除 {r.failed} 次失败</small>}
        </span>
        <b dir="auto">{r.prompt}</b>
        {!qa&&!!r.valid&&<small>排第一 {r.first} 次　正文提到品牌 {r.mentions} 次</small>}
      </span>
      <span className="shp-result">
        {qa?<b>{resultName(r)}</b>:<>
          <b>{hits(r)}</b>
          <Meter value={r.valid?r.hits/r.valid:0} tone="good"/>
          <small>{r.hits} / {r.valid} 推荐</small>
        </>}
      </span><Icon name="chev-right" size={16}/>
    </button>)}
    {rows.some(r=>r.change)&&<small>新增与丢失按同题最近两个有效批次是否推荐判断。</small>}
  </Card>;
}

export function Overview({board:b,mode,openScene,view}:{
  board:Board; mode:Question["mode"]; openScene:(s:Question)=>void; view:(tab:string,asin?:string)=>void;
}) {
  const s=b.summary;
  const qa=mode==="asin";
  const rivals=b.competitors.slice(0,3);
  const tested=b.scenes.filter(r=>r.valid>0);
  const missed=tested.filter(r=>!r.hits).length;
  const takeaway=mode!=="natural"||!tested.length?modeTips[mode]:
    missed===tested.length?tested.length+" 个购物问题中，Alexa 都没推荐本品。":
    missed?tested.length+" 个购物问题中，有 "+missed+" 个没推荐过本品。":
    "这 "+tested.length+" 个购物问题都至少推荐过一次本品。";
  return <>
    <div className="shp-summary">
      <div className="shp-explain">
        <span>{takeaway}</span>
        <small>{s.valid} 次有效{Boolean(s.failed)&&" · 排除 "+s.failed+" 次失败"} · 本组 {b.spent} 积分</small>
      </div>
      {!qa&&<StatGroup items={[
        {key:"hits",label:"商品卡推荐率",value:hits(s),tone:"brand",hint:s.hits+" / "+s.valid},
        {key:"first",label:"排第一占比",value:rate(s.first,s.valid),hint:s.first+" / "+s.valid},
        {key:"avg",label:"推荐时平均排名",value:s.avg_position==null?"—":"第 "+Number(s.avg_position.toFixed(2))+" 位"},
        {key:"brand",label:"正文品牌提及率",value:rate(s.mentions,s.valid),hint:s.mentions+" / "+s.valid},
      ]}/>}
      {!qa&&<div className="shp-info-row">
        <small>仅统计模拟提问，不代表实际流量或曝光。</small>
        <details><summary>指标怎么算？</summary>
          <p>商品卡推荐率和排第一占比都以本组有效回答为分母。按接口顺序计位，平均排名只看入选的回答。提及率只查正文里的品牌名，可能与商品卡不同。失败和拒答不计入。</p>
        </details>
      </div>}
      {!qa&&<History board={b}/>}
    </div>
    <div className={"shp-main-grid"+(qa?" is-qa":"")}>
      <Scenes board={b} qa={qa} openScene={openScene}/>
      <div className="shp-stack shp-aside">
        {!qa&&!!rivals.length&&<Card className="shp-ranks" title="谁更常被推荐？" actions={<button className="shp-link" onClick={()=>view("competition")}>全部竞品</button>}>
          {rivals.map((c,i)=><button type="button" key={c.asin} className="shp-strip" onClick={()=>view("competition",c.asin)}>
            <span className="shp-rank-no">{i+1}</span>
            <span className="shp-competitor"><b title={c.title}>{c.title||c.asin}</b><small>{c.asin} · 查看理由</small></span>
            <strong>{c.count} 次</strong><Icon name="chev-right" size={15}/>
          </button>)}
        </Card>}
        <button className="shp-open-report" onClick={()=>view("analysis")} type="button">
          <Icon name="step-think" size={19}/>
          <span><b>{b.reports.length?"查看诊断与改稿建议":"用已有回答做商品诊断"}</b>
          <small>{b.reports.length?"核对商品理解，查看 Listing 怎么改":"分析使用任务已有数据，不扣采集积分"}</small></span>
          <Icon name="arrow-right" size={16}/>
        </button>
      </div>
    </div>
  </>;
}

function Side({card,site,own=false}:{card?:Product|null;site:string;own?:boolean}) {
  return <div className="shp-side shp-stack">
    <b>{own?"目标商品":"推荐竞品"}{card?" · 第 "+card.position+" 位":""}</b>
    {card?<>
      <span>{card.title}</span>
      <div className="shp-row"><b>{price(card.price,site)}</b><span>评分 {card.rating||"—"}</span><span>评价 {card.reviews||"—"}</span></div>
      <small>{card.reason||"当前商品卡没有推荐理由"}</small>
    </>:<small>本次回答没有目标商品卡，无法同场比较。可查看商品资料与其他采样。</small>}
  </div>;
}

export function Competition({board:b,mode,task,inspect,focus,change}:{
  board:Board;mode:string;task:Task;inspect:(id:string)=>void;focus:string;change:(id:string)=>void;
}){
  if(!b.competitors.length)return <Card><EmptyState title="没有可对比的竞品卡" desc="可调整日期、问题类型或测试模式。"/></Card>;
  const picked=b.competitors.find(c=>c.asin===focus);
  const show=picked?[picked]:b.competitors;
  return <div className="shp-stack">
    <div className="shp-row">
      <div className="shp-grow">
        <FieldSelect title="选择竞品" value={picked?.asin||""} onChange={change} options={[{value:"",label:"全部竞品 · "+b.competitors.length+" 件"},
          ...b.competitors.map(c=>({value:c.asin,label:c.asin+" · "+c.count+" 次",sub:c.title.slice(0,70)}))]}/>
      </div>
      {picked&&<Button onClick={()=>change("")}>查看全部</Button>}
      <span className="shp-note">{mode==="control"?"条件对照":"自然购物"} · 同一回答内只计一次，价格和评分取最近一次入选的卡片。</span>
    </div>
    {show.map((c,i)=>{
      const gaps=c.prompts.filter(p=>b.scenes.some(s=>s.prompt===p&&s.mode===mode&&s.valid>0&&!s.hits));
      const rank=b.competitors.indexOf(c)+1;
      return <details key={c.asin} className="shp-compare dsx-card" open={i===0}>
        <summary><Pill tone="brand">#{rank}</Pill>
          <span>{c.asin} · {c.title}</span>
          <b>{c.count} 次</b><Icon name="chev-down" size={16}/></summary>
        <div className="shp-stack">
          <div className="shp-row">
            {task.competitors.includes(c.asin)&&<Pill tone="info">重点竞品</Pill>}
            <Link className="shp-link" to={detail(c.asin,task.site)}>商品详情</Link>
            <a className="shp-link" target="_blank" rel="noreferrer" href={market(c.asin,task.site)}>市场调研 ↗</a>
          </div>
          <div className="shp-pair"><Side card={c} site={task.site}/><Side card={c.own_card} site={task.site} own/></div>
          <div className="shp-pair">
            <div className="shp-stack"><b>推荐场景</b>{c.prompts.map((p,n)=><span key={n}>{gaps.includes(p)&&<Pill tone="warn">我方未推荐</Pill>} {p}</span>)}</div>
            <div className="shp-stack"><b>历次推荐理由</b>{c.reasons.length?c.reasons.map((v,n)=><span key={n}>{v}</span>):<small>接口没有返回理由。</small>}</div>
          </div>
          <div className="shp-row"><small>查看原始回答</small>{c.sample_ids.map((id,n)=><Button key={id+n} size="sm" onClick={()=>inspect(id)}>#{n+1}</Button>)}</div>
        </div>
      </details>;
    })}
  </div>;
}
