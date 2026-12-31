import Icon from "./Icon";
import AppDialog from "./AppDialog";
import "../styles/update-modal.css";
import { useEffect, useState } from "react";
import { getUpdateInfo, getUpdateProgress, importUpdate, installUpdate, startUpdateDownload, type UpdateInfo } from "../api/setup";
import { getServerVersion } from "../api/settings";
import { errText } from "../lib/errText";

type Phase = "local" | "importing" | "checking" | "current" | "manual" | "starting" | "downloading" | "installing" | "done" | "error";

const updateSourceNames = new Map([
  ["ivyea", "Ivyea 官网"], ["github", "GitHub"], ["local", "本地文件"],
]);

const version = (v: string) => (v || "").trim().replace(/^v/i, "");
const valid = (v: string) => /^\d+\.\d+\.\d+(?:\+[a-zA-Z0-9.-]+)?$/.test(version(v));

function fmtMB(n: number): string {
  return n > 0 ? `${(n / 1024 / 1024).toFixed(1)}MB` : "—";
}

export default function UpdateModal({
  onChecked,
  mode,
  onClose,
}: {
  mode: "online" | "local";
  onChecked: (data: UpdateInfo) => void;
  onClose: () => void;
}) {
  const [phase, setPhase] = useState<Phase>("checking");
  const [percent, setPercent] = useState(0);
  const [bytes, setBytes] = useState<[number, number]>([0, 0]);
  const [target, setTarget] = useState("");
  const [message, setMessage] = useState("");
  const [job, setJob] = useState<{mode: "local" | "online" | "import"; files?: File[]}>({mode});
  const [local, setLocal] = useState(mode === "local");
  const [files, setFiles] = useState<File[]>([]);
  const [source, setSource] = useState("");
  const [verifying, setVerifying] = useState(false);

  useEffect(() => {
    let stopped = false;
    const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
    async function run() {
      setTarget("");
      setSource("");
      setPercent(0);
      setVerifying(false);
      setBytes([0, 0]);
      if (job.mode === "local") {
        setFiles([]);
        setPhase("local");
        return;
      }
      let tag: string;
      if (job.mode === "import") {
        setPhase("importing");
        const imported = await importUpdate(job.files || [], n => { if (!stopped) setPercent(n); });
        if (stopped) return;
        tag = imported.target;
        if (!valid(tag)) throw new Error("未能确认导入的版本。");
        setTarget(tag);
        setVerifying(true);
      } else {
        setPhase("checking");
        const info = await getUpdateInfo();
        if (stopped) return;
        onChecked(info);
        setLocal(!!info.offline_import);
        setSource(info.source || "");
        if (!valid(info.current) || !valid(info.latest)) {
          const retry = info.retry_at && info.retry_at * 1000 > Date.now()
            ? "\n可在 " + new Date(info.retry_at * 1000).toLocaleTimeString("zh-CN", {hour12:false}) + " 后重试（本机时间）。" : "";
          throw new Error((info.detail || "未能取得有效的版本信息，请稍后重试。") + retry);
        }
        if (!info.update_available) {
          setMessage(info.detail || "当前版本 " + info.current);
          setPhase("current");
          return;
        }
        tag = info.latest;
        setTarget(tag);
        if (!info.platform_update_supported) {
          setMessage("请在运行工作台的电脑上升级到 " + tag + "。");
          setPhase("manual");
          return;
        }
        setPhase("starting");
        const dl = await startUpdateDownload(tag);
        if (stopped) return;
        if (version(dl.target || "") !== version(tag)) throw new Error("目标版本已变化，请重新检查。");
      }
      const expected = version(tag);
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
        setSource(p.source || "");
        setVerifying(!!p.verifying);
        setBytes([p.downloaded || 0, p.total || 0]);
        if (p.phase === "downloaded") break;
      }
      if (stopped) return;
      setPhase("installing");
      try {
        await installUpdate(tag);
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
        ? "工作台未响应，请确认服务正在运行。" : e?.message || "未能完成更新，请重试。");
      setPhase("error");
    });
    return () => { stopped = true; };
  }, [job, onChecked]);

  const busy = ["starting", "importing", "downloading", "installing"].includes(phase);
  const transfer = phase === "importing" || phase === "downloading";
  const origin = updateSourceNames.get(source) || "";
  const choose = () => setJob({mode:"local"});
  return (
    <AppDialog title={phase === "local" ? "导入本地更新包" : "工作台更新" + (target ? " · " + target : "")}
      icon={<Icon name="version" size={17}/>} width={460} onClose={onClose} dismissible={!busy}>
      <div className="ops-update">
        {phase === "local" ? <>
          <p>选择 Windows x64 安装包（ZIP），无需解压。离线时请同时选择同版本的官网签名清单（JSON）。</p>
          <label className="ops-update-file">
            <Icon name="download" size={18}/>
            <span>{files.length ? files.map(f => f.name).join(" · ") : "选择 ZIP 和签名清单"}</span>
            <input type="file" multiple accept=".zip,.json" aria-label="选择更新文件"
              onChange={e => setFiles(Array.from(e.currentTarget.files || []))}/>
          </label>
          <small>校验通过后会自动重启工作台，原配置和数据保留在原处。</small>
          <div className="ops-update-buttons">
            <a href="https://ivyea.com/updates/ivyeaops/" target="_blank" rel="noreferrer">官网下载</a>
            <button className="ops-update-main" disabled={!files.length}
              onClick={() => setJob({mode:"import", files})}>校验并更新</button>
          </div>
        </> : <>
          <div role="status" aria-live="polite" className={phase === "error" ? "ops-update-error" : ""}>
            {phase === "checking" && "正在检查最新版本…"}
            {["current", "manual", "error"].includes(phase) && message}
            {phase === "starting" && "正在准备更新…"}
            {phase === "importing" && "正在导入安装包…"}
            {phase === "downloading" && (verifying ? "正在校验并解压安装包…" : "正在下载安装包…")}
            {phase === "installing" && "正在安装并重启工作台…"}
            {phase === "done" && "已更新到 " + target + "，即将自动刷新。"}
          </div>
          {(busy || phase === "checking") && <progress max="100" value={transfer && !verifying ? percent : undefined} />}
          {transfer && !verifying && <div className="ops-update-bytes">
            <strong>{percent}%</strong>{bytes[1] > 0 && <span>{fmtMB(bytes[0])} / {fmtMB(bytes[1])}</span>}
          </div>}
          {(origin || busy) && <small>{[origin, busy && "请保持工作台窗口开启"].filter(Boolean).join(" · ")}</small>}
          {!busy && phase !== "checking" && <div className="ops-update-buttons">
            <a href="https://github.com/Hector-xue/IvyeaOps/releases/latest" target="_blank" rel="noreferrer">发行说明</a>
            {local && phase !== "done" && <button onClick={choose}>导入本地包</button>}
            {phase === "error" ? <button className="ops-update-main" onClick={() => setJob({mode:"online"})}>重新检查</button>
              : phase === "done" ? <button onClick={() => window.location.reload()}>刷新页面</button>
              : <button onClick={onClose}>关闭</button>}
          </div>}
        </>}
      </div>
    </AppDialog>
  );
}
