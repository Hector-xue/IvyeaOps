/* 数据仓（server/app/services/warehouse）：取过的数据存在服务器上，有效期内同样的查询直接复用、不再扣数据源的点。
   这里只做三件事：开关、看这个月复用了几次 / 省了多少、清空。各类数据存多久是服务端一张表，照着列出来，不在前端另写一份。 */
import { useEffect, useState } from "react";
import { Switch } from "../../../components/ds";
import { warehouseClear, warehouseInfo, warehouseSwitch, type WarehouseInfo } from "../../../api/dataSources";
import { errText } from "../../../lib/errText";

const SOURCE_LABEL: Record<string, string> = { sorftime: "Sorftime", "sorftime#relay": "Sorftime（智能体直连）" };

function fmtBytes(n: number): string {
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** 有效期按天数分组：「3 天：商品详情、原文…」，一行一档。 */
function ttlGroups(info: WarehouseInfo): [number, string[]][] {
  const by = new Map<number, string[]>();
  for (const t of info.ttl) by.set(t.days, [...(by.get(t.days) || []), t.tool]);
  return [...by.entries()].sort((a, b) => a[0] - b[0]);
}

export default function DataWarehouse() {
  const [info, setInfo] = useState<WarehouseInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [showTtl, setShowTtl] = useState(false);

  const load = () => warehouseInfo().then(setInfo).catch((e) => setMsg(errText(e, "读取数据仓失败")));
  useEffect(() => { void load(); }, []);

  if (!info) return msg ? <div className="hs-test-result err">{msg}</div> : <div className="skeleton line lg" />;

  const hits = info.stats.reduce((n, s) => n + s.hits, 0);
  const saved = info.stats.reduce((n, s) => n + s.saved, 0);
  const entries = info.stats[0]?.entries ?? 0;
  const bytes = info.stats[0]?.bytes ?? 0;

  const toggle = async (on: boolean) => {
    setBusy(true); setMsg("");
    try { setInfo({ ...info, enabled: await warehouseSwitch(on) }); }
    catch (e) { setMsg(errText(e, "保存失败")); }
    finally { setBusy(false); }
  };
  const clear = async () => {
    if (!window.confirm("清空数据仓？已经存下的数据都删掉，之后的查询会重新去数据源取（重新扣点）。")) return;
    setBusy(true); setMsg("");
    try { const n = await warehouseClear(); setMsg(`已清空 ${n} 条`); await load(); }
    catch (e) { setMsg(errText(e, "清空失败")); }
    finally { setBusy(false); }
  };

  return (
    <div className="dwh">
      <label className="dwh-switch">
        <Switch checked={info.enabled} onChange={(v) => void toggle(v)} disabled={busy} />
        <span>
          <b>同样的查询复用已取的数据</b>
          <span className="hs-hint">有效期内再查同一个 ASIN / 关键词 / 类目，直接用存下的，不再扣点；报告里会写明哪些是复用的、多久以前取的。</span>
        </span>
      </label>
      <div className="dwh-stats">
        <span>本月复用 <b className="dsx-num">{hits}</b> 次</span>
        <span>省约 <b className="dsx-num">{saved}</b> 点</span>
        <span className="dwh-store">在库 {entries} 条 · {fmtBytes(bytes)}</span>
      </div>
      {info.stats.filter((s) => s.source).length > 1 && (
        <div className="hs-hint">{info.stats.filter((s) => s.source).map((s) => `${SOURCE_LABEL[s.source] || s.source}：复用 ${s.hits} 次 / 新取 ${s.fetches} 次`).join("；")}</div>
      )}
      <div className="cnx-actions">
        <button type="button" className="dsx-btn sm ghost" onClick={() => setShowTtl((v) => !v)} aria-expanded={showTtl}>
          {showTtl ? "收起有效期" : "各类数据存多久"}
        </button>
        <button type="button" className="dsx-btn sm ghost" onClick={() => void clear()} disabled={busy || !entries}>清空</button>
        {msg && <span className="hs-test-result">{msg}</span>}
      </div>
      {showTtl && (
        <ul className="dwh-ttl">
          {ttlGroups(info).map(([days, tools]) => (
            <li key={days}><b>{days < 1 ? `${Math.round(days * 24)} 小时` : `${days} 天`}</b><span>{tools.join("、")}</span></li>
          ))}
          <li className="hs-hint">没列出来的（余额查询、别家数据源）一律现查，不存。</li>
        </ul>
      )}
    </div>
  );
}
