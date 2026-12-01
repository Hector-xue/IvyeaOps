import type { LLMProvider } from '../types/app';

/**
 * 真有后端驱动的四家（server/app/agents/overview.py 的 DRIVEN）。
 * 以前选择器里列了八家，Cursor / Gemini / OpenCode / Antigravity 发消息没有任何回音。
 * 它们的标识和类型还留着：老会话记录里可能有。
 */
export const DRIVEN_PROVIDERS: LLMProvider[] = ['claude', 'codex', 'hermes', 'ivyea'];

export const PROVIDER_NAMES: Record<LLMProvider, string> = {
  claude: 'Claude Code',
  codex: 'Codex',
  hermes: 'Hermes',
  ivyea: 'IvyeaAgent',
  cursor: 'Cursor',
  gemini: 'Gemini',
  opencode: 'OpenCode',
  agy: 'Antigravity',
};

/** 浏览器里记着的可能是已经下线的那几家：退回 Claude。 */
export function drivenOr(p: string | null | undefined): LLMProvider {
  return DRIVEN_PROVIDERS.includes(p as LLMProvider) ? (p as LLMProvider) : 'claude';
}
