import { X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../../shared/view/ui';
import AgentsSettingsTab from '../view/tabs/agents-settings/AgentsSettingsTab';
import { useSettingsController } from '../hooks/useSettingsController';
import type { SettingsProps } from '../types/types';

function Settings({ isOpen, onClose }: SettingsProps) {
  const { t } = useTranslation('settings');
  const {
    saveStatus,
    claudePermissions,
    setClaudePermissions,
    codexPermissionMode,
    setCodexPermissionMode,
  } = useSettingsController({ isOpen });

  if (!isOpen) {
    return null;
  }

  return (
    <div className="modal-backdrop fixed inset-0 z-[9999] flex items-center justify-center bg-background/80 backdrop-blur-sm md:p-4">
      <div className="flex h-full w-full flex-col overflow-hidden border border-border bg-background shadow-2xl md:h-[min(720px,90vh)] md:max-w-2xl md:rounded-xl">
        {/* Header */}
        <div className="flex flex-shrink-0 items-center justify-between border-b border-border px-4 py-3 md:px-5">
          <h2 className="text-base font-semibold text-foreground">外部智能体设置</h2>
          <div className="flex items-center gap-2">
            {saveStatus === 'success' && (
              <span className="animate-in fade-in text-xs text-muted-foreground">{t('saveStatus.success')}</span>
            )}
            <Button
              variant="ghost"
              size="sm"
              onClick={onClose}
              className="h-10 w-10 touch-manipulation p-0 text-muted-foreground hover:text-foreground active:bg-accent/50"
            >
              <X className="h-5 w-5" />
            </Button>
          </div>
        </div>

        <main className="min-h-0 flex-1 overflow-y-auto">
          <AgentsSettingsTab
            claudePermissions={claudePermissions}
            onClaudePermissionsChange={setClaudePermissions}
            codexPermissionMode={codexPermissionMode}
            onCodexPermissionModeChange={setCodexPermissionMode}
          />
        </main>
      </div>
    </div>
  );
}

export default Settings;
