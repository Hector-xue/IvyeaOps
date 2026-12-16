/**
 * 任务台的模型位：这条会话由谁跑、显示什么、能不能逐轮选模型、附件走哪条路。
 *
 * 以前只在进页面时读一次 IvyeaAgent 的主脑：在「系统配置」里换了全局智能体（或改了模型），
 * 任务台还显示上一家的模型，要发一条消息、开跑事件带回模型名才变；刷新后又变回 IvyeaAgent 的。
 * 现在：
 *   - 显示谁由后端判定（/ivyea-agent/console/agent：会话在哪家就是哪家，新开的看全局）；
 *   - 换会话、或系统配置里改了智能体/模型（lib/agentEvents 广播）就重读；
 *   - 那一家不说任务台原生协议 → 模型位只读，点它去「系统配置 → 智能体」。
 * 开跑事件（start）带回的模型名照样用 setModel 覆盖 —— 那是这一轮真用上的。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { getConsoleAgent } from "../../../api/globalAgent";
import { ivyeaAgentStatus } from "../../../api/ivyeaAgentAdmin";
import { onAgentChanged } from "../../../lib/agentEvents";
import { atLeast } from "../consoleModel";

export type ModelLock = { hint: string; section?: string };

const OLD_VERSION_LOCK: ModelLock = { hint: "当前 IvyeaAgent 版本不支持按会话切换" };

export function useConsoleModel(sessionId: string) {
  const [model, setModel] = useState("");
  /** agent 认不认 payload.model（≥ v1.15.4）。老版本会忽略它 —— 那就别给假开关。 */
  const [modelSwitchable, setModelSwitchable] = useState(false);
  /**
   * 这台机器上的 agent 认不认识 `attachments`（≥ v1.15.3）。
   * 认识：附图的文字版进 user 消息，跟着历史走；不认识：退回老路子塞 system。
   */
  const [agentTakesAttachments, setAgentTakesAttachments] = useState(false);
  /** 模型位只读时为什么、点它去系统配置的哪一节。 */
  const [modelLock, setModelLock] = useState<ModelLock>(OLD_VERSION_LOCK);
  /** 只认最后一次读的结果：连着换会话 / 改配置时，先发出的请求晚回来不能盖掉新的。 */
  const seq = useRef(0);

  const load = useCallback(async (sid: string) => {
    const mine = ++seq.current;
    const [brief, status] = await Promise.allSettled([getConsoleAgent(sid), ivyeaAgentStatus()]);
    if (mine !== seq.current) return;
    const health: any = status.status === "fulfilled" ? (status.value?.health as any) || {} : {};
    const ver = String(health.version || "");
    setAgentTakesAttachments(atLeast(ver, "1.15.3"));
    const b = brief.status === "fulfilled" ? brief.value : null;
    if (b && !b.per_turn_model) {
      setModel(b.chip || b.label);
      setModelSwitchable(false);
      setModelLock({ hint: `这条由 ${b.display} 来跑，它用哪个模型在「系统配置 → 全局智能体 → 各家用哪个模型」里指定`, section: "agents" });
      return;
    }
    // 说原生协议的那家：显示它的主脑；≥ v1.15.4 认 payload.model，那枚 chip 才是真的选择器。
    if (status.status !== "fulfilled") return;
    const m = health.model || {};
    setModel(String(m.model || m.label || ""));
    setModelSwitchable(atLeast(ver, "1.15.4"));
    setModelLock(OLD_VERSION_LOCK);
  }, []);

  useEffect(() => { void load(sessionId); }, [load, sessionId]);
  useEffect(() => onAgentChanged(() => void load(sessionId)), [load, sessionId]);

  return { model, setModel, modelSwitchable, agentTakesAttachments, modelLock };
}
