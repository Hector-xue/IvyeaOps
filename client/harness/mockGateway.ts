import type { GatewayCatalog, MemberSource } from "../src/api/dataSources";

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
  ],
  sources: [{id:"sorftime",name:"Sorftime",capabilities:["monthly_sales","search_volume","product_detail","home_asin_pulse","home_keyword_pulse"]}]
};
const channels: MemberSource[] = ["sellersprite","helium10","lingxing"].map((name, i) => ({
  source: "web:"+name, label: ["卖家精灵网页","Helium 10 网页","领星网页"][i], task_type: "member."+name,
  enabled: false, node: "", cap: 10, reason: i===1?"检测到验证码，查询已暂停。请在电脑上确认后重新授权。":"",
  today: 0, attempts: i===1?1:0, monthly: 0, reused: 0, saved: 0, retry_in: 0, on_demand:false,
}));
let bridge={enabled:false,endpoint:"",has_token:false};
const w=window as any;
const cache=new Set<string>();
export function memberViews() {
  if (new URLSearchParams(location.search).get("gw") === "on") {
    channels[0]={...channels[0],enabled:true,node:"n1",on_demand:true};
  }
  return channels.filter(c=>c.enabled && c.source!=="web:lingxing")
    .map(c=>({id:c.source,name:c.label+(c.on_demand?" · 按需":" · 仅读库"),on_demand:c.on_demand}));
}
export function mockGateway(full: string, body: any, params: any, method:string) {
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
  if (full.startsWith("/data-sources/members")) {
    const channel = channels.find(c=>decodeURIComponent(full).endsWith("/"+c.source));
    if (channel && (!body.enabled || body.approved)) {
      Object.assign(channel,body,{reason:""});
      catalog.recent=catalog.recent.filter(r=>r.source!==channel.source);
      cache.clear();
    }
    return {channels:channels.map(c=>({...c})),bridge,
      downloads: {windows:{bytes:17000000,sha256:"abcdef01".repeat(8)},guide:{bytes:620000,sha256:"abcdef02".repeat(8)}},
      nodes:[{id:"n1",name:"办公室电脑",locked:false,online:true,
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
  const cached=params.cache_only || cache.has(key);
  if (!cached) {
    cache.add(key);
    catalog.recent.unshift({source,name,site:params.site,query:params[c.kind],shop:params.shop||"",capability:c.key,
      fresh:true,fetched_at:stamp});
    if (provider) {provider.monthly++;provider.attempts++;provider.today++;}
  }
  const data = c.key==="lingxing_item"?{asin:params.asin,shop:params.shop,msku:"BAG-01",fba_available:0,units_30d:13,price:19.99}:
    c.key==="home_asin_pulse"?{asin:params.asin,title:"Travel Bag",est_sales:1234}:
    c.key==="home_keyword_pulse"?{keyword:params.keyword,detail:{searchVolume:7654},trend:null}:
    c.kind==="asin"?{asin:params.asin,monthly_sales:1234}:{keyword:params.keyword,search_volume:7654};
  return {source, source_name:name, channel:"snapshot", site:params.site,query:params[c.kind],capability:c.key,
    definition:c.definition, ttl_days:c.days, fetched_at:stamp,cached, persisted:true, coalesced:false, warnings:[],data};
}
