// Listing 工作台 API 层：普通请求 + 后台 job（SSE 进度、轮询兜底）。
// 自己一个 axios 实例：生图 / 抓取的请求很长，不能套公共实例的 30 秒超时。
import axios from "axios";
import { protectContext } from "./sessionContext";
import type { Job, ProjectDetail, ProjectSummary, RefImages } from "../types/listing";
import { errText } from "../lib/errText";

const api = axios.create({ baseURL: "/api/listing", withCredentials: true });
protectContext(api, /^\//);

export function messageOf(error: unknown): string {
  const err = error as { response?: { data?: { detail?: string } }; message?: string };
  return errText(err, String(error));
}

// ─── 项目 ─────────────────────────────────────────────────────────────────────

export const listProjects = async (): Promise<ProjectSummary[]> =>
  (await api.get("/projects")).data;

export const createProject = async (asin: string, marketplace: string) =>
  (await api.post("/projects", { asin, marketplace })).data as { id: string };

export const getProject = async (id: string): Promise<ProjectDetail> =>
  (await api.get(`/projects/${id}`)).data;

export const deleteProject = async (id: string) => api.delete(`/projects/${id}`);

export const saveProductInfo = async (id: string, info: Record<string, string>) =>
  (await api.post(`/projects/${id}/product-info`, info)).data;

export const getReferenceImages = async (id: string): Promise<RefImages> =>
  (await api.get(`/projects/${id}/reference-images`)).data;

export const uploadImage = async (id: string, file: File) => {
  const fd = new FormData();
  fd.append("file", file);
  return (await api.post(`/projects/${id}/upload-image`, fd, {
    headers: { "Content-Type": "multipart/form-data" },
  })).data;
};

export const setUploadedImageRole = async (id: string, filename: string, role: string): Promise<RefImages> =>
  (await api.post(`/projects/${id}/uploaded-image/${encodeURIComponent(filename)}/role`, { role })).data;

export const deleteUploadedImage = async (id: string, filename: string) =>
  (await api.delete(`/projects/${id}/uploaded-image/${encodeURIComponent(filename)}`)).data;

/**
 * 成图的下载文件名，和服务端 PSD 的命名规则一致（routers/listing/export.py）：
 * `{ASIN}_{gallery|aplus}_{序号两位}_{角色}.{扩展名}`。以前 PNG 直接用存储文件名
 * （一串哈希），同一张图下 PNG 和 PSD 名字对不上，下多了也认不出是哪张。
 */
export function listingFileName(asin: string, deliverable: string, index: number, role: string, ext: string): string {
  const safe = (v: string, fb: string) =>
    (String(v || "").replace(/[\\/:*?"<>|\u0000-\u001f]+/g, "-").replace(/^[ .-]+|[ .-]+$/g, "").slice(0, 60)) || fb;
  const kind = deliverable === "aplus" ? "aplus" : "gallery";
  return `${safe(asin, "listing")}_${kind}_${String(index + 1).padStart(2, "0")}_${safe(role, "shot")}.${ext}`;
}

/** 从成图 URL 推扩展名（存储文件名带后缀），推不出来按 png。 */
export function extOfUrl(url: string): string {
  const m = /\.(png|jpe?g|webp)(?:\?|$)/i.exec(url || "");
  return m ? m[1].toLowerCase().replace("jpeg", "jpg") : "png";
}

/** 拉某张成图的 PSD（分层文件）。服务端要做 RLE 压缩，1600×1600 约两三秒。 */
export const fetchPsd = async (id: string, deliverable: string, slot: string) => {
  let resp;
  try {
    resp = await api.get(`/projects/${id}/psd`, {
      params: { deliverable, slot }, responseType: "blob", timeout: 180000,
    });
  } catch (error) {
    // responseType:"blob" 会把 JSON 错误体也包成 Blob，不拆开的话用户只看到
    // "Request failed with status code 400"，真正的原因（这张还没渲染等）全丢了。
    const data = (error as { response?: { data?: unknown } }).response?.data;
    if (data instanceof Blob) {
      const text = await data.text();
      let detail = text;
      try { detail = JSON.parse(text).detail || text; } catch { /* 非 JSON：原样带出 */ }
      throw new Error(detail || "PSD 导出失败");
    }
    throw error;
  }
  const disposition = String(resp.headers["content-disposition"] || "");
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  const plain = /filename="([^"]+)"/i.exec(disposition);
  const name = encoded ? decodeURIComponent(encoded[1]) : plain ? plain[1] : "listing.psd";
  return { blob: resp.data as Blob, name };
};

export const saveCreativeSet = async (id: string, deliverable: string, plan: unknown) =>
  (await api.post(`/projects/${id}/creative-set`, { deliverable, plan }, { timeout: 120000 })).data;

// ─── 后台任务 ─────────────────────────────────────────────────────────────────

export const getJob = async (jobId: string): Promise<Job> =>
  (await api.get(`/jobs/${jobId}`)).data;

export const getProjectJobs = async (id: string): Promise<{ jobs: Job[]; active: Job[] }> =>
  (await api.get(`/projects/${id}/jobs`)).data;

export const startScrape = async (id: string): Promise<Job> =>
  (await api.post(`/projects/${id}/scrape`)).data;

export const startAnalyze = async (id: string): Promise<Job> =>
  (await api.post(`/projects/${id}/ai-analyze`)).data;

export const startCopy = async (id: string, extraNotes = "", competitorAsins: string[] = []): Promise<Job> =>
  (await api.post(`/projects/${id}/copy`, { extra_notes: extraNotes, competitor_asins: competitorAsins })).data;

export const startPlan = async (id: string, params: {
  target_count: number; color_scheme?: string; deliverable: string;
  visual_tone: string; language: string; brief: string;
}): Promise<Job> => (await api.post(`/projects/${id}/plan-image-set`, params)).data;

export const startRenderImage = async (id: string, params: {
  deliverable: string; index: number; expected_source?: string; prompt_override?: string;
}): Promise<Job> => (await api.post(`/projects/${id}/render-image`, params)).data;

export const startRenderSet = async (id: string, params: {
  deliverable: string; expected_source?: string; only_missing?: boolean;
}): Promise<Job> => (await api.post(`/projects/${id}/render-set`, params)).data;

export const startReviewSet = async (id: string, deliverable: string): Promise<Job> =>
  (await api.post(`/projects/${id}/review-image-set`, { deliverable })).data;

/**
 * 订阅一个 job 的进度：SSE 优先，断线自动退回 2s 轮询。
 * onUpdate 在每次进度和终态时都会被调用；返回取消函数。
 */
export function watchJob(jobId: string, onUpdate: (job: Job) => void): () => void {
  let closed = false;
  let source: EventSource | null = null;
  let pollTimer: ReturnType<typeof setTimeout> | null = null;

  const finish = () => {
    closed = true;
    source?.close();
    if (pollTimer) clearTimeout(pollTimer);
  };

  const handle = (job: Job) => {
    if (closed) return;
    onUpdate(job);
    if (job.status !== "running") finish();
  };

  const poll = async () => {
    if (closed) return;
    try {
      handle(await getJob(jobId));
    } catch {
      /* 网络抖动继续等 */
    }
    if (!closed) pollTimer = setTimeout(poll, 2000);
  };

  try {
    source = new EventSource(`/api/listing/jobs/${jobId}/events`, { withCredentials: true });
protectContext(api, /^\//);
    source.onmessage = (event) => {
      try {
        handle(JSON.parse(event.data) as Job);
      } catch {
        /* 跳过坏帧 */
      }
    };
    source.onerror = () => {
      // SSE 断开（代理缓冲/网络切换）→ 轮询兜底
      source?.close();
      source = null;
      if (!closed && !pollTimer) poll();
    };
  } catch {
    poll();
  }
  return finish;
}
