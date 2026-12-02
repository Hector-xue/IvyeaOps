import { useCallback, useEffect, useRef, useState } from 'react';

import type { ClaudePermissionsState, CodexPermissionMode } from '../types/types';

const parse = <T,>(raw: string | null, fallback: T): T => {
  try { return raw ? (JSON.parse(raw) as T) : fallback; } catch { return fallback; }
};

const codexMode = (v: unknown): CodexPermissionMode => (v === 'acceptEdits' || v === 'bypassPermissions' ? v : 'default');

/** 权限设置存在这个浏览器里，每条消息带给后端驱动。改完自动保存。 */
export function useSettingsController({ isOpen }: { isOpen: boolean }) {
  const [saveStatus, setSaveStatus] = useState<'success' | 'error' | null>(null);
  const [claudePermissions, setClaude] = useState<ClaudePermissionsState>({ allowedTools: [], disallowedTools: [], skipPermissions: false });
  const [codexPermissionMode, setCodex] = useState<CodexPermissionMode>('default');
  const timer = useRef<number | null>(null);
  const pending = useRef<Record<string, object>>({});

  useEffect(() => {
    if (!isOpen) return;
    const c = parse<Partial<ClaudePermissionsState>>(localStorage.getItem('claude-settings'), {});
    setClaude({ allowedTools: c.allowedTools || [], disallowedTools: c.disallowedTools || [], skipPermissions: !!c.skipPermissions });
    setCodex(codexMode(parse<{ permissionMode?: string }>(localStorage.getItem('codex-settings'), {}).permissionMode));
  }, [isOpen]);

  const flush = useCallback(() => {
    if (timer.current !== null) { window.clearTimeout(timer.current); timer.current = null; }
    const todo = pending.current;
    if (!Object.keys(todo).length) return;
    pending.current = {};
    try {
      for (const [k, v] of Object.entries(todo)) localStorage.setItem(k, JSON.stringify({ ...v, lastUpdated: new Date().toISOString() }));
      setSaveStatus('success');
    } catch { setSaveStatus('error'); }
  }, []);

  const save = useCallback((key: string, value: object) => {
    pending.current[key] = value;
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(flush, 400);
  }, [flush]);

  // 改完马上关窗口也不丢
  useEffect(() => () => flush(), [flush]);
  useEffect(() => { if (!isOpen) flush(); }, [isOpen, flush]);

  useEffect(() => {
    if (saveStatus === null) return undefined;
    const t = window.setTimeout(() => setSaveStatus(null), 2000);
    return () => window.clearTimeout(t);
  }, [saveStatus]);

  return {
    saveStatus,
    claudePermissions,
    setClaudePermissions: (v: ClaudePermissionsState) => { setClaude(v); save('claude-settings', v); },
    codexPermissionMode,
    setCodexPermissionMode: (v: CodexPermissionMode) => { setCodex(v); save('codex-settings', { permissionMode: v }); },
  };
}
