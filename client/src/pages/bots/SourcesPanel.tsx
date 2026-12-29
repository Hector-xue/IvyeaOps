/**
 * 经营规则、飞书团队派单和开发者连接统一登记到自动化。经营规则只生成草稿。
 */
import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Button, Card, Notice, Pill, Select, Switch } from "../../components/ds";
import Icon from "../../components/Icon";
import { useConfirm } from "../../components/ConfirmDialog";
import {
  createSource, deleteSource, editSource, listSources, pollSource, previewRule, retryWriteback, type OperationRule, type RulePreview, type SourceKind, type TaskSource,
} from "../../api/botsExtras";
import { errText } from "../../lib/errText";
import { ago, clockText } from "./labels";
import { announceBots } from "./useBots";

const POLLS = [
  { value: "*/30 * * * *", label: "每 30 分钟" },
  { value: "0 * * * *", label: "每小时" },
  { value: "0 9-18 * * 1-5", label: "工作日 9–18 点每小时" },
  { value: "0 9 * * *", label: "每天 9:00" },
];
const STATE: Record<string, [string, "info" | "good" | "warn" | "bad" | "neutral"]> = {
  working: ["在做", "info"], done: ["已写回", "good"], done_with_failures: ["已写回（有失败的卡）", "warn"],
  writeback_failed: ["没写回去", "bad"],
};

function AddForm({ kinds, onDone }: { kinds: SourceKind[]; onDone: () => void }) {
  const kind = kinds[0]?.kind;
  const spec = kinds.find((k) => k.kind === kind);
  const [cfg, setCfg] = useState<Record<string, string>>({});
  const [name, setName] = useState("");
  const [cron, setCron] = useState(POLLS[0].value);
  const [auto, setAuto] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => setCfg(Object.fromEntries((spec?.fields || []).map((f) => [f.key, f.default]))), [kind]); // eslint-disable-line react-hooks/exhaustive-deps
  const ok = (spec?.fields || []).every((f) => !f.required || (cfg[f.key] || "").trim());
  const save = async () => {
    setBusy(true);
    setErr("");
    try {
      await createSource({ kind, name: name.trim(), cfg, cron, auto_start: auto });
      onDone();
    } catch (e) {
      setErr(errText(e, "没加上"));
    }
    setBusy(false);
  };
  return (
    <div className="bxe-form bxe-add">

      <label className="bxe-row"><span className="bxe-lb">名字</span>
        <input value={name} maxLength={40} placeholder={spec?.label} onChange={(e) => setName(e.target.value)} /></label>
      {(spec?.fields || []).filter(f=>f.required).map((f) => (
        <label key={f.key} className="bxe-row"><span className="bxe-lb">{f.label}{f.required ? " *" : ""}</span>
          <input value={cfg[f.key] || ""} maxLength={500} placeholder={f.hint || f.default}
            onChange={(e) => setCfg({ ...cfg, [f.key]: e.target.value })} /></label>
      ))}
      <details className="bw-order-extra"><summary>{kind==="bitable"?"团队字段与回写设置":"标签与筛选设置"}</summary>
        <div className="bw-order-fields">{spec?.fields.filter(f=>!f.required).map(f=><label key={f.key}>{f.label}
          <input maxLength={60} placeholder={f.hint} value={cfg[f.key]??""} onChange={e=>setCfg({...cfg,[f.key]:e.target.value})}/></label>)}</div>
      </details>
      <div className="bxe-row"><span className="bxe-lb">多久看一次</span>
        <Select<string> value={cron} onChange={setCron} options={POLLS} /></div>
      <label className="bxe-row"><Switch checked={auto} onChange={setAuto} />
        <span>{auto ? "接到就直接开始（拆完不等你）" : "接到后由智能体拆成草稿，确认后执行"}</span></label>
      {kind === "bitable" && <Notice>用「系统配置 → 通知」的飞书应用读表。请在多维表格中添加该应用并授权读写。参考图可填图片链接，附件在原表查看。建单后回写处理中，完成后回写状态和结果。拆单会使用智能体额度。</Notice>}
      {kind === "github" && <Notice>通过本机登录的 gh 命令行接收带指定标签的开放 issue，完成后评论结果并更新标签。</Notice>}
      {err && <Notice tone="bad">{err}</Notice>}
      <div className="bxe-acts"><span className="bw-grow" />
        <Button size="sm" onClick={onDone}>取消</Button>
        <Button size="sm" kind="primary" disabled={busy || !ok} onClick={() => void save()}>{busy ? "正在连接…" : "启用接单"}</Button></div>
    </div>
  );
}

function SourceRow({ s, onChange }: { s: TaskSource; onChange: () => void }) {
  const nav = useNavigate();
  const confirm = useConfirm();
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState("");
  const doit = async (key: string, fn: () => Promise<unknown>, done = "") => {
    setBusy(key);
    setMsg("");
    try {
      await fn();
      if (done) setMsg(done);
      onChange();
    } catch (e) {
      setMsg(errText(e, "没成"));
    }
    setBusy("");
  };
  return (
    <li className="bxe-src">
      <div className="bxe-src-hd">
        <Icon name={s.kind === "github" ? "branch" : "report"} size={14} />
        <b>{s.name}</b>{s.kind!=="operation" && <Pill>{s.kind_label}</Pill>}
        {s.last_error && <Pill tone="bad" title={s.last_error}>上次出错</Pill>}
        <span className="bw-grow" />
        <Switch checked={s.enabled} onChange={(x) => void doit("en", () => editSource(s.id, { enabled: x }))} />
        <Button size="sm" kind="ghost" icon="regenerate" disabled={!!busy}
          onClick={() => void doit("poll", async () => {
            const r = await pollSource(s.id);
            announceBots();
            setMsg(r.made.length ? `已建 ${r.made.length} 单` : r.error || "没有新的");
          })}>{busy === "poll" ? "检查中…" : s.kind==="operation"?"检查并建单":"立即接单"}</Button>
        <button type="button" className="bw-icon-btn" aria-label={`删掉来源 ${s.name}`}
          onClick={() => void (async () => {
            if (await confirm({ title: `删掉来源「${s.name}」？`, message: "保留已建的工作单，停止后续接单。", confirmText: "删掉", danger: true }))
              void doit("del", () => deleteSource(s.id));
          })()}><Icon name="trash" size={13} /></button>
      </div>
      <div className="bxe-src-meta">
        <span>{s.kind === "operation" ? s.last_note || "尚未检查" : s.kind === "github" ? `${s.cfg.repo} · 标签 ${s.cfg.label}` : `表 ${s.cfg.table_id} · ${s.cfg.status_field} = ${s.cfg.todo_value}`}</span>
        <span>已建 {s.taken} 单</span>
        <span>{s.auto_start ? "接到直接开始" : "接到先建草稿"}</span>
        {s.enabled && s.next_at && <span>下次 {clockText(s.next_at)}</span>}
        {s.last_poll && <span>上次 {ago(s.last_poll)}</span>}
      </div>
      {s.last_error && <p className="bx-err">{s.last_error}</p>}
      {msg && <p className="bx-muted">{msg}</p>}
      {s.recent.length > 0 && (
        <ul className="bxe-ledger">
          {s.recent.map((r) => {
            const [txt, tone] = STATE[r.state] || [r.state, "neutral"];
            return (
              <li key={r.ref}>
                {s.kind!=="operation" && <code>#{r.ref}</code>}
                <button type="button" className="bx-link" onClick={() => nav(`/bots/${r.mission}`)}>{r.title || r.mission}</button>
                <Pill tone={tone} title={r.error || undefined}>{s.kind==="operation"?(r.state==="draft"?"已建单":"已结束"):txt}</Pill>
                {r.state === "writeback_failed" && (
                  <Button size="sm" kind="ghost" disabled={!!busy} onClick={() => void doit("wb" + r.ref, () => retryWriteback(s.id, r.ref), "写回去了")}>再写一次</Button>
                )}
                <em>{ago(r.at)}</em>
              </li>
            );
          })}
        </ul>
      )}
    </li>
  );
}

function RuleEditor({rule, current, refresh}:{rule:OperationRule;current?:TaskSource;refresh:()=>void}){
  const [value,setValue]=useState(current?.cfg.value??String(rule.default));
  const [channel,setChannel]=useState(current?.cfg.channel || "warehouse");
  const [cron,setCron]=useState(current?.cron||"0 9 * * *");
  const [busy,setBusy]=useState("");
  const [error,setError]=useState("");
  const [sample,setSample]=useState<RulePreview>();
  const [saved,setSaved]=useState(false);
  const project=rule.key==="listing";
  const cfg={rule:rule.key,value,channel,zone:current?.cfg.zone||Intl.DateTimeFormat().resolvedOptions().timeZone};
  const changed=!!current && (current.cfg.value!==value || current.cfg.channel!==channel || current.cron!==cron);
  function clear(){setError("");setSample(undefined);setSaved(false)}
  async function run(preview:boolean){
    setBusy(preview?"preview":"save");clear();
    try{
      if(preview) setSample(await previewRule(cfg));
      else {
        if(current) await editSource(current.id,{cfg,cron});
        else await createSource({kind:"operation",name:rule.title,cfg,cron});
        setSaved(true);refresh();
      }
    }catch(e){setError(errText(e,"规则检查失败"))}finally{setBusy("")}
  }
  const options=[...POLLS];
  if(!options.some(v=>v.value===cron)) options.push({value:cron,label:cron});
  return <div className="bw-order-editor">
    <div className="bw-order-heading"><strong>{rule.title}</strong>
      <Pill tone={current?.enabled?"good":"neutral"}>{current?.enabled?"已启用":current?"已暂停":"未启用"}</Pill></div>
    <p>{rule.description}</p>
    <fieldset className="bw-order-fields" disabled={!!busy}>
      {!project && <label>数据来源<select value={channel} onChange={e=>{setChannel(e.target.value);clear()}}>
        <option value="warehouse">本机数据仓</option><option value="api">领星 API</option>
      </select></label>}
      {rule.threshold && <label>{rule.threshold}（{rule.unit}）
        <input type="number" step={rule.unit==="天"?1:"any"} value={value} onChange={e=>{setValue(e.target.value);clear()}}/>
      </label>}
      <label>检查频率（服务器时间）<select value={cron} onChange={e=>{setCron(e.target.value);setSaved(false)}}>
        {options.map(o=><option key={o.value} value={o.value}>{o.label}</option>)}
      </select></label>
    </fieldset>
    {!project && <small>{channel==="api"?"预览和运行都会查询领星 API，使用该接口的调用额度。":"读取最近 24 小时同步的报表，过期时请先到我的店铺刷新。"}</small>}
    {error && <Notice tone="bad">{error}</Notice>}
    {sample && <div className="bw-order-sample" role="status"><b>{sample.note}</b>
      {sample.examples.map((e,i)=><div key={i}><strong>{e.title}</strong><small>{e.detail.split("\n").at(-1)}</small></div>)}
      <small>仅预览，未创建工作单。已建过的项目在运行时会去重。</small></div>}
    {saved && <Notice tone="good">规则已保存。</Notice>}
    <div className="bw-order-heading">
      <Button disabled={!!busy||value===""} onClick={()=>void run(true)}>{busy==="preview"?"正在核对…":"预览命中"}</Button>
      {(!current||changed) && <Button kind="primary" disabled={!!busy||value===""} onClick={()=>void run(false)}>
        {busy==="save"?"正在保存…":current?"保存修改":"启用规则"}</Button>}
    </div>
    {current && !changed && <ul className="bxe-srcs"><SourceRow s={current} onChange={refresh}/></ul>}
  </div>;
}

export default function SourcesPanel() {
  const [data,setData]=useState<Awaited<ReturnType<typeof listSources>>>();
  const [choice,select]=useState("");
  const [adding,setAdding]=useState("");
  const [err,setErr]=useState("");
  const load=useCallback(async()=>{
    setErr("");
    try {setData(await listSources())} catch(e){setErr(errText(e,"无法读取自动建单设置"))}
  },[]);
  useEffect(()=>{void load()},[load]);
  const rules=data?.rules||[];
  const rule=rules.find(r=>r.key===choice)||rules[0];
  const active=(key:string)=>data?.items.find(x=>x.kind==="operation"&&x.cfg.rule===key);
  const current=rule && active(rule.key);
  function connection(kind:string,title:string){
    const kinds=data?.kinds.filter(s=>s.kind===kind)||[];
    if(!kinds.length)return null;
    const sources=data?.items.filter(s=>s.kind===kind)||[];
    return <div className="bw-order-connect">
      <div className="bw-order-heading"><strong>{title}</strong>
        {adding!==kind && <Button size="sm" icon="plus" onClick={()=>setAdding(kind)}>{kind==="github"?"连接仓库":"连接表格"}</Button>}</div>
      {kind==="bitable"&&<p>新品上架、文案和美工需求从待办行接入。可映射站点、店铺、ASIN、负责人、截止时间和参考图。</p>}
      {adding===kind && <AddForm key={kind} kinds={kinds} onDone={()=>{setAdding("");void load()}}/>}
      <ul className="bxe-srcs">{sources.map(s=><SourceRow key={s.id} s={s} onChange={()=>void load()}/>)}</ul>
    </div>
  }
  return <div className="bw-order">
    {err && <Notice tone="bad" action={<Button onClick={()=>void load()}>重试</Button>}>{err}</Notice>}
    {!data&&!err && <div className="bx-loading">正在读取规则…</div>}
    {rule && <Card title="经营异常" desc="每次最多建 3 张草稿，同一天同一对象的同类异常只建一次。点击开始后才使用智能体额度。"
      actions={<Link className="bx-link" to="/bots">查看工作单 ↗</Link>}>
      <div className="bw-order-grid">
        <div className="bw-order-menu" role="group" aria-label="经营规则">
          {rules.map(r=><button key={r.key} aria-pressed={r.key===rule.key} type="button" onClick={()=>select(r.key)}>
            {r.label}{active(r.key)?.enabled && <i aria-label="已启用"/>}</button>)}
        </div>
        <RuleEditor key={rule.key+(current?.id||"")} rule={rule} current={current} refresh={()=>void load()}/>
      </div>
    </Card>}
    {data && <Card title="团队派单">{connection("bitable","飞书多维表格")}</Card>}
    {data && <details className="bw-order-extra"><summary>开发者选项{data.items.some(s=>s.kind==="github"&&s.enabled)?" · 有规则运行中":""}</summary>
      {connection("github","GitHub Issues")}</details>}
  </div>
}
