import { useState } from 'react';

import { DRIVEN_PROVIDERS } from '../../../../../constants/providers';
import type { AgentCategory, AgentProvider } from '../../../types/types';
import { McpServers } from '../../../../mcp';

import AccountContent from './sections/content/AccountContent';
import PermissionsContent from './sections/content/PermissionsContent';
import AgentCategoryTabsSection from './sections/AgentCategoryTabsSection';
import AgentSelectorSection from './sections/AgentSelectorSection';
import type { AgentsSettingsTabProps } from './types';

/** 各家有哪几页：Hermes 和 IvyeaAgent 的权限由它们自己管，没有就不摆空页。 */
const CATEGORIES: Partial<Record<AgentProvider, AgentCategory[]>> = {
  claude: ['account', 'permissions', 'mcp'],
  codex: ['account', 'permissions', 'mcp'],
  hermes: ['account', 'mcp'],
  ivyea: ['account'],
};

export default function AgentsSettingsTab({
  claudePermissions, onClaudePermissionsChange, codexPermissionMode, onCodexPermissionModeChange,
}: AgentsSettingsTabProps) {
  const [agent, setAgent] = useState<AgentProvider>('claude');
  const [picked, setPicked] = useState<AgentCategory>('account');
  const categories = CATEGORIES[agent] || ['account'];
  const category = categories.includes(picked) ? picked : 'account';

  return (
    <div className="flex min-h-full flex-col">
      <AgentSelectorSection agents={DRIVEN_PROVIDERS} selectedAgent={agent} onSelectAgent={setAgent} />
      {categories.length > 1 && <AgentCategoryTabsSection categories={categories} selectedCategory={category} onSelectCategory={setPicked} />}
      <div className="flex-1 p-4 md:p-5">
        {category === 'account' && <AccountContent key={agent} agent={agent} />}
        {category === 'permissions' && agent === 'claude' && (
          <PermissionsContent
            agent="claude"
            skipPermissions={claudePermissions.skipPermissions}
            onSkipPermissionsChange={(value) => onClaudePermissionsChange({ ...claudePermissions, skipPermissions: value })}
            allowedTools={claudePermissions.allowedTools}
            onAllowedToolsChange={(value) => onClaudePermissionsChange({ ...claudePermissions, allowedTools: value })}
            disallowedTools={claudePermissions.disallowedTools}
            onDisallowedToolsChange={(value) => onClaudePermissionsChange({ ...claudePermissions, disallowedTools: value })}
          />
        )}
        {category === 'permissions' && agent === 'codex' && (
          <PermissionsContent agent="codex" permissionMode={codexPermissionMode} onPermissionModeChange={onCodexPermissionModeChange} />
        )}
        {category === 'mcp' && <McpServers selectedProvider={agent} />}
      </div>
    </div>
  );
}
