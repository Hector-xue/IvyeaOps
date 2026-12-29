import {api} from "./client";
import {saveBlob} from "../lib/saveBlob";

export type ReportFields = {kind:string; currency:string; start:string; end:string};
export type ReportCheck = ReportFields & {
  shops:string[]; rows:number; dates:number; proof:string; duplicates:number; imported:number; warnings:string[];
};
export type WarehouseReport = ReportFields & {
  id:string; filename:string; status:string; origin:"upload"|"center"|"export"; detail:string;
  sha256:string; attempts:number; bytes:number; updated:number; shops:string[]; imported:number; remote_id:string;
  generation:string; download:string; parse:string; can_inspect?:boolean; can_download?:boolean; preview?:ReportCheck; result?:ReportCheck;
};
export type ReportList = {
  revision:string; enabled:boolean; grant_state:string; items:WarehouseReport[]; total:number; storage_bytes:number;
};
const path="/data-sources/reports";
export const listReports=async (params:{kind:string;status:string;q:string;start:string;end:string;offset:number;limit:number},signal:AbortSignal)=>
  (await api.get<ReportList>(path,{params,signal})).data;

export async function uploadReport(revision:string,file:File,fields:ReportFields) {
  const form=new FormData();
  form.append("file",file);
  form.append("revision",revision);
  for (const [key,value] of Object.entries(fields)) form.append(key,value);
  return (await api.post<WarehouseReport>(path+"/upload",form,{timeout:120000})).data;
}
export async function processReport(revision:string,id:string,action:"inspect"|"retry"|"commit",fields:Partial<ReportFields>={},proof?:string) {
  return (await api.post<WarehouseReport>(path+"/"+encodeURIComponent(id),{revision,action,...fields,proof},{timeout:action==="retry"?530000:150000})).data;
}
export async function originalReport(report:WarehouseReport) {
  const {data}=await api.get<Blob>(path+"/"+encodeURIComponent(report.id)+"/file",{responseType:"blob",timeout:90000});
  const file=report.filename.replace(/[\\/\x00-\x1F]/g,"_");
  saveBlob(data,/\.(csv|xlsx)$/i.test(file)?file:"领星报表.xlsx");
}
