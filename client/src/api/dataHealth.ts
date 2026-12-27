import { api } from "./client";
import type { WebRefresh, GrantState } from "./dataSources";

export type Dataset = {
  revision:string; error?:string; rows:number; currency:string; first:string; last:string; fetched:number;
  stores:{sid:number;name:string;site:string;currency:string;group:string;days:number;first?:string;last?:string}[];
  progress?:{running:boolean;done:number;total:number;finished_at:number;last_error:string}|null;
  check:string; compared?:boolean; start:string; end:string; missing:string[];
};
export type Health = {
  preferred:string; as_of:number;
  channels:{grant_state?:GrantState;name:string;account?:string;ready:boolean|null;reason:string;at:number}[];
  datasets:Record<string,Dataset>;
  reports:{scope:string;period?:string[];rows:number;skipped:number;stale:boolean;fetched:number;origin:string}[];
  plans:(WebRefresh & {attempt?:number;retry_at?:number})[];
  preheat:{enabled:boolean;running:boolean;last_finished_at?:string;last_result?:{status?:string;ok:boolean;error?:string}};
  resources:{error?:string;images:number;copy:number;missing:number;approvals:number};
  backup:{error?:string;created?:number;count?:number;media?:boolean;key?:boolean;verified?:boolean};
  space:{size:number;free:number;warehouse:number;bi:number};
};


export async function dataHealth() {
  return (await api.get<Health>("/data-sources/health")).data;
}

export async function mediaBackup() {
  const {data}=await api.post<{path:string}>("/admin/backup",{include_media:true},{timeout:600000});
  return data.path;
}

export async function backupKey(passphrase:string) {
  return (await api.post<Blob>("/admin/backup-key",{passphrase},{responseType:"blob"})).data;
}
