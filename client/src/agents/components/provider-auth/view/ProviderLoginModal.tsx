import { createPortal } from 'react-dom';
import { X } from 'lucide-react';

import { DEFAULT_PROJECT_FOR_EMPTY_SHELL } from '../../../constants/config';
import { PROVIDER_NAMES } from '../../../constants/providers';
import type { LLMProvider } from '../../../types/app';
import StandaloneShell from '../../standalone-shell/view/StandaloneShell';

type ProviderLoginModalProps = {
  isOpen: boolean;
  onClose: () => void;
  provider?: LLMProvider;
  onComplete?: (exitCode: number) => void;
};

/** 登录命令。Claude 不能带 --dangerously-skip-permissions：root 下它会直接拒绝启动。
 *  Codex 用设备码：默认那种要回调 localhost，服务器上打不开。 */
const STEPS: Partial<Record<LLMProvider, { command: string; hint: string }>> = {
  claude: { command: 'claude /login', hint: '按提示选账号类型，复制链接到浏览器授权，再把得到的代码贴回这里。完成后关掉这个窗口。' },
  codex: { command: 'codex login --device-auth', hint: '在浏览器打开下面的链接，输入屏幕上的代码。完成后关掉这个窗口。' },
  hermes: { command: 'hermes model', hint: '按提示选厂商和模型、填 Key。完成后关掉这个窗口。' },
};

export default function ProviderLoginModal({ isOpen, onClose, provider = 'claude', onComplete }: ProviderLoginModalProps) {
  const step = STEPS[provider];
  if (!isOpen || !step) return null;

  return createPortal(
    <div className="fixed inset-0 z-[10000] flex items-center justify-center bg-background/70 backdrop-blur-sm md:p-4">
      <div role="dialog" aria-modal="true" aria-label={`登录 ${PROVIDER_NAMES[provider]}`}
        className="flex h-full w-full flex-col overflow-hidden border border-border bg-background shadow-2xl md:h-3/4 md:max-w-4xl md:rounded-xl">
        <div className="flex items-start gap-3 border-b border-border px-5 py-3.5">
          <div className="min-w-0 flex-1">
            <h3 className="text-base font-semibold text-foreground">{provider === 'hermes' ? '给 Hermes 选模型' : `登录 ${PROVIDER_NAMES[provider]}`}</h3>
            <p className="mt-0.5 text-sm text-muted-foreground">{step.hint}</p>
          </div>
          <button type="button" onClick={onClose} aria-label="关闭" className="rounded-md p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground">
            <X className="h-5 w-5" />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-hidden">
          {/* 登录完不自动关：终端里的最后几行要看得到 */}
          <StandaloneShell project={DEFAULT_PROJECT_FOR_EMPTY_SHELL} command={step.command} onComplete={(code) => onComplete?.(code)} minimal />
        </div>
      </div>
    </div>,
    document.getElementById('agents-portal-root') || document.body,
  );
}
