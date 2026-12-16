import { useState } from 'react';

import { PROVIDER_NAMES } from '../../../../../../../constants/providers';
import { Button } from '../../../../../../../shared/view/ui';
import { AgentFix, StatusDot } from '../../../../../../agents-overview/AgentCard';
import { useAgentsOverview } from '../../../../../../agents-overview/useAgentsOverview';
import ProviderLoginModal from '../../../../../../provider-auth/view/ProviderLoginModal';
import SessionProviderLogo from '../../../../../../llm-logo-provider/SessionProviderLogo';
import type { AgentProvider } from '../../../../../types/types';

/** 这一家的真实状态。登录、安装、去配置都在这里做。 */
export default function AccountContent({ agent: id }: { agent: AgentProvider }) {
  const { agents, error, refresh } = useAgentsOverview();
  const [relogin, setRelogin] = useState(false);
  const a = agents?.find((x) => x.id === id);
  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!a) return <div className="h-40 animate-pulse rounded-xl bg-muted/60" />;

  const rows = [['版本', a.version && `v${a.version}`], ['账号', a.account], ['模型', a.model]].filter(([, v]) => v);
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <SessionProviderLogo provider={id} className="h-6 w-6" />
        <div className="min-w-0 flex-1">
          <h3 className="text-base font-semibold text-foreground">{PROVIDER_NAMES[id]}</h3>
          <p className="text-sm text-muted-foreground">{a.desc}</p>
        </div>
        <StatusDot agent={a} />
      </div>
      <div className="rounded-xl border border-border bg-card p-4">
        {rows.length > 0 && (
          <dl className="grid grid-cols-[4rem_1fr] gap-y-2 text-sm">
            {rows.map(([k, v]) => [<dt key={k} className="text-muted-foreground">{k}</dt>, <dd key={`${k}v`} className="break-all text-foreground">{v}</dd>])}
          </dl>
        )}
        {a.problem && <p className={`${rows.length ? 'mt-3 ' : ''}mb-3 text-sm text-foreground`}>{a.problem}</p>}
        {!a.ready && <AgentFix agent={a} onChanged={() => void refresh()} />}
        {a.ready && (id === 'claude' || id === 'codex') && (
          <div className="mt-4 border-t border-border pt-3">
            <Button size="sm" variant="outline" className="h-8" onClick={() => setRelogin(true)}>换个账号登录</Button>
          </div>
        )}
        {a.ready && id === 'hermes' && <p className="mt-3 text-sm text-muted-foreground">换模型：在终端里运行 hermes model。</p>}
        {a.ready && id === 'ivyea' && <p className="mt-3 text-sm text-muted-foreground">换模型：系统配置 → IvyeaAgent 设置 → 模型。</p>}
      </div>
      <ProviderLoginModal isOpen={relogin} provider={id} onClose={() => { setRelogin(false); void refresh(); }} onComplete={() => void refresh()} />
    </div>
  );
}
