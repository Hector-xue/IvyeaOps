import { useEffect, useRef, useState } from 'react';

import { installAgentStreamUrl } from '../../../api/setup';
import { cn } from '../../lib/utils';
import ProviderLoginModal from '../provider-auth/view/ProviderLoginModal';
import SessionProviderLogo from '../llm-logo-provider/SessionProviderLogo';
import { Button } from '../../shared/view/ui';

import { goOps, type AgentStatus } from './useAgentsOverview';

/** 缺什么就给什么按钮：没装给「安装」，没登录给「登录」，主脑没配给「去配置」。 */
export function AgentFix({ agent, onChanged }: { agent: AgentStatus; onChanged: () => void }) {
  const [login, setLogin] = useState(false);
  const [log, setLog] = useState<string[]>([]);
  const [state, setState] = useState<'' | 'run' | 'bad'>('');
  const es = useRef<EventSource | null>(null);
  const logRef = useRef<HTMLPreElement>(null);
  useEffect(() => () => es.current?.close(), []);
  useEffect(() => { logRef.current?.scrollTo(0, logRef.current.scrollHeight); }, [log]);

  const install = () => {
    setState('run'); setLog([]);
    const src = new EventSource(installAgentStreamUrl(agent.id));
    es.current = src;
    const end = (ok: boolean, text: string) => {
      src.close(); setState(ok ? '' : 'bad'); setLog((p) => [...p, text]);
      if (ok) onChanged();
    };
    src.onmessage = (ev) => {
      const line = String(ev.data);
      if (line === '__DONE__') end(true, '安装完成');
      else if (line === '__ERROR__' || line.startsWith('ERROR')) end(false, line === '__ERROR__' ? '安装失败，看上面的日志' : line);
      else setLog((p) => [...p.slice(-200), line]);
    };
    src.onerror = () => end(false, '连接中断，再点一次重试');
  };

  return (
    <div className="space-y-2">
      {agent.fix === 'install' && (
        <Button size="sm" variant="outline" className="h-8" disabled={state === 'run'} onClick={install}>
          {state === 'run' ? '安装中…' : state === 'bad' ? '重试安装' : '安装'}
        </Button>
      )}
      {agent.fix === 'login' && <Button size="sm" variant="outline" className="h-8" onClick={() => setLogin(true)}>{agent.id === 'hermes' ? '选模型' : '登录'}</Button>}
      {agent.fix === 'settings' && <Button size="sm" variant="outline" className="h-8" onClick={() => goOps(agent.fix_link)}>去配置</Button>}
      {log.length > 0 && (
        <pre ref={logRef} className="max-h-32 overflow-auto whitespace-pre-wrap rounded-md bg-muted p-2 text-left text-xs text-muted-foreground">{log.join('\n')}</pre>
      )}
      <ProviderLoginModal isOpen={login} provider={agent.id} onClose={() => { setLogin(false); onChanged(); }} onComplete={onChanged} />
    </div>
  );
}

export function StatusDot({ agent }: { agent: AgentStatus }) {
  return (
    <span className="inline-flex flex-shrink-0 items-center gap-1.5 whitespace-nowrap text-xs text-muted-foreground">
      <i className={cn('h-1.5 w-1.5 rounded-full', agent.ready ? 'bg-primary' : agent.installed ? 'bg-amber-500' : 'bg-muted-foreground/40')} />
      {agent.ready ? '可用' : agent.installed ? '差一步' : '没安装'}
    </span>
  );
}

export function agentFacts(a: AgentStatus): string {
  return [a.version && `v${a.version}`, a.model, a.account].filter(Boolean).join(' · ');
}

/** 一家一张：能不能用、什么版本、差什么。可用时整张可点。 */
export default function AgentCard({ agent, selected, onPick, onChanged }: {
  agent: AgentStatus; selected?: boolean; onPick?: () => void; onChanged: () => void;
}) {
  const body = (
    <>
      <span className="flex items-center gap-2.5">
        <SessionProviderLogo provider={agent.id} className="h-5 w-5 flex-shrink-0" />
        <span className="min-w-0 flex-1 truncate text-sm font-semibold text-foreground">{agent.name}</span>
        <StatusDot agent={agent} />
      </span>
      <span className="mt-2 block text-xs leading-relaxed text-muted-foreground">{agent.ready ? agentFacts(agent) || agent.desc : agent.problem}</span>
    </>
  );
  const cls = cn('flex h-full w-full flex-col justify-start rounded-xl border bg-card p-3.5 text-left transition-colors', selected ? 'border-primary ring-1 ring-primary' : 'border-border');
  if (agent.ready && onPick) {
    return <button type="button" aria-pressed={!!selected} onClick={onPick} className={cn(cls, 'hover:border-primary/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary')}>{body}</button>;
  }
  return (
    <div className={cls}>
      {body}
      {!agent.ready && <div className="mt-2.5"><AgentFix agent={agent} onChanged={onChanged} /></div>}
    </div>
  );
}
