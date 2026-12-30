import { useCurrentEntry } from "../../lib/useCurrentEntry";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowRight, ChartNoAxesCombined, ChevronRight, FileText, Images, Rocket, SlidersHorizontal, Telescope } from "lucide-react";
import { createLaunch, type SpecReport } from "../../api/digital";
import { insightEstimate, insightKinds } from "../../api/insight";
import { messageOf } from "../../api/listing";
import { Card } from "../../components/ds";
import FieldSelect, { siteOptions } from "../../components/ds/FieldSelect";
import { ANALYSIS_SITES } from "../../lib/marketplaces";
import { announceBots } from "./useBots";
import LaunchReports from "./LaunchReports";
import "./launch-start.css";

const stages = [
  [Telescope, "选品定规格", "你决定做哪款"],
  [Images, "备货做图文", "用实拍做套图"],
  [Rocket, "上架投放", "发布前再确认"],
  [ChartNoAxesCombined, "复盘", "投放第 14、30 天"],
] as const;
const examples = [["旅行收纳包","travel organizer"],["电热水壶","electric kettle"],["笔记本支架","laptop stand"]];

type Props = { ready: boolean; preferred: string; reports: SpecReport[]; children: ReactNode };
type Request = Omit<Parameters<typeof createLaunch>[0], "request_id">;

export default function LaunchStart({ready,preferred,reports,children}: Props) {
  const navigate = useNavigate();
  const isCurrent = useCurrentEntry();
  const entry = useRef<HTMLDivElement>(null);
  const [open,setOpen] = useState(!!preferred);
  const [history,setHistory] = useState(!!preferred);
  const [report,setReport] = useState(preferred);
  const [query,setQuery] = useState("");
  const [site,setSite] = useState("US");
  const [sample,setSample] = useState("40");
  const [top,setTop] = useState("10");
  const [vision,setVision] = useState(true);
  const [estimate,setEstimate] = useState<{key:string; points:number|null}>();
  const [accepted,setAccepted] = useState("");
  const [source,setSource] = useState<"loading"|"missing"|"ready"|"error">("loading");
  const [attempt,retry] = useState(0);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [nonce] = useState(()=>Array.from(crypto.getRandomValues(new Uint32Array(4)),n=>n.toString(16).padStart(8,"0")).join(""));
  const text = query.trim();
  const rangeOk = Number.isInteger(+sample) && +sample>=10 && +sample<=100 &&
    top!=="" && Number.isInteger(+top) && +top>=0 && +top<=20;
  const params = {query:text,site,sample:+sample,review_top:+top,vision};
  const key = JSON.stringify(params);
  const points = estimate?.key===key ? estimate.points : undefined;
  const signature = key+":"+points;
  const match = reports.find(r=>r.site===site && text.toLowerCase()===r.query.toLowerCase());
  const fresh = open && !history;
  const canStart = ready && !busy && fresh && !!text && rangeOk && source==="ready" &&
    points!=null && accepted===signature;
  useEffect(()=>{
    if (!open) return;
    const frame = requestAnimationFrame(()=>{
      const card=entry.current?.closest("section");
      if (card && (card.getBoundingClientRect().bottom > innerHeight-60 || card.getBoundingClientRect().top < 75 || preferred))
        card.scrollIntoView({block:"start"});
    });
    return ()=>cancelAnimationFrame(frame);
  },[open,preferred]);

  useEffect(()=>{
    if (!fresh) return;
    let live=true;
    setSource("loading");
    void insightKinds().then(r=>{ if(live)setSource(r.configured?"ready":"missing"); })
      .catch(()=>{ if(live)setSource("error"); });
    return ()=>{ live=false; };
  },[fresh,attempt]);

  useEffect(()=>{
    setAccepted("");
    if(!fresh || !text || !rangeOk || source!=="ready") return;
    let live=true;
    const timer=setTimeout(()=>{
      void insightEstimate("deep_spec",JSON.parse(key)).then(value=>{if(live)setEstimate({key,points:value});});
    },300);
    return ()=>{live=false;clearTimeout(timer);};
  },[key,fresh,text,rangeOk,source,attempt]);

  function mode(useReport:boolean, id="") {
    setError(""); setAccepted(""); setReport(id); setHistory(useReport);
  }
  function fromQuery(name:string,market:string) {
    mode(false); setQuery(name); setSite(market);
  }
  async function start(body:Request) {
    if (busy || !ready || !open || (history ? !report || body.report_id!==report : !canStart)) return;
    setBusy(true); setError("");
    try {
      const m=await createLaunch({request_id:nonce,...body});
      announceBots();
      if (isCurrent()) navigate("/bots/"+m.id);
    } catch(e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  }
  const retryBtn = <button type="button" className="bw-up-link" onClick={()=>{setEstimate(undefined);retry(n=>n+1);}}>重新检查</button>;
  return <Card className={"bw-up"+(open?" is-open":"")} title="新品上市"
    desc="选品员先给出规格和售价建议。你确认后，团队再跟进备货、上架和广告。"
    actions={<button type="button" className="dsx-btn sm bw-staff-launch" aria-expanded={open} disabled={busy}
      onClick={()=>{setOpen(!open);setError("");}}><Rocket size={15}/>{open?"收起":"开始上新"}</button>}>
    <div ref={entry} className="bw-up-road" aria-label="新品上市流程">
      {stages.map(([Icon,name,desc],i)=><div key={name}>
        <Icon size={18} aria-hidden/><div><b>{name}</b><small>{desc}</small></div>
        {i<stages.length-1 && <ChevronRight size={14} aria-hidden/>}
      </div>)}
    </div>
    {open && <div className="cmx bw-staff-start">
      {!ready && <p role="alert" className="cmx-warn">上新需要四位员工协作。请在上方员工名单里恢复已停用的岗位。</p>}
      <fieldset disabled={busy} onChangeCapture={()=>setError("")}>
        {(reports.length>0 || preferred) && <div className="dsx-seg bw-up-modes" role="group" aria-label="从哪里开始">
          <button type="button" aria-pressed={!history} className={!history?"on":""}
            onClick={()=>{if(history)mode(false);}}>从商品开始</button>
          <button type="button" aria-pressed={history} className={history?"on":""}
            onClick={()=>{if(!history)mode(true,reports.length?"":preferred);}}>用已有报告{!!reports.length && <span className="dsx-seg-n">{reports.length}</span>}</button>
        </div>}
        {history ? <LaunchReports reports={reports} selected={report} choose={id=>mode(true,id)}
          fresh={fromQuery} ready={ready} busy={busy} start={()=>void start({report_id:report})}/>
        : <>
          <div className="bw-up-fields">
            <label>想卖什么？<input className="bw-staff-query" maxLength={120} value={query} autoComplete="off"
              placeholder="品类 / ASIN / 类目号" onChange={e=>setQuery(e.target.value)}/></label>
            <label>销售站点<FieldSelect title="销售站点" className="bw-up-site" value={site} disabled={busy}
              onChange={v=>{setSite(v);setError("");}} options={siteOptions(ANALYSIS_SITES.includes(site) ? ANALYSIS_SITES : [site,...ANALYSIS_SITES])}/></label>
          </div>
          {!text && <div className="bw-up-examples"><small>试填</small>{examples.map(([label,word])=>
            <button key={word} type="button" className="bw-up-link" onClick={()=>fromQuery(word,site)}>{label}</button>)}</div>}
          {match && <button className="bw-up-match" type="button" onClick={()=>mode(true,match.id)}>
            <FileText size={16}/>这个站点已有同名报告，查看后可直接用<ChevronRight size={15}/></button>}
          <div className="bw-up-output">
            <FileText size={18}/><div><b>先生成产品定义报告</b>
              <p>对比同类商品，给出规格和售价建议{+top>0 && "，列出买家常提的问题"}。</p>
              <details>
                <summary><SlidersHorizontal size={14}/>{sample || "—"} 件{+top>0 && " · "+top+" 件看差评"}{vision && " · 含主图"}</summary>
                <div className="cmx-grid">
                  <label>分析商品数（10 到 100）<input type="number" min={10} max={100} value={sample} onChange={e=>setSample(e.target.value)}/></label>
                  <label>查差评的商品数（0 到 20）<input type="number" min={0} max={20} value={top} onChange={e=>setTop(e.target.value)}/></label>
                </div>
                <label className="cmx-checkbox"><input type="checkbox" checked={vision} onChange={e=>setVision(e.target.checked)}/>分析商品主图（需要视觉模型）</label>
              </details>
              {!rangeOk && <p role="alert" className="cmx-warn">请在分析范围内填入有效的整数。</p>}
            </div>
          </div>
          <div className="bw-up-cost" role="status">
            {source==="loading" ? "正在检查市场数据…" :
              source==="error" ? <>暂时无法检查市场数据。{retryBtn}</> :
              source==="missing" ? <>生成新报告需要 Sorftime 的商品参数和评论数据。
                <Link target="_blank" rel="noopener" to="/hub-settings#conn:market">连接 Sorftime</Link> {retryBtn}</> :
              !text || !rangeOk ? "输入商品可预估点数，确认前不扣点。" :
              points===null ? <>暂时无法估算点数。{retryBtn}</> :
              points===undefined ? "正在估算 Sorftime 点数…" :
              <label className="cmx-checkbox"><input className="bw-staff-agree" type="checkbox" checked={accepted===signature}
                onChange={e=>setAccepted(e.target.checked?signature:"")}/>
                <span>同意使用 Sorftime 约 <b>{points} 点</b>，模型费另计。</span></label>}
          </div>
          <div className="bw-up-next"><small>上架和投广告需要另行确认。</small>
            <button type="button" className="dsx-btn primary bw-staff-create" disabled={!canStart}
              onClick={()=>void start({...params,estimate:points!,confirmed:true})}>
              {busy?"正在创建…":"生成报告并创建工作单"}<ArrowRight size={16}/></button>
          </div>
        </>}
      </fieldset>
      {error && <p role="alert" className="cmx-error">{error}</p>}
    </div>}
    {children}
  </Card>;
}
