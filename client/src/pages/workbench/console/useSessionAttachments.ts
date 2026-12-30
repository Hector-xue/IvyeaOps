/**
 * 会话附件（文档）：**默认只带进这一轮对话，不进知识库**。想长期留着是附件胶囊上的
 * 一个显式按钮（toKnowledge）。报告页「在任务台追问」带着 ?insight=<任务id> 进来时，
 * 把那份报告的 Markdown 当成一份附件挂上（同一条路）。
 * 从 Console.tsx 拆出（2026-12-09）。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { uploadLimit } from "../../../api/fileTransfer";
import { insightJob } from "../../../api/insight";
import { ivyeaKnowledgeUpload, ivyeaSessionFile } from "../../../api/ivyeaKnowledge";
import type { ComposerDoc } from "../../../components/console/Composer";
import { errText } from "../../../lib/errText";
import { isVideoFile, uploadVideo, waitVideo } from "../../../api/media";
import type { Notify } from "./useConsoleCatalog";

const MAX_DOCS = 4;

export function useSessionAttachments(notify: Notify, insightJobId: string) {
  const [docs, setDocs] = useState<ComposerDoc[]>([]);
  const pending = useRef(0);
  const sequence = useRef(0);
  const attaching = docs.some(d => d.uploading !== undefined);

  const attach = useCallback(async (file: File, originalOnly = false) => {
    if (file.size > uploadLimit) return notify("warn", "单个文件最大 300 MB");
    if (docs.filter(d => !d._key).length + pending.current >= MAX_DOCS) {
      return notify("warn", "一轮最多带 4 份附件，先移除一份再加。");
    }
    pending.current += 1;
    const key = String(++sequence.current);
    const initial: ComposerDoc = { name: file.name, file, text: "", chars: 0, url: "",
      _key: key, truncated: false, uploading: 0 };
    const patch = (change: Partial<ComposerDoc>) =>
      setDocs(prev => prev.map(d => d._key === key ? { ...d, ...change } : d));
    setDocs(prev => [...prev, initial]);
    try {
      if (!originalOnly && isVideoFile(file)) {
        try {
          const job = await uploadVideo(file, pct => patch({ uploading: pct }));
          const done = await waitVideo(job.id, j => patch({ uploading: undefined,
            url: j.source_url, video: {
              id: j.id, status: j.status, step: j.step, duration: j.duration, frames: j.frames,
              transcriptChars: j.transcript_chars,
              note: [j.look_error && "画面 " + j.look_error, j.asr_note && "声音 " + j.asr_note].filter(Boolean).join("\n"),
            },
          }));
          if (done.status !== "failed" && done.dossier) {
            patch({ _key: undefined, text: done.dossier, chars: done.dossier.length });
            if (done.look_error) notify("warn", "画面没看成，" + done.look_error);
            return;
          }
        } catch {
          // Unsupported codecs and installations without video analysis still accept originals.
        }
        notify("warn", "视频未能解析，改为上传原件");
        patch({ video: undefined, uploading: 0 });
        originalOnly = true;
      }
      const got = await ivyeaSessionFile(file, uploading => patch({ uploading }), originalOnly ? "original" : "auto");
      patch({ ...got, uploading: undefined, _key: undefined });
    } catch (error) {
      setDocs(prev => prev.filter(d => d._key !== key));
      notify("error", file.name + " · " + errText(error, "文件上传失败"));
    } finally {
      pending.current -= 1;
    }
  }, [docs, notify]);

  const toKnowledge = useCallback(async (index: number) => {
    const d = docs[index];
    if (!d) return;
    try {
      await ivyeaKnowledgeUpload({ file: d.file, title: d.name, sourceType: "user",
                                   tags: "", confirm: true, rebuild: true });
      notify("success", `已把「${d.name}」收进知识库（这一轮照样带着它）`);
    } catch (e: any) {
      notify("error", errText(e, "收进知识库失败"));
    }
  }, [docs, notify]);

  useEffect(() => {
    if (!insightJobId) return;
    let alive = true;
    (async () => {
      try {
        const job = await insightJob(insightJobId);
        if (!alive) return;
        if (!job.report_md) { notify("warn", "这份报告还没生成完，没能带过来"); return; }
        const name = `${(job.title || "报告").replace(/[\\/:*?"<>|]+/g, " ").trim().slice(0, 60)}.md`;
        await attach(new File([job.report_md], name, { type: "text/markdown" }));
      } catch (e: any) {
        if (alive) notify("error", errText(e, "没能把报告带过来"));
      }
    })();
    return () => { alive = false; };
    // 只在进页面时挂一次
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return { docs, setDocs, attaching, attach, toKnowledge };
}
