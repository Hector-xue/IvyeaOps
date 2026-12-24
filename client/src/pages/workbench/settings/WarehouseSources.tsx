import { Suspense, useState } from "react";
import { CheckCircle, Monitor } from "lucide-react";
import { setupBridge, setupMember, type MemberSource, type MemberState, type ShopBridge } from "../../../api/dataSources";
import { errText } from "../../../lib/errText";
import { lazyRetry } from "../../../lib/lazyRetry";
import { showSettingsSection } from "../../../lib/settingsNav";
import { CopyBlock, WarehouseDownloads } from "./WarehouseHelp";

const CustomDataSources = lazyRetry(() => import("./CustomDataSources"));

type Saved = (source:string, active:boolean)=>Promise<void>;
type Access = {row:MemberSource; nodes:MemberState["nodes"]; files:MemberState["downloads"]; onSave:Saved};

function Website({row,nodes,files,onSave}:Access) {
  const [node,setNode] = useState(row.node);
  const [limit,setLimit] = useState(String(row.cap));
  const [approved,setApproved] = useState(false);
  const [demand,setDemand] = useState(row.on_demand);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [site,setSite] = useState("US");
  const [kind,setKind] = useState("asin");
  const provider = row.source.split(":")[1];
  const store = provider==="lingxing";
  const eligible = nodes.filter(n=>n.types.includes(row.task_type) && n.member_scopes?.some(s=>s.startsWith(provider+":")));
  const selected = eligible.find(n=>n.id===node);
  const scopes = selected?.member_scopes?.filter(v=>v.startsWith(provider+":"));
  const ok = approved && !!selected && Number.isInteger(+limit) && +limit>=1 && +limit<=40;
  const validCommand = /^[A-Z]{2}$/.test(site) && Number.isInteger(+limit) && +limit>=1 && +limit<=40;
  async function change(enabled:boolean) {
    setBusy(true);setError("");
    try {
      await setupMember(row.source,{enabled,approved:enabled && approved,node,cap:enabled?Number(limit):row.cap,
        on_demand:enabled && !store && demand});
      setApproved(false);
      await onSave(row.source,enabled);
    } catch(e) { setError(errText(e,"无法保存授权")); }
    finally { setBusy(false); }
  }
  return <article className="cmx-box gw-member">
    <div className="cmx-row"><Monitor size={17}/><h3>{row.label}</h3>
      <span className="cmx-tag">{row.enabled?"已开启":row.reason?"已暂停":"未开启"}</span>
      {row.enabled && <button className="dsx-btn sm cmx-refresh gw-disable" type="button" disabled={busy}
        onClick={()=>void change(false)}>关闭并取消查询</button>}</div>
    <small>今日已派 {row.today} / {row.cap} 次 · 本月成功 {row.monthly} 次 · 复用 {row.reused} 次</small>
    {row.reason && <p className="cmx-warn">{row.reason}</p>}
    <p>网站可能限制自动化操作，违规访问有停用账号风险。请先核对
      {provider==="sellersprite" ? <a className="cmx-link" href="https://www.sellersprite.com/v3/knowledge/article/terms" target="_blank" rel="noreferrer">卖家精灵条款</a> :
        provider==="helium10" ? <a className="cmx-link" href="https://www.helium10.com/terms-and-conditions/" target="_blank" rel="noreferrer">Helium 10 条款</a> :
        <a className="cmx-link" href="https://www.lingxing.com/help/article/listing1" target="_blank" rel="noreferrer">领星商品列表说明</a>}
      ，取得对应的自动化访问许可后再登记。网站密码只在电脑的专用浏览器里输入。</p>
    <WarehouseDownloads files={files} setup/>
    <details open={!eligible.length} className="gw-setup">
      <summary>第一步　在 Windows 电脑上登记查询页</summary>
      <p>准备 Windows 电脑、64 位 Python 3.12（含 py 启动器）及 Edge 或 Chrome。{!files?.windows && "如需配套安装包，请向工作台部署人员索取。"}</p>
      <ol className="gw-steps">
        <li>在 <button type="button" className="gw-text" onClick={()=>showSettingsSection("desk")}>电脑节点</button> 添加电脑。完整解压配套的 Windows 包，双击「数据仓助手.cmd」，按菜单安装、配对。配对需要工作台 HTTPS 地址和一次显示的电脑令牌。</li>
        <li>在助手里选「登记网页」，选择{row.label}和站点。输入 ALLOW 后自己登录，仅保留一个查询页。{store?"使用 Listing 列表，选择 ASIN 搜索，显示店铺、MSKU、ASIN 和所需指标，按提示登记店铺全名。":"ASIN 与关键词要分别登记，确认页面有对应的输入框和查询按钮。"}核对无误输入 SAVE。</li>
        <li>在助手里选「启动节点」，保持窗口运行、电脑解锁。返回本页点「刷新」。新增登记后需重启节点。</li>
      </ol>
      <details><summary>已装好节点，使用命令行登记</summary>
        <p className="cmx-sub">在解压目录打开 PowerShell，确认已安装 desk 和 member 组件。工作台和电脑各有上限，以先达到的为准。</p>
        <div className="cmx-grid">
          <label>站点<input maxLength={2} value={site} onChange={e=>setSite(e.target.value.toUpperCase().replace(/[^A-Z]/g,""))}/></label>
          {!store && <label>登记类型<select value={kind} onChange={e=>setKind(e.target.value)}>
            <option value="asin">ASIN</option><option value="keyword">关键词</option>
          </select></label>}
        </div>
        {validCommand && <CopyBlock text={`.\\.venv\\Scripts\\ivyea.exe node member --app ${provider} --site ${site} --lookup ${kind} --limit ${+limit}`}/>}
        <CopyBlock text={`.\\.venv\\Scripts\\ivyea.exe node run --member-only --server (Read-Host "工作台 HTTPS 根地址")`}/>
      </details>
    </details>
    <h4>第二步　绑定电脑并授权</h4>
    <fieldset disabled={busy}>
      {!eligible.length && <p className="gw-hint">还没有电脑登记这个来源。完成第一步后，刷新查看已登记的电脑。</p>}
      <div className="cmx-grid">
        <label>已登记的电脑<select className="gw-node" value={selected?node:""} onChange={e=>{setNode(e.target.value);setApproved(false);}}>
          <option value="">请选择</option>
          {eligible.map(n=><option key={n.id} value={n.id}>{n.name} · {n.locked?"已锁屏":n.online?"在线":"离线"}</option>)}
        </select></label>
        <label>每天最多派发 1 至 40 次<input inputMode="numeric" value={limit} maxLength={2}
          onChange={e=>setLimit(e.target.value.replace(/\D/g,""))}/></label>
      </div>
      {!!scopes?.length && <span className="cmx-row"><CheckCircle size={16}/>已登记 {scopes.map(s=>s.split(":")[2]+(s.includes(":asin:")?" ASIN":" 关键词")).join("、")}</span>}
      {!store && <label className="cmx-checkbox"><input className="gw-demand" type="checkbox" checked={demand} onChange={e=>setDemand(e.target.checked)}/>
        允许看板、调研和打法推荐在我手动查单条且仓内缺数据时唤起电脑。关闭时这些页面仅读库。</label>}
      <label className="cmx-checkbox"><input className="gw-consent" type="checkbox" checked={approved} onChange={e=>setApproved(e.target.checked)}/>
        我已取得网站的自动访问许可，了解账号风险，允许这台电脑进行只读查询。</label>
      {row.enabled && <small>重新保存会更新授权并隔离原记录，请确认需要调整后再操作。</small>}
      <div className="cmx-row"><button type="button" className="dsx-btn primary gw-grant" disabled={!ok} onClick={()=>void change(true)}>
        {row.enabled?"更新授权":"开启此来源"}</button>
        <small>同一来源两次派发间隔 20 至 40 秒。每日按 UTC 计算，派发失败也计入。</small></div>
    </fieldset>
    <details><summary>如何停止电脑端授权</summary>
      <p>先在此处关闭来源，再用助手关闭本机授权，或在解压目录执行下方命令。若要注销网站，请在专用浏览器里退出。</p>
      <CopyBlock text={`.\\.venv\\Scripts\\ivyea.exe node member --app ${provider} --disable`}/>
    </details>
    {error && <p className="cmx-error" role="alert">{error}</p>}
  </article>;
}

function Bridge({state,onSave}:{state:ShopBridge;onSave:Saved}) {
  const [endpoint,setEndpoint]=useState(state.endpoint);
  const [token,setToken]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const local = /^http:\/\/(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?\//i.test(endpoint);
  async function save(enabled:boolean) {
    if (!enabled && !window.confirm("移除领星自建接口及保存的令牌？这个接口的旧记录会停止显示。")) return;
    setBusy(true); setError("");
    try {
      await setupBridge(enabled ? {enabled,endpoint:endpoint.trim(),token:token.trim()} : {enabled});
      setToken("");
      await onSave("rest:lingxing",enabled);
    } catch (e) { setError(errText(e,"保存接口失败")); }
    finally { setBusy(false); }
  }
  return <section className="cmx-box gw-bridge">
    <div className="cmx-row"><h3>领星自建 API</h3><span className="cmx-tag">{state.enabled?"已登记":"未登记"}</span></div>
    <p>适合已有只读商品接口的用户。没有接口时可以直接选「领星网页」。保存仅登记地址，查商品时才会发请求。</p>
    <fieldset disabled={busy}>
      <label>单品查询地址<input className="gw-endpoint" type="url" placeholder="https://api.example.com/v1/item" maxLength={1024}
        value={endpoint} onChange={e=>{setEndpoint(e.target.value);setToken("");}} autoComplete="off"/></label>
      <label>接口签发的只读令牌（Bearer）<input className="gw-token" type="password" value={token} autoComplete="new-password"
        placeholder={state.has_token ? "已加密保存。重新登记需要再填" : "不要填网站密码或 Cookie"} onChange={e=>setToken(e.target.value)}/></label>
      <small>工作台服务器连接此地址。只允许 HTTPS，同机回环地址可用 HTTP。127.0.0.1 指运行工作台的机器。重新登记后旧缓存失效。</small>
      <div className="cmx-row"><button className="dsx-btn primary gw-bind" type="button" disabled={!endpoint.trim() || (!local && !token.trim())}
        onClick={()=>void save(true)}>保存只读接口</button>
        {state.enabled && <button className="dsx-btn" type="button" onClick={()=>void save(false)}>移除接口</button>}</div>
    </fieldset>
    {error && <p className="cmx-error" role="alert">{error}</p>}
    <details><summary>给接口开发者的请求与返回示例</summary>
      <p>填完整路径。工作台附加 shop、site、asin 三个查询参数。返回同一家店、站点和 ASIN 的一个对象，MSKU 必填。至少提供一项指标。缺失项请省略，库存 0 可保留。</p>
      <CopyBlock text={"GET /v1/item?shop=Demo-US&site=US&asin=B0TESTA123"}/>
      <CopyBlock text={JSON.stringify({data:{shop:"Demo-US",site:"US",asin:"B0TESTA123",msku:"BAG-01",fba_available:0,units_30d:13,price:19.99}},null,2)}/>
    </details>
  </section>;
}

export function WarehouseSources({state,onSave,initial}:{state:MemberState;onSave:Saved;initial:string}) {
  const [picked,setPicked]=useState(initial);
  const selected = state.channels.find(r=>r.source===picked);
  return <>
    <nav className="gw-sources" aria-label="接入方式">
      {[...state.channels.map(r=>[r.source,r.label,r.enabled?"已开启":r.reason?"已暂停":"未开启"]),
        ["rest:lingxing","领星自建 API",state.bridge.enabled?"已登记":"未登记"],["custom","其他市场接口","REST / MCP"]].map(([id,name,status])=>
          <button className="gw-choice" type="button" key={id} aria-pressed={picked===id} onClick={()=>setPicked(id)}>
            <b>{name}</b><span>{status}</span>
          </button>)}
    </nav>
    {selected && <Website key={picked+selected.enabled+selected.cap+selected.node+selected.on_demand} row={selected} nodes={state.nodes} files={state.downloads} onSave={onSave}/>}
    {picked==="rest:lingxing" && <Bridge key={String(state.bridge.enabled)} state={state.bridge} onSave={onSave}/>}
    {picked==="custom" && <Suspense fallback={<p>正在加载…</p>}><CustomDataSources/></Suspense>}
  </>;
}
