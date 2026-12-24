import { flowListing } from "./mockDigital";
import type { PublishDraft, PublishOrder } from "../src/api/commerce";

let order: PublishOrder | undefined;
export function mockCommerce(path: string, d: PublishDraft) {
  const desktop = new URLSearchParams(location.search).get("channel") === "desk";
  const now = Date.now()/1000;
  if (path.endsWith("/publish")) return {
    site:"US", currency:"USD", fields:{item_name:"标题",purchasable_offer:"报价",fulfillment_availability:"自配送库存"},
    defaults:{price:"29.99",stock:35,name:"Hard Shell 8L Travel Organizer",brand:"West",bullets:["Expandable body","Double zipper"],
      description:"Protect accessories during travel.",keywords:"travel organizer",gtin_type:"upc",gtin:"036000291452",product_type:"TRAVEL_CASE"},
    nodes:[{id:"n1",name:"办公室电脑",online:true}], origin_ready:true,
    markets:desktop ? [] : [{sid:"7",name:"West",country:"US",seller_id:"ASELLER",marketplace_id:"ATVPDKIKX0DER",reason:""}],
    titles:["Hard Shell 8L Travel Organizer"],bullets_b:["Travel with a compact case"],images:[], history:flowListing()?[flowListing()]:order?[order]:[],
  };
  if (path.endsWith("/fields")) return {version:1,required:["brand"],fields:[{key:"brand",label:"品牌",required:true,options:[],parts:["value"]}]};
  if (path.endsWith("/preview")) {
    const blockers = !d.sku || !d.reviewed ? ["请填写 SKU 并确认商品资料"] : [];
    order = {
      id:"order-"+now, status:blockers.length?"blocked":"preview", actor:"admin", created:now, expires:now+900,receipt:{},
      payload:{title:"修改商品 · US · "+d.sku,site:"US",confirm_text:d.sku, draft:d,blockers,
        route:desktop?{channel:"desk",label:"Windows 电脑",skipped:[{channel:"SP-API",reason:"尚未配置亚马逊凭据"}]}
          :{channel:"sp",label:"亚马逊 SP-API",skipped:[]},target:desktop ? {}:{sid:"7", seller_id:"ASELLER",marketplace_id:"ATVPDKIKX0DER"},
        params:{sku:d.sku,product_type:d.product_type,attributes:{item_name:[{value:d.name}]}},
        validation:desktop?{}:{status:"VALID",before:{item_name:[{value:"Travel Organizer"}]}},
      },
    };
  }
  if (order && path.endsWith("/submit")) order = {...order,status:desktop?"queued":"accepted",
    receipt:desktop?{task_id:"t1"}:{submission_id:"R-123456"}};
  if (order && path.endsWith("/check")) order = {...order,status:"verified",receipt:{summary:{asin:"B0EXAMPLE1",status:["BUYABLE","DISCOVERABLE"]}}};
  return order;
}

import type { LaunchDraft, LaunchOrder, LaunchCampaign } from "../src/api/commerce";
let campaigns: LaunchOrder[] = [];
export function mockAds(path: string, d: LaunchDraft, params?: {sid?:string; listing_order?:string}) {
  const now = Date.now()/1000;
  if (path.endsWith("/start")) return {
    scope:["7"], sites:["US","UK","CA"], active:true, nodes:[],
    markets:[{sid:"7",name:"West",country:"US",ads_profile_id:"102",reason:""}],
    history:campaigns.filter(o=>o.payload.draft.sid===params?.sid &&
      (!params?.listing_order || (o.payload.draft.listing_order===params.listing_order && o.status==="paused"))),
  };
  if (path.endsWith("/preview")) {
    const bid = Number(d.price)*Number(d.target_acos_pct)*Number(d.conversion_pct)/10000;
    const items: LaunchCampaign[] = ["自动","手动精准","手动词组","品牌防御"].map((name,i)=>({
      name:d.sku+" · SP · "+name,sku:d.sku,allocation:40-10*i,budget:Number(d.daily)*(.4-.1*i),
      keywords:i===0?[]:i===3?[d.brand]:d.keywords,match:i===0?"AUTO":i===2?"PHRASE":"EXACT",state:"PAUSED",bid,
    }));
    campaigns = items.map((c,i)=>(d.listing_order && campaigns.find(o=>o.status==="paused" &&
      o.payload.draft.listing_order===d.listing_order && o.payload.params.allocation===c.allocation)) ||
      ({id:"ad-"+i,status:"preview",actor:"admin",created:now,expires:now+900,receipt:{},
      payload:{title:c.name,site:d.site,confirm_text:d.sku, draft:d,blockers:[],params:c,
        route:{channel:"ads",label:"亚马逊广告 API",skipped:[]},target:{sid:d.sid,ads_profile_id:"102",marketplace_id:"ATVPDKIKX0DER"}}}));
    return {currency:"USD",daily:Number(d.daily),bid,raw_bid:bid,orders:campaigns,campaigns:items};
  }
  if (path.endsWith("/submit")) {
    const index = campaigns.findIndex(o=>path.includes("/"+o.id+"/"));
    campaigns[index] = {...campaigns[index],status:"paused",receipt:{receipts:[{resource:"campaigns",index:0,id:"502"}]}};
    return campaigns[index];
  }
  const rules = ["关键词降价","关键词提价","活动降预算","活动提预算"].map((label,i)=>({
    rule:"rule"+i,label,locked:false,samples:i*2,wins:i,rate:i?.5:null,tier:"recommend",
    reasons:["只建议对账 5/14 天","成熟样本不足","未授权按战绩执行"],required_samples:i%2?30:15,required_rate:i%2?90:80,
    executions:i+1,mature:i*2,rolled_back:0,saved:4*i,orders_delta:2*i,
  }));
  if(path.endsWith("/weekly")) return {from:"2026-12-14",to:"2026-12-20",rules,changes:[]};
  return {settings:{active:true,permitted:false,locks:[],since:"2026-12-15",synced:now,promo:false,error:""},
    quota:{cap:2540,used:0,pct:5,daily_average:508},days:5,global_auto:false,fresh:true,rules};
}
