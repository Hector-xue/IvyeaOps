import Icon from "./Icon";
import { useEffect, useState } from "react";
import { getUpdateInfo, getUpdateProgress, installUpdate, startUpdateDownload, type UpdateInfo } from "../api/setup";
import { getServerVersion } from "../api/settings";
import { errText } from "../lib/errText";

type Phase = "checking" | "current" | "manual" | "starting" | "downloading" | "installing" | "done" | "error";

const version = (v: string) => (v || "").trim().replace(/^v/i, "");
const valid = (v: string) => /^\d+\.\d+\.\d+(?:\+[a-zA-Z0-9.-]+)?$/.test(version(v));

function fmtMB(n: number): string {
  return n > 0 ? `${(n / 1024 / 1024).toFixed(1)}MB` : "—";
}

export default function UpdateModal({
  onChecked,
  onClose,
}: {
  onChecked: (data: UpdateInfo) => void;
  onClose: () => void;
}) {
  const [phase, setPhase] = useState<Phase>("checking");
  const [percent, setPercent] = useState(0);
  const [bytes, setBytes] = useState<[number, number]>([0, 0]);
  const [target, setTarget] = useState("");
  const [message, setMessage] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let stopped = false;
    const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
    async function run() {
      setPhase("checking");
      setTarget("");
      setPercent(0);
      setBytes([0, 0]);
      const info = await getUpdateInfo();
      if (stopped) return;
      onChecked(info);
      if (!valid(info.current) || !valid(info.latest)) {
        throw new Error("未能取得有效的版本信息，请检查网络后重试。");
      }
      const expected = version(info.latest);
      if (!info.update_available) {
        const same = version(info.current) === expected;
        setMessage(same ? "当前工作台已是最新版本 " + info.latest :
          "当前工作台 " + info.current + "，最新正式版 " + info.latest + "。未自动切换版本。");
        setPhase("current");
        return;
      }
      setTarget(info.latest);
      if (!info.platform_update_supported) {
        setMessage("已连接的工作台有新版 " + info.latest + "。此安装需要在运行工作台的电脑上升级。");
        setPhase("manual");
        return;
      }
      setPhase("starting");
      const dl = await startUpdateDownload(info.latest);
      if (stopped) return;
      if (version(dl.target || "") !== expected) throw new Error("目标版本已变化，请重新检查。");
      setPhase("downloading");
      while (!stopped) {
        await sleep(800);
        if (stopped) return;
        const p = await getUpdateProgress();
        if (stopped) return;
        if (p.phase === "error") throw new Error(p.error || "下载失败");
        if (version(p.target) !== expected || !["downloading", "downloaded"].includes(p.phase))
          throw new Error("下载状态已变化，请重新检查。");
        setPercent(p.percent || 0);
        setBytes([p.downloaded || 0, p.total || 0]);
        if (p.phase === "downloaded") break;
      }
      if (stopped) return;
      setPhase("installing");
      try {
        await installUpdate(info.latest);
      } catch (e: any) {
        if (e?.response) throw e; // 服务正常返回的拒绝不能当作重启断线。
      }
      const deadline = Date.now() + 5 * 60 * 1000;
      while (!stopped && Date.now() < deadline) {
        await sleep(1800);
        if (stopped) return;
        const live = await getServerVersion(2000).catch(() => "");
        if (!live || stopped) continue;
        const state = await getUpdateProgress().catch(() => null);
        if (stopped) return;
        if (state?.phase === "error") throw new Error(state.error || "安装失败，请检查更新日志。");
        if (version(live) === expected && state && state.phase !== "installing") {
          setPhase("done");
          await sleep(900);
          if (!stopped) window.location.reload();
          return;
        }
      }
      if (!stopped) throw new Error("未确认目标版本已启动，请查看安装目录 logs/update.log。");
    }
    run().catch(e => {
      if (stopped) return;
      setMessage(e?.response ? errText(e, "更新失败") : e?.isAxiosError
        ? "无法连接工作台，请检查连接后重试。" : e?.message || "未能完成更新，请重试。");
      setPhase("error");
    });
    return () => { stopped = true; };
  }, [attempt, onChecked]);

  const busy = ["checking", "starting", "downloading", "installing"].includes(phase);
  const barPct = phase === "downloading" ? percent : phase === "done" ? 100 : undefined;

  return (
    <div
      style={{
        position: "fixed", inset: 0, zIndex: 3000, display: "grid", placeItems: "center",
        background: "rgba(0,0,0,.55)", backdropFilter: "blur(2px)",
      }}
      onClick={busy ? undefined : onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          width: 420, maxWidth: "92vw", background: "var(--bg1, #11161d)",
          border: "1px solid var(--b)", borderRadius: 10, padding: "20px 22px",
          boxShadow: "0 18px 60px rgba(0,0,0,.5)", color: "var(--t)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 14 }}>
          <span style={{ fontSize: "var(--fs-14)" }}>⟳</span>
          <span style={{ fontSize: "var(--fs-13)", fontWeight: 600, letterSpacing: ".04em" }}>
            工作台更新{target ? ` · ${target}` : ""}
          </span>
          {!busy && (
            <button className="tbtn" onClick={onClose}
              style={{ marginLeft: "auto", padding: "2px 6px", display: "inline-grid" }} aria-label="关闭"><Icon name="x" size={14} /></button>
          )}
        </div>

        {/* Stage line */}
        <div style={{ fontSize: "var(--fs-11)", color: "var(--t2)", marginBottom: 10, lineHeight: 1.7 }}>
          {phase === "checking" && "正在检查最新版本…"}
          {(phase === "current" || phase === "manual") && message}
          {phase === "starting" && "正在准备更新…"}
          {phase === "downloading" && (
            <>正在下载安装包… <span style={{ color: "var(--t3)" }}>
              {fmtMB(bytes[0])} / {fmtMB(bytes[1])}</span></>
          )}
          {phase === "installing" && "正在安装并重启工作台…"}
          {phase === "done" && (
            <span style={{ color: "var(--acc)" }}>✓ 已更新到 {target}，即将自动刷新。</span>
          )}
          {phase === "error" && <span style={{ color: "var(--red, #f66)" }}>{message}</span>}
        </div>

        {/* Progress bar */}
        <div style={{
          display: busy || phase === "done" ? "block" : "none", height: 8, borderRadius: 4, background: "var(--bg2, rgba(255,255,255,.06))",
          border: "1px solid var(--b)", overflow: "hidden", marginBottom: 16,
        }}>
          {barPct !== undefined ? (
            <div style={{
              height: "100%", width: `${barPct}%`, background: "var(--acc)",
              transition: "width .4s ease", borderRadius: 4,
            }} />
          ) : (
            <div className="upd-indeterminate" style={{
              height: "100%", width: "38%", background: "var(--acc)", borderRadius: 4,
              animation: phase === "installing" || phase === "starting"
                ? "upd-slide 1.2s ease-in-out infinite" : "none",
              opacity: phase === "error" ? 0 : 1,
            }} />
          )}
        </div>
        <style>{`@keyframes upd-slide{0%{margin-left:-38%}100%{margin-left:100%}}`}</style>

        {/* Footer actions */}
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
          {phase === "done" && (
            <button className="tbtn" onClick={() => window.location.reload()}
              style={{ padding: "4px 14px", fontSize: "var(--fs-11)", color: "var(--acc)" }}>
              刷新页面
            </button>
          )}
          {phase === "current" && <button className="tbtn" onClick={onClose}>关闭</button>}
          {(phase === "error" || phase === "manual") && (
            <>
              {phase === "error" && <button className="tbtn" onClick={() => setAttempt(a => a + 1)}>重新检查</button>}
              <a className="tbtn" href="https://github.com/Hector-xue/IvyeaOps/releases/latest"
                target="_blank" rel="noreferrer"
                style={{ padding: "4px 12px", fontSize: "var(--fs-11)", textDecoration: "none" }}>
                查看发行说明
              </a>
              <button className="tbtn" onClick={onClose} style={{ padding: "4px 14px", fontSize: "var(--fs-11)" }}>
                关闭
              </button>
            </>
          )}
          {busy && phase !== "checking" && (
            <span style={{ fontSize: "var(--fs-10)", color: "var(--t3)", alignSelf: "center" }}>
              更新期间请勿关闭 IvyeaOps 窗口
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
