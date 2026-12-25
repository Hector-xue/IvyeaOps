import type { GatewayCatalog, MemberSource, ShopProduct } from "../src/api/dataSources";

const catalog: GatewayCatalog = {
  enabled: true,
  recent: [],
  capabilities: [
    { key: "product_detail", label: "商品详情", kind: "asin", definition: "指定站点单个 ASIN 的商品卡片", days: 3 },
    { key: "monthly_sales", label: "月销量", kind: "asin", definition: "来源提供的月销量估算，非订单结算数据", days: 7 },
    { key: "search_volume", label: "月搜索量", kind: "keyword", definition: "指定站点完整关键词的月搜索量", days: 30 },
    { key: "lingxing_item", label: "领星店铺商品", kind: "asin", definition: "单店铺、单个 ASIN 的一条 MSKU 记录，库存和销量以取数时为准", days: 1 },
    { key: "home_asin_pulse", label: "ASIN 监控卡片", kind: "asin", definition: "单个 ASIN 的商品卡片", days: 3 },
    { key: "home_keyword_pulse", label: "关键词监控卡片", kind: "keyword", definition: "单个关键词详情和来源提供的趋势", days: 30 },
    { key: "asin_pipeline", label: "ASIN 采集", kind: "asin", definition: "报告所需的 ASIN 采集包", days: 3 },
    { key: "keyword_pipeline", label: "关键词采集", kind: "keyword", definition: "报告所需的关键词采集包", days: 7 },
    { key: "home_keyword_extends", label: "拓展词", kind: "keyword", definition: "基于输入词扩展的相关词", days: 7 },
    { key: "home_keyword_purchase_evidence", label: "购买佐证", kind: "keyword", definition: "来源提供的购买指标", days: 7 },
    { key: "home_category", label: "类目大盘", kind: "keyword", definition: "类目样本及汇总", days: 3 },
    { key: "home_market_metrics", label: "市场指标", kind: "keyword", definition: "关键词对应市场的汇总指标", days: 1 },
    { key: "home_keyword_trend_series", label: "搜索趋势", kind: "keyword", definition: "日期与搜索量序列", days: 30 },
    { key: "home_product_trend_series", label: "销量趋势", kind: "asin", definition: "日期与销量序列", days: 1 },
    { key: "home_market_sales_series", label: "市场销量", kind: "keyword", definition: "日期与市场销售量序列", days: 7 },
  ],
  sources: [{id:"sorftime",name:"Sorftime",capabilities:["monthly_sales","search_volume","product_detail","home_asin_pulse","home_keyword_pulse","asin_pipeline","keyword_pipeline"]}]
};
const channels: MemberSource[] = ["sellersprite","helium10","lingxing"].map((name, i) => ({
  source: "web:"+name, label: ["卖家精灵网页","Helium 10 网页","领星网页"][i], task_type: "member."+name,
  enabled: false, node: "", cap: null, reason: "",
  today: 0, attempts: i===1?1:0, monthly: 0, reused: 0, saved: 0, retry_in: 0, on_demand:false,
}));
const fresh=new URLSearchParams(location.search).get("gw")==="new";
if(fresh)catalog.sources=[];
const existing=new URLSearchParams(location.search).get("gw")==="existing";
if(existing)catalog.sources.push({id:"sellersprite",name:"卖家精灵",capabilities:catalog.sources[0].capabilities},
  {id:"helium10",name:"Helium 10 MCP",capabilities:catalog.sources[0].capabilities});
let bridge={enabled:false,endpoint:"",has_token:false};
const w=window as any;
const cache=new Set<string>();
const mode=new URLSearchParams(location.search).get("gw");
const revision="0123456789abcdef";
const plans=new Map<string,any>();
if(mode==="direct")Object.assign(channels[0],{enabled:true,builtin:true,node:"workbench-browser",rev:revision});
const products:ShopProduct[]=[
  {shop:"青屿生活",site:"US",asin:"B0DEMO0001",msku:"BAG-SAND-M",fba_available:0,units_30d:76,price:29.99},
  {shop:"青屿生活",site:"US",asin:"B0DEMO0002",msku:"BAG-INK-L",fba_available:24,units_30d:90,price:34.99},
  {shop:"云杉户外",site:"CA",asin:"B0DEMO0001",msku:"BAG-SAND-M",fba_available:115,units_30d:120,price:42.99},
  {shop:"云杉户外",site:"CA",asin:"B0DEMO0003",msku:"PACK-FOREST",fba_available:108,units_30d:60,price:54.99},
  {shop:"青屿生活",site:"US",asin:"B0DEMO0004",msku:"PACK-NAVY",units_30d:34,price:39.99},
].map(row=>({...row,fetched_at:new Date().toISOString()}));
let inventory:ShopProduct[]=[];
if(mode==="shop"){
  Object.assign(channels[2],{enabled:true,builtin:true,today:1});
  inventory=products.slice();
}
if(mode==="off")catalog.enabled=false;
export function memberViews() {
  if (new URLSearchParams(location.search).get("gw") === "on") {
    channels[0]={...channels[0],enabled:true,node:"n1",on_demand:true};
  }
  return channels.filter(c=>c.enabled && c.source!=="web:lingxing")
    .map(c=>({id:c.source,direct:mode==="direct",name:mode==="direct"?"本机数据仓 · 卖家精灵":c.label+(c.on_demand?" · 按需":" · 仅读库"),on_demand:c.on_demand}));
}
export function mockGateway(full: string, body: any, params: any, method:string) {
  if(full.endsWith("/refresh")){
    const {scope,site=""}=params||body,key=scope+"-"+site;
    const plan=plans.get(key)||{scope,site,enabled:false,zone:"",clock:"08:00",status:"idle",rev:revision,due:0};
    if(method==="post"){
      w.__refreshCommands=[...(w.__refreshCommands||[]),body];
      if(body.revision!==revision)throw new Error("账号已变化");
      if(body.action==="ensure" && scope==="listing" && !inventory.length) {
        inventory=products.slice();
        Object.assign(plan,{updated:Date.now()/1000,status:"queued"});
        setTimeout(()=>Object.assign(plan,{status:"done",updated:Date.now()/1000,done:1}),120);
      }
      if(body.action==="enable")Object.assign(plan,{enabled:true,zone:body.zone,clock:body.clock});
      if(body.action==="disable")plan.enabled=false;
      if(body.action==="run"){
        Object.assign(plan,{updated:Date.now()/1000,status:"done",done:1});
        if(scope==="market")Object.assign(plan,{query:body.query,fetched:plan.updated,
          sample:[{title:"桌面阅读灯",brand:"青屿",price:29.95,asin:"B0DEMO0001",parent_asin:"B0DEMO0002",units:1345,
            revenue:41700,rating:4.6,reviews:352}]});
      }
      plans.set(key,plan);
    }
    return {...plan};
  }
  if(full.endsWith("/operations/orders")){
    if(method==="post"){
      w.__draft={id:"demo",created:Date.now()/1000,expires:Date.now()/1000+900,status:"preview",receipt:{},
        payload:{...body,op:body.campaign?"campaign":"listing",confirm_text:[body.shop,body.site,body.msku].join(" "),currency:"USD",image_count:0}};
      return w.__draft;
    }
    return {items:w.__draft?[w.__draft]:[]};
  }
  if(full.endsWith("/operations/profile"))return {listing:products[1],period:["2026-11-24","2026-12-07"],market:{title:"桌面灯"},products:[],queries:[],keywords:[],targets:[],fetched:{}};
  if(full.includes("/operations/strategy/"))return {site:"US",asin:"B0DEMO0002",campaigns:[{name:"桌面灯 · 精准",group:"精准",targets:[{word:"reading light",match:"Exact",bid:1.12}]}],negatives:[{word:"free",match:"否定精准"}]};
  if(full.endsWith("/ad-advice")){
    const {scope} = params||body;
    w.__lastAdvice=params||body;
    w.__reports=[...(w.__reports||[]),scope];
    const row={shop:"青屿生活",site:"US",currency:"USD",campaign:"桌面灯 · 自动投放",ads_cost:24,ads_sales:0,clicks:25,ads_orders:0};
    if(scope.startsWith("keywords_"))Object.assign(row,{word:"reading light",match:"精准",id:"777",campaign_id:"456",group_id:"123",group:"阅读灯 · 一组",bid:1.2});
    const item={id:"row",row,name:scope==="settlement"?"PACK-NAVY":scope.startsWith("keywords_")?"reading light":row.campaign,action:"核查低效流量",reason:"25 次点击没有产生订单",basis:"核查订单归因与搜索词相关性。",plan:{}};
    w.__candidate=method==="post"?{...item,ai:{priority:"高",advice:"检查搜索词和归因窗口，复查无关流量。"}}:item;
    return {scope,count:2,items:[w.__candidate],fingerprint:"abc",fetched:Date.now()/1000,period:["2026-11-24","2026-12-07"]};
  }
  if(full.includes("/ad-tasks")){
    if(method==="post"){
      if(body.action){w.__task.status=body.action;w.__task.note=body.note}
      else w.__task={id:"abc",candidate:w.__candidate,status:"pending",updated:Date.now()/1000};
      return {ids:["abc"]};
    }
    return {active:false,items:w.__task?[w.__task]:[]};
  }
  if(full.includes("/lingxing-boards/")){
    const kind=full.split("/").pop();
    w.__boards=[...(w.__boards||[]),kind];
    if(params.revision!==revision || w.__reportError)throw new Error("本机报表暂不可用");
    const stamp="2026-12-07T18:22:00Z";
    const base={sid:-2,store:"青屿生活",currency:"USD",marketplace:"US",synced_at:stamp};
    const item={...base,msku:"BAG-SAND-M",asin:"B0DEMO0001"};
    if(kind==="profit"){
      const row={...item,profit:300,sales:1620,ads_cost:94,margin:.1852,tacos:.058};
      return {stores:[{...row,asins:1,losing:0}],summary:{asins:1,losing:0,stores:1},rows:[row],window:"2026-12-01 至 2026-12-07",days:7};
    }
    if(kind==="inventory")return {stores:[base],synced_at:stamp,params:{target_days:60,warn_days:21},
      summary:{skus:1,out:0,low:0,excess:1,restock_skus:1,dormant:0},
      rows:[{...item,name:"测试",fulfillable:100,inbound:20,reserved:4,unsellable:1,days_of_supply:20,daily_sales:5,
        detail:{warehouse:"东区仓",reserved:4,unsellable:1,age_0:39,age_31:45,age_365:3,awd_stock:99,awd_inbound:16},cover_days:24,restock:180,age_365_plus:3,age_181_365:0,status:"excess",dormant:false}]};
    if(kind==="ads"){
      const activity=params.report==="campaign";
      w.__adReads=[...(w.__adReads||[]),params];
      const metrics={...base,spend:94,sales:350,orders:15,acos:.269,roas:3.72,clicks:activity?100:null,cpc:activity?0.94:null};
      const campaign=activity?{ad_type:"SP",targeting_type:"自动",portfolio:"灯饰",serving_status:"投放中",state:"已启用",
        name:"桌面灯 · 自动投放",daily_budget:40,direct_sales:320,direct_orders:13,ad_units:16}:{name:item.msku};
      return {generated_at:stamp,report:params.report,origin:"visible-grid",window:params.days===14?"2026-11-24 至 2026-12-07":"2026-12-01 至 2026-12-07",
        scope:{skipped:[]},totals:metrics,
        by_store:[{...metrics,target:{note:""}}],by_campaign:[{...metrics,...campaign,campaign_id:"local-1",anomalies:[],health:"unknown"}],
        delta:{},anomalies:[],trend:[],errors:[]};
    }
    const dates=Array.from({length:30},(_,i)=>new Date(Date.UTC(2026,10,8+i)).toISOString().slice(0,10));
    const performance={dates,covered:dates,currency:"USD",fetched:Date.now()/1000,rows:dates.map((day,i)=>({...item,day,shop:"青屿生活-US",item_name:"沙色通勤双肩包",amount:330,promotion_amount:20+(i*11)%85,promotion_discount:-5,promotion_volume:4,promotion_orders:3}))};
    return {performance,generated_at:stamp,stores:[base],scope:{},summary:{running:1},freshness:{known:true,hint:"日期以导入为准"},errors:[],
      items:[{...base,id:"a",kind:"manage",name:"春日礼遇",sales_amount:480,sales_volume:22,currency_icon:"USD",start_local:"2027-04-05",end_local:"2027-04-10",status_label:"进行中",phase:"running",asins:[],asin_count:0}]};
  }
  if(full.includes("/lingxing-reports/")){
    const kind=full.split("/")[3];
    w.__reports=[...(w.__reports||[]),kind];
    if(w.__reportError)throw new Error("本机报表暂不可用");
    const item={msku:"BAG-SAND-M",asin:"B0DEMO0001",shop:"青屿生活",site:"US",currency:"USD"};
    const rows=mode!=="shop"?[]:kind==="fba"?[{...item,warehouse:"东区仓",available:100,inbound:20,reserved:4,unsellable:1,days:20,age_365:3}]:
      kind==="settlement"?[
        {...item,units:80,sales:1500,profit:315,margin:0.21,purchase:-320,discount:-32,ads_cost:70,ads_sales:350,ads_orders:15,acos:0.2,roas:5},
        {...item,msku:"PACK-NAVY",units:2,sales:120,profit:-15,margin:-0.125,discount:0,ads_cost:24,ads_sales:0,ads_orders:0},
        {...item,msku:"BAG-RED-S",site:"CA",currency:"CAD",shop:"云杉",profit:1000,sales:9100,units:42,ads_cost:45,ads_sales:150,ads_orders:4}
      ]:kind?.match(/^(keywords|terms)_/)?[{...item,word:"reading light",ads_cost:19,ads_sales:50,ads_orders:2,clicks:23,bid:.58,campaign:"阅读灯",group:"通用词"}]:kind?.startsWith("campaign_")?[{shop:"青屿生活",site:"US",currency:"USD",campaign:"桌面灯 · 自动投放",ads_cost:24,ads_sales:0,ads_orders:0}]:kind==="promotion"?[{promotion:"春日礼遇",state:"进行中",end:"2027-04-10",discount_rate:.1}]:[];
    return {kind,rows,pages:1,period:kind==="settlement"||kind?.startsWith("campaign_")?["2026-12-01","2026-12-07"]:null,
      origin:kind==="promotion"?"import":"visible-grid",fetched:rows.length?Date.now()/1000:0};
  }
  if(full.endsWith("/lingxing-products")){
    const account=channels[2];
    if(method==="post"){
      w.__shopReads=[...(w.__shopReads||[]),body];
      if(!body.approved||body.revision!==revision)throw new Error("请确认授权");
      if(w.__shopFail)throw new Error("本页没有可核对的商品，请查单品");
      account.today++;
      inventory=products.slice();
    }
    return {account:{...account,rev:revision},rows:account.enabled&&catalog.enabled?[...inventory]:[],
      enabled:catalog.enabled,api_ready:!(fresh||mode==="off"||mode==="shop"),days:1,sites:["US","CA","JP"],imported:products.length,skipped:0};
  }
  if(full.endsWith("/oauth/start"))return {authorize_url:"about:blank"};
  if(full.endsWith("/helium10")&&!full.includes("/members/")){
    catalog.sources.push({id:"helium10",name:"Helium 10",capabilities:["monthly_sales","search_volume","product_detail"]});
    return {connected:true};
  }
  if (full.startsWith("/data-sources/warehouse")) {
    if (typeof body.enabled==="boolean") catalog.enabled=body.enabled;
    if (method==="delete") {const n=cache.size; cache.clear();catalog.recent=[];return {cleared:n};}
    return {enabled:catalog.enabled,ttl:[{source:"sorftime",tool:"商品详情",days:3}],stats:[{
      source:"web:sellersprite",hits:1,saved:1,fetches:cache.size,entries:cache.size,bytes:cache.size*540,
    }]};
  }
  if (full.startsWith("/data-sources/shop-bridge")) {
    bridge={enabled:body.enabled,endpoint:body.endpoint||"",has_token:!!body.token};
    return bridge;
  }
  if (full.startsWith("/data-sources/gateway")) {
    for (const c of catalog.capabilities) if (body.days?.[c.key]) c.days = body.days[c.key];
    return {...catalog,recent:catalog.enabled?[...catalog.recent]:[], sources:[...catalog.sources,
      ...(bridge.enabled?[{id:"rest:lingxing",name:"领星自建 API",capabilities:["lingxing_item"]}]:[])]};
  }
  if (full.startsWith("/data-sources/members/") && full.endsWith("/login")) {
    const channel=channels.find(c=>decodeURIComponent(full).includes("/"+c.source+"/"))!;
    w.__logins=[...(w.__logins||[]),body.action];
    if(w.__screenStub)return w.__screenStub(body);
    if(body.action==="approve" && body.approved){
      Object.assign(channel,{enabled:true,builtin:true,node:"workbench-browser",on_demand:body.on_demand,reason:""});
    }
    return {revision,id:"sample",native:true,ready:body.action==="view",domain:"example.test"};
  }
  if (full.startsWith("/data-sources/members")) {
    const channel = channels.find(c=>decodeURIComponent(full).endsWith("/"+c.source));
    if (channel && (!body.enabled || body.approved)) {
      Object.assign(channel,body,{reason:""});
      catalog.recent=catalog.recent.filter(r=>r.source!==channel.source);
      if (channel.source==="web:lingxing")inventory=[];
      cache.clear();
    }
    return {channels:channels.map(c=>({...c})),bridge,
      downloads: {windows:{bytes:17000000,sha256:"abcdef01".repeat(8)},guide:{bytes:620000,sha256:"abcdef02".repeat(8)}},
      nodes:fresh||existing?[]:[{id:"n1",name:"办公室电脑",locked:false,online:true,
      types:["member.sellersprite","member.lingxing"],member_scopes:["sellersprite:asin:US","sellersprite:keyword:US","lingxing:asin:US"]}]};
  }
  params = params || {...body, cache_only:false, manual:true};
  w.__gateway = params;
  w.__gatewayCalls = [...(w.__gatewayCalls||[]),params];
  const c = catalog.capabilities.find(c=>full.endsWith("/"+c.key))!;
  const source=["auto","stored"].includes(params.source)?"sorftime":params.source;
  const provider=channels.find(s=>s.source===source);
  const name=provider?.label || (source==="rest:lingxing"?"领星自建 API":"Sorftime");
  const key=[source,c.key,params.shop,params.site,params[c.kind]].join("|");
  const stamp = new Date().toISOString();
  if((fresh||existing) && params.cache_only && !cache.size) throw Object.assign(new Error("没有有效的查询结果"), {
    isAxiosError:true,response:{status:404,data:{detail:"数据仓里没有有效的查询结果。"}}});
  const cached=params.cache_only || (!params.force && cache.has(key));
  if (!cached) {
    cache.add(key);
    catalog.recent.unshift({source,name,site:params.site,query:params[c.kind],shop:params.shop||"",capability:c.key,
      fresh:true,fetched_at:stamp});
    if (provider) {provider.monthly++;provider.attempts++;provider.today++;}
  }
  const data = mode==="direct" && c.key==="monthly_sales" ?
    {asin:params.asin,monthly_sales_min:200,parent_units_30d:1345,parent_revenue_30d:41700,parent_asin:"B0DEMO0002",
     price:29.95,rating:4.6,review_count:352,title:"桌面阅读灯",brand:"青屿",variations:5,bsr:325,gross_margin_pct:22.5,fba_fee:5.6}:
    source==="web:sellersprite" && c.key==="monthly_sales" && params.asin==="B0DEMO0800" ?
    {asin:params.asin,monthly_sales_min:8000}:
    c.key==="lingxing_item"?{asin:params.asin,shop:params.shop,msku:"BAG-01",fba_available:0,units_30d:13,price:19.99}:
    c.key==="home_asin_pulse"?{asin:params.asin,title:"Travel Bag",est_sales:1234}:
    c.key==="home_keyword_pulse"?{keyword:params.keyword,detail:{searchVolume:7654},trend:null}:
    c.kind==="asin"?{asin:params.asin,monthly_sales:1234}:{keyword:params.keyword,search_volume:7654};
  if(source==="web:lingxing" && !cached)inventory.unshift({...data,site:params.site,fetched_at:stamp} as ShopProduct);
  return {source, source_name:name, channel:"snapshot", site:params.site,query:params[c.kind],capability:c.key,
    definition:"monthly_sales_min" in data && !("parent_units_30d" in data)?"卖家精灵显示的近 30 天子体购买量下限":c.definition,
    ttl_days:c.days, fetched_at:stamp,cached, persisted:true, coalesced:false, warnings:[],data};
}
