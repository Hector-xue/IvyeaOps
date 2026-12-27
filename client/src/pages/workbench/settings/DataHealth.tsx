import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { grantLabels } from "../../../api/dataSources";
import { dataHealth, mediaBackup, backupKey, type Dataset, type Health } from "../../../api/dataHealth";
import { biSync } from "../../../api/bi";
import { saveRefresh, type WebRefresh } from "../../../api/dataSources";
import { errText } from "../../../lib/errText";
import { saveBlob } from "../../../lib/saveBlob";

function time(stamp?:number|string) {
  if(!stamp)return "暂无记录";
  return new Date(typeof stamp==="number"?stamp*1000:stamp).toLocaleString("zh-CN",{hour12:false});
}
const size=(bytes:number)=>bytes>=1073741824?(bytes/1073741824).toFixed(1)+" GB":(bytes/1048576).toFixed(1)+" MB";
const sources:Record<string,string>={api:"领星 API",web:"本机领星账号"};
const labels:Record<string,string>={listing:"商品列表",settlement:"结算",fba:"FBA 库存",performance:"产品表现",
  promotion_calendar:"活动日历",own:"自有商品",competitor:"竞品",market:"市场看板",keyword:"关键词",
  campaign:"广告活动",terms:"搜索词",keywords:"广告关键词",products:"推广商品",queries:"搜索词",targets:"投放目标"};
const states:Record<string,string>={idle:"待执行",queued:"排队中",running:"读取中",done:"完成",complete:"完成",partial:"部分成功",failed:"失败",stopped:"已停止"};
const label=(key:string)=>labels[key]||key.replace(/^(\w+?)_(\d+)d$/,(_,k,n)=>(labels[k]||k)+" · "+n+" 天");
const active=(plan:WebRefresh)=>["queued","running"].includes(plan.status);

export default function DataHealth() {
  const [data,setData]=useState<Health>();
  const [refresh,reload]=useState(0);
  const [msg,notice]=useState("");
  const [error,setError]=useState("");
  const [busy,mark]=useState(false);
  const [password,setPassword]=useState("");
  useEffect(()=>{
    let live=true;
    let timer:number|undefined;
    async function load() {
      try {
        const next=await dataHealth();
        if(!live)return;
        if(!next?.plans || !next.datasets)throw new Error("数据健康服务尚未就绪");
        setData(next);setError("");
        if(next.plans.some(active)||next.preheat.running||next.datasets.api?.progress?.running)timer=window.setTimeout(load,10000);
      } catch(e) {if(live)setError(errText(e,"暂时无法核对数据，请刷新重试"));}
    }
    void load();
    return ()=>{live=false;window.clearTimeout(timer);};
  },[refresh]);
  async function run(work:()=>Promise<string>) {
    if(busy)return;
    mark(true);notice("");
    try {notice(await work());reload(n=>n+1);}
    catch(e) {notice(errText(e,"操作未完成，请刷新后核对状态"));}
    finally {mark(false);}
  }
  async function fill(mode:string,d:Dataset) {
    if(mode==="web") {
      const plan=await saveRefresh({scope:"performance",site:"",rev:d.revision} as WebRefresh,
        "ensure","08:00","UTC",[d.start,d.end,0].join("/"));
      if(plan.status==="stopped")return "已手动停止，请到经营分析点击刷新后恢复。";
      return plan.detail||states[plan.status];
    }
    await biSync(false);
    return "已请求 API 同步，按当前设置补齐日表。";
  }
  async function backup() {
    return "已完成预检，文件保存在 "+await mediaBackup();
  }
  async function key() {
    const passphrase=password;
    setPassword("");
    saveBlob(await backupKey(passphrase),"ivyea-master.enc");
    return "已请求下载加密密钥，请与备份包分开保管，并保存好口令。";
  }
  if(!data)return <p className="gw-hint" role="status">{error||"正在核对本机快照…"}</p>;
  const {backup:b,resources:r,space:s,preheat:heat}=data;
  const last=heat.last_result;
  return <section className="gw-health" aria-label="数据健康中心">
    <div className="cmx-box">
      <div className="cmx-row"><h3>数据健康中心</h3><Link className="gw-text" to="/warehouse?tab=connect">管理账号</Link></div>
      <p className="cmx-sub">{time(data.as_of)} 核对本机快照 · 当前偏好为{sources[data.preferred]}。两套店铺分别统计，切换来源不会合并数据。</p>
      {data.channels.map((c,i)=><div className="gw-hline" key={i}>
        <strong>{c.name} {c.account&&"· "+c.account}</strong>
        <span>{c.grant_state?grantLabels[c.grant_state]:c.ready==null?"待验证":c.ready?c.account?"已授权":"已连接":"未连接"} · {time(c.at)}</span>
        {c.reason&&<small>{c.reason}</small>}
      </div>)}
    </div>
    {(msg||busy||error)&&<p className="gw-hint" role="status">{error||(busy?"正在处理，请稍候…":msg)}</p>}
    <div className="gw-datasets">{Object.entries(data.datasets).map(([mode,d])=>
      <article className="cmx-box" key={mode}>
        <div className="cmx-row"><h3>{sources[mode]}</h3><Link className="gw-text" to={"/bi?source="+mode}>经营分析</Link></div>
        {(d.error||d.progress?.last_error)&&<p className="cmx-error">{d.error||d.progress?.last_error}</p>}
        {d.progress?.running&&<p role="status">正在同步 {d.progress.done} / {d.progress.total||"核对店铺中"}</p>}
        {d.stores&&<>
          <div className="gw-hline"><b>{d.stores.length} 家店 · {d.rows.toLocaleString()} 行 · {d.currency}</b>
            <span>{d.first?d.first+" 至 "+d.last:"尚无经营日表"}</span>
            <small>最近成功读取 · {time(d.fetched)}</small>
          </div>
          {!!d.stores.length&&<details><summary>查看店铺、站点和覆盖范围</summary>
            {d.stores.map(x=><div className="gw-hline" key={x.sid}><strong>{x.group&&x.group+" · "}{x.name}</strong>
              <span>{x.site} · {x.currency} · {x.days} 天</span>
              {x.first&&<small>{x.first} 至 {x.last}</small>}</div>)}</details>}
          <div className="gw-hline"><strong>近 7 天对账 · {d.check}</strong><span>{d.start} 至 {d.end}</span>
            <small>核对日表、店铺、商品和父体的销售额、销量、订单、广告花费与毛利。{d.compared?"已核对上期与增量。":"两期齐全后核对环比。"}</small>
            {!!d.missing.length&&<><small>缺失或待确认的日期 {d.missing.join("、")}</small>
              <button className="dsx-btn sm" type="button" disabled={busy||d.progress?.running} onClick={()=>void run(()=>fill(mode,d))}>{mode==="web"?"补齐近 7 天":"按 API 设置同步"}</button></>}
          </div>
        </>}
      </article>)}</div>
    <section className="cmx-box">
      <h3>后台刷新</h3>
      {data.plans.map(job=><div className="gw-hline" key={job.scope+job.site}>
        <strong>{label(job.scope)} {job.site} · {states[job.status]}</strong>
        <span>{!!job.total&&job.done+" / "+job.total+" · "}{time(job.updated)}</span>
        {job.detail&&<small>{job.detail}</small>}
        {job.status==="queued"&&!!job.retry_at&&job.retry_at>data.as_of&&<small>预计重试 {time(job.retry_at)}</small>}
        {!!job.enabled&&<small>下次计划 {time(job.due)}</small>}
        {active(job)&&<button className="dsx-btn sm" type="button" disabled={busy} onClick={()=>void run(async()=>{
          await saveRefresh(job,"stop",job.clock,job.zone||"UTC");return "已停止后续读取，保留已有数据。";
        })}>停止本次刷新</button>}
      </div>)}
      <div className="gw-hline"><strong>API 看板预热 · {heat.running?"执行中":!heat.enabled?"已关闭":last?states[last.status||""]||(last.ok?"完成":"失败"):"待执行"}</strong>
        <span>{time(heat.last_finished_at)}</span>{last?.error&&<small>{last.error}</small>}</div>
      {!!data.reports.length&&<details><summary>本机报表 · {data.reports.length} 份</summary>
        {data.reports.map(t=><div key={t.scope} className="gw-hline"><strong>{label(t.scope)} · {t.rows} 行</strong>
          <span>{t.stale?"已过期 · ":""}{time(t.fetched)}</span>
          <small>{t.period?.join(" 至 ")||"来源未标日期"}{t.skipped?" · 已跳过 "+t.skipped+" 行":""}</small></div>)}</details>}
    </section>
    <section className="cmx-box">
      <h3>存储与历史资源</h3>
      <p>数据保存在运行工作台的设备，磁盘剩余 {size(s.free)} / {size(s.size)}。{s.free/s.size<0.15&&"空间偏低，请检查大文件和手动备份。"}</p>
      <p className="cmx-sub">本机数据仓 {size(s.warehouse)} · API 经营库 {size(s.bi)}。网页产品表现保留 730 天，店铺报表可复用 90 天，超过 24 小时标为过期。普通查询按指标有效期复用。网页每日观测保留到手动清理，其他来源每日观测保留 90 天。</p>
      <p className="cmx-sub">{r.error||("已删除项目下有 "+r.images+" 张图片、"+r.copy+" 条文案任务，已归档保留。知识库有 "+r.missing+" 条上传记录找不到文件，"+r.approvals+" 条审批缺少原会话。")}</p>
      <details><summary>备份与恢复预检 · {b.count||0} 份</summary>
        <p>{b.error||(!b.created?"暂无备份":time(b.created)+" · "+(b.verified?"已通过恢复预检":"旧包未记录预检")+" · "+(b.media?"包含媒体":"未含媒体")+" · "+(b.key?"包含加密密钥":"未含密钥"))}</p>
        <p className="cmx-sub">日常备份保留最近 7 份。含媒体的手动备份单独保存在服务端，需自行归档。备份包包含业务数据，只有单独导出的主密钥使用口令加密。</p>
        <button type="button" disabled={busy} className="dsx-btn sm" onClick={()=>void run(backup)}>创建含媒体的备份</button>
        <label>密钥保护口令<input autoComplete="new-password" type="password" value={password} minLength={12} maxLength={1024} placeholder="至少 12 个字符" onChange={e=>setPassword(e.target.value)}/></label>
        <button type="button" disabled={busy||password.trim().length<12} className="dsx-btn sm" onClick={()=>void run(key)}>单独下载加密密钥</button>
      </details>
    </section>
  </section>;
}
