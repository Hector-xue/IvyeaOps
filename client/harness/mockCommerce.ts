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
    titles:["Hard Shell 8L Travel Organizer"],bullets_b:["Travel with a compact case"],images:[], history:order?[order]:[],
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
