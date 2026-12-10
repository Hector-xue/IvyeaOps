/**
 * 会话附件（文档）：**默认只带进这一轮对话，不进知识库**。想长期留着是附件胶囊上的
 * 一个显式按钮（toKnowledge）。报告页「在任务台追问」带着 ?insight=<任务id> 进来时，
 * 把那份报告的 Markdown 当成一份附件挂上（同一条路）。
 * 从 Console.tsx 拆出（2026-12-09）。
 */
import { useCallback, useEffect, useState } from "react";
import { insightJob } from "../../../api/insight";
import { ivyeaKnowledgeUpload, ivyeaSessionFile } from "../../../api/ivyeaKnowledge";
import type { ComposerDoc } from "../../../components/console/Composer";
import { errText } from "../../../lib/errText";
import type { Notify } from "./useConsoleCatalog";

const MAX_DOCS = 4;

export function useSessionAttachments(notify: Notify, insightJobId: string) {
  const [docs, setDocs] = useState<ComposerDoc[]>([]);
  const [attaching, setAttaching] = useState(false);

  const attach = useCallback(async (file: File) => {
    setAttaching(true);
    try {
      const got = await ivyeaSessionFile(file);
      setDocs((prev) => (prev.length >= MAX_DOCS
        ? (notify("warn", `一轮最多带 ${MAX_DOCS} 份附件，先去掉一份再加。`), prev)
        : [...prev, { ...got, file }]));
    } catch (e: any) {
      notify("error", errText(e, "读取文件失败"));
    } finally {
      setAttaching(false);
    }
  }, [notify]);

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
