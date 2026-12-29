import { useConfirm } from "../../../components/ConfirmDialog";
/* 数据仓（server/app/services/warehouse）：取过的数据存在服务器上，有效期内同样的查询直接复用、不再扣数据源的点。
   这里只做三件事：开关、看这个月复用了几次 / 省了多少、清空。各类数据存多久是服务端一张表，照着列出来，不在前端另写一份。 */
import { useEffect, useState } from "react";
import { Switch } from "../../../components/ds";
import { warehouseClear, warehouseInfo, warehouseSwitch, type WarehouseInfo } from "../../../api/dataSources";
import { errText } from "../../../lib/errText";

const SOURCE_LABEL: Record<string, string> = { sorftime: "Sorftime", "sorftime#relay": "Sorftime（智能体直连）",
  "web:sellersprite":"卖家精灵网页", "web:helium10":"Helium 10 网页", "web:lingxing":"领星网页",
  "rest:lingxing":"领星自建 API", sellersprite:"卖家精灵接口", helium10:"Helium 10 MCP" };

function fmtBytes(n: number): string {
  if (!n) return "0 KB";
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** 有效期按天数分组：「3 天：商品详情、原文…」，一行一档。 */
function ttlGroups(info: WarehouseInfo): [number, string[]][] {
  const by = new Map<number, string[]>();
  for (const t of info.ttl) by.set(t.days, [...(by.get(t.days) || []), t.tool]);
  return [...by.entries()].sort((a, b) => a[0] - b[0]);
}

export default function DataWarehouse({onChange}: {onChange:()=>void}) {
  const confirm = useConfirm();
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
    try { setInfo({ ...info, enabled: await warehouseSwitch(on) }); onChange(); }
    catch (e) { setMsg(errText(e, "保存失败")); }
    finally { setBusy(false); }
  };
  const clear = async () => {
    if (!await confirm({ title:"清空本机数据仓？", danger:true, confirmText:"清空全部缓存",
      message:"将移除所有账号的网页经营日表、库存、结算、广告、促销快照、查询缓存与每日观测。已生成的报告、API 经营库和本月统计保留。清理前请先备份，重新取数可能产生费用。" })) return;
    setBusy(true); setMsg("");
    try { const n = await warehouseClear(); setMsg(`已清空 ${n} 条`); await load(); onChange(); }
    catch (e) { setMsg(errText(e, "清空失败")); }
    finally { setBusy(false); }
  };

  return (
    <div className="dwh">
      <label className="dwh-switch">
        <Switch checked={info.enabled} onChange={(v) => void toggle(v)} disabled={busy} />
        <span>
          <b>启用本机数据仓</b>
          <span className="hs-hint">数据存放在运行工作台的电脑或服务器。关闭后暂停读写，保留已有记录。其他页面直接调用接口仍可能产生费用。</span>
        </span>
      </label>
      <div className="dwh-stats">
        <span>本月复用 <b className="dsx-num">{hits}</b> 次</span>
        <span>折合 Sorftime 约 <b className="dsx-num">{saved}</b> 点</span>
        <span className="dwh-store">在库 {entries} 条 · {fmtBytes(bytes)}</span>
      </div>
      <div className="hs-hint">在库总数含工具缓存和待清理的过期条目。点数按同类 Sorftime 接口查询估算，与网页会员计费无关。</div>
      {info.stats.some((s) => s.source) && (
        <div className="hs-hint">{info.stats.filter((s) => s.source).map((s) => `${SOURCE_LABEL[s.source] || s.source}：复用 ${s.hits} 次 / 新取 ${s.fetches} 次`).join("；")}</div>
      )}
      <div className="cnx-actions">
        <button type="button" className="dsx-btn sm ghost" onClick={() => setShowTtl((v) => !v)} aria-expanded={showTtl}>
          {showTtl ? "收起有效期" : "Sorftime 工具有效期"}
        </button>
        <button type="button" className="dsx-btn sm ghost" onClick={() => void clear()} disabled={busy || !entries}>清空全部缓存</button>
        {msg && <span className="hs-test-result">{msg}</span>}
      </div>
      {showTtl && (
        <ul className="dwh-ttl">
          {ttlGroups(info).map(([days, tools]) => (
            <li key={days}><b>{days < 1 ? `${Math.round(days * 24)} 小时` : `${days} 天`}</b><span>{tools.join("、")}</span></li>
          ))}
          <li className="hs-hint">这些时间用于底层工具。在「查数据」里选择指标，可单独设置该指标的有效期。</li>
        </ul>
      )}
    </div>
  );
}
