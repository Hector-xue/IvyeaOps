import type { StoreRow } from "../../../api/dataSources";

export const labels:Record<string,string> = {
  promo_cost:"已花费",group:"广告组",word:"投放词",match:"匹配方式",portfolio:"广告组合",suggested:"建议竞价",bid:"当前竞价",serving:"服务状态",target_count:"投放数",
  direct_sales:"直接销售额",direct_orders:"直接订单",ad_units:"广告销量",cpa:"CPA",
  fba_available:"FBA 可售",sales:"销售额",profit:"结算毛利",margin:"毛利率",units:"销量",cost:"合计成本",purchase:"采购成本",fba_fee:"FBA 发货费",
  first_fee:"头程成本",storage_fee:"仓储费",platform_fee:"平台费",returns:"退货量",refunds:"退款量",refund_rate:"退款率",
  refund:"收入退款额",discount:"促销折扣",ads_cost:"广告花费",ads_sales:"广告销售额",ads_orders:"广告订单",
  acos:"ACOS",tacos:"TACOS",roas:"ROAS",cpc:"CPC",ctr:"点击率",conversion:"转化率",campaign:"广告活动",budget:"日预算",
  clicks:"点击",impressions:"曝光",state:"状态",start:"开始日期",end:"结束日期",promo_type:"活动类型",discount_rate:"折扣比例",
  sku:"SKU", warning:"预警状态", pending_transfer:"待调仓", planned:"计划入库", marked:"标发在途", investigating:"调查中",
  awd_stock:"AWD 在库",awd_available:"AWD 可用",awd_shipping:"AWD 待发货",awd_marked:"AWD 标发在途",awd_inbound:"AWD 实际在途",
  awd_to_fba:"AWD → FBA 实际在途",awd_fba_marked:"AWD → FBA 标发在途",awd_total:"AWD 可用及在途",
  age_0:"0–30 天",age_31:"31–60 天",age_61:"61–90 天",
  total_stock:"总库存",available:"FBA 可售",usable:"可用库存",merchant:"FBM 可售",inbound:"实际在途",days:"历史供货天数",
  unsellable:"不可售",reserved:"预留",daily:"报表日均销量",estimated_daily:"库存反推日均（估算）",cover:"预计可售天数",restock:"建议补货",receiving:"入库中",
  transferring:"调仓中",shipping:"待发货",age_91:"91–180 天",age_181:"181–270 天",age_271:"271–330 天",
  age_331:"331–365 天",age_365:"365 天以上",fnsku:"FNSKU",ad_type:"广告类型",suggestion:"建议核查",asin:"ASIN",
  msku:"MSKU",shop:"店铺",site:"站点",currency:"币种",warehouse:"仓库",promotion:"促销活动",
};
export const fields:Record<string,string[]> = {
  profit:["sales","profit","margin","units","ads_cost","discount","cost","purchase","platform_fee","fba_fee","storage_fee","first_fee","returns","refunds","refund","refund_rate"],
  fba:["available","inbound","cover","restock","reserved","unsellable","total_stock","usable","daily","estimated_daily","days","merchant","transferring","shipping","receiving","pending_transfer","planned","marked","investigating","age_0","age_31","age_61","age_91","age_181","age_271","age_331","age_365","sku","fnsku","warning","awd_stock","awd_available","awd_shipping","awd_marked","awd_inbound","awd_to_fba","awd_fba_marked","awd_total"],
  ads:["ads_cost","ads_sales","acos","roas","ads_orders","tacos","profit","sales","suggestion"],
  promo:["discount","sales","units","profit","margin"],
  campaign:["ads_cost","ads_sales","acos","roas","ads_orders","clicks","impressions","budget","ctr","conversion","cpc","state","ad_type","start","end","suggestion"],
  promotion:["budget","promo_cost","end","state","discount","discount_rate","sales","start","promo_type","units","asin","msku"],
};
const percent=new Set(["margin","acos","tacos","refund_rate","ctr","conversion","discount_rate"]);
const numeric=new Intl.NumberFormat("zh-CN",{maximumFractionDigits:2});
export function display(k:string,v:StoreRow[string]) {
  if(typeof v!=="number")return v||"—";
  if(!Number.isFinite(v))return "—";
  if(percent.has(k))return numeric.format(v*100)+"%";
  return numeric.format(v)+(k==="roas"?"×":"");
}
export function inventory(r:StoreRow,target:number) {
  const {available,days,inbound}=r;
  const row={...r};
  if(typeof available==="number" && available>0 && typeof days==="number" && days>0){
    const velocity=available/days;
    row.estimated_daily=velocity;
    if(typeof inbound==="number"){
      row.cover=(available+inbound)/velocity;
      row.restock=Math.max(0,Math.ceil(velocity*target-(available+inbound)-1e-9));
    }
  }
  return row;
}
export function advice(row:StoreRow,goal:number) {
  if(!row.currency || typeof row.ads_cost!=="number" || !(row.ads_cost>0) || row.ads_sales==null)return;
  if(row.ads_sales===0 || row.ads_orders===0)return "已有花费且销售额或订单为零，核对归因周期和搜索词。";
  if(typeof row.profit==="number" && row.profit<0)return "结算亏损，先核对费用和折扣，再评估投放。";
  if(typeof row.acos==="number" && row.acos>goal/100)return "ACOS 超出目标，按花费检查搜索词和出价。";
}
// 只汇总覆盖完整、币种相同的列。缺失不补零，比例按分子分母总和计算。
export function sum(rows:StoreRow[],key:string):number|undefined {
  if(!rows.length || rows.some(r=>!Number.isFinite(r[key])))return;
  if(["sales","profit","discount","ads_cost","ads_sales"].includes(key) &&
    (!rows[0].currency || rows.some(r=>r.currency!==rows[0].currency)))return;
  return rows.reduce((n,r)=>n+Number(r[key]),0);
}
export function totals(rows:StoreRow[],view:string) {
  const m:StoreRow={};
  if(view==="fba"){
    for(const k of ["available","inbound","reserved","unsellable"])m[k]=sum(rows,k);
  } else if(view==="promotion"){
    m["活动行数"]=rows.length;
    m["到期日期数"]=new Set(rows.map(r=>r.end)).size;
  } else if(view==="ads" || view==="campaign"){
    m.ads_cost=sum(rows,"ads_cost");m.ads_sales=sum(rows,"ads_sales");m.ads_orders=sum(rows,"ads_orders");
    m.acos=m.ads_sales && m.ads_sales>0 && m.ads_cost!=null?m.ads_cost/m.ads_sales:undefined;
  } else {
    if(view==="promo")m.discount=sum(rows,"discount");
    m.sales=sum(rows,"sales");m.profit=sum(rows,"profit");m.units=sum(rows,"units");
    if(view==="profit")m.margin=m.sales && m.sales>0 && m.profit!=null?m.profit/m.sales:undefined;
  }
  return m;
}
