import FieldSelect from "../../components/ds/FieldSelect";
import { useState } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight, FileText } from "lucide-react";
import type { Campaign, Recap, StepAction, Workflow } from "../../api/digital";
import { currencyOf } from "../../lib/marketplaces";
import { stateName } from "../workbench/commerce/OrderReview";

type Props = { id:string; flow:Workflow; act:(body:StepAction)=>Promise<void>; busy:boolean };
const link = (path:string,p:Record<string,string>)=>path+"?"+new URLSearchParams(p).toString();
const fmt = (n?:number|null)=>n==null ? "—" : n.toLocaleString(undefined,{maximumFractionDigits:2});
const stats = {cost:"广告花费",sales:"广告销售额",orders:"广告订单",clicks:"点击",acos:"ACOS",conversion:"转化率"};
const proposals:Record<string,string> = { reviewing:"复核中", awaiting_human:"待本人确认", guardrail_blocked:"被护栏拦截",
  review_rejected:"复核未通过", executing:"执行中", executed:"已执行", rejected:"已拒绝", failed:"执行失败",
  reverting:"撤销中", rolled_back:"已撤销", desktop_pending:"等待电脑", uncertain:"待核对", reconciled:"已人工核对" };

function compare(value:number|null, target:number) {
  if (value == null) return "暂无可比数据";
  const delta = Math.round((value - target) * 100) / 100;
  return delta === 0 ? "持平" : (delta > 0 ? "高 " : "低 ") + fmt(Math.abs(delta)) + " 个百分点";
}

export function RecapPanel({data:r}:{data:Recap}) {
  return <section className="cmx-box bw-staff-recap">
    <div className="cmx-row"><h3>第 {r.window} 天复盘</h3>
      <span className="cmx-tag" data-partial={r.partial}>{r.partial?"数据不全":"日报齐全"}</span></div>
    <p className="cmx-sub">{r.start} 至 {r.end} UTC · {r.targets.currency} · <span>本单 {r.rows} / {r.expected_rows} 份活动日报</span></p>
    <dl className="bw-staff-metrics">{(Object.keys(stats) as (keyof typeof stats)[]).map(k=>
      <div key={k}><dt>{stats[k]}</dt><dd>{fmt(r.metrics[k])}{r.metrics[k]!=null && (k==="acos"||k==="conversion") ? "%" : ""}</dd></div>)}
    </dl>
    <div className="bw-staff-diff">
      <p>ACOS 较目标 {r.targets.target_acos_pct}% · {compare(r.metrics.acos,r.targets.target_acos_pct)}</p>
      <p>转化率较预估 {r.targets.conversion_pct}% · {compare(r.metrics.conversion,r.targets.conversion_pct)}</p>
      {r.partial && <small>仅比较已收到的记录，补齐日报后可重新计算。</small>}
    </div>
    {!!r.absent.length && <p className="cmx-warn">缺少日报 · {r.absent.join("、")}</p>}
    {!!r.incomplete.length && <p className="cmx-warn">缺少部分活动 · {r.incomplete.join("、")}</p>}
    <details className="bw-staff-breakdown"><summary>逐项查看活动表现和缺报日期</summary>
      {r.details.map(d=><div key={d.campaign}>
        <strong>{d.name}</strong>
        <div className="cmx-sub">活动 {d.campaign} · {d.rows} / {r.window} 天</div>
        <div>花费 {fmt(d.metrics.cost)} · 销售额 {fmt(d.metrics.sales)} · 订单 {fmt(d.metrics.orders)} · 点击 {fmt(d.metrics.clicks)}</div>
        <div>ACOS {d.metrics.acos==null?"—":fmt(d.metrics.acos)+"%"} · 转化率 {d.metrics.conversion==null?"—":fmt(d.metrics.conversion)+"%"}</div>
        {!!d.incomplete.length && <p className="cmx-warn">该活动缺报 · {d.incomplete.join("、")}</p>}
      </div>)}
    </details>
    <small>缺报不当作零。比率按合计计算，分母为零时显示横线。</small>
  </section>;
}

function Definition({flow:w,act}:Props) {
  const [choice,setChoice]=useState(()=>w.definition?.specs.map(s=>s.name+" "+s.value+(s.unit||"")).join("\n") || "");
  const [ok,setOk]=useState(false);
  const d=w.definition;
  if (!d) return null;
  return <>
    <div className="cmx-row"><h4>产品定义书</h4>
      <small>{w.reused?"已复用报告 · 本次不扣点":w.spent!=null?"取数 "+w.spent+(w.unit||"点"):""}</small></div>
    {d.positioning && <p>{d.positioning}</p>}
    <div className="bw-staff-specs">{d.specs.map((s,i)=><details key={i}>
      <summary>{s.name} · {s.value}{s.unit}</summary>
      <p>{s.why || "详见原报告"}</p>
      {!!s.evidence?.length && <small>{s.evidence.join("、")}</small>}
    </details>)}</div>
    {!!d.price?.target && <p>报告建议售价 · {currencyOf(w.site)} {fmt(d.price.target)}</p>}
    {!!d.risks?.length && <p className="cmx-sub">需要验证 · {d.risks.join("、")}</p>}
    {!!d.inferences?.length && <details><summary>尚未证实的推断</summary><ul>{d.inferences.map((x,i)=><li key={i}>{x}</li>)}</ul></details>}
    <label>准备采用的规格、材料与功能
      <small>已填入报告建议。按实物调整后再确认，下一步是打样、备货和上传实拍。</small>
      <textarea className="bw-staff-choice" rows={5} value={choice} maxLength={3000}
      onChange={e=>{setChoice(e.target.value);setOk(false);}}/></label>
    <small>只有确认的规格会写入项目。样本 {w.reference} 仅供参考。</small>
    <label className="cmx-checkbox"><input className="bw-staff-confirm" type="checkbox" checked={ok} onChange={e=>setOk(e.target.checked)}/>
      我决定做这款商品，并已核对采用的规格</label>
    <div><button className="dsx-btn primary bw-staff-sign" disabled={!ok || !choice.trim()}
      onClick={()=>void act({action:"spec",choice,confirmed:true})}>确认规格并建项目</button></div>
  </>;
}

function Supply({act}:Props) {
  const [ok,setOk]=useState(false);
  const [generate,setGenerate]=useState(true);
  const [images,setImages]=useState(6);
  return <>
    <label>备货完成后，图文怎么做？<FieldSelect className="bw-staff-mode" title="图文制作方式"
      value={generate?"generate":"existing"} onChange={v=>{setGenerate(v==="generate"); setOk(false);}}
      options={[
        {value:"generate",label:"自动补齐文案、策划和套图",sub:"根据项目内的实拍制作，可能收费"},
        {value:"existing",label:"使用已有图文或自行制作",sub:"只检查项目里的材料"},
      ]}/></label>
    {generate && <>
      <label>计划套图数量<FieldSelect title="计划套图数量" className="bw-staff-images" value={String(images)}
        onChange={v=>{setImages(+v);setOk(false);}} options={[5,6,7,8].map(n=>({value:String(n),label:n+" 张"}))}/></label>
      <small>使用项目内实拍。模型调用、出图和质检可能收费，单图检查未通过可能触发重绘。不会自动发布。</small>
    </>}
    <label className="cmx-checkbox"><input type="checkbox" className="bw-staff-confirm" checked={ok} onChange={e=>setOk(e.target.checked)}/>
      已完成打样、采购与发货{generate && "，确认已上传自有实拍并同意生成内容"}</label>
    <div><button className="dsx-btn primary bw-staff-supply" disabled={!ok} onClick={()=>void act({
      action:"supply",mode:generate?"generate":"existing",images,confirmed:true})}>{generate?"完成备货并开始制作":"完成备货并核对项目"}</button></div>
  </>;
}

function Manual({flow:w,act,row}:Props & {row?:Campaign}) {
  const p=w.product!;
  const [sid,setSid]=useState(p.sid);
  const [value,setValue]=useState("");
  const [note,setNote]=useState("");
  const [sku,setSku]=useState("");
  const valid=(row ? /^[1-9][0-9]{0,29}$/.test(value) : /^[A-Z0-9]{10}$/.test(value) && sid.trim() && note.trim());
  return <div className="cmx-approve">
    <h4>{row?"已在控制台核实活动与暂停状态":"已在本店实查可售、前台可搜索"}</h4>
    {!row && <>
      <label>本店 SID<input readOnly={!!p.sid} value={sid} onChange={e=>setSid(e.target.value)} maxLength={100}/></label>
      <label>核对时间、页面与依据<textarea value={note} onChange={e=>setNote(e.target.value)} maxLength={1000} rows={2}/></label>
    </>}
    <label>{row?"本活动 ID":"本商品 ASIN"}<input className="bw-staff-identity" value={value} onChange={e=>setValue(e.target.value.toUpperCase())}
      maxLength={row?30:10}/></label>
    <label>输入 SKU 确认 · {p.sku}<input autoComplete="off" className="bw-staff-sku" value={sku} onChange={e=>setSku(e.target.value)}/></label>
    <div><button className="dsx-btn" disabled={!valid || sku!==p.sku} onClick={()=>void act({
      confirmed:true, confirmation:sku,...(row ? {action:"campaign",oid:row.id,identity:value} : {action:"verify",sid,asin:value,note})})}>
      登记本人核对结果</button></div>
  </div>;
}

export function Links({flow:w,id}:{flow:Workflow;id:string}) {
  const p=w.product;
  const pid=w.project || "";
  const rules=["activate","day14","day30","done"].includes(w.phase);
  return <div className="cmx-row bw-staff-links">
    {w.report_id && (w.definition || w.phase==="selection") && <Link className="cmx-link" to={link("/tools",{specReport:w.report_id})} target="_blank" rel="noopener"><FileText size={15}/>{w.definition?"查看产品定义报告":"查看分析进度"}</Link>}
    {pid && <Link className="cmx-link bw-staff-project" to={link("/listing",{project:pid,flow:id})}>
      <ArrowUpRight size={15}/>{w.phase==="supply"?"上传产品实拍":"Listing 项目"}</Link>}
    {pid && (p || w.phase==="publish") && <Link className="cmx-link bw-staff-publish" to={link("/listing",{project:pid,step:"publish",flow:id})}>
      <ArrowUpRight size={15}/>{p?"刊登回执":"审核与发布"}</Link>}
    {p?.verified && <Link className="cmx-link bw-staff-ad" to={link("/store",{tab:"ads",seg:"launch",sid:p.sid,project:pid,order:p.order,flow:id,
      ...(rules?{view:"rules"}:{})})}><ArrowUpRight size={15}/>{rules?"店铺对账与规则":"预算与广告结构"}</Link>}
    {rules && <Link className="cmx-link" to="/store?tab=tickets&source=api"><ArrowUpRight size={15}/>店铺操作工单</Link>}
  </div>;
}

export function LaunchSteps(props:Props) {
  const {flow:w,act,busy}=props;
  const [sku,setSku]=useState("");
  const p=w.product;
  const a=w.materials;
  return <fieldset disabled={busy}>
    {w.phase==="spec" && <Definition {...props}/>}
    {w.phase==="supply" && <Supply {...props}/>}
    {a && w.phase==="content" && <div className="cmx-row"><span className="cmx-tag">{a.own?"已上传实拍":"缺少实拍"}</span>
      <span>{a.copy?"已有文案":"待生成文案"} · 已出图 {a.rendered} / {a.planned} · 审图通过 {a.reviewed}</span></div>}
    {p && <div className="bw-staff-proof"><b>{p.site} · {p.shop || "SID "+p.sid} · {p.sku}</b>
      <div>{p.asin} {p.brand} · {p.price}</div><small>{p.verified==="manual"?"本人实查可售且可搜索":
        p.verified==="platform"?"平台已核实可售且可搜索":stateName(p.status)}</small></div>}
    {w.phase==="verify" && p?.status==="reconciled" && <Manual {...props}/>}
    {!!w.campaigns?.length && <div className="bw-staff-campaigns">
      {w.campaigns.map(c=>{
        const t=w.tickets?.[c.campaign];
        return <div key={c.id}>
          <div className="cmx-row"><b>{c.name}</b><span className="cmx-refresh">起步日预算 {fmt(c.budget)}</span></div>
          <div className="cmx-row">
            <small>{c.campaign?"活动 "+c.campaign+" · 创建时暂停":stateName(c.status)}</small>
            {t && <Link className="cmx-link bw-staff-ticket" to={link("/store",{tab:"tickets",source:"api",focus:t.id})}>
              <ArrowUpRight size={14}/>启用工单 · {proposals[t.status] || "查看详情"}</Link>}
          </div>
          {w.phase==="ads" && !c.campaign && c.status==="reconciled" && <Manual {...props} row={c}/>}
        </div>;
      })}
    </div>}
    {p && w.phase==="activate" && Object.keys(w.tickets||{}).length<4 && <div className="cmx-approve">
      <h4>提交启用申请</h4>
      <p className="cmx-sub">为未申请的活动创建复核工单，可能调用模型。实际日预算与起步金额不符时停止。请在店铺工单逐项决定是否启用。</p>
      <label>输入 SKU 核对预算与结构 · {p.sku}<input autoComplete="off" className="bw-staff-sku" value={sku} onChange={e=>setSku(e.target.value)}/></label>
      <div><button className="dsx-btn primary bw-staff-propose" disabled={sku!==p.sku}
        onClick={()=>void act({action:"propose",confirmation:sku,confirmed:true})}>生成启用工单</button></div>
    </div>}
    {w.tracking && <div className="bw-staff-proof">
      <b>{w.tracking.active ? (w.tracking.permitted?"已授权按规则档位执行":"仅建议"):"逐日对账未开启"}</b>
      <div>{w.start_day?"实际投放首日 · "+w.start_day:"以本单首次出现实际点击或花费的日期作为投放首日"}</div>
      {w.tracking.error && <div className="cmx-error">{w.tracking.error}</div>}
    </div>}
  </fieldset>;
}
