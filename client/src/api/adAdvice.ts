import type { AdDetailScope, CampaignScope, StoreRow } from "./dataSources";
import { api } from "./client";

export type Scope=AdDetailScope|CampaignScope|"settlement";
export type Candidate={id:string;name:string;action:string;reason:string;basis:string;goal:number;row:StoreRow;period?:string[];
  plan:{op?:string;before?:number;after?:number};ai?:{priority:string;advice:string}};
export type Advice={quality?:string;note?:string;items:Candidate[];fingerprint:string;count:number;waiting:number;fetched:number;period?:string[];stale:boolean};
export type Task={daily?:Scope;follow?:{start:string;end:string;days:number;coverage:number;metrics:StoreRow}[];id:string;candidate:Candidate;actor:string;created:number;updated:number;status:"pending"|"done"|"cancelled"|"sending"|"submitted";note:string;native:string};
type Options={revision:string;scope:Scope;goal:number};
type Request=Options & {fingerprint:string};
const advice="/data-sources/ad-advice",tasks="/data-sources/ad-tasks";
export const readAdvice=async(params:Options)=>(await api.get<Advice>(advice,{params})).data;
export const analyze=async(body:Request & {shop:string;ids:string[];context:boolean})=>(await api.post<Advice>(advice,body,{timeout:600000})).data;
export const createTasks=async(body:Request & {ids:string[];ai:boolean})=>(await api.post<{ids:string[]}>(tasks,body)).data;
export const readTasks=async(revision:string)=>(await api.get<{active:boolean;items:Task[]}>(tasks,{params:{revision}})).data;
export const updateTask=async(id:string,revision:string,action:"done"|"cancelled"|"review",note:string)=>
  (await api.post(tasks+"/"+id,{revision,action,note},{timeout:120000})).data;
