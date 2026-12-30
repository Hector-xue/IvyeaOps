import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { Laptop, ShieldCheck } from "lucide-react";
import { deskAddNode, deskCancel, deskCreateTask, deskDecide, deskOverview, deskResume, deskRevokeNode, deskTask,
  type DeskDetail, type DeskNode, type DeskOverview, type DeskStatus } from "../../../api/desk";
import { INBOX_CHANGED_EVENT } from "../../../api/insights";
import { errText } from "../../../lib/errText";
import "./desk.css";

const statuses: Record<DeskStatus, string> = {queued: "排队中", dispatched: "已领取", running: "执行中",
  waiting_confirm: "等你确认", suspended: "已挂起", done: "已完成", failed: "已停止", cancelled: "已取消", expired: "已超时"};
const modes: Record<string, string> = {dry: "演练 · 不操作", background: "后台 · 不动鼠标", takeover: "接管 · 需本机同意"};
const decisions: Record<string, string> = {approve: "已同意", reject: "已拒绝", timeout: "已超时", cancelled: "已取消"};
const phases: Record<string, string> = {observe: "观察", transport: "传输", inference: "推理", dispatch: "下发", response: "响应", feedback: "反馈"};
const active = (s: DeskStatus) => ["queued", "dispatched", "running", "waiting_confirm", "suspended"].includes(s);
const when = (n: number) => new Date(n * 1000).toLocaleString("zh-CN", { hour12: false });
const nodeStatus = (node: DeskNode) => !node.online ? node.last_seen ? "离线" : "待连接" :
  node.locked ? "已锁屏" : node.drivers.length ? "在线" : "仅测连通";

function Playback({task}: {task: DeskDetail}) {
  const result = (task.result || {}) as Record<string, unknown>;
  return <div className="dnx-play">
    <strong>{task.title} · {statuses[task.status]}</strong>
    {task.params.mode != null && <span>{modes[String(task.params.mode)]}</span>}
    {task.error && <div className="dnx-error">{task.error}</div>}
    {task.steps.length > 0 && <ol>{task.steps.map(s =>
      <li key={s.seq}>
        <b>{s.kind === "intent" ? "准备" : s.kind === "dry" ? "演练" : s.ok === false ? "中止" : "记录"}</b>
        {" "}{s.summary || s.line || s.action} {s.kind !== "intent" && s.note}
        {s.times && <small>{Object.entries(s.times).map(([k, ms]) => (phases[k] || k) + " " + Math.round(ms) + " ms").join(" · ")}</small>}
      </li>)}</ol>}
    {task.confirm_history?.map(c => <div key={c.id}>{c.body.summary} · {c.decision ? decisions[c.decision] : "待确认"} {c.decided_by}</div>)}
    {typeof result.summary === "string" && <p>{result.summary}</p>}
    {typeof result.note === "string" && <p>{result.note}</p>}
    {typeof result.elapsed_ms === "number" && <small>
      {String(result.source || "控件读取")} · 用时 {(result.elapsed_ms / 1000).toFixed(1)} 秒 · 调用模型 {Number(result.model_calls)} 次 · 截图 {Number(result.screenshots)} 次
    </small>}
    {typeof result.controls === "string" && <pre>{result.controls}</pre>}
    {typeof result.draft_script === "string" && <span>本机已保存草稿。在该电脑上核对步骤，确认后才能重放。
      <code>ivyea node scripts --script {result.draft_script}</code></span>}
  </div>;
}

function Setup({token, clear}: {token: string; clear: () => void}) {
  const [status, setStatus] = useState("");
  const base = window.location.origin;
  return <div className="dnx-play">
    <strong>在目标 Windows 电脑上连接</strong>
    <div>先安装带有 node 命令的 IvyeaAgent 版本。若已用 pipx 安装，可在 PowerShell 中补装依赖。</div>
    <code>pipx inject ivyea-agent "uiautomation&gt;=2.0.20,&lt;3" "keyring&gt;=24" "Pillow&gt;=11.2.1"{"\n"}ivyea node status</code>
    <div>将下方两行命令依次运行。配对时粘贴令牌，保存在这台电脑的 Windows 凭据管理器中。工作台需使用 HTTPS。</div>
    <code>ivyea node pair --server {base}{"\n"}ivyea node run --server {base}</code>
    {token && <>
      <strong>令牌只显示这一次，请勿分享或放进命令行。</strong>
      <input className="dsx-input" readOnly aria-label="电脑令牌" type="password" value={token} onFocus={e => e.target.select()} />
      <div className="dnx-row">
        <button type="button" className="dsx-btn sm" onClick={async () => {
          try { await navigator.clipboard.writeText(token); setStatus("已复制"); } catch { setStatus("请选中令牌手动复制"); }
        }}>复制令牌</button>
        <button type="button" className="dsx-btn sm ghost" onClick={clear}>已保存，隐藏令牌</button>{status}
      </div>
    </>}
    <small>先测连通，再读取窗口。连按两次 Esc 可在本机停止。移除电脑后，旧令牌立即失效。</small>
  </div>;
}

export default function DeskSection() {
  const { search, hash } = useLocation();
  const fromInbox = new URLSearchParams(search).get("desk") || "";
  const [data, setData] = useState<DeskOverview>();
  const [selected, setSelected] = useState(fromInbox);
  const [detail, setDetail] = useState<DeskDetail>();
  const [name, setName] = useState("");
  const [token, setToken] = useState("");
  const [help, setHelp] = useState(false);
  const [nodeId, setNodeId] = useState("");
  const [type, setType] = useState("desk.ping");
  const [app, setApp] = useState("lingxing");
  const [mode, setMode] = useState("dry");
  const [goal, setGoal] = useState("");
  const [region, setRegion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [now, setNow] = useState(Date.now());
  const seq = useRef(0);
  const top = useRef<HTMLDivElement>(null);
  const load = useCallback(async () => {
    const n = ++seq.current;
    try {
      const overview = await deskOverview();
      if (seq.current !== n) return;
      setData(overview);
      setNodeId(id => id || overview.nodes[0]?.id || "");
      const d = selected ? await deskTask(selected) : undefined;
      if (seq.current === n) { setDetail(d); setLoadError(""); }
    } catch (e) { if (seq.current === n) setLoadError(errText(e, "读取电脑节点失败")); }
  }, [selected]);
  const [loadError, setLoadError] = useState("");
  useEffect(() => { setSelected(fromInbox); }, [fromInbox]);
  useEffect(() => {
    void load();
    const poll = setInterval(() => { if (!document.hidden) void load(); }, 6000);
    return () => { clearInterval(poll); seq.current++; };
  }, [load]);
  useEffect(() => {
    if (!data?.confirms.length) return;
    setNow(Date.now());
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(tick);
  }, [!!data?.confirms.length]);
  useEffect(() => {
    if (data && hash === "#desk") top.current?.scrollIntoView({block: "start"});
  }, [!!data, hash, fromInbox]);

  const act = async (fn: () => Promise<unknown>) => {
    if (busy) return;
    setBusy(true); setError("");
    try {
      await fn();
      window.dispatchEvent(new CustomEvent(INBOX_CHANGED_EVENT));
    } catch (e) { setError(errText(e, "操作失败")); }
    finally { setBusy(false); void load(); }
  };
  if (!data) return loadError ? <button className="dsx-btn" type="button" onClick={load}>{loadError} · 重试</button> : <div className="skeleton line lg" />;
  const node = data.nodes.find(n => n.id === nodeId);
  const kind = data.catalog.types.find(t => t.key === type);
  const isGoal = type === "desk.goal";
  const isRead = type === "desk.inspect";
  const send = () => {
    if (!node || !kind) return;
    if (isGoal && mode !== "dry" && !window.confirm("将操作「" + node.name + "」上的真实网页。确认派发？")) return;
    void act(async () => {
      const task = await deskCreateTask({type, node_id: node.id,
        params: isGoal ? {app, mode, goal: goal.trim()} : isRead ? {app, region: region.trim()} : {}});
      setSelected(task.id);
      setGoal("");
    });
  };
  const allowed = node && (!node.online || ((!node.types.length || node.types.includes(type)) &&
    (type === "desk.ping" || !node.apps.length || node.apps.includes(app))));
  return <div className="dnx-panel" ref={top}>
    <div className="dnx-row"><strong>已连接 {data.nodes.filter(n => n.online).length} / {data.nodes.length} 台</strong>
      <button type="button" className="dsx-btn sm ghost" disabled={busy} onClick={load}>刷新</button>
      <button type="button" className="dsx-btn sm ghost" onClick={() => setHelp(!help)}>{help ? "收起说明" : "连接说明"}</button>
    </div>
    {(error || loadError) && <div role="alert" className="dnx-error">{error || loadError}</div>}
    {data.confirms.map(c => {
      const left = Math.max(0, Math.ceil(c.deadline - now / 1000));
      const task = data.tasks.find(t => t.id === c.task_id);
      return <div className="dnx-confirm" key={c.id}>
        <strong><ShieldCheck size={16} /> {c.summary || c.action} · 还剩 {left} 秒</strong>
        <span>{task?.title || c.task_id} {c.window && " · " + c.window}</span>
        {c.readback && <dl className="dnx-readback">{Object.entries(c.readback).map(([k,v]) =>
          <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>}
        <small>仅批准这一步，电脑上还要再确认。超时将自动停止。</small>
        <div className="dnx-row">
          <button type="button" className="dsx-btn sm" disabled={busy || !left} onClick={() => void act(() => deskDecide(c.id, false))}>拒绝</button>
          <button type="button" className="dsx-btn sm primary" disabled={busy || !left} onClick={() => void act(() => deskDecide(c.id, true))}>同意这一步</button>
        </div>
      </div>;
    })}
    {data.nodes.map(n => <div key={n.id} className="dnx-row dnx-node">
      <Laptop size={18} aria-hidden="true" />
      <div className="dnx-grow"><b>{n.name}</b> · <span className={n.online ? "dnx-good" : ""}>{nodeStatus(n)}</span>
        <small>{[n.platform, n.version, ...n.drivers, n.last_seen && "上次连接 " + when(n.last_seen)].filter(Boolean).join(" · ") || "先在 Windows 上完成配对"}</small>
      </div>
      <button className="dsx-btn sm ghost" type="button" disabled={busy} onClick={() => {
        if (window.confirm("移除「" + n.name + "」并吊销令牌？它未完成的任务将取消。")) {
          void act(async () => { await deskRevokeNode(n.id); setToken(""); });
        }
      }}>移除</button>
    </div>)}
    <div className="dnx-row">
      <input className="dsx-input dnx-grow" aria-label="电脑名称" maxLength={60} placeholder="电脑名称，例如办公室电脑" value={name} onChange={e => setName(e.target.value)} />
      <button type="button" className="dsx-btn sm" disabled={busy || !!token || !name.trim()} onClick={() => void act(async () => {
        const issued = await deskAddNode(name.trim());
        setNodeId(issued.node.id); setToken(issued.token); setName("");
      })}>添加电脑</button>
    </div>
    {(token || help || !data.nodes.length) && <Setup token={token} clear={() => setToken("")} />}
    {nodeId && !node && !!data.nodes.length && <div className="dnx-box">
      原电脑已移除，请重新选择目标电脑。
      <select className="dsx-input" value="" aria-label="目标电脑" onChange={e => setNodeId(e.target.value)}>
        <option disabled value="">选择电脑</option>
        {data.nodes.map(n => <option key={n.id} value={n.id}>{n.name} · {n.id}</option>)}
      </select>
    </div>}
    {node && <div className="dnx-box">
      <strong>派桌面任务</strong>
      <div className="dnx-fields">
        <label>目标电脑<select className="dsx-input" value={node.id} onChange={e => setNodeId(e.target.value)}>
          {data.nodes.map(n => <option value={n.id} key={n.id}>{n.name} · {nodeStatus(n)}</option>)}</select></label>
        <label>任务<select className="dsx-input" value={type} onChange={e => setType(e.target.value)}>
          {data.catalog.types.filter(t => t.key.startsWith("desk.")).map(t => <option key={t.key} value={t.key}>{t.label}</option>)}</select></label>
        {(isGoal || isRead) && <label>窗口<select className="dsx-input" value={app} onChange={e => setApp(e.target.value)}>
          {data.catalog.apps.map(a => <option key={a.key} value={a.key}>{a.label}</option>)}</select></label>}
        {isGoal && <label>模式<select className="dsx-input" value={mode} onChange={e => setMode(e.target.value)}>
          {data.catalog.modes.map(m => <option key={m} value={m}>{modes[m]}</option>)}</select></label>}
        {isRead && <label>读取区域<input className="dsx-input" placeholder="留空读取当前页" value={region} maxLength={150} onChange={e => setRegion(e.target.value)} /></label>}
      </div>
      {isGoal && <input className="dsx-input" aria-label="任务目标" maxLength={2000} value={goal} onChange={e => setGoal(e.target.value)} placeholder="例如，查看指定 ASIN 的广告数据" />}
      <small>{kind?.hint}。{isGoal && "按目标规划可能调用本机配置的模型并发送控件文字。"}
        {!allowed ? "该节点不支持当前任务或应用。" : ((!node.online || node.locked) && "电脑暂不可用，任务将排队。")}</small>
      <div><button className="dsx-btn sm primary" type="button" disabled={busy || !allowed || (isGoal && !goal.trim())}
        onClick={send}>{isGoal && mode === "dry" ? "开始演练" : "派发任务"}</button></div>
    </div>}
    {data.tasks.length > 0 && <strong>最近任务</strong>}
    {data.tasks.map(t => <div className="dnx-item" key={t.id}>
      <div className="dnx-row">
        <button type="button" className="dnx-link dnx-grow" aria-expanded={selected === t.id}
          onClick={() => setSelected(selected === t.id ? "" : t.id)}>{t.title}<small>{when(t.created_at)} · {selected === t.id ? "收起回放" : "查看回放"}</small></button>
        <span className={t.status === "done" ? "dnx-good" : ""}>{statuses[t.status]}</span>
        {t.status === "suspended" && <button type="button" className="dsx-btn sm" disabled={busy} onClick={() => void act(() => deskResume(t.id))}>恢复</button>}
        {active(t.status) && <button type="button" className="dsx-btn sm ghost" disabled={busy} onClick={() => void act(() => deskCancel(t.id))}>取消</button>}
      </div>
      {selected === t.id && detail?.id === t.id && <Playback task={detail} />}
    </div>)}
    {detail && detail.id === selected && !data.tasks.some(t => t.id === selected) && <Playback task={detail} />}
  </div>;
}
