import FieldSelect from "../../../components/ds/FieldSelect";
import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ArrowRight, FileCheck2, Loader2, ScanSearch, Store } from "lucide-react";
import { messageOf } from "../../../api/listing";
import { previewPublication, productFields, publicationAction, publishOptions } from "../../../api/commerce";
import type { ProductFields, PublishDraft, PublishOptions, PublishOrder } from "../../../api/commerce";
import { WebReview } from "../commerce/WebOrder";
import { previewWeb,type WebOrder } from "../../../api/warehouseOps";
import { shopProducts,type ShopProducts } from "../../../api/dataSources";
import { useStoreSource } from "../home/StoreSource";
import WarehouseRefresh from "../home/WarehouseRefresh";
import { OrderReview, stateName } from "../commerce/OrderReview";

const empty: PublishDraft = { sid: "", node_id: "", shop: "", app: "seller_central", intent: "create",
  change: [], sku: "", product_type: "", name: "", brand: "", description: "", bullets: [], keywords: "",
  gtin: "", gtin_type: "", price: null, stock: null, images: [], extra: {}, reviewed: false };
const checkable = new Set(["accepted","queued","verified","processing","issues","uncertain"]);
const toggle = <T,>(values: T[], value: T) => values.includes(value) ? values.filter(v => v !== value) : [...values,value];
const print = (v: unknown) => {
  if (v == null) return "未设置";
  if (Array.isArray(v)) return v.map(o => o?.value ?? o?.media_location ?? JSON.stringify(o)).join("\n");
  return JSON.stringify(v);
};

function PreviewFields({ order, names }: {order: PublishOrder; names: Record<string,string>}) {
  const { validation, draft, params } = order.payload;
  return <>
    {validation.issues?.map((v,i) => <div key={i} className="cmx-warn">{v.code} · {v.message}</div>)}
    <div className="cmx-row"><b>{params.product_type} · {params.sku}</b>
      <span>{draft.shop || draft.sid} · {draft.intent === "create" ? "新建商品" : "替换下列属性"}</span>
      {validation.status && <span className="cmx-tag">亚马逊预校验 {validation.status}</span>}</div>
    {draft.intent === "edit" && <small>整组替换。请仔细核对已有的多档报价、促销日程或其他配送方式是否仍需保留。</small>}
    <dl className="cmx-kv">{Object.entries(params.attributes).map(([key, value]) =>
      <div key={key}><dt>{names[key] || key}</dt>
        <dd className="cmx-diff">
          {draft.intent === "edit" && <div><span>修改前</span>{validation.before ? print(validation.before[key]) : "请在电脑上核对"}</div>}
          <div className={draft.intent === "create" ? "cmx-full" : ""}><span>本次提交</span>{print(value)}</div>
        </dd>
      </div>)}</dl>
    <details><summary>查看完整属性</summary><pre>{JSON.stringify(params.attributes,null,2)}</pre></details>
  </>;
}

export default function PublishStep({ id, onStatus }: {id: string; onStatus: (state: string) => void}) {
  const [params] = useSearchParams();
  const flow = params.get("project")===id ? params.get("flow") || "" : "";
  const {web,loading:choosing}=useStoreSource(!flow);
  const [local,chooseLocal]=useState<boolean>();
  const useLocal=local??web;
  const [warehouse,loaded]=useState<ShopProducts>();
  const [selected,select]=useState("");
  const [revision,bump]=useState(0);
  const [webOrder,showWeb]=useState<WebOrder>();
  useEffect(()=>{
    if(!useLocal)return;
    let alive=true;
    loaded(undefined);select("");showWeb(undefined);
    shopProducts().then(s=>{if(alive)loaded(s)}).catch(e=>{if(alive)setError(messageOf(e))});
    return ()=>{alive=false};
  },[useLocal,revision]);
  const [options, setOptions] = useState<PublishOptions>();
  const [d, setDraft] = useState<PublishDraft>(empty);
  const [extra, setExtra] = useState("");
  const [schema, setSchema] = useState<ProductFields>();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [order, setOrder] = useState<PublishOrder>();
  const [fresh, setFresh] = useState(false);
  const results = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let live = true;
    publishOptions(id).then(o => {
      if (!live) return;
      const recent = o.history[0];
      setOptions(o);
      const initial = { ...empty, ...o.defaults, sid: o.markets.length === 1 ? o.markets[0].sid : "",
        node_id: o.nodes.length === 1 ? o.nodes[0].id : "" };
      setDraft(recent ? { ...recent.payload.draft, reviewed: false } : initial);
      if (recent) {
        setExtra(JSON.stringify(recent.payload.draft.extra || {}, null, 2));
        setOrder(recent);
        onStatus(recent.status);
      }
    }).catch(e => { if (live) setError(messageOf(e)); });
    return () => { live = false; };
  }, [id]);

  if (choosing || !options) return <div className="cmx"><div className="cmx-box" role="status">{error || "读取刊登资料…"}</div></div>;
  const market = options.markets.find(m => m.sid === d.sid);
  const official = !useLocal && !!market && !market.reason;
  const create = d.intent === "create";
  const choices=warehouse?.rows.filter(r=>r.site===options.site)||[];
  const selectedSku=choices.find(r=>r.shop===selected&&(create||r.msku===d.sku));
  const needs = (key: string) => create || d.change.includes(key);
  const set = (patch: Partial<PublishDraft>) => {
    setDraft(old => ({ ...old, reviewed: false, ...patch }));
    setFresh(false);showWeb(undefined);
    if ("intent" in patch)select("");
    if ("product_type" in patch || "sid" in patch) setSchema(undefined);
  };

  async function action(label: string, fn: () => Promise<void>) {
    if (busy) return;
    setBusy(label); setError("");
    try { await fn(); } catch (e) { setError(messageOf(e)); }
    finally { setBusy(""); }
  }
  function display(o: PublishOrder) {
    setOrder(o); onStatus(o.status);
    setOptions(prev => prev && ({ ...prev, history: [o, ...prev.history.filter(r => r.id !== o.id).map(r =>
      r.status === "preview" && r.payload.params.sku === o.payload.params.sku ? {...r,status:"superseded"} : r)].slice(0,8) }));
    requestAnimationFrame(() => results.current?.scrollIntoView({ block: "start" }));
  }
  function preview() {
    void action("生成预览", async () => {
      if(useLocal){
        if(!warehouse||!selectedSku)throw new Error("请在本机账号选择实际店铺和商品");
        const listing={...d,shop:selectedSku.shop,sid:"",node_id:"",app:"lingxing" as const,extra:{},
          gtin:d.gtin_type==="exempt"?"":d.gtin,bullets:d.bullets.map(b=>b.trim()).filter(Boolean)};
        showWeb(await previewWeb({revision:warehouse.account.rev,project:id,listing,shop:selectedSku.shop,site:options!.site,asin:create?"":selectedSku.asin,msku:d.sku}));
        return;
      }
      let attrs;
      try { attrs = JSON.parse(extra.trim() || "{}"); }
      catch { throw new Error("附加属性的 JSON 格式有误，请检查括号和引号。"); }
      const next = await previewPublication(id, { ...d, extra: create ? attrs : {}, gtin: d.gtin_type === "exempt" ? "" : d.gtin,
        bullets: d.bullets.map(b=>b.trim()).filter(Boolean) });
      display(next); setFresh(true);
    });
  }
  function handle(kind: "submit" | "reconcile" | "check", confirmation = "", note = "") {
    if (!order) return;
    setFresh(false);
    void action(kind === "check" ? "回查中" : "处理中", async () => {
      display(await publicationAction(id, order.id, kind, confirmation, note));
    });
  }
  const selector = (key: keyof PublishDraft, label: string, values: {v: string; label: string}[]) =>
    <label>{label}<FieldSelect title={label} className={"cmx-publish-"+key} value={String(d[key])}
      disabled={!!busy} onChange={v=>set({ [key]:v })} options={values.map(o=>({value:o.v,label:o.label}))}/></label>;

  return <div className="cmx cmx-listing">
    <section className="cmx-box">
      <div className="cmx-row"><Store size={18}/><h3>刊登到 {options.site} 站</h3>
        <span className="cmx-tag">{useLocal?"领星网页":official ? "SP-API 预校验" : d.node_id ? "电脑填表" : "待连接"}</span>
      </div>
      {!flow&&<div className="cmx-row">
        <button className={"dsx-btn sm"+(useLocal?" primary":"")} type="button" onClick={()=>{chooseLocal(true);set({})}}>本机账号 · 领星</button>
        <button className={"dsx-btn sm"+(!useLocal?" primary":"")} type="button" onClick={()=>{chooseLocal(false);set({})}}>SP-API / 电脑</button>
        {useLocal&&warehouse?.account.enabled&&<WarehouseRefresh scope="listing" revision={warehouse.account.rev} reload={()=>bump(x=>x+1)}/>}
        {useLocal&&warehouse&&!warehouse.account.enabled&&<Link to="/warehouse?tab=connect&type=lingxing_item">登录领星</Link>}
      </div>}
      <p className="cmx-sub">只使用你选定的文案与成图。项目参考 ASIN 不会作为商品标识提交。</p>
      <fieldset disabled={!!busy}>
        <div className="cmx-grid">
          {selector("intent","操作",[{v:"create",label:"新建 · 全新商品，自配送"},{v:"edit",label:"编辑 · 只改选中的字段"}])}
          {useLocal?<label>{create?"领星店铺":"选择要修改的商品"}
            <select value={selectedSku?String(choices.indexOf(selectedSku)):""} onChange={e=>{
              const row=choices[Number(e.target.value)];
              select(e.target.value===""?"":row.shop);
              set(create?{}:{sku:e.target.value===""?"":row.msku});
            }}>
              <option value="">{choices.length?"请选择":"请先读取本站点商品"}</option>
              {choices.map((r,i)=>!create||choices.findIndex(v=>v.shop===r.shop)===i?<option key={i} value={i}>{r.shop}{create?"":" · "+r.asin+" · "+r.msku}</option>:null)}
            </select></label>:selector("sid","店铺",[{v:"",label: options.markets.length ? "请选择店铺" : "未配置本站点的凭据"},...options.markets.map(m => ({v:m.sid,label:m.name+" · "+m.sid}))])}
          <label>卖家 SKU<input className="cmx-sku" readOnly={useLocal&&!create} value={d.sku} maxLength={40} onChange={e=>set({sku:e.target.value})} placeholder="填写自己的 SKU" /></label>
          <label>商品类型代码<input value={d.product_type} onChange={e=>set({product_type:e.target.value.toUpperCase()})} placeholder="例如 LAMP" /></label>
        </div>
        {useLocal?<small>只在当前领星授权下准备资料。请在原页面复核现有属性、商品类型与价格。</small>:official ? <>
          <div className="cmx-row">
            <button type="button" className="dsx-btn sm" disabled={!d.name} onClick={()=>void action("匹配类型", async () =>
              setSchema(await productFields(id, {sid:d.sid,name:d.name,product_type:""})))}><ScanSearch size={15}/>按标题匹配类型</button>
            <button type="button" className="dsx-btn sm" disabled={!d.product_type} onClick={()=>void action("读取字段",async () =>
              setSchema(await productFields(id, {sid:d.sid,name:d.name,product_type:d.product_type})))}>读取官方字段</button>
            <small>卖家 {market?.seller_id} · {market?.marketplace_id}</small>
          </div>
          {schema?.types && <div className="cmx-row">{!schema.types.length && "未找到匹配的商品类型。"}{schema.types.map(t =>
            <button type="button" className="dsx-btn sm" key={t.name} onClick={()=>set({product_type:t.name})}>{t.label} · {t.name}</button>)}</div>}
          {schema?.fields && <>
            <div>必填字段　{schema.required?.join("、") || "请以预校验为准"}</div>
            <details><summary>全部字段与取值 · {schema.fields.length}</summary>
              <div className="cmx-results">{schema.fields.map(f => <p key={f.key}>
                <b>{f.required && "＊"}{f.label}</b>　{f.key} · {f.parts.join(" / ")} {f.options.map(String).join("、")}</p>)}</div>
              {schema.conditional && <small>还有条件必填字段，以官方预校验返回为准。</small>}
            </details>
          </>}
        </> : <>
          <div className="cmx-sub">{market?.reason || "没有可用的 SP-API 店铺。"} 请先在电脑上打开对应的商品表单。
            {" "}<Link className="cmx-link" to="/hub-settings#desk">配置电脑</Link></div>
          <div className="cmx-grid">
            {selector("node_id","执行电脑",[{v:"",label:"选择已配对的 Windows 电脑"},...options.nodes.map(n=>({v:n.id,label:n.name+" · "+(n.locked?"锁屏":n.online?"在线":"离线")}))])}
            {selector("app","目标页面",[{v:"seller_central",label:"卖家后台"},{v:"lingxing",label:"领星刊登页"}])}
            <label className="cmx-full">网页上显示的店铺名<input value={d.shop} onChange={e=>set({shop:e.target.value})} placeholder="必须与当前店铺完全一致" /></label>
          </div>
        </>}
        {!create && <div className="cmx-row">{Object.entries(options.fields).map(([key,label]) =>
          <label className="cmx-checkbox" key={key}><input type="checkbox" checked={d.change.includes(key)}
            onChange={()=>set({change:toggle(d.change,key)})} />{label}</label>)}</div>}
      </fieldset>
    </section>

    <section className="cmx-box">
      <div className="cmx-row"><FileCheck2 size={18}/><h3>商品与报价</h3><small>金额以 {options.currency || "站点币种"} 计</small></div>
      <fieldset disabled={!!busy}>
        {!create && !d.change.length && <small>请先勾选本次要改的字段。</small>}
        <div className="cmx-grid">
          {needs("item_name") && <label className="cmx-full">标题
            <FieldSelect editable title="标题" value={d.name} maxLength={250} disabled={!!busy}
              options={[...new Set(options.titles)].map(t=>({value:t,label:t}))} onChange={name=>set({name})}/>
          </label>}
          {create && <>
            <label>品牌<input value={d.brand} onChange={e=>set({brand:e.target.value})}/></label>
            {selector("gtin_type","商品编码",[{v:"",label:"请选择"},{v:"upc",label:"UPC · 12 位"},{v:"ean",label:"EAN · 13 位"},
              {v:"gtin",label:"GTIN · 14 位"},{v:"exempt",label:"已取得该品牌和类目的豁免"}])}
            {d.gtin_type && d.gtin_type !== "exempt" && <label>编码值<input inputMode="numeric" value={d.gtin} maxLength={14}
              onChange={e=>set({gtin:e.target.value})}/></label>}
          </>}
          {needs("purchasable_offer") && <label>售价<input type="number" min="0.01" step="0.01" value={d.price ?? ""} onChange={e=>set({price:e.target.value || null})}/></label>}
          {needs("fulfillment_availability") && <label>自配送可售库存<input type="number" min="0" step="1" value={d.stock ?? ""}
            onChange={e=>set({stock:e.target.value==="" ? null : Number(e.target.value)})}/></label>}
          {needs("bullet_point") && <div className="cmx-full"><label>五点 · 每行一条
            <textarea rows={5} value={d.bullets.join("\n")} onChange={e=>set({bullets:e.target.value.split("\n")})}/></label>
            {options.bullets_b.length > 0 && <div className="cmx-row">{[options.defaults.bullets || [],options.bullets_b].map((b,i) =>
              <button key={i} type="button" className="dsx-btn sm" onClick={()=>set({bullets:b})}>使用方案 {i ? "B" : "A"}</button>)}</div>}
          </div>}
          {needs("product_description") && <label className="cmx-full">商品描述<textarea rows={4} value={d.description} onChange={e=>set({description:e.target.value})}/></label>}
          {needs("generic_keyword") && <label className="cmx-full">搜索词<input value={d.keywords} maxLength={500} onChange={e=>set({keywords:e.target.value})}/></label>}
        </div>
        {needs("main_product_image_locator") && <>
          <h4>成图 · 先选的图片作为主图</h4>
          {!options.images.length && <small>暂无成图，请先在视觉套图步骤完成渲染、质检和人工核对。</small>}
          {official && !options.origin_ready && <small>生成限时链接需要在服务器设置 IVYEA_OPS_PUBLIC_URL。</small>}
          <div className="cmx-images">{options.images.map(img=>
            <label key={img.index}><input type="checkbox" disabled={!img.ready} checked={d.images.includes(img.index)}
              onChange={()=>set({images:create ? toggle(d.images,img.index) : d.images.includes(img.index) ? [] : [img.index]})}/>
              <img src={img.url} alt={img.role || "商品图"}/>
              {img.ready ? (d.images.includes(img.index) ? "第 "+(d.images.indexOf(img.index)+1)+" 张" : img.role) : "尚未核对"}</label>)}</div>
        </>}
        {create && official && <details><summary>品类附加属性</summary>
          <label>按官方字段填写 JSON，每个属性对应一个对象数组。请勿重复上面的字段。
            <textarea rows={5} value={extra} onChange={e=>{setExtra(e.target.value);set({});}} placeholder="{}"/></label>
        </details>}
        <label className="cmx-checkbox"><input className="cmx-reviewed" type="checkbox" checked={d.reviewed} onChange={e=>set({reviewed:e.target.checked})}/>
          已核对产品事实、价格、库存、图片与合规声明，资料属于本次刊登的商品。</label>
        <div className="cmx-row"><button type="button" className="dsx-btn primary cmx-preview" onClick={preview}>
          {busy ? <Loader2 size={16} className="spin" /> : <ArrowRight size={16}/>} {busy || "生成刊登预览"}</button>
          <small>先检查缺项，不会提交商品。</small></div>
      </fieldset>
    </section>
    {error && <div role="alert" className="cmx-error">{error}</div>}
    {useLocal&&webOrder&&<WebReview key={webOrder.id} initial={webOrder}/>}
    <div hidden={useLocal} ref={results} style={{scrollMarginTop:90}}>
      {order && <OrderReview key={order.id} order={order} busy={!!busy} canSubmit={fresh} submitLabel="确认发布"
        onSubmit={s=>handle("submit",s)}
        onCheck={checkable.has(order.status) && (order.status==="queued" || order.payload.route.channel==="sp") ? ()=>handle("check") : undefined}
        onReconcile={(s,n)=>handle("reconcile",s,n)}>
        <PreviewFields order={order} names={options.fields}/>
        {!flow && (order.status==="verified" || !!order.receipt.manual_visibility) && <Link className="cmx-link" to={
          "/store?tab=ads&seg=launch&" + new URLSearchParams({project:id,order:order.id}).toString()}>
          核对在售状态后，测算起步广告 <ArrowRight size={15}/></Link>}
        {order.status === "verified" && order.payload.draft.intent === "edit" && order.payload.route.channel === "sp"
          && <button type="button" className="dsx-btn sm" disabled={!!busy} onClick={() => void action("预校验原值", async () => {
            display(await publicationAction(id,order.id,"restore-preview")); setFresh(true);
          })}>用编辑前的原值生成恢复预览</button>}
      </OrderReview>}
    </div>
    {options.history.length > 0 && <section className="cmx-box">
      <h3>最近的刊登记录</h3>
      {options.history.map(o => <div className="cmx-row" key={o.id}>
        <span className="cmx-grow">{o.payload.title} · {stateName(o.status)}</span><small>{new Date(o.created*1000).toLocaleString()}</small>
        <button type="button" className="dsx-btn sm" disabled={!!busy} onClick={()=>{
          setOrder(o); setFresh(false); results.current?.scrollIntoView({block:"start"});
        }}>查看</button>
      </div>)}
    </section>}
  </div>;
}
