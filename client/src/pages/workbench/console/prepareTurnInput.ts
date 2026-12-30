/**
 * 发一轮之前，把输入框里带的东西（@ 引用、图片、文档附件）整理成这一轮要下发的
 * system 段落和 attachments。不碰 React 状态，取不到的照实报给 notify。
 * 从 Console.tsx 的 send 里拆出（2026-12-09 解耦复查）。
 */
import { imageRef } from "../../../api/assistant";
import type { ComposerDoc, ComposerRef } from "../../../components/console/Composer";
import type { IvyeaChatAttachment } from "../../../api/ivyeaAgent";
import { visionDescribe } from "../../../api/ivyeaAgentAdmin";
import { ivyeaKnowledgeFile } from "../../../api/ivyeaKnowledge";
import { errText } from "../../../lib/errText";
import type { Notify } from "./useConsoleCatalog";

export type TurnInput = {
  /** @ 引用的资料正文 */
  refSystem: string;
  /** 老 agent（不认 attachments）才用：视觉模型读出的图片内容 */
  visionSystem: string;
  /** 附图的原图句柄（作图 / 改图用） */
  imageRefSystem: string;
  attachments: IvyeaChatAttachment[];
};

export async function prepareTurnInput(opts: {
  picked: ComposerRef[];
  images: string[];
  docs: ComposerDoc[];
  agentTakesAttachments: boolean;
  notify: Notify;
}): Promise<TurnInput> {
  const { picked, images, docs, agentTakesAttachments, notify } = opts;
  const refSystem = await referencedDocs(picked, notify);
  const { visionSystem, imageRefSystem, attachments } = await imageInputs(images, agentTakesAttachments, notify);
  // 会话附件（文档）。**放在图片那段之外** —— 只传文档不传图也要带下去。
  // agent 按 kind 分流成独立的一段，有自己的份数和字数上限，不跟图片挤同一个池子。
  for (const d of docs) {
    const text = d.original_only && d.path
      ? "用户上传的原件（未提取正文，" + d.size + " 字节）。服务器文件路径 " + d.path
      : d.text;
    if (text) attachments.push({ kind: "document", name: d.name, ref: d.url, text });
  }
  return { refSystem, visionSystem, imageRefSystem, attachments };
}

/** @ 引用：把选中条目的正文取出来随本轮带下去。取不到的跳过并说明，
 *  不要让用户以为引用了、实际什么都没带。 */
async function referencedDocs(picked: ComposerRef[], notify: Notify): Promise<string> {
  if (!picked.length) return "";
  const parts: string[] = [];
  const failed: string[] = [];
  for (const r of picked) {
    try {
      const d = await ivyeaKnowledgeFile(r.path);
      const body = String(d?.content || "").slice(0, 12000);
      if (body.trim()) parts.push(`### ${r.title}\n${body}`);
      else failed.push(r.title);
    } catch {
      failed.push(r.title);
    }
  }
  if (failed.length) notify("warn", `这些引用读不到，已跳过：${failed.join("、")}`);
  return parts.length ? "[用户显式引用的资料 —— 优先据此作答]\n" + parts.join("\n\n") : "";
}

/**
 * 图片有两条完全不同的用途，分开处理，不要互相拖累：
 *
 *   看图 —— ops 侧视觉旁路读成文字再带下去（主脑没有视觉，图直接发过去会被
 *           agent 拒）。只有 data URL 走得通：/vision/describe 明确只收
 *           data:image/。
 *   作图 —— 图**不进模型**。先在 ops 这边换成 ivyea-ref:// 短句柄，只把句柄
 *           告诉 agent，它拿句柄调 image_generate 就是图生图。让 base64 穿过
 *           工具参数是不可能的：光是抄一遍就能撑爆上下文，抄错一位图还废了。
 *           远程地址（比如上一轮出的图）本来就能直接当原图，原样带过去。
 */
async function imageInputs(images: string[], agentTakesAttachments: boolean, notify: Notify) {
  const attachments: IvyeaChatAttachment[] = [];
  let visionSystem = "";
  let imageRefSystem = "";
  if (!images.length) return { visionSystem, imageRefSystem, attachments };
  const local = images.filter((u) => u.startsWith("data:"));
  const remote = images.filter((u) => !u.startsWith("data:"));
  // **一张一张读**，不是一次把几张图丢过去拿回一整段文字：那样句柄和描述对不上
  // 号，模型下一轮说"第 2 张里的表格"就会张冠李戴。
  const failed: any[] = [];
  const read = await Promise.all(local.map(async (u) => {
    const [desc, handle] = await Promise.all([
      visionDescribe([u])
        .then((d) => ({ text: String(d?.text || "").trim(), by: String(d?.provider || "") }))
        .catch((e: any) => { failed.push(e); return { text: "", by: "" }; }),
      // 拿不到句柄就当没有 —— 把 undefined 拼进提示词，模型会拿着
      // "第 1 张：undefined" 去调作图，然后报一个谁也看不懂的错。
      imageRef(u).then(({ ref }) => (typeof ref === "string" ? ref.trim() : "")).catch(() => ""),
    ]);
    return { ...desc, ref: handle };
  }));
  if (failed.length) {
    const why = errText(failed[0], "图片没能读出来，这一轮按纯文字继续。可在「系统配置 → AI 服务」配一个视觉模型。");
    notify("error", failed.length > 1 ? `${failed.length} 张图没读出来：${why}` : why);
  }
  for (const r of read) {
    if (r.text) attachments.push({ kind: "image", ref: r.ref, by: r.by, text: r.text });
  }
  // 老 agent（< v1.15.3）不认识 attachments —— 那就还按老路子把这段文字塞进
  // system。**新 agent 上不要重复塞**：同一段描述在一轮里出现两遍纯属浪费上下文。
  if (!agentTakesAttachments && attachments.length) {
    visionSystem = "[用户附图 —— 由视觉模型读出的内容]\n" +
      attachments.map((a, i) => `第 ${i + 1} 张${a.by ? `（${a.by}）` : ""}：\n${a.text}`).join("\n\n");
  }
  const handles = [...read.map((r) => r.ref).filter(Boolean), ...remote];
  if (handles.length) {
    imageRefSystem =
      "[用户附图的原图句柄]\n" +
      handles.map((h, idx) => `第 ${idx + 1} 张：${h}`).join("\n") +
      "\n要以这些图为原图作图/改图时，把对应句柄原样填进 image_generate 的 image_urls。";
  }
  return { visionSystem, imageRefSystem, attachments };
}
