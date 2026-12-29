import { useEffect, useMemo, useState } from "react";
import { listAudit } from "../../api/lingxing";
import { Btn, LxTable, LxTableSkeleton, fmtTs, type LxCol } from "./lingxingUi";
import { errText } from "../../lib/errText";

const STATUS_COLOR: Record<string, string> = {
  ok: "var(--acc)", denied: "var(--t3)", blocked: "var(--red)", error: "var(--red)",
};

const STATUS_ZH: Record<string, string> = { ok: "成功", received: "已返回", denied: "被拒", blocked: "被拦截", error: "出错" };
const STATUS_TONE: Record<string, string> = { ok: "good", received: "warn", denied: "warn", blocked: "warn", error: "bad" };

export default function LingXingAudit() {
  const [rows, setRows] = useState<any[]>([]);
  const [filter, setFilter] = useState<string>("");
  const [loaded, setLoaded] = useState(false);
  const [msg, setMsg] = useState("");

  useEffect(() => { void load(); const t = setInterval(load, 8000); return () => clearInterval(t); }, []);
  async function load() {
    try { setRows(await listAudit(300)); setMsg(""); }
    catch (e: any) { setMsg(errText(e, "加载失败")); }
    finally { setLoaded(true); }
  }

  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const r of rows) c[r.status] = (c[r.status] || 0) + 1;
    return c;
  }, [rows]);
  const shown = filter ? rows.filter((r) => r.status === filter) : rows;

  const cols: LxCol[] = [
    { key: "ts", label: "时间", render: (r) => fmtTs(r.ts), sortVal: (r) => r.ts },
    { key: "caller", label: "调用方" },
    { key: "tool", label: "工具/路由", maxWidth: 260 },
    { key: "kind", label: "类型" },
    { key: "status", label: "状态", render: (r) => <span className={"dsx-pill " + (STATUS_TONE[r.status] || "")}>{STATUS_ZH[r.status] || r.status}</span> },
    { key: "latency_ms", label: "耗时", num: true, render: (r) => (r.latency_ms ? `${r.latency_ms}ms` : "—") },
    { key: "detail", label: "详情", maxWidth: 320, render: (r) => <span className="lxd-detail">{r.detail || "—"}</span> },
  ];

  return (
    <div className="lxd-audit">
      <div className="lxd-audit-bar">
        <div className="dsx-seg" role="tablist">
          <button className={filter === "" ? "on" : ""} onClick={() => setFilter("")}>全部 <span className="dsx-seg-n">{rows.length}</span></button>
          {["ok", "received", "denied", "blocked", "error"].map((st) => (
            <button key={st} className={filter === st ? "on" : ""} onClick={() => setFilter(filter === st ? "" : st)}>
              {STATUS_ZH[st]} <span className="dsx-seg-n">{counts[st] || 0}</span>
            </button>
          ))}
        </div>
        <span className="lxd-audit-hint">调用日志每 8 秒刷新，写入结果请核对工单</span>
        <Btn onClick={load}>刷新</Btn>
      </div>

      <section className="dsx-card lxd-table">
        {!loaded ? <LxTableSkeleton lines={8} />
          : <LxTable rows={shown} cols={cols} empty={msg || "还没有审计记录"} initSort={{ key: "ts", dir: "desc" }} />}
      </section>
    </div>
  );
}
