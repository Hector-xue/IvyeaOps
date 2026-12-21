import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Database, Monitor, RefreshCw, Search } from "lucide-react";
import { gatewayCatalog, gatewayDays, lookupData, members, setupMember } from "../../../api/dataSources";
import type { GatewayCatalog, GatewayResult, MemberSource, MemberState } from "../../../api/dataSources";
import { loadCustomDataSources } from "../../../lib/dataSource";
import { errText } from "../../../lib/errText";
import "../commerce/commerce.css";

function Website({ row, nodes, onSave }: {row: MemberSource; nodes: MemberState["nodes"]; onSave: (s: MemberState)=>void}) {
  const [node,setNode] = useState(row.node);
  const [cap,setCap] = useState(String(row.cap));
  const [approved,setApproved] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const provider = row.source.split(":")[1];
  const eligible = nodes.filter(n=>n.types.includes(row.task_type) && n.member_scopes?.some(v=>v.startsWith(provider+":")));
  const scopes = eligible.find(n=>n.id===node)?.member_scopes?.filter(v=>v.startsWith(provider+":"));
  async function change(enabled:boolean) {
    setBusy(true); setError("");
    try {
      const updated = await setupMember(row.source,{enabled,approved:enabled && approved,node,cap:enabled?Number(cap):row.cap});
      setApproved(false);
      onSave(updated);
      void loadCustomDataSources(true);
    } catch(e) { setError(errText(e,"无法保存授权")); }
    finally { setBusy(false); }
  }
  const ok = approved && eligible.some(n=>n.id===node) && Number.isInteger(+cap) && +cap>=1 && +cap<=40;
  return <article className="cmx-rule gw-member">
    <div className="cmx-row"><h4>{row.label}</h4>
      <span className="cmx-tag">{row.enabled?"已开启":row.reason?"已暂停":"关闭"}</span></div>
    <div>本月成功 {row.monthly} 次 / 派发 {row.attempts} 次</div>
    <small>今日派发 {row.today} / {row.cap} · 复用 {row.reused} 次 · 估计省 {row.saved} 点</small>
    {!!scopes?.length && <small>已登记 {scopes.map(s=>s.split(":")[2]+(s.includes(":asin:")?" ASIN":" 关键词")).join("、")}</small>}
    {row.reason && <div className="cmx-warn">{row.reason}</div>}
    {row.enabled && <button type="button" className="dsx-btn sm" disabled={busy} onClick={()=>void change(false)}>
      关闭并取消查询</button>}
    <details>
      <summary>{row.enabled?"调整上限或更换电脑":"登记电脑并授权"}</summary>
      <fieldset disabled={busy}>
        <p className="cmx-sub">在已配对电脑安装浏览器支持后运行。自己在新窗口登录，打开目标工具页，按提示确认。查询关键词时把 asin 换成 keyword。</p>
        <pre>ivyea node member --app {provider} --site US --lookup asin --limit {cap || "10"}</pre>
        <label>已在本机授权的电脑<select value={node} onChange={e=>setNode(e.target.value)}>
          <option value="">请选择</option>
          {eligible.map(n=><option key={n.id} value={n.id}>{n.name} · {n.locked?"已锁屏":n.online?"在线":"离线"}</option>)}
        </select></label>
        {eligible.length===0 && <Link className="cmx-link" to="/hub-settings#desk">查看配对与本机节点</Link>}
        <label>每天最多派发 1 至 40 次<input inputMode="numeric" value={cap} maxLength={2}
          onChange={e=>setCap(e.target.value.replace(/\D/g,""))}/></label>
        <label className="cmx-checkbox"><input type="checkbox" checked={approved} onChange={e=>setApproved(e.target.checked)}/>
          我已取得该网站自动访问许可，了解账号风险，并同意在这台电脑执行只读查询。</label>
        <button type="button" className="dsx-btn sm primary" disabled={!ok} onClick={()=>void change(true)}>
          {row.enabled?"保存授权":"开启此通道"}</button>
        <p className="cmx-sub">在电脑端关闭本机授权</p>
        <pre>ivyea node member --app {provider} --disable</pre>
      </fieldset>
    </details>
    {error && <div className="cmx-warn" role="alert">{error}</div>}
  </article>;
}

function Result({data}:{data:GatewayResult}) {
  const view = typeof data.data === "object" && data.data!==null && !Array.isArray(data.data) ?
    Object.entries(data.data).filter(([k,v])=>!["raw_report","data_source","error","marketplace"].includes(k)
      && (typeof v==="string" || typeof v==="number")).slice(0,20) : [];
  const labels:Record<string,string> = {monthly_sales:"月销量",search_volume:"月搜索量",asin:"ASIN",title:"标题",brand:"品牌",
    est_sales:"预估月销量",price:"价格",keyword:"关键词",bsr:"BSR",rating:"评分",review_count:"评论数"};
  return <section className="cmx-box gw-result" aria-live="polite">
    <div className="cmx-row"><span className="cmx-tag">{data.cached ? "已复用" : data.coalesced ? "合并查询" : "本次获取"}</span>
      <b>{data.source_name} · {data.site}</b></div>
    <small>{new Date(data.fetched_at).toLocaleString()} · 有效 {data.ttl_days} 天 · {data.definition}</small>
    {view.length>0 && <dl className="cmx-kv">{view.map(([k,v])=><div key={k}><dt>{labels[k] || k}</dt><dd>{String(v)}</dd></div>)}</dl>}
    {data.warnings.map(w=><small key={w}>{w}</small>)}
    <details><summary>查看字段</summary><pre>{JSON.stringify(data.data,null,2)}</pre></details>
  </section>;
}

export default function DataGateway() {
  const [config,setConfig] = useState<GatewayCatalog>();
  const [state,setState] = useState<MemberState>();
  const [cap,setCap] = useState("monthly_sales");
  const [source,setSource] = useState("auto");
  const [site,setSite] = useState("US");
  const [query,setQuery] = useState("");
  const [cacheOnly,setCacheOnly] = useState(true);
  const [days,setDays] = useState("");
  const [result,setResult] = useState<GatewayResult>();
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const [notice,setNotice] = useState("");
  async function load() {
    try {
      const [cat,details]=await Promise.all([gatewayCatalog(),members()]);
      setConfig(cat); setState(details);
    } catch(e) { setError(errText(e,"读取按需查询设置失败")); }
  }
  useEffect(()=>{ void load(); },[]);
  const spec = config?.capabilities.find(c=>c.key===cap);
  const sources = (config?.sources || []).filter(s=>s.capabilities.includes(cap));
  const web = ["home_asin_pulse","home_keyword_pulse","monthly_sales","search_volume","product_detail"].includes(cap)
    ? (state?.channels || []).filter(s=>s.enabled) : [];
  const usable = source==="auto" || sources.some(s=>s.id===source) || web.some(s=>s.source===source);
  const asin = spec?.kind==="asin";
  const member = web.find(s=>s.source===source);
  const machine = state?.nodes.find(n=>n.id===member?.node);
  const canSend = !member || cacheOnly || (machine?.online && !machine.locked &&
    machine.member_scopes?.includes(source.split(":")[1]+":"+spec?.kind+":"+site));
  function reset() { setResult(undefined); setNotice(""); setError(""); }
  async function run() {
    if (!spec || !usable || !canSend || busy) return;
    setBusy(true); reset();
    try { setResult(await lookupData(cap,{[spec.kind]:query.trim(),source,site,cache_only:cacheOnly})); }
    catch(e){ setError(errText(e,"查询未完成")); }
    finally { await load(); setBusy(false); }
  }
  async function save() {
    reset(); setBusy(true);
    try {
      await gatewayDays({[cap]:Number(days)}); await load(); setDays(""); setNotice("已保存当前指标的有效期。");
    } catch(e) { setError(errText(e,"未能更新有效期")); }
    finally { setBusy(false); }
  }
  if (!state || !config || !spec) return <div className="cmx">{error || "读取数据来源和授权状态…"}</div>;
  return <div className="cmx gw-panel">
    <section className="cmx-box">
      <div className="cmx-row"><Database size={17}/><h3>按需查询</h3>
        <button className="dsx-btn sm cmx-refresh" type="button" disabled={busy} onClick={()=>void load()}><RefreshCw size={14}/>刷新</button></div>
      {!config.enabled && <p className="cmx-warn">数据仓已关闭，无法读取缓存，新结果也不会入库。</p>}
      <fieldset disabled={busy}>
        <div className="cmx-grid">
          <label>指标<select className="gw-cap" value={cap} onChange={e=>{
            reset();setCap(e.target.value);setSource("auto");setQuery("");setDays("");setCacheOnly(true);
          }}>{config.capabilities.map(c=><option value={c.key} key={c.key}>{c.label}</option>)}</select></label>
          <label>来源<select className="gw-source" value={usable?source:""} onChange={e=>{reset();setSource(e.target.value);setCacheOnly(true);}}>
            {!usable && <option value="">请重新选择</option>}
            <option value="auto">自动 · 仅接口</option>{sources.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}
            {web.map(s=><option key={s.source} value={s.source}>{s.label}</option>)}
          </select></label>
          <label>站点<input maxLength={2} value={site} onChange={e=>{reset();setSite(e.target.value.toUpperCase());}}/></label>
          <label>{asin?"ASIN":"关键词"}<input className="gw-input" value={query} maxLength={asin?10:120}
            onChange={e=>{reset();setQuery(e.target.value);}}/></label>
        </div>
        <small>{spec.definition} · 有效 {spec.days} 天</small>
        <label className="cmx-checkbox"><input type="checkbox" checked={cacheOnly} onChange={e=>{reset();setCacheOnly(e.target.checked);}}/>
          只读数据仓。取消勾选后，缺少结果时会调用所选来源，可能扣点。</label>
        {!canSend && <small className="cmx-warn">请确认电脑已在线、解锁并登记此站点的{asin?" ASIN ":"关键词"}查询。</small>}
        <div className="cmx-row"><button type="button" className="dsx-btn primary gw-search" disabled={busy || !usable || !canSend ||
          !/^[A-Z]{2}$/.test(site) || (asin ? !/^[A-Za-z0-9]{10}$/.test(query.trim()) : !query.trim())} onClick={()=>void run()}>
          <Search size={15}/>{busy?"请稍候…":cacheOnly?"查数据仓":source.startsWith("web:")?"派发一次会员查询":"按需取数"}</button>
          <span className="cmx-sub">自动选择以有效缓存为先，单次只查一家。</span></div>
        <details><summary>调整当前指标的有效期</summary>
          <div className="cmx-row"><label>有效天数<input inputMode="numeric" placeholder={String(spec.days)} maxLength={2}
            value={days} onChange={e=>setDays(e.target.value.replace(/\D/g,""))}/></label>
            <button type="button" className="dsx-btn sm cmx-submit" disabled={+days<1 || +days>90} onClick={()=>void save()}>保存 1 至 90 天</button>
          </div></details>
      </fieldset>
      {notice && <small>{notice}</small>}{error && <div className="cmx-error" role="alert">{error}</div>}
    </section>
    {result && <Result data={result}/>}
    <section className="cmx-box gw-members">
      <div className="cmx-row"><Monitor size={17}/><h3>网页会员</h3><span className="cmx-sub">默认关闭</span></div>
      <p>网站可能禁止未经授权的自动访问，存在账号停用风险。请先核对
        <a className="cmx-link" href="https://www.sellersprite.com/en/help/terms" target="_blank" rel="noreferrer">卖家精灵条款</a>和
        <a className="cmx-link" href="https://www.helium10.com/terms-and-conditions/" target="_blank" rel="noreferrer">Helium 10 条款</a>。
        建议优先选用授权接口。</p>
      <p className="cmx-sub">只在上方明确选定网页来源时派发。看板、调研和打法推荐仅使用入库结果。登录失效、验证码或账号警告会暂停查询并通知。省点按一次单项缓存复用约 1 个 Sorftime 点估算。</p>
      <div className="cmx-grid">{state.channels.map(row=><Website key={row.source+row.enabled+row.cap+row.node}
        row={row} nodes={state.nodes} onSave={s=>{setState(s);reset();setCacheOnly(true);}}/>)}</div>
    </section>
  </div>;
}
