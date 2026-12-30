/**
 * 「新开的任务由谁跑 / 用什么模型」变了的广播。
 *
 * 系统配置是盖在任务台上面的对话框，换全局智能体、给某家指定模型、改 IvyeaAgent 的主脑都在那里做，
 * 而任务台（和悬浮球）的模型位只在进页面时读一次 —— 以前要等发一条消息、开跑事件带回模型名才会变。
 * 现在改的那一刻在 API 层广播（不依赖是哪个页面调的），任务台收到就重读。
 */
export const AGENT_CHANGED_EVENT = "ivyea-ops:agent-changed";

export function announceAgentChanged(): void {
  window.dispatchEvent(new Event(AGENT_CHANGED_EVENT));
}

/** 订阅；返回取消订阅。 */
export function onAgentChanged(cb: () => void): () => void {
  window.addEventListener(AGENT_CHANGED_EVENT, cb);
  return () => window.removeEventListener(AGENT_CHANGED_EVENT, cb);
}

/** 这些系统配置项一改，任务台的模型位就可能变（IvyeaAgent 的主脑、各家指定的模型）。 */
export function touchesAgentModel(keys: string[]): boolean {
  return keys.some((k) => k === "ivyea_agent_provider" || k === "ivyea_agent_model" || k === "agent_models" || k.endsWith("_bin") || k.startsWith("image_"));
}
