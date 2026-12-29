import {api} from "./client";
import type {LoginEvent, LoginView, ShopProduct,StoreRow} from "./dataSources";
import type {PublishDraft} from "./commerce";

export type Keyword={word:string;match:string;bid?:string|number|null};
export type Plan={name:string;group:string;targets:Keyword[];budget?:string;strategy?:string};
export type Strategy={site:string;asin:string;campaigns:Plan[];negatives:Keyword[]};
export type Destination=Pick<ShopProduct,"shop"|"site"|"asin"|"msku">;
export type WebOrder={id:string;actor:string;expires:number;created:number;status:string;receipt:{note?:string};
  payload:Destination&{op:"listing"|"campaign"|"change";revision:string;stock?:number;currency?:string;
    campaign?:Plan;ticket?:string;intent?:string;fields?:Record<string,string>;before?:StoreRow;image_count:number;confirm_text:string;
    action?:string;row?:StoreRow;plan?:{before?:number;after?:number}}};
export type Frame=LoginView&{key:string;seq:number;closed?:boolean;order?:WebOrder;hint:string;warning?:string;upload?:boolean};
export type Profile={ad_notes?:Record<string,string>;listing:ShopProduct;market:StoreRow;period?:string[];finance_period?:string[];settlement?:StoreRow;
  products:StoreRow[];queries:StoreRow[];keywords:StoreRow[];targets:StoreRow[];fetched:Record<string,number>};
export type WordReport={fetched:number;cached:boolean;complete:boolean;total?:number;rows:{keyword:string;search_volume?:number;bid?:number;organic?:{page:number;pos:number};ad?:{page:number;pos:number}}[]};
const base="/data-sources/operations";
export const importPlan=async(job:string)=>(await api.get<Strategy>(base+"/strategy/"+encodeURIComponent(job))).data;
export const previewWeb=async(body:Destination & {revision:string;campaign?:Plan;project?:string;listing?:PublishDraft})=>(await api.post<WebOrder>(base+"/orders",body)).data;
export const webHistory=async(revision:string)=>(await api.get<{items:WebOrder[]}>(base+"/orders",{params:{revision}})).data;
export const taskWeb=async(tid:string,revision:string,choice:string)=>(await api.post<WebOrder>(base+"/task/"+encodeURIComponent(tid),{},{params:{revision,choice}})).data;
export const receipt=async(id:string,revision:string,submitted:boolean,note:string)=>(await api.post<WebOrder>(base+"/orders/"+id+"/receipt",{revision,submitted,note})).data;
export const windowAction=async(id:string,body:{action:"open"|"view"|"close";key?:string;seq?:number;revision?:string;confirmation?:string;authorize?:boolean;events?:LoginEvent[];insert?:string;image?:number})=>
  (await api.post<Frame>(base+"/orders/"+id+"/window",body,{timeout:270000})).data;
export const productProfile=async(params:Destination & {revision:string;days:number})=>(await api.get<Profile>(base+"/profile",{params})).data;
export const wordReport=async(query:string,site:string,reverse:boolean,refresh=false)=>(await api.post<WordReport>(base+"/terms",{query,site,reverse,refresh},{timeout:1860000})).data;
export function destination(x:ShopProduct):Destination {
  const {shop,site,asin,msku}=x;
  return {shop,site,asin,msku};
}
