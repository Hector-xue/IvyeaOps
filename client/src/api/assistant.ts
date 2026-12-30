import { api } from "./client";

/**
 * 把一张附图换成 `ivyea-ref://` 短句柄。
 *
 * 任务台在发送前调它：图片本体留在服务器上，只有句柄跟着这一轮进模型，agent 拿
 * 句柄填 image_generate 的 image_urls 就是图生图。data URL 有几百 KB，让它穿过
 * 工具调用参数是不可能的。
 */
export async function imageRef(dataUrl: string): Promise<{ ref: string; bytes: number }> {
  const r = await fetch("/api/assistant/image/ref", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify({ data_url: dataUrl }),
  });
  if (!r.ok) {
    const d = await r.json().catch(() => ({} as any));
    throw new Error(d.detail || `HTTP ${r.status}`);
  }
  return r.json();
}

/**
 * `ivyea-ref://<id>` → 能直接放进 `<img src>` 的地址。
 *
 * 历史会话是从 agent 的存档里恢复的，而存档里只有文字（图片从来不进模型），
 * 用户发过的那张图只剩这串句柄 —— 会话记录里的缩略图靠它取回原图。
 * 不是句柄（http 地址、data URL）就原样返回。
 */
export function imageRefUrl(ref: string): string {
  const id = String(ref || "").trim();
  if (!id.startsWith("ivyea-ref://")) return id;
  return "/api/assistant/image/ref/" + encodeURIComponent(id.slice("ivyea-ref://".length));
}

export type ImageSource = "agent"|"api";
export type ImageAvailability = {
  image_source:ImageSource; image_label:string; image_ready:boolean;
  agent_supported?:boolean; agent_label:string; agent_problem:string; api_ready:boolean;
};
export type ImageResult = {status:string;images:string[];error?:string};
export async function imageAvailability(){
  const {data}=await api.get<ImageAvailability>("/assistant/status");
  return data;
}
export async function drawImage(prompt:string,size:string,refs:string[],expected_source:ImageSource){
  const {data}=await api.post<{task_id:string}>("/assistant/image",{prompt,size,n:1,image_urls:refs,expected_source},{timeout:220000});
  return data.task_id;
}
export async function imageResult(task_id:string){
  const {data}=await api.get<ImageResult>("/assistant/image/status",{params:{task_id}});
  return data;
}

export type ImageReceipt = {
  task_id:string; ts:number; prompt:string; size:string; status:string; count:number; preview:string; remote:boolean;
};
export async function imageHistory(offset:number){
  const {data}=await api.get<{items:ImageReceipt[];total:number}>("/assistant/image/history",{params:{offset,limit:8}});
  if(!Array.isArray(data?.items)) throw new Error("当前服务未返回作图记录，请检查工作台版本。");
  return data;
}
