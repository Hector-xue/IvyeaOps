import { api } from "./client";
import { errText } from "../lib/errText";

export const uploadLimit = 300 * 1024 * 1024;

export function fileSize(bytes: number): string {
  if (bytes < 1024) return bytes + " B";
  return bytes < 1048576 ? (bytes / 1024).toFixed(1) + " KB" : (bytes / 1048576).toFixed(1) + " MB";
}

export async function uploadFile<T>(route: string, file: File, progress?: (pct: number) => void,
                                    fields: Record<string, string> = {}): Promise<T> {
  if (file.size > uploadLimit) throw new Error("单个文件最大 300 MB");
  const form = new FormData();
  form.append("file", file);
  for (const [key, value] of Object.entries(fields)) form.append(key, value);
  try {
    const { data } = await api.post<T>(route, form, {
      timeout: 20 * 60 * 1000,
      onUploadProgress: ({ loaded, total }) => {
        if (total) progress?.(Math.min(100, Math.round(loaded * 100 / total)));
      },
    });
    return data;
  } catch (error: any) {
    if (error.response?.status === 413) throw new Error("文件超过上传限制，单个文件最大 300 MB");
    throw new Error(errText(error, "文件上传失败，请重试"));
  }
}

export async function copyFilePath(path: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(path);
    return true;
  } catch {
    window.prompt("复制文件路径", path);
    return false;
  }
}
