import { useCallback, useEffect, useState } from 'react';

import type { LLMProvider } from '../../types/app';
import { authenticatedFetch } from '../../utils/api';

export type AgentStatus = {
  id: LLMProvider;
  name: string;
  desc: string;
  installed: boolean;
  ready: boolean;
  version: string;
  account: string;
  model: string;
  problem: string;
  fix: '' | 'install' | 'login' | 'settings';
  fix_link: string;
};

let cache: AgentStatus[] | null = null;
const subs = new Set<(v: AgentStatus[]) => void>();

/** 几处（空状态、新会话、设置）共用一份状态，装完或登录完一起变。 */
export function useAgentsOverview() {
  const [agents, setAgents] = useState<AgentStatus[] | null>(cache);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    try {
      const res = await authenticatedFetch('/api/providers/overview');
      const body = await res.json();
      if (!res.ok || !body?.data?.agents) throw new Error(`HTTP ${res.status}`);
      cache = body.data.agents as AgentStatus[];
      subs.forEach((fn) => fn(cache!));
      setError('');
    } catch (e) {
      setError(`读不到智能体状态：${e instanceof Error ? e.message : '请求失败'}`);
    }
  }, []);

  useEffect(() => {
    subs.add(setAgents);
    void refresh();
    return () => { subs.delete(setAgents); };
  }, [refresh]);

  return { agents, error, refresh };
}

/** agents 是独立的 React root，跳 ops 的页面要走地址栏。 */
export function goOps(path: string) {
  window.history.pushState({}, '', path);
  window.dispatchEvent(new PopStateEvent('popstate'));
}
