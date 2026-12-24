import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, Boxes, ChartNoAxesCombined, Database, RefreshCw, Search, Store, Tag } from "lucide-react";
import StoreReports, { StoreTickets } from "./StoreReports";
import { Segmented } from "../../../components/ds";
import FieldSelect, { siteOptions } from "../../../components/ds/FieldSelect";
import { errText } from "../../../lib/errText";
import { lookupData, readProducts, shopProducts, warehouseSwitch, type ShopProducts } from "../../../api/dataSources";
import { WarehouseLogin } from "../settings/WarehouseLogin";
import { rememberStoreSource } from "./StoreSource";
import StoreInventory from "./StoreInventory";
import WarehouseRefresh from "./WarehouseRefresh";
import "../commerce/commerce.css";
import "../settings/warehouse.css";
import "./store-products.css";

type Request = {shop:string; site:string; asin:string};
function SingleProduct({data, disabled, onRead}:{
  data:ShopProducts; disabled:boolean; onRead:(v:Request)=>void;
}) {
  const shops = [...new Set(data.rows.map(r=>r.shop))];
  const [shop,setShop] = useState(shops.length===1?shops[0]:"");
  const [site,setSite] = useState(data.rows[0]?.site || "US");
  const [asin,setAsin] = useState("");
  const valid = !!shop.trim() && /^[A-Z0-9]{10}$/.test(asin);
  return <form className="stp-single" onSubmit={e=>{
    e.preventDefault();
    if (valid && !disabled) onRead({shop:shop.trim(),site,asin});
  }}>
    <label>店铺全名<FieldSelect title="店铺全名" value={shop} editable maxLength={64} placeholder="与领星列表一致"
      options={shops.map(value=>({value,label:value}))} onChange={setShop} disabled={disabled}/></label>
    <label>站点<FieldSelect title="站点" onChange={setSite} value={site} options={siteOptions(data.sites)} disabled={disabled}/></label>
    <label>ASIN<input value={asin} disabled={disabled} maxLength={200} placeholder="10 位 ASIN 或商品链接"
      onChange={e=>{const text=e.target.value.trim().toUpperCase();
        setAsin(text.match(/\/(?:DP|GP\/PRODUCT)\/([A-Z0-9]{10})(?:\b|$)/)?.[1] || text);}}/></label>
    <button type="submit" className="dsx-btn primary" disabled={!valid || disabled}>查询商品</button>
    <small>先找本机已有的记录，缺少时用领星网页查 1 次。</small>
  </form>;
}

export default function StoreProducts({initial,tab,focusTicket}:{initial?:ShopProducts;tab:string;focusTicket:string}) {
  const inventory=tab==="inventory";
  const [stock,setStock]=useState<"products"|"fba">("products");
  const [data,setData] = useState(initial);
  const opening = useRef(initial);
  const loaded=!!data;
  const [busy,setBusy] = useState("");
  const [error,setError] = useState("");
  const [note,setNote] = useState("");
  const [login,setLogin] = useState<"listing"|"account"|null>(null);
  const [single,setSingle] = useState(false);
  const [retry,setRetry] = useState(0);
  const [focus,setFocus] = useState<Request>();
  const [reset,setReset] = useState(0);
  const seq = useRef(0);
  const account = data?.account;
  const previousGrant = useRef(initial?.account.rev);
  const connected = account?.enabled && data?.enabled;
  const count = data?.rows.length || 0;
  const receive = useCallback((result:ShopProducts)=>{
    if (previousGrant.current !== result.account.rev || !result.enabled || result.rows.length===0) {
      setFocus(undefined);setNote("");
    }
    previousGrant.current=result.account.rev;
    setData(result);
    setRetry(result.account.retry_in);
  },[]);
  // 读本机状态不会打开领星。切回窗口时核实授权，丢弃早于手动操作发起的响应。
  const refresh = useCallback(async (preserveError=false)=>{
    const id=++seq.current;
    try {
      const result=await shopProducts();
      if (id!==seq.current) return;
      receive(result);
      if(!preserveError) setError("");
    } catch(e) {
      if(id!==seq.current)return;
      setData(undefined);
      setError(errText(e,"未能读取本机店铺记录，请重试。"));
    }
  },[receive]);
  useEffect(()=>{
    if (new URLSearchParams(window.location.search).get("source")==="web") rememberStoreSource("web");
    if (opening.current) receive(opening.current); else void refresh();
    return ()=>{seq.current++;};
  },[receive,refresh]);
  useEffect(()=>{
    if (busy || login) return;
    const check=()=>{if(!document.hidden)void refresh(loaded);};
    window.addEventListener("focus",check);
    document.addEventListener("visibilitychange",check);
    const timer=window.setInterval(check,60000);
    return ()=>{
      window.removeEventListener("focus",check);
      document.removeEventListener("visibilitychange",check);
      clearInterval(timer);
    };
  },[busy,login,refresh,loaded]);
  useEffect(()=>{
    if(!retry)return;
    const timer=setTimeout(()=>setRetry(n=>Math.max(0,n-1)),1000);
    return ()=>clearTimeout(timer);
  },[retry]);
  async function run(kind:"enable"|"list"|"item", revision?:string, query?:Request) {
    if(busy)return;
    const id=++seq.current;
    setNote("");setError("");setBusy(kind);
    try {
      if(kind==="list" && revision) {
        const result=await readProducts(revision);
        if(seq.current!==id)return;
        receive(result);
        setNote("本次读取 "+result.imported+" 条商品"+(result.skipped?"，跳过 "+result.skipped+" 条无法核对的记录":"")+"。");
      } else {
        if(kind==="enable") await warehouseSwitch(true);
        if(query && revision) {
          const result=await lookupData("lingxing_item",{...query,source:"web:lingxing",revision});
          if(seq.current!==id)return;
          if(!result.persisted) throw new Error("商品未能保存到本机，请检查数据仓状态。");
          setNote(query.asin+(result.cached?" 已复用本机记录。":" 已加入商品列表。"));
        }
        await refresh();
      }
      setFocus(query);setReset(n=>n+1);setSingle(false);
    } catch(e) {
      if(seq.current!==id)return;
      setError(errText(e,"读取失败，请检查领星登录状态。"));
      if(kind==="list") setSingle(true);
      await refresh(true);
    } finally {setBusy("");}
  }
  const reading=busy==="list";
  const inventoryDetail=inventory && account?.builtin && stock==="fba";
  useEffect(()=>{setStock("products");},[account?.rev]);
  if(tab==="tickets")return <StoreTickets focus={focusTicket}/>;
  return <div className="stp-page">
      {!data && !error && <p role="status">正在读取本机店铺…</p>}
      {account && data && <>
        {connected && inventory && account.builtin && <div className="stp-stock" role="group" aria-label="库存视图">
          <Segmented<"products"|"fba"> value={stock} onChange={setStock} options={[
            {value:"products",label:"商品与销量"},{value:"fba",label:"FBA 库存与补货"},
          ]}/>
        </div>}
        {!connected ? <section className="stp-panel stp-welcome">
          <div className="stp-row">
            <span className="stp-icon"><Store size={24}/></span>
            <div><h2>{!data.enabled?"开启本机数据仓":account.reason?"重新登录领星":"登录领星，查看店铺数据"}</h2>
              <p>{!data.enabled?"开启后，工作台会在本机保存和复用查询记录。":account.reason ||
                "登录一次，复用本机数据仓的授权读取经营报表。"}</p></div>
            {!data.enabled?<button className="dsx-btn primary" disabled={!!busy} onClick={()=>void run("enable")}>开启本机数据仓</button>:
              <button className="dsx-btn primary stp-login" disabled={!!busy} onClick={()=>setLogin(inventory?"listing":"account")}>
                {reading?"正在读取…":"登录领星"}<ArrowRight size={16}/></button>}
          </div>
          <div className="stp-capabilities">
            <div><Boxes/><b>FBA 库存</b><p>找出已断货和即将售罄的商品</p></div>
            <div><ChartNoAxesCombined/><b>结算利润与广告</b><p>核对毛利、广告花费和订单转化</p></div>
            <div><Tag/><b>促销折扣</b><p>核对已结算折扣和活动截止日期</p></div>
          </div>
        </section> : !inventory || inventoryDetail ? <StoreReports key={account.rev+tab} tab={inventoryDetail?"fba":tab} account={account} /> : <section className="stp-panel stp-tools">
          <div className="stp-row">
            <span className="stp-icon"><Store size={22}/></span>
            <div><h2>{count?"商品库存与销量":account.builtin?"读取领星商品列表":"按店铺查询商品"}</h2>
              <p>{account.builtin?"每次更新读取领星商品列表当前页，最多 100 行。":"当前连接的电脑支持查单品。"}工作台今日已查 {account.today} 次</p></div>
            <div className="stp-buttons">
              {account.builtin && <button className="dsx-btn stp-add" disabled={!!busy} aria-expanded={single} onClick={()=>setSingle(!single)}>
                <Search size={15}/>{single?"收起查询":"查单品"}</button>}
              {account.builtin ? <button className="dsx-btn primary stp-read" disabled={!!busy||!!retry}
                onClick={()=>void run("list",account.rev)}><RefreshCw size={15}/>
                {reading?"正在读取…":retry?retry+" 秒后可更新":count?"刷新商品":"读取商品列表"}</button>:
                <button className="dsx-btn" disabled={!!busy} onClick={()=>setLogin(inventory?"listing":"account")}>登录领星读取列表</button>}
            </div>
          </div>
          {account.builtin && <WarehouseRefresh key={account.rev} scope="listing" reload={()=>{if(!busy)void refresh(true);}}/>}
          {(single || !account.builtin) && <SingleProduct key={account.rev} data={data} disabled={!!busy}
            onRead={q=>void run("item",account.rev,q)}/>}
        </section>}
        {login && <WarehouseLogin row={account} readListing={login==="listing"} close={()=>setLogin(null)} onSave={async (_s,_a,revision)=>{
          rememberStoreSource("web");setLogin(null);
          if(login==="listing")void run("list",revision);else void refresh();
        }}/>}
      </>}
      {error?<div className="stp-error" role="alert">{error} {!data && <button className="dsx-btn sm" onClick={()=>void refresh()}>重试</button>}</div>:
        ((inventory && !inventoryDetail && note && connected) || busy) && <div className="stp-note" role="status">
          {busy?reading?"正在核对店铺、站点和商品，请稍候…":busy==="item"?"正在查询单品…":"正在开启本机数据仓…":note}</div>}
      {data && connected && inventory && !inventoryDetail && count>0 && <StoreInventory key={data.account.rev+"-"+reset} data={data} focus={focus}/>}
      <div className="stp-foot"><Link to="/warehouse?tab=connect&type=lingxing_item"><Database size={15}/>管理领星账号</Link>
        <span>网页登录只读，修改广告和预算需单独授权。</span></div>
  </div>;
}
