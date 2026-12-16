// 视频给智能体看（server/app/routers/media.py）：上传 → 后台抽帧 / 看画面 / 转写 → 「视频档案」。
import { api } from "./client";

export type VideoJob = {
  id: string;
  name: string;
  status: "queued" | "running" | "done" | "failed";
  step: string;
  error: string;
  duration: number;
  width: number;
  height: number;
  has_audio: boolean;
  frames: { t: number; url: string }[];
  transcript_chars: number;
  transcriber: string;
  asr_note: string;
  look_error: string;
  /** 给智能体的那份文字（时间点画面描述 + 转写） */
  dossier: string;
  source_url: string;
};

export const VIDEO_EXT = ["mp4", "mov", "m4v", "webm", "mkv", "avi", "3gp", "ogv", "flv", "wmv", "mpeg", "mpg"];

export function isVideoFile(f: File): boolean {
  const ext = (f.name.split(".").pop() || "").toLowerCase();
  return f.type.startsWith("video/") || VIDEO_EXT.includes(ext);
}

export async function uploadVideo(file: File, onProgress?: (pct: number) => void): Promise<VideoJob> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await api.post<VideoJob>("/media/video", form, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 20 * 60 * 1000,
    onUploadProgress: (e) => { if (onProgress && e.total) onProgress(Math.round((e.loaded / e.total) * 100)); },
  });
  return data;
}

export async function videoStatus(id: string): Promise<VideoJob> {
  const { data } = await api.get<VideoJob>(`/media/video/${encodeURIComponent(id)}`);
  return data;
}

/** 等处理完（每 1.5 秒问一次）。onStep 每次都回调，界面显示进度。 */
export async function waitVideo(id: string, onStep: (j: VideoJob) => void, signal?: { stop: boolean }): Promise<VideoJob> {
  for (;;) {
    const j = await videoStatus(id);
    onStep(j);
    if (j.status === "done" || j.status === "failed" || signal?.stop) return j;
    await new Promise((r) => setTimeout(r, 1500));
  }
}

export function fmtClock(t: number): string {
  const s = Math.max(0, Math.round(t));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${String(m).padStart(2, "0")}:${ss}`;
}
