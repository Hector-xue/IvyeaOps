import type { GatewayCatalog, MemberSource } from "../src/api/dataSources";

const catalog: GatewayCatalog = {
  enabled: true,
  capabilities: [
    { key: "monthly_sales", label: "月销量", kind: "asin", definition: "来源提供的月销量估算，非订单结算数据", days: 7 },
    { key: "search_volume", label: "月搜索量", kind: "keyword", definition: "指定站点完整关键词的月搜索量", days: 30 }
  ],
  sources: [{id:"sorftime",name:"Sorftime",capabilities:["monthly_sales","search_volume"]}]
};
const channels: MemberSource[] = ["sellersprite","helium10"].map((name, i) => ({
  source: "web:"+name, label: i?"Helium 10 网页":"卖家精灵网页", task_type: "member."+name,
  enabled: false, node: "", cap: 10, reason: i?"检测到验证码，查询已暂停。请在电脑上确认后重新授权。":"",
  today: 0, attempts: 8, monthly: 7, reused: 13, saved: 13, retry_in: 0
}));
export function mockGateway(full: string, body: any, params: any) {
  if (full.startsWith("/data-sources/gateway")) {
    for (const c of catalog.capabilities) if (body.days?.[c.key]) c.days = body.days[c.key];
    return {...catalog};
  }
  if (full.startsWith("/data-sources/members")) {
    const channel = channels.find(c=>decodeURIComponent(full).endsWith("/"+c.source));
    if (channel && (!body.enabled || body.approved)) Object.assign(channel,body,{reason:""});
    return {channels:channels.map(c=>({...c})),nodes:[{id:"n1",name:"办公室电脑",locked:false,online:true,types:["member.sellersprite"],member_scopes:["sellersprite:asin:US"]}]};
  }
  params = params || {...body, cache_only:false, manual:true};
  (window as any).__gateway = params;
  const c = catalog.capabilities.find(c=>full.endsWith("/"+c.key))!;
  const source=params.source==="auto"?"sorftime":params.source;
  return {source, source_name:channels.find(s=>s.source===source)?.label || "Sorftime",
    channel:"snapshot", site:params.site, query:params[c.kind], capability:c.key,
    definition:c.definition, ttl_days:c.days, fetched_at:new Date().toISOString(), cached:params.cache_only,
    coalesced:false, warnings:[], data: c.kind==="asin"?{asin:params.asin,monthly_sales:1234}:{keyword:params.keyword,search_volume:7654}};
}
