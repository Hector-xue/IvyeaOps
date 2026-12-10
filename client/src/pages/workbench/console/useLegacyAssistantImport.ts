/**
 * 老 AI 问答页留在 localStorage 里的历史，搬一次家进会话库。
 *
 * **按 id 幂等**（服务端按 id 覆盖写），localStorage 标记只是省一次请求；失败不标记，
 * 下次进任务台再试。从 Console.tsx 拆出（2026-12-09）。
 */
import { useEffect } from "react";
import { consoleSessionImport, notifyConsoleSessionsChanged } from "../../../api/consoleSessions";
import { LEGACY_ASSISTANT_KEY, LEGACY_IMPORTED_KEY } from "../consoleModel";

export function useLegacyAssistantImport() {
  useEffect(() => {
    if (localStorage.getItem(LEGACY_IMPORTED_KEY)) return;
    let legacy: any[] = [];
    try {
      const raw = localStorage.getItem(LEGACY_ASSISTANT_KEY);
      const v = raw ? JSON.parse(raw) : [];
      legacy = (Array.isArray(v) ? v : []).filter((x) => x?.id && x.turns?.length);
    } catch { return; }
    if (!legacy.length) { localStorage.setItem(LEGACY_IMPORTED_KEY, "0"); return; }
    void (async () => {
      try {
        const r = await consoleSessionImport("assistant", legacy.map((x) => ({
          id: String(x.id).replace(/[^A-Za-z0-9_-]/g, ""),
          created: Math.floor((x.updatedAt || Date.now()) / 1000),
          messages: (x.turns || [])
            .filter((t: any) => t?.content?.trim())
            .map((t: any) => ({ role: t.role, content: t.content })),
        })).filter((x) => x.id && x.messages.length));
        localStorage.setItem(LEGACY_IMPORTED_KEY, String(r.count));
        if (r.count) notifyConsoleSessionsChanged();
      } catch {
        // 不标记，下次进任务台再试
      }
    })();
  }, []);
}
