import { useCurrentEntry } from "../../../lib/useCurrentEntry";
import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { createMission, type Attachment } from "../../../api/bots";
import type { ComposerDoc, ComposerRef } from "../../../components/console/Composer";
import { errText } from "../../../lib/errText";
import { announceBots } from "../../bots/useBots";
import { prepareTurnInput } from "./prepareTurnInput";
import type { Notify } from "./useConsoleCatalog";

/** 只交付显式附上的本轮材料。历史会话由「转成工作单」对话框单独带入。 */
export function useBotHandoff(options: {
  sessionId: string; docs: ComposerDoc[]; images: string[]; picked: ComposerRef[];
  attaching: boolean; notify: Notify; enabled: boolean; reasoningEffort: string;
}) {
  const nav = useNavigate();
  const isCurrent = useCurrentEntry();
  const [opening, setOpening] = useState(false);
  const lock = useRef(false);

  async function submit(goal: string) {
    if (lock.current) return;
    const { sessionId, docs, images, picked, attaching, notify, enabled } = options;
    if (!enabled) return notify("warn","你暂时没有 Bot 中控台权限");
    if (goal.length < 4 || goal.length > 6000) return notify("warn","请写一个 4 至 6000 字的工作单目标");
    if (attaching || docs.some(d=>d.video && d.video.status!=="done")) return notify("warn","请等附件处理完成再交给 Bot");
    if (docs.some(d => d.original_only)) return notify("warn", "工作单需要可读取的正文，请移除仅上传原件的附件后再提交");
    lock.current = true;
    setOpening(true);
    try {
      const materials: Attachment[] = docs.map(d=>d.video
        ? { kind:"video", name:d.name, video:d.video.id }
        : { kind:"doc", name:d.name, text:d.text });
      if (picked.length || images.length) {
        const problems: string[] = [];
        const context = await prepareTurnInput({ docs:[], picked, images, agentTakesAttachments:false,
          notify:(_,message)=>problems.push(message) });
        const text = [context.refSystem, context.visionSystem, context.imageRefSystem].filter(Boolean).join("\n\n");
        if (problems.length || !text) {
          notify("warn","有图片或知识库资料读不到，请检查附件后重试。工作单尚未创建。");
          return;
        }
        materials.push({ kind:"doc", name:"本轮引用和图片说明.md", text });
      }
      if (materials.length > 6 || materials.some(m=>m.kind==="doc" && (!m.text?.trim() || m.text.length > 60000))) {
        notify("warn","工作单最多带 6 份材料，每份文档需有正文且不超过 6 万字。请检查附件。");
        return;
      }
      const m = await createMission(goal, true, { from_console:true, from_session:sessionId, attachments:materials,
        reasoning_effort:options.reasoningEffort });
      announceBots();
      if (isCurrent()) nav("/bots/" + m.id);
    } catch (e) {
      notify("error",errText(e,"工作单没建成，已保留本轮输入"));
    } finally {
      lock.current=false;
      setOpening(false);
    }
  }
  return { opening, submit };
}
