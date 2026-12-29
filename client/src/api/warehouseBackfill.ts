import {api} from "./client";

export type BackfillSource = "web" | "api";
type Job = {
  id:string; start:string; end:string; kinds:string[]; currency:string; status:string; total:number;
  done:number; failed:number; skipped:number; rows:number; note:string; retry_at?:number;
};
type Interval = {kind:string; sid:number; start:string; attempts:number; status:string; rows:number; note:string; evidence:string};
export type BackfillSnapshot = {
  revision:string; ready:boolean; currency:string; kinds:string[]; stores:{sid:number;name:string;country:string}[];
  jobs:Job[]; intervals?:Interval[]; more?:boolean;
  coverage?:{kind:string;requested:number;verified:number;failed:number}[];
};
type BackfillCommand = {source:BackfillSource; revision:string; id:string} & (
  | {action:"start"; start:string; end:string; kinds:string[]; sids:number[]; overlap:number}
  | {action:"pause"|"resume"|"cancel"}
);
export type BackfillAction = BackfillCommand["action"];
const path = "/data-sources/backfill";

export async function listBackfills(source:BackfillSource, id:string, offset:number) {
  return (await api.get<BackfillSnapshot>(path,{params:{source,id,offset}})).data;
}

export async function changeBackfill(command:BackfillCommand) {
  await api.post(path,command);
}
