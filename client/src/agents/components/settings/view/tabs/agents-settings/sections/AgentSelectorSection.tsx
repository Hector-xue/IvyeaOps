import { PROVIDER_NAMES } from '../../../../../../constants/providers';
import { PillBar, Pill } from '../../../../../../shared/view/ui';
import { useAgentsOverview } from '../../../../../agents-overview/useAgentsOverview';
import SessionProviderLogo from '../../../../../llm-logo-provider/SessionProviderLogo';
import type { AgentSelectorSectionProps } from '../types';

export default function AgentSelectorSection({ agents, selectedAgent, onSelectAgent }: AgentSelectorSectionProps) {
  const { agents: status } = useAgentsOverview();
  return (
    <div className="flex-shrink-0 overflow-x-auto border-b border-border px-3 py-2 md:px-5 md:py-3">
      <PillBar>
        {agents.map((agent) => (
          <Pill key={agent} isActive={selectedAgent === agent} onClick={() => onSelectAgent(agent)} className="flex-shrink-0 justify-center">
            <SessionProviderLogo provider={agent} className="h-4 w-4 flex-shrink-0" />
            <span className="whitespace-nowrap">{PROVIDER_NAMES[agent]}</span>
            {status?.find((s) => s.id === agent)?.ready && <span className="h-1.5 w-1.5 flex-shrink-0 rounded-full bg-primary" />}
          </Pill>
        ))}
      </PillBar>
    </div>
  );
}
