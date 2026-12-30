/**
 * 一家 AI 的标志：命令行智能体（额度面板 / Bot 名册）和模型服务商（能力市场、系统配置的服务商选择、
 * 任务台的模型选择）共用这一张表。加一家 = 放一个 svg + 下面 LOGOS 里一行；查不到就退回首字母方块。
 *
 * 两套 id 都在这里：命令行按额度接口返回的 provider id（claude / codex / antigravity / grok…），
 * 模型服务商按 IvyeaAgent 的 provider id（openai / anthropic-oauth / qwen-oauth…）和系统配置里的 id
 * （siliconflow / dashscope / zhipu…）。同一家的几种接法（API / 订阅登录 / Coding Plan）指到同一个标志。
 *
 * 用 <img> 引而不内联：几家的 svg 里带 mask / 渐变 id，内联多份会互相串。单色标志的填充是
 * currentColor，在 <img> 里按黑色画（全站只有浅色主题）。标志来源与许可见 logos/NOTICE.md。
 */
import anthropic from "./logos/anthropic.svg";
import antigravity from "./logos/antigravity.svg";
import azure from "./logos/azure.svg";
import bailian from "./logos/bailian.svg";
import bedrock from "./logos/bedrock.svg";
import claude from "./logos/claude.svg";
import codex from "./logos/codex.svg";
import copilot from "./logos/copilot.svg";
import deepseek from "./logos/deepseek.svg";
import doubao from "./logos/doubao.svg";
import gemini from "./logos/gemini.svg";
import grok from "./logos/grok.svg";
import groq from "./logos/groq.svg";
import kimi from "./logos/kimi.svg";
import minimax from "./logos/minimax.svg";
import nous from "./logos/nous.svg";
import ollama from "./logos/ollama.svg";
import openai from "./logos/openai.svg";
import openrouter from "./logos/openrouter.svg";
import qwen from "./logos/qwen.svg";
import siliconflow from "./logos/siliconflow.svg";
import together from "./logos/together.svg";
import xai from "./logos/xai.svg";
import xiaomi from "./logos/xiaomi.svg";
import zai from "./logos/zai.svg";
import zhipu from "./logos/zhipu.svg";

const LOGOS: Record<string, string> = {
  // 命令行智能体
  claude, codex, antigravity, grok, deepseek, dsh: deepseek, hermes: "/icons/hermes.png",
  // 模型服务商（IvyeaAgent 主脑可选的 provider + 系统配置里的模型槽）
  openai, anthropic,
  "anthropic-oauth": claude,
  "openai-codex": codex,
  gemini, google: gemini, "google-gemini-cli": gemini,
  copilot,
  qwen, "qwen-oauth": qwen, dashscope: bailian,
  kimi, "kimi-code": kimi, "kimi-coding": kimi, moonshot: kimi,
  zai, "zai-coding": zai,
  zhipu, "glm-coding": zhipu, "glm-legacy": zhipu,
  doubao, minimax, openrouter, nous, xai, ollama, bedrock,
  "azure-foundry": azure, siliconflow, groq, together, xiaomi,
};

/** 这一家有没有标志（没有的话调用方可以换一种占位，比如「自定义接口」画个插头）。 */
export function hasProviderLogo(id: string): boolean {
  return !!LOGOS[id];
}

export default function ProviderMark({ id, label, size = 22 }: { id: string; label: string; size?: number }) {
  const src = LOGOS[id];
  return (
    <span className="qp-mark" style={{ width: size, height: size }} aria-hidden>
      {src ? <img src={src} alt="" width={size - 6} height={size - 6} draggable={false} />
           : <span className="qp-mark-txt">{label.slice(0, 1)}</span>}
    </span>
  );
}
