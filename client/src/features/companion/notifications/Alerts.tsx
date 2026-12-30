import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Bell, BellOff, Check, ChevronRight, Laptop, X } from "lucide-react";
import { useAuth } from "../../../App";
import type { DeskNode } from "../../../api/desk";
import { BOARDS, canSee } from "../../../lib/navRegistry";
import { openSettings } from "../../../lib/settingsNav";
import { safeTarget, scopeKey, type Notice, type Settings } from "./events";
import { CHANGE, preferences, save, start, systemAlert, takeLink } from "./runtime";
import { clientKind } from "../install";
import "./alerts.css";

function useAlerts() {
  const { username, role, permissions } = useAuth();
  const admin = role === "admin";
  const agents = BOARDS.some(b => b.to === "/bots" && canSee(b, { isAdmin: admin, permissions }));
  const scope = useMemo(() => ({ user: username, admin, agents }), [username, admin, agents]);
  const key = scopeKey(scope);
  const [, refresh] = useState(0);
  useEffect(() => {
    const sync = () => refresh(n => n + 1);
    const storage = (e: StorageEvent) => { if (!e.key || e.key === key) sync(); };
    window.addEventListener(CHANGE, sync);
    window.addEventListener("storage", storage);
    return () => {
      window.removeEventListener(CHANGE, sync);
      window.removeEventListener("storage", storage);
    };
  }, [key]);
  return { scope, key, settings: preferences(key) };
}

export function CompanionNotifier() {
  const { scope, key, settings } = useAlerts();
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const consumed = useRef("");
  const [message, setMessage] = useState<Notice | null>(null);
  useEffect(() => {
    setMessage(null);
    if (scope.user && settings.enabled) return start(scope, setMessage);
  }, [scope, settings.enabled]);
  useEffect(() => {
    if (!message) return;
    const timer = window.setTimeout(() => setMessage(null), 8500);
    return () => window.clearTimeout(timer);
  }, [message]);
  useEffect(() => {
    if (pathname !== "/inbox" || !scope.user) return;
    const ticket = new URLSearchParams(search).get("opsNotice");
    if (!ticket || ticket === consumed.current) return;
    consumed.current = ticket;
    let target = "/inbox";
    try { target = takeLink(scope, ticket); } catch { /* 存储失效时回收件箱。 */ }
    navigate(target, { replace: true });
  }, [pathname, search, key, scope, navigate]);

  if (!message || !settings.enabled) return null;
  return <div className="iav-alert-banner" role="status" aria-live="polite">
    <button type="button" className="iav-view" onClick={() => {
      setMessage(null);
      navigate(safeTarget(message.href, scope));
    }}>
      {message.kind === "result" ? <Check size={18} /> : <Bell size={18} />}
      <span><strong>{message.label}</strong><small>{message.detail}</small></span>
      <ChevronRight size={16} />
    </button>
    <button type="button" className="iav-dismiss" aria-label="关闭提醒" onClick={() => setMessage(null)}><X size={16}/></button>
  </div>;
}

function Switch({ label, sub, on, toggle }: { label: string; sub?: string; on: boolean; toggle: () => void }) {
  return <button type="button" className="iav-row" role="switch" aria-checked={on} aria-label={label} onClick={toggle}>
    <span>{label}{sub && <small>{sub}</small>}</span><i aria-hidden="true" />
  </button>;
}

type Device = Pick<DeskNode, "id" | "name">;
export function DeviceAlerts({ nodes = [] }: { nodes?: Device[] }) {
  const { scope, key, settings: cfg } = useAlerts();
  const [hint, setHint] = useState("");
  const kind=clientKind();
  const supported = kind!=="android" && window.isSecureContext && "Notification" in window && "serviceWorker" in navigator;
  const allowed = supported && Notification.permission === "granted";
  const denied = supported && Notification.permission === "denied";
  const change = (patch: Partial<Settings>) => {
    try {
      save(key, { ...preferences(key), ...patch });
      setHint("");
    } catch { setHint("浏览器未允许本地存储，设置没有保存。"); }
  };
  const toggleSystem = async () => {
    if (cfg.system && allowed) { change({system: false}); return; }
    try {
      if (denied) return setHint("请在浏览器的网站设置里允许通知。");
      if (!supported) return setHint("系统通知需要安全连接和支持通知的浏览器。");
      if (!allowed && await Notification.requestPermission() !== "granted") return setHint("未授权，仍使用应用内提醒。");
      if (!preferences(key).enabled) return;
      const sent = await systemAlert(scope);
      change({system: sent});
      setHint(sent ? "已请求显示一条测试通知。" : "系统通知尚未就绪，请刷新后重试。");
    } catch { setHint("当前环境无法开启系统通知，仍使用应用内提醒。"); }
  };

  return <section className="iav-alerts" aria-label="本机提醒">
    <div className="iav-head">
      <span className="iav-icon">{cfg.enabled ? <Bell size={17} /> : <BellOff size={17}/>}</span>
      <Switch label="本机提醒" sub={kind==="android"?"当前窗口内的待办和任务动态":"待确认、任务结果与异常"} on={cfg.enabled}
        toggle={() => change({ enabled: !cfg.enabled, system: false })} />
    </div>
    {cfg.enabled && <div className="iav-options">
      {supported ? <Switch label="系统通知" sub={denied ? "浏览器已阻止通知" : "隐藏标题与电脑名，首次开启会测试"}
        on={cfg.system && allowed} toggle={() => void toggleSystem()} />
        : <p>{kind==="android"?"系统通知请在应用首页的电脑菜单中连接。":kind==="windows"?"此窗口仅支持应用内提醒。":"此处仅支持应用内提醒。iPhone 请从主屏幕打开，电脑请使用安全连接。"}</p>}
      <Switch label="进度节点" sub="电脑开始执行、Bot 完成任务卡" on={cfg.progress}
        toggle={() => change({ progress: !cfg.progress })} />
      {scope.admin && !!nodes.length && <details>
        <summary><Laptop size={16} />接收提醒的电脑
          <span>{nodes.filter(n => !cfg.muted.includes(n.id)).length} / {nodes.length}</span><ChevronRight size={15}/></summary>
        {nodes.map(n => {
          const muted = cfg.muted.includes(n.id);
          return <Switch key={n.id} label={n.name} on={!muted} toggle={() => change({
            muted: muted ? cfg.muted.filter(id => id !== n.id) : [...cfg.muted, n.id],
          })}/>;
        })}
      </details>}
    </div>}
    {hint && <p role="status">{hint}</p>}
    <p className="iav-foot">{kind==="android"?"本机提醒仅在此窗口内显示。已配对的手机后台提醒另行管理。":"关闭或冻结窗口后，本机提醒会暂停。Android 客户端可单独配对。"}
      {scope.admin && <button type="button" onClick={() => openSettings("notify")}>配置飞书等通知<ChevronRight size={13}/></button>}
    </p>
  </section>;
}
