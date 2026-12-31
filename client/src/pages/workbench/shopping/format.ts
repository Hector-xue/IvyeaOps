import type { Stats } from "../../../api/shopping";
import { currencyOf } from "../../../lib/marketplaces";

export const options = (labels:Record<string,string>)=>Object.entries(labels).map(([value,label])=>({value,label}));
export const stamp = (ts:number)=>ts?new Date(ts*1000).toLocaleString("zh-CN",{hour12:false}):"—";
export const rate = (n:number,d:number)=>d ? Number((n*100/d).toFixed(1))+"%" : "—";
export const hits = (s:Stats)=>rate(s.hits,s.valid);
export const price = (n:unknown,site:string)=>n==null || n==="" ? "—" : /^\d+(\.\d+)?$/.test(String(n)) ? currencyOf(site)+" "+n : String(n);
export const market = (asin:string,site:string)=>"/market?mode=asin&q="+encodeURIComponent(asin)+"&site="+encodeURIComponent(site);
export const detail = (asin:string,site:string)=>"/asin/"+encodeURIComponent(asin)+"?marketplace="+encodeURIComponent(site);
