/**
 * 能力市场里和「数据源」有关的两块：授权页的清单、MCP 页的「数据源怎么到智能体手里」。
 *
 * 清单只从后端 /connections/sources（services/source_catalog.py）取 —— 以前授权页写死四家、
 * 只看「这个键是不是密钥」（没填的 SIF 也显示已接入），后来接的 Helium 10、西柚哪儿都没有（2026-12-16）。
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Button, Card, Pill, Skeleton } from "../../../components/ds";
import { grantLabels, historyLabel, members, type MemberSource } from "../../../api/dataSources";
import { listDataSources, type DataSource } from "../../../api/connections";
import { errText } from "../../../lib/errText";
import { openSettings } from "../../../lib/settingsNav";

/** 能力市场的表格卡片：卡片外观在外壳上，表格比屏幕宽时只在卡片里横滑（以前整页跟着横向溢出，手机上很明显）。 */
export function TableCard({ children }: { children: ReactNode }) {
  return <div className="capx-tcard"><table className="dsx-table">{children}</table></div>;
}

const TONE: Record<DataSource["status"], "good" | "bad" | "neutral" | "info"> = {
  ok: "good", bad: "bad", unset: "neutral", set: "info", unknown: "neutral", off: "neutral",
};

/** 拉清单；后台还在检查（刚打开、结果过期）就隔几秒再拉，最多 6 次。 */
function useDataSources() {
  const [items, setItems] = useState<DataSource[] | null>(null);
  const [checking, setChecking] = useState(false);
  const [err, setErr] = useState("");
  const tries = useRef(0);

  const load = useCallback(async () => {
    try {
      const d = await listDataSources();
      setItems(d.items);
      setChecking(d.checking.length > 0);
      setErr("");
    } catch (e: any) {
      setErr(errText(e, "读取数据源清单失败"));
      setChecking(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (!checking || tries.current >= 6) return;
    const t = window.setTimeout(() => { tries.current += 1; void load(); }, 4000);
    return () => window.clearTimeout(t);
  }, [checking, items, load]);

  return { items, checking, err };
}

function Name({ s }: { s: DataSource }) {
  return (
    <>
      <b>{s.label}</b>
      {s.kind === "custom" && <span className="cap-tag">自己接的</span>}
    </>
  );
}

// 每个网站仅有一份当前授权。仅展示状态，不把节点、归属、凭据和历史账号带入清单。
function webAccount(row: MemberSource) {
  const saved = row.enabled && row.builtin && row.grant_state === "saved" && !row.history_only;
  const label = row.history_only ? historyLabel(row.history_reason) :
    row.grant_state ? grantLabels[row.grant_state] : row.enabled ? "授权待核对" : "网页未授权";
  return { source: row.source, name: row.label.replace(/网页$/, ""), label, saved };
}

/** 仅在管理员视图挂载。账号授权和 MCP 注册表分开读取，任一侧失败都能展示另一侧。 */
export function LocalAccounts() {
  const [rows, setRows] = useState<ReturnType<typeof webAccount>[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [revision, refresh] = useState(0);
  useEffect(() => {
    let current = true;
    setFailed(false);
    setRows(null);
    members().then(data => {
      if (current) setRows(data.channels.map(webAccount));
    }).catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, [revision]);
  const saved = rows?.filter(r => r.saved).length;
  return <Card className="capx-local" title={<>本机网页账号{rows && <span> · 已保存 {saved} 个授权</span>}</>}
    desc="网页授权供本机数据仓使用，查询新数据时核对登录状态。MCP 另计。"
    actions={<Link className="dsx-btn sm" to="/warehouse?tab=connect">管理账号</Link>}>
    {failed ? <div role="alert">未能读取本机授权 <Button size="sm" onClick={() => refresh(v => v + 1)}>重试</Button></div>
      : !rows ? <Skeleton rows={2} /> : rows.length === 0 ? "暂无网页账号"
      : <ul>{rows.map(r => <li key={r.source} data-source={r.source}>
        <b>{r.name}</b><span>{r.label}</span>
      </li>)}</ul>}
  </Card>;
}

export function AuthTab() {
  const { items, checking, err } = useDataSources();
  if (!items) return err ? <Card><div className="muted">{err}</div></Card> : <Card><Skeleton rows={5} /></Card>;

  return (
    <Card flush title="数据源授权"
          desc={<>只读状态。密钥和登录统一在「系统配置 → 数据源」管，避免两处都能改{checking && <span className="capx-checking"> · 正在检查…</span>}</>}
          actions={<Button icon="settings" onClick={() => openSettings()}>去系统配置</Button>}>
      <div className="dsx-table-wrap">
        <table className="dsx-table capx-src-table">
          <thead><tr><th>数据源</th><th>能做什么</th><th>授权方式</th><th>状态</th></tr></thead>
          <tbody>
            {items.map((s) => (
              <tr key={s.id}>
                <td><Name s={s} /></td>
                <td className="muted">{s.use}</td>
                <td className="muted">{s.auth}</td>
                <td>
                  <Pill tone={TONE[s.status]} dot={s.status === "ok" || s.status === "bad"}>{s.status_label}</Pill>
                  {s.status === "bad" && s.detail && <div className="capx-src-detail">{s.detail}</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function ivyeaRoute(v: string): { text: string; tone: "good" | "neutral" | "info" } {
  if (v.startsWith("direct:")) return { text: `直连（${v.slice(7)}）`, tone: "info" };
  if (v === "native") return { text: "自带", tone: "good" };
  if (v === "relay") return { text: "经 ivyea-ops 中转", tone: "info" };
  return { text: "—", tone: "neutral" };
}

/** MCP 页：每个数据源，IvyeaAgent 和别家智能体各怎么用得到。 */
export function SourceRoutes() {
  const { items, err } = useDataSources();
  if (!items) return err ? <div className="muted">{err}</div> : <div className="skeleton line lg" />;
  const rows = items.filter((s) => s.configured !== false && s.enabled);
  if (rows.length === 0) return <div className="muted">还没有配置接口数据源。</div>;
  return (
    <TableCard>
        <thead><tr><th>数据源</th><th title="IvyeaAgent">内置智能体</th><th title="Claude、Codex、Antigravity 等">外部智能体</th></tr></thead>
        <tbody>
          {rows.map((s) => {
            const r = ivyeaRoute(s.agent.ivyea);
            return (
              <tr key={s.id}>
                <td><Name s={s} />
                  <div className="capx-src-detail">{s.id === "lingxing" ? "OpenAPI" : s.id === "sellersprite" ? "MCP" : "接口"}
                    {" · "}<Pill tone={TONE[s.status]}>{s.status_label}</Pill></div>
                </td>
                <td>{r.tone === "neutral" ? <span className="muted">{r.text}</span> : <Pill tone={r.tone}>{r.text}</Pill>}</td>
                <td>{s.agent.others === "relay" ? <Pill tone="info">经 ivyea-ops 中转</Pill> : <span className="muted">—</span>}</td>
              </tr>
            );
          })}
      </tbody>
    </TableCard>
  );
}
