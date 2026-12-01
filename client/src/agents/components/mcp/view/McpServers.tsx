import { useEffect, useState } from 'react';

import { PROVIDER_NAMES } from '../../../constants/providers';
import type { LLMProvider } from '../../../types/app';
import { authenticatedFetch } from '../../../utils/api';

type Server = { name: string; scope: string; workspacePath: string; transport: string; command: string; args: string[]; url: string; envVars: string[] };
type Data = { servers: Server[]; where: string; add: string };

/**
 * 这一家自己配置文件里真有的 MCP，只读。
 * 以前这里有「添加」按钮，后端是空壳：永远列空，点添加回「成功」但什么都没存。
 */
export default function McpServers({ selectedProvider }: { selectedProvider: LLMProvider }) {
  const [data, setData] = useState<Data | null>(null);
  const [err, setErr] = useState('');
  useEffect(() => {
    let live = true;
    setData(null); setErr('');
    authenticatedFetch(`/api/providers/${selectedProvider}/mcp/servers`)
      .then(async (r) => { const b = await r.json(); if (!r.ok) throw new Error(`HTTP ${r.status}`); if (live) setData(b.data); })
      .catch((e) => { if (live) setErr(`读不到 MCP 清单：${e instanceof Error ? e.message : '请求失败'}`); });
    return () => { live = false; };
  }, [selectedProvider]);

  if (err) return <p className="text-sm text-destructive">{err}</p>;
  if (!data) return <div className="h-32 animate-pulse rounded-xl bg-muted/60" />;
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        {PROVIDER_NAMES[selectedProvider]} 能用的 MCP，读自 <code className="rounded bg-muted px-1">{data.where}</code>。
        要增删：<code className="rounded bg-muted px-1">{data.add}</code>
      </p>
      {data.servers.length === 0 && <p className="rounded-xl border border-dashed border-border px-4 py-5 text-sm text-muted-foreground">一个都没配。</p>}
      {data.servers.length > 0 && (
        <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
          {data.servers.map((s) => (
            <li key={`${s.scope}:${s.workspacePath}:${s.name}`} className="px-4 py-3">
              <div className="flex flex-wrap items-baseline gap-x-2">
                <b className="text-sm font-medium text-foreground">{s.name}</b>
                <span className="text-xs text-muted-foreground">{s.transport}{s.workspacePath ? ` · 只在 ${s.workspacePath}` : ''}</span>
              </div>
              <p className="mt-0.5 break-all text-xs text-muted-foreground">{s.url || [s.command, ...s.args].join(' ')}</p>
              {s.envVars.length > 0 && <p className="mt-0.5 break-all text-xs text-muted-foreground">环境变量：{s.envVars.join('、')}（值不显示）</p>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
