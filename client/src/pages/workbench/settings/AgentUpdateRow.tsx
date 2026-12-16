/** IvyeaAgent 版本与一键更新。从 HubSettings 拆出，「IvyeaAgent 设置 → 服务」里用。 */
import { useEffect, useRef, useState } from "react";
import {
  getAgentVersion, startAgentUpgrade, getAgentUpgradeProgress, type AgentVersionResp,
} from "../../../api/settings";
import { errText } from "../../../lib/errText";

// ── IvyeaAgent version + 一键更新（后台任务 + 进度条，不再阻塞超时）──────────────
const _PHASE_LABEL: Record<string, string> = {
  preparing: "准备中…", downloading: "拉取最新 IvyeaAgent…（可能需要 1–2 分钟）",
  restarting: "重启本机服务…", done: "完成", error: "失败",
};

export default function AgentUpdateRow() {
  const [ver, setVer] = useState<string>("");
  const [latest, setLatest] = useState<string>("");
  const [hasUpd, setHasUpd] = useState(false);
  const [frozen, setFrozen] = useState(false);
  const [latestKnown, setLatestKnown] = useState(true);
  const [busy, setBusy] = useState(false);
  const [phase, setPhase] = useState<string>("");
  const [percent, setPercent] = useState(0);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const timer = useRef<number | null>(null);
  const apply = (r: AgentVersionResp) => {
    setVer(r.installed || r.version || "");
    setLatest(r.latest || "");
    setHasUpd(!!r.update_available);
    setFrozen(!!r.frozen);
    setLatestKnown(r.latest_known !== false);
  };
  const load = () => { getAgentVersion().then(apply).catch(() => setVer("")); };

  /**
   * 内置（frozen）构建下的「重新检查」。
   *
   * 这一档**没有"独立升级"这回事**：点原来的「检查并更新」，后端只会立刻回一段
   * "内置 IvyeaAgent 随 IvyeaOps 一起更新——请用左下角的「更新」…"，和卡片说明里
   * 那句一字不差。在一张 180px 宽的卡里把同一句话再说一遍，卡片被撑到 700px 高，
   * 同排两张还跟着一起拉高（align-items:stretch）。所以这一档只保留"检查"这半件
   * 事：重新拉一次版本号，结果一行话说完。
   */
  const recheck = () => {
    setBusy(true); setMsg(null);
    getAgentVersion().then(r => {
      apply(r);
      setMsg({ ok: true, text: r.update_available
        ? `有新版 ${r.latest || "?"}`
        : `已是最新（${r.installed || r.version || "未知"}）` });
    }).catch(e => setMsg({ ok: false, text: errText(e, "检查失败") }))
      .finally(() => setBusy(false));
  };
  useEffect(load, []);
  useEffect(() => () => { if (timer.current) window.clearInterval(timer.current); }, []);

  const poll = () => {
    timer.current = window.setInterval(async () => {
      try {
        const p = await getAgentUpgradeProgress();
        setPhase(p.phase); setPercent(p.percent || 0);
        if (p.phase === "done" || p.phase === "error") {
          if (timer.current) window.clearInterval(timer.current);
          setBusy(false);
          setVer(p.after || ver);
          if (p.ok) load();   // 刷新 最新版/有更新 徽标
          setMsg(p.ok
            ? { ok: true, text: p.note ? p.note                               // frozen: 随 IvyeaOps 更新的说明
                : (p.before === p.after ? `已是最新（${p.after || "未知"}）` : `已更新 ${p.before || "?"} → ${p.after || "?"}`) }
            : { ok: false, text: p.note || p.error || "更新失败" });
        }
      } catch { /* keep polling; transient errors during serve restart are expected */ }
    }, 1500);
  };

  const run = async () => {
    if (!confirm("将从 GitHub 拉取最新 IvyeaAgent 并重启本机服务（约 1–2 分钟），期间右下角 Agent 会短暂中断。继续？")) return;
    setBusy(true); setMsg(null); setPercent(0); setPhase("preparing");
    try {
      await startAgentUpgrade();
      poll();
    } catch (e: any) {
      setBusy(false);
      setMsg({ ok: false, text: errText(e, "启动更新失败") });
    }
  };

  return (
    <div className="hs-agent-card">
      <div className="hs-agent-card-title">版本与更新
        {hasUpd && <span className="ds-badge warn" style={{ marginLeft: 8 }}>有新版</span>}
      </div>
      <div className="hs-agent-card-desc">
        当前 IvyeaAgent 版本 <b style={{ color: "var(--t)" }}>{ver || "未知/未运行"}</b>
        {latest && <> · 最新 <b style={{ color: hasUpd ? "#dc2626" : "var(--t)" }}>{latest}</b></>}
        {!latestKnown
          ? "（暂时无法连 GitHub 检查最新版，可能网络问题，稍后再试）。"
          : hasUpd
            ? (frozen
                ? "，有新版：内置版本随 IvyeaOps 一起更新，请点左下角「更新」升级。"
                : "，点「检查并更新」升级。")
            : "（已是最新）。"}
        {/* 上面那句已经把"随 IvyeaOps 更新"说清楚了，就别再缀一遍 —— 这张卡只有
            180px 宽，重复一句就是多占三四行。只有没提到它的时候才补这个尾巴。 */}
        {frozen && !hasUpd && <>{" "}<span style={{ color: "var(--t3)" }}>（内置版本，随 IvyeaOps 更新）</span></>}
      </div>
      {busy && (
        <div style={{ margin: "8px 0" }}>
          <div style={{ height: 6, borderRadius: 3, background: "var(--line,#e5e7eb)", overflow: "hidden" }}>
            <div style={{ height: "100%", width: `${Math.max(percent, 8)}%`, background: "var(--acc,#16a34a)", transition: "width .4s ease" }} />
          </div>
          <div style={{ fontSize: "var(--fs-10)", color: "var(--t3)", marginTop: 4 }}>{_PHASE_LABEL[phase] || "更新中…"}（{percent}%）</div>
        </div>
      )}
      <div className="hs-test-row" style={{ marginTop: 6 }}>
        <button className="hs-test-btn" onClick={frozen ? recheck : run} disabled={busy} type="button">
          {busy ? (frozen ? "检查中…" : "更新中…") : (frozen ? "重新检查" : "检查并更新")}
        </button>
        {msg && <span className={"hs-test-result " + (msg.ok ? "ok" : "err")}>{msg.ok ? "✓" : "✗"} {msg.text}</span>}
      </div>
    </div>
  );
}
