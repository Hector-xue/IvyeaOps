import { Folder, FolderPlus } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { usePaletteOps } from '../../../../contexts/PaletteOpsContext';
import { Button } from '../../../../shared/view/ui';
import AgentCard from '../../../agents-overview/AgentCard';
import { goOps, useAgentsOverview } from '../../../agents-overview/useAgentsOverview';
import type { MainContentStateViewProps } from '../../types/types';

import MobileMenuButton from './MobileMenuButton';

/** 没选文件夹时的首屏：先说清哪几家能用、差什么，再给最近的文件夹。 */
function Home({ projects, onOpenProject }: Pick<MainContentStateViewProps, 'projects' | 'onOpenProject'>) {
  const ops = usePaletteOps();
  const { agents, error, refresh } = useAgentsOverview();
  const ready = (agents || []).filter((a) => a.ready).length;
  const recent = projects.slice(0, 6);

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="mx-auto max-w-3xl px-5 py-8 md:px-8 md:py-14">
        <h2 className="text-xl font-semibold text-foreground">外部智能体</h2>
        <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground">
          在一个文件夹里用 Claude Code、Codex 这类命令行智能体改文件、写代码、跑命令。
          查数据、做运营的事去<button type="button" className="text-primary hover:underline" onClick={() => goOps('/console')}>任务台</button>。
        </p>

        <div className="mt-7 flex items-baseline justify-between gap-3">
          <h3 className="text-sm font-semibold text-foreground">智能体</h3>
          <button type="button" className="text-xs text-muted-foreground hover:text-foreground" onClick={() => void refresh()}>
            {agents ? `${ready} / ${agents.length} 可用 · 重新检查` : ''}
          </button>
        </div>
        {error && <p className="mt-2 text-sm text-destructive">{error}</p>}
        <div className="mt-2.5 grid gap-2.5 sm:grid-cols-2">
          {agents ? agents.map((a) => <AgentCard key={a.id} agent={a} onChanged={() => void refresh()} />)
            : !error && [0, 1, 2, 3].map((i) => <div key={i} className="h-[76px] animate-pulse rounded-xl bg-muted/60" />)}
        </div>

        <div className="mt-8 flex items-center justify-between gap-3">
          <h3 className="text-sm font-semibold text-foreground">文件夹</h3>
          <Button size="sm" className="h-8" onClick={() => ops.createProject()}><FolderPlus />添加文件夹</Button>
        </div>
        {recent.length > 0 ? (
          <ul className="mt-2.5 divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
            {recent.map((p) => (
              <li key={p.projectId}>
                <button type="button" onClick={() => onOpenProject(p)} className="flex w-full items-center gap-3 px-3.5 py-2.5 text-left transition-colors hover:bg-muted/60">
                  <Folder className="h-4 w-4 flex-shrink-0 text-muted-foreground" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium text-foreground">{p.displayName}</span>
                    <span className="block truncate text-xs text-muted-foreground">{p.fullPath}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-2.5 rounded-xl border border-dashed border-border px-4 py-5 text-sm text-muted-foreground">
            还没有文件夹。添加一个，就能在里面开会话；这台机器上用过的智能体会话也会自动出现在左边。
          </p>
        )}
      </div>
    </div>
  );
}

export default function MainContentStateView({ mode, isMobile, onMenuClick, projects, onOpenProject }: MainContentStateViewProps) {
  const { t } = useTranslation();
  return (
    <div className="flex h-full flex-col">
      {isMobile && (
        <div className="pwa-header-safe flex-shrink-0 border-b border-border/50 bg-background/80 p-2 backdrop-blur-sm sm:p-3">
          <MobileMenuButton onMenuClick={onMenuClick} compact />
        </div>
      )}
      {mode === 'loading' ? (
        <div className="flex flex-1 items-center justify-center">
          <div className="text-center text-sm text-muted-foreground">
            <div className="mx-auto mb-3 h-7 w-7 animate-spin rounded-full border-2 border-muted border-t-primary" />
            {t('mainContent.loading')}
          </div>
        </div>
      ) : <Home projects={projects} onOpenProject={onOpenProject} />}
    </div>
  );
}
