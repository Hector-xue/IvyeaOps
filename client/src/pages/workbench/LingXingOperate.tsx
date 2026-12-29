import { groupedStoreOptions } from "../../lib/storeGroups";
import { Link } from "react-router-dom";
import { adOptions, type AdOptions } from "../../api/commerce";
import { useEffect, useMemo, useRef, useState } from "react";
import FieldSelect from "../../components/ds/FieldSelect";
import AdTasks from "./home/AdTasks";
import * as lx from "../../api/lingxing";
import { sidCurrencyMap, fmtBudget, type Cur } from "./lingxingCurrency";
import { useConfirm } from "../../components/ConfirmDialog";
import { useLingXing } from "./home/lingxingContext";
import Icon from "../../components/Icon";
import { Button, Card, EmptyState, Notice, Pill, Segmented, Select } from "../../components/ds";
import { useToast } from "../../components/toast";
import { TicketStatus, TICKET_STATUS_ZH, fmtDur, fmtTs, humanErr } from "./lingxingUi";
import { checkLabel, isNegativeMatch, matchLabel, optionLabel, riskTone } from "../../lib/lingxingLabels";
import { agentLabel } from "../../api/globalAgent";

type TicketProps = { focusTicket?: string; onFocusConsumed?: () => void };

export default function LingXingOperate(props: TicketProps) {
  const { warehouse } = useLingXing();
  // 只挂载当前来源，切换时连同轮询、详情和已勾选的工单一起卸载。
  if (warehouse) return <div className="dsx-stack lxt">
    <AdTasks key={warehouse.revision} revision={warehouse.revision} />
  </div>;
  return <ApiTickets {...props} />;
}

/** 写开关开多久：2 小时 / 今天内 / 一直开着（0 = 不自动关）。 */
type OpTtl = "2h" | "today" | "forever";
const TTL_OPTIONS: { value: OpTtl; label: string }[] = [
  { value: "2h", label: "开 2 小时" }, { value: "today", label: "开到今天 24 点" }, { value: "forever", label: "一直开着" },
];
function ttlMinutes(p: OpTtl): number {
  if (p === "forever") return 0;
  if (p === "today") {
    const end = new Date(); end.setHours(24, 0, 0, 0);
    return Math.max(30, Math.round((end.getTime() - Date.now()) / 60000));
  }
  return 120;
}

function ApiTickets({ focusTicket, onFocusConsumed }: TicketProps) {
  // status / sellers 走板块级 provider —— 这个组件以前自己每 5 秒轮一次
  // /lingxing/status，而外面的 tab 徽标也在轮同一条。合并后两份会叠在一起打
  // 领星的限流接口（约 340ms/次），挤掉真正要用配额的读操作。
  const { status, sellers, reload: reloadLx } = useLingXing();
  const [tickets, setTickets] = useState<any[]>([]);
  const [sel, setSel] = useState<any | null>(null);
  const [filter, setFilter] = useState<string>("");
  const [checked, setChecked] = useState<Record<string, boolean>>({});
  const [runs, setRuns] = useState<any[]>([]);
  const [runId, setRunId] = useState("");
  const [opTypes, setOpTypes] = useState<any[]>([]);
  const [mForm, setMForm] = useState<any>({ op_type: "keyword_bid" });
  const [showManual, setShowManual] = useState(false);
  const [channels, setChannels] = useState<AdOptions>();
  const [receipt, setReceipt] = useState({confirmation:"",note:""});
  const current = useRef(sel);
  current.current = sel;
  useEffect(()=>{ setReceipt({confirmation:"",note:""}); },[sel?.id]);
  useEffect(()=>{
    if (showManual) void adOptions().then(setChannels).catch(()=>setChannels(undefined));
  },[showManual]);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const curMap = useMemo(() => sidCurrencyMap(sellers), [sellers]);
  const curOf = (sid: any): Cur | undefined => curMap[String(sid)];
  const confirm = useConfirm();

  useEffect(() => {
    void load();
    // 只轮工单：status 由 provider 统一刷新。
    const t = setInterval(() => { void refreshTickets(); }, 5000);
    return () => clearInterval(t);
  }, []);
  async function load() {
    try {
      const [t, r, ot] = await Promise.all([
        lx.listTickets(), lx.listAutoRuns(),
        lx.listOpTypes().catch(() => []),
      ]);
      setTickets(t); setRuns(r);
      setOpTypes(ot);
      if (!runId && r[0]) setRunId(r[0].id);
    } catch (e: any) { toast("error", humanErr(e)); }
  }
  // 手工建单的默认店铺跟着 provider 的店铺列表走（它可能比本组件先到）。
  useEffect(() => {
    if (!mForm.sid && sellers[0]) setMForm((f: any) => ({ ...f, sid: sellers[0].sid }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sellers]);
  async function refreshTickets() {
    try {
      const t = await lx.listTickets();
      setTickets(t);
      // keep the open ticket in sync while its review pipeline finishes
      const sel = current.current;
      if (sel && ["reviewing", "executing","reverting","desktop_pending"].includes(sel.status)) {
        const fresh = t.find((x: any) => x.id === sel.id);
        if (fresh && fresh.status !== sel.status) void openTicket(sel.id, true);
      }
    } catch { /* */ }
  }

  /* 从「优化建议」跳转过来时，自动打开刚生成的工单 */
  useEffect(() => {
    if (focusTicket) { void openTicket(focusTicket); onFocusConsumed?.(); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusTicket]);

  async function toggleOperate(on: boolean, ttlMinutes?: number) {
    setBusy(true);
    try {
      await lx.setOperateSwitch(on, ttlMinutes);
      await reloadLx();   // 写开关变了，顶栏那三个芯片也得跟着变
      toast(on ? "warn" : "success", on ? "操作开关已开启（可写态）" : "操作开关已关闭（恢复只读）");
    } catch (e: any) { toast("error", humanErr(e)); } finally { setBusy(false); }
  }
  async function genFromRun() {
    if (!runId) return;
    setBusy(true);
    try { const r = await lx.ticketsFromRun(runId); toast("success", `已生成 ${r.created} 张工单（后台复核中）`); await refreshTickets(); }
    catch (e: any) { toast("error", humanErr(e)); } finally { setBusy(false); }
  }
  async function submitManual() {
    setBusy(true);
    try {
      const r = await lx.createManualTicket(mForm);
      toast("success", `工单 ${r.id} 已进入后台复核`);
      setShowManual(false); await refreshTickets(); setSel(r);
    } catch (e: any) { toast("error", humanErr(e)); } finally { setBusy(false); }
  }
  const mSet = (k: string, v: any) => setMForm((f: any) => ({ ...f, [k]: v }));
  async function report(tid: string, download: boolean) {
    try {
      const url = URL.createObjectURL(await lx.getTicketReport(tid, download));
      if (download) {
        const a = document.createElement("a"); a.href = url; a.download = `lingxing-op-${tid}.html`; a.click();
      } else { window.open(url, "_blank"); }
      setTimeout(() => URL.revokeObjectURL(url), 15000);
    } catch (e: any) { toast("error", humanErr(e)); }
  }
  async function openTicket(id: string, silent = false) {
    try { setSel(await lx.getTicket(id)); }
    catch (e: any) { if (!silent) toast("error", humanErr(e)); }
  }
  async function act(id: string, action: string, body: any = {}, okMsg?: string) {
    setBusy(true);
    try {
      const updated = await lx.ticketAction(id, action, body);
      setSel(updated); await refreshTickets(); await reloadLx();
      if (updated.status==="desktop_pending") okMsg = "电脑已接单，点击提交前仍需确认";
      if (okMsg) toast("success", okMsg);
    } catch (e: any) { toast("error", humanErr(e)); } finally { setBusy(false); }
  }

  const active = !!status?.operate_active;
  const remain = status?.operate_remaining_seconds || 0;
  const noExpiry = !!status?.operate_no_expiry;
  const [ttlPick, setTtlPick] = useState<OpTtl>("2h");
  const shown = filter ? tickets.filter((t) => t.status === filter) : tickets;
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const t of tickets) c[t.status] = (c[t.status] || 0) + 1;
    return c;
  }, [tickets]);

  const statuses = [
    { value: "", label: "全部", count: tickets.length },
    ...Array.from(new Set([...Object.keys(TICKET_STATUS_ZH), ...Object.keys(counts), filter]))
      .filter(k => k && (counts[k] || k === filter))
      .map(k => ({ value: k, label: TICKET_STATUS_ZH[k] || k, count: counts[k] || 0 })),
  ];

  /* 批量确认/驳回：只对 awaiting_human 的选中项 */
  const selectable = shown.filter((t) => t.status === "awaiting_human");
  const chosenIds = selectable.filter((t) => checked[t.id]).map((t) => t.id);
  async function batch(action: "confirm" | "reject") {
    if (!chosenIds.length) return;
    if (action === "confirm") {
      if (!active) { toast("warn", "请先开启操作开关"); return; }
      const lines = selectable.filter((t) => checked[t.id])
        .map((t) => decisionText(t.intent, curOf(t.intent?.sid))).join("\n\n");
      const ok = await confirm({
        title: `批量确认执行 ${chosenIds.length} 张工单`,
        message: `${lines}\n\n任一执行失败时停止后续操作。确定执行？`,
        confirmText: "确认执行", danger: true, icon: "⚠",
      });
      if (!ok) return;
    }
    setBusy(true);
    try {
      const r = await lx.batchTicketAction(action, chosenIds);
      const fails = (r.results || []).filter((x: any) => !x.ok);
      toast(fails.length ? "warn" : "success", `批量${action === "confirm" ? "执行" : "驳回"}：成功 ${r.done}/${r.total}`);
      for (const f of fails) toast("error", `${f.id}：${f.error}`);
      setChecked({}); await refreshTickets(); await reloadLx();
      if (sel) void openTicket(sel.id, true);
    } catch (e: any) { toast("error", humanErr(e)); } finally { setBusy(false); }
  }

  const nameOf = (t: any) => t.intent?.target_name || t.intent?.campaign_name || t.intent?.target_id || t.intent?.campaign_id || t.id;
  const changeOf = (t: any) => t.intent?.keyword_text
    ? `新增「${t.intent.keyword_text}」${matchLabel(t.intent.match_type)}` : fmtChange(t.intent?.change, curOf(t.intent?.sid));
  const storeName = (sid: any) => sellers.find((x) => String(x.sid) === String(sid))?.name || sid;

  return (
    <div className="dsx-stack lxt">
      {status?.circuit_reason && (
        <Notice tone="bad"><b>熔断已触发：</b>{status.circuit_reason}　重新开启操作开关即确认并清除。</Notice>
      )}

      {/* 写操作开关：这一页唯一的「危险」开关，单独一张卡，开着的时候整张卡变成警示色 */}
      <section className={"dsx-card lxt-switch" + (active ? " on" : "")}>
        <div className="lxt-switch-main">
          <span className="lxt-switch-ic"><Icon name={active ? "mode-full" : "mode-readonly"} size={18} /></span>
          <div>
            <div className="lxt-switch-title">写操作开关 · {active ? "已开启，按工单通道执行" : "关闭，只读"}</div>
            <div className="lxt-switch-desc">
              {active
                ? (noExpiry ? "一直开着，直到你手动关闭。" : <>剩余 <b className="dsx-num">{fmtDur(remain)}</b> 后自动关闭。</>)
                : "要执行工单时再打开，可以选开多久。"}
              {!status?.master_enabled && " 注意：数据总开关没开，写操作仍会被拦截。"}
            </div>
          </div>
        </div>
        <ol className="lxt-gates" aria-label="每一笔写操作都要过的关">
          <li><b>1</b>三重独立复核</li>
          <li><b>2</b>确定性护栏</li>
          <li><b>3</b>你人工确认</li>
          <li className="end" title="执行前先抓回滚快照，失败自动熔断"><Icon name="step-ok" size={13} />执行</li>
        </ol>
        <div className="lxt-switch-act">
          {active
            ? <Button onClick={() => toggleOperate(false)} disabled={busy}>关闭</Button>
            : <>
                <Select<OpTtl> value={ttlPick} onChange={setTtlPick} options={TTL_OPTIONS} />
                <Button kind="danger" disabled={busy} onClick={async () => {
                  const ttl = ttlMinutes(ttlPick);
                  const how = ttl === 0 ? "一直开着，直到你手动关闭" : ttlPick === "today" ? "开到今天 24 点" : "开 2 小时后自动关闭";
                  const extra = ttl === 0 ? "\n\n注意：一直开着期间，已授权且达标的数值规则可自动执行。" : "";
                  if (await confirm({ title: "开启操作开关", message: `${how}。已达标的自动规则仍需逐店授权，其他工单都要人确认。确定开启？${extra}`,
                                      confirmText: "开启", danger: true, icon: "⚠" })) toggleOperate(true, ttl);
                }}>开启写操作</Button>
              </>}
        </div>
      </section>

      <div className="ads-toolbar">
        <div className="dsx-toolbar-start lxt-status-filter">
          {statuses.length <= 5 && <Segmented value={filter} onChange={setFilter} options={statuses} />}
          <FieldSelect title="工单状态" value={filter} onChange={setFilter}
            options={statuses.map(s => ({ value: s.value, label: s.label + " · " + s.count }))} />
        </div>
        <div className="dsx-toolbar-end">
          {runs.length > 0 && (
            <>
              <Select<string> icon="assistant" value={runId} onChange={setRunId}
                label={runId ? `AI 分析 ${fmtTs(runs.find((r) => String(r.id) === runId)?.started_at)}` : "选一次 AI 分析"}
                options={runs.map((r) => ({ value: String(r.id), label: fmtTs(r.started_at), sub: r.summary?.slice(0, 30) || r.status }))} />
              <Button onClick={genFromRun} disabled={busy || !runId}>从它生成工单</Button>
            </>
          )}
          <Button kind={showManual ? "secondary" : "primary"} icon={showManual ? "close" : "plus"} onClick={() => setShowManual((v) => !v)}>{showManual ? "收起" : "新建工单"}</Button>
        </div>
      </div>

      {showManual && (() => {
        const op = opTypes.find((o) => o.key === mForm.op_type);
        return (
          <Card title="新建写操作工单" desc="会先核对通道与护栏。手动工单需你确认后执行。"
                actions={<Button kind="primary" onClick={submitManual} disabled={busy || !mForm.sid}>提交进复核</Button>}>
            <div className="lxt-form">
              <label>操作类型
                <Select<string> value={mForm.op_type} onChange={(v) => setMForm({ op_type: v, sid: mForm.sid })}
                  options={opTypes.map((o) => ({ value: o.key, label: o.label }))} /></label>
              <label>店铺
                {sellers.length===0 ? <input className="dsx-input" inputMode="numeric" placeholder="店铺 SID"
                  value={mForm.sid || ""} onChange={e=>mSet("sid",e.target.value.replace(/[^0-9]/g,""))}/> :
                <Select<string> value={String(mForm.sid ?? "")} onChange={(v) => mSet("sid", Number(v))}
                  label={storeName(mForm.sid) || "选择店铺"}
                  options={groupedStoreOptions(sellers, (x) => String(x.sid))} />}</label>
              {(op?.fields || []).map((f: any) => (
                <label key={f.name}>{f.label}{f.required && <span className="lxt-req">*</span>}
                  {f.type === "select"
                    ? <Select<string> value={String(mForm[f.name] ?? "")} onChange={(v) => mSet(f.name, v)}
                        label={optionLabel(mForm[f.name] || "")} options={f.options.map((o: string) => ({ value: o, label: optionLabel(o) }))} />
                    : <input className="dsx-input" value={mForm[f.name] ?? ""} onChange={(e) => mSet(f.name, e.target.value)}
                        inputMode={f.type === "number" ? "decimal" : undefined} placeholder={f.type === "number" ? "数字" : ""} />}
                </label>
              ))}
              {op?.category==="modify" && !mForm.new_state && <>
                <label>接口不可用时
                  <Select<string> value={mForm.node_id || ""} onChange={v=>mSet("node_id",v)}
                    options={[{value:"",label:"不转到电脑"}, ...(channels?.nodes || [])
                      .filter(n=>n.apps.includes("ads_console") && n.types.includes("desk.form"))
                      .map(n=>({value:n.id,label:n.name}))]}/></label>
                {mForm.node_id && <>
                  <label>当前值（电脑将重新核对）<input className="dsx-input" inputMode="decimal"
                    value={mForm.cur_value ?? ""} onChange={e=>mSet("cur_value",e.target.value || null)}/></label>
                  <label>网页店铺名<input className="dsx-input" value={mForm.shop ?? ""} onChange={e=>mSet("shop",e.target.value)}/></label>
                  <label>站点<Select<string> value={mForm.site || ""} onChange={v=>mSet("site",v)}
                    options={[{value:"",label:"请选择"}, ...(channels?.sites || []).map(x=>({value:x,label:x}))]}/></label>
                </>}
              </>}
              <label className="wide">依据 / 理由
                <input className="dsx-input" value={mForm.rationale ?? ""} onChange={(e) => mSet("rationale", e.target.value)} placeholder="为什么这么做（复核会读）" /></label>
            </div>
            <div className="lxt-form-hint">
              {op?.category === "add"
                ? "通过广告 API 新增的词可按回执暂停。领星通道只支持归档新增的否定词。"
                : "优先走广告 API，领星次之。电脑只可调整单个竞价或预算，核对原值后填表，提交前还需你确认。"}
            </div>
          </Card>
        );
      })()}

      <div className="lxt-split">
        <Card flush title={filter ? TICKET_STATUS_ZH[filter] || filter : "工单"} desc={`${shown.length} 张`}
              actions={selectable.length > 0 && (
                <label className="lxo-check">
                  <input type="checkbox" checked={chosenIds.length === selectable.length && selectable.length > 0}
                    onChange={(e) => { const n: Record<string, boolean> = {}; if (e.target.checked) selectable.forEach((t) => { n[t.id] = true; }); setChecked(n); }} />
                  全选待确认
                </label>
              )}>
          {chosenIds.length > 0 && (
            <div className="lxt-batch">
              <span>已选 <b className="dsx-num">{chosenIds.length}</b> 张</span>
              <Button size="sm" kind="danger" onClick={() => batch("confirm")} disabled={busy || !active}
                      title={active ? "" : "先开启写操作开关"}>确认执行</Button>
              <Button size="sm" onClick={() => batch("reject")} disabled={busy}>驳回</Button>
            </div>
          )}
          {shown.length === 0 ? <EmptyState compact icon="todo" title={filter ? "这个状态下没有工单" : "还没有工单"} desc={filter ? undefined : "在「广告 → 优化建议」里勾选建议生成，或者点右上角新建。"} /> : (
            <ul className="lxt-list">
              {shown.map((t) => (
                <li key={t.id} className={sel?.id === t.id ? "on" : ""}>
                  <span className="lxt-list-check">
                    {t.status === "awaiting_human" && (
                      <input type="checkbox" checked={!!checked[t.id]} onClick={(e) => e.stopPropagation()}
                        onChange={(e) => setChecked((c) => ({ ...c, [t.id]: e.target.checked }))} />
                    )}
                  </span>
                  <button className="lxt-list-main" onClick={() => openTicket(t.id)}>
                    <span className="lxt-list-top">
                      <span className="lxt-list-name">{nameOf(t)}</span>
                      <TicketStatus s={t.status} />
                    </span>
                    <span className="lxt-list-sub">{t.intent?.op_label ? `${t.intent.op_label} · ` : ""}{changeOf(t)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <section className="dsx-card lxt-detail">
          {!sel ? <EmptyState icon="todo" title="选一张工单" desc="左边点一张，看它的改动、护栏和三重复核结论。" /> : (
            <div className="dsx-enter" key={sel.id}>
              <div className="lxt-d-hd">
                <div className="lxt-d-title">
                  <h2>{nameOf(sel)}</h2>
                  <div className="lxt-d-meta">
                    <TicketStatus s={sel.status} />
                    {sel.intent?.op_label && <Pill tone="info">{sel.intent.op_label}</Pill>}
                    <span className="lxt-d-store"><Icon name="store" size={13} />{storeName(sel.intent?.sid)}</span>
                    <span className="lxt-d-id dsx-num">#{sel.id}</span>
                  </div>
                </div>
              </div>

              <div className="lxt-d-body">
                {sel.intent?.delivery && <div className="lxt-change">
                  <strong>执行通道 · {sel.intent.delivery.label}</strong>
                  {sel.intent.delivery.skipped.map((v:{channel:string;reason:string})=><div key={v.channel}>{v.channel} · {v.reason}</div>)}
                  {sel.intent.reservation && <div>本次占用自动额度 {sel.intent.reservation.impact/100}</div>}
                  {sel.result?.task_id && <Link to={"/hub-settings?desk="+encodeURIComponent(sel.result.task_id)+"#desk"}>查看电脑回放与提交确认</Link>}
                  {sel.result?.note && <div>核对记录 · {sel.result.note}</div>}
                </div>}
                {sel.status==="uncertain" && <div className="lxt-form">
                  <label>输入工单号 {sel.id}<input className="dsx-input" value={receipt.confirmation}
                    onChange={e=>setReceipt({...receipt,confirmation:e.target.value})}/></label>
                  <label>平台核对说明<input className="dsx-input" value={receipt.note}
                    onChange={e=>setReceipt({...receipt,note:e.target.value})}/></label>
                  <Button disabled={busy || receipt.confirmation!==sel.id || !receipt.note.trim()}
                    onClick={()=>act(sel.id,"reconcile",receipt,"核对已登记")}>登记核对结果</Button>
                </div>}
                {sel.status === "reviewing" ? (
                  <Notice tone="warn" icon="schedule"><span className="lx-spin-dot" />三重复核在后台进行中，完成后这里自动刷新。</Notice>
                ) : (
                  <div className="lxt-change">
                    {sel.intent?.keyword_text ? (
                      <>
                        <div className="lxt-change-row">
                          <span>{isNegativeMatch(sel.intent.match_type) ? "否定" : "新增"}</span>
                          <span className="lxt-kw">
                            <b>「{sel.intent.keyword_text}」</b>
                            {sel.intent.match_type && (
                              <span className={"lxt-mt " + (isNegativeMatch(sel.intent.match_type) ? "neg" : "pos")}>{matchLabel(sel.intent.match_type)}</span>
                            )}
                          </span>
                        </div>
                        <div className="lxt-change-row"><span>位置</span><span className="lxt-where dsx-num">活动 {sel.intent.campaign_id}{sel.intent.ad_group_id ? ` / 组 ${sel.intent.ad_group_id}` : ""}</span></div>
                        {sel.intent.bid != null && <div className="lxt-change-row"><span>竞价</span><b className="lxt-to dsx-num">{fmtBudget(sel.intent.bid, curOf(sel.intent.sid))}</b></div>}
                      </>
                    ) : (
                      // 每个改了的字段一行：「预算 $30 → $25.5（−15%）」。以前是把「改前全部状态」和
                      // 「改后」两串字拼在一起，读出来是「开启 · 预算 $30 → 预算 → $25.5」。
                      changeRows(sel.intent?.before, sel.intent?.change, curOf(sel.intent?.sid)).map((r) => (
                        <div className="lxt-change-row" key={r.label}>
                          <span>{r.label}</span>
                          <span className="lxt-fromto dsx-num">
                            <span className="lxt-from">{r.from}</span> <span className="lxo-arrow">→</span> <b className="lxt-to">{r.to}</b>
                            {r.pct != null && <span className={"lxt-pct " + (r.pct < 0 ? "down" : "up")}>{r.pct > 0 ? "+" : "−"}{Math.abs(r.pct).toFixed(0)}%</span>}
                          </span>
                        </div>
                      ))
                    )}
                    {sel.intent?.launch_budget != null && <div className="lxt-change-row lxt-start-budget">
                      <span>起步日预算</span><b className="lxt-to dsx-num">{campaignBudget(sel.intent,sel.intent.launch_budget,curOf(sel.intent.sid))}</b>
                    </div>}
                    {sel.intent?.op_type==="campaign_budget" && sel.intent?.change?.state==="enabled" &&
                      <div className="lxt-change-row"><span>复核时日预算</span>
                        <b className="lxt-to dsx-num">{campaignBudget(sel.intent,sel.intent.before?.daily_budget,curOf(sel.intent.sid))}</b>
                      </div>}
                    <div className="lxt-change-row"><span>依据</span><span className="lxt-why">{sel.intent?.rationale || "—"}</span></div>
                  </div>
                )}

                {sel.guardrail && (
                  <div className="lxt-block">
                    {(() => {
                      const checks: any[] = sel.guardrail?.checks || [];
                      const bad = checks.filter((c) => !c.ok).length;
                      return (
                        <div className="lxt-block-hd">确定性护栏
                          <Pill tone={bad ? "bad" : "good"}>{bad ? `${bad} 项没过` : `${checks.length} 项全过`}</Pill>
                        </div>
                      );
                    })()}
                    <ul className="lxt-checks">
                      {(sel.guardrail?.checks || []).map((c: any, i: number) => (
                        <li key={i} className={c.ok ? "ok" : "no"} title={c.name}>
                          <Icon name={c.ok ? "step-ok" : "step-err"} size={15} />
                          <span>{checkLabel(c.name)}</span>
                          {c.detail && <small>{c.detail}</small>}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {sel.reviews && (
                  <div className="lxt-block">
                    <div className="lxt-block-hd">三重复核 <Pill tone={sel.reviews?.approved ? "good" : "bad"}>{sel.reviews?.approved ? "全部通过" : "未通过"}</Pill></div>
                    <div className="lxt-reviews">
                      {(sel.reviews?.reviews || []).map((r: any, i: number) => (
                        <div key={i} className={"lxt-review " + (r.approve ? "ok" : "no")}>
                          <div className="lxt-review-hd">
                            <b>{r.reviewer}</b>
                            <Pill tone={r.approve ? "good" : "bad"}>{r.approve ? "批准" : "否决"}</Pill>
                          </div>
                          <div className="lxt-review-meta">
                            {r.provider && <span>{r.provider === "none" ? "不可用" : r.provider === "fallback" ? "IvyeaAgent" : agentLabel(r.provider)}</span>}
                            <span>风险 <b className={"dsx-num lxt-risk is-" + riskTone(r.risk_score)}>{Math.round((r.risk_score ?? 1) * 100)}%</b></span>
                          </div>
                          {r.reasons && <div className="lxt-review-why">{r.reasons}</div>}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {sel.result?.dry_run && (
                  <div className="lxt-block">
                    <div className="lxt-block-hd">预览：将发送的请求</div>
                    <pre className="lxt-pre">{JSON.stringify(sel.result.body, null, 1)}</pre>
                  </div>
                )}
                {sel.error && <Notice tone="bad">出错：{sel.error}</Notice>}
              </div>

              <div className="lxt-d-foot">
                <div className="lxt-d-foot-start">
                  <Button size="sm" kind="ghost" icon="preview" onClick={() => report(sel.id, false)}>预览报告</Button>
                  <Button size="sm" kind="ghost" icon="download" onClick={() => report(sel.id, true)}>下载报告</Button>
                </div>
                <div className="lxt-d-foot-end">
                  {sel.status === "awaiting_human" && <>
                    {!active && <span className="lxt-need">要先开启写操作开关</span>}
                    <Button onClick={() => act(sel.id, "reject", {}, "已驳回")} disabled={busy}>驳回</Button>
                    <Button onClick={() => act(sel.id, "confirm", { dry_run: true })} disabled={busy}>预览请求</Button>
                    <Button kind="primary" onClick={async () => { if (await confirm({ title: "确认执行写操作", message: decisionText(sel.intent,curOf(sel.intent?.sid)), confirmText: "确认执行", danger: true, icon: "⚠" })) act(sel.id, "confirm", { dry_run: false }, "已执行"); }} disabled={busy || !active}>确认执行</Button>
                  </>}
                  {sel.status === "executed" && <Button kind="danger" onClick={async () => { if (await confirm({ title: "回滚操作", message: undoText(sel,curOf(sel.intent?.sid)), confirmText: "回滚", danger: true, icon: "⚠" })) act(sel.id, "rollback", {}, "已回滚"); }} disabled={busy || !active}>回滚</Button>}
                </div>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

function numField(o: any): [string, any] {
  if (o?.daily_budget != null) return ["预算", o.daily_budget];
  if (o?.bid != null) return ["竞价", o.bid];
  if (o?.defaultBid != null) return ["默认竞价", o.defaultBid];
  return ["", null];
}
function campaignBudget(intent:any, value:unknown, cur?:Cur) {
  if (value==null) return "尚未核实";
  return intent.launch_currency ? intent.launch_currency+" "+fmtBudget(value) : fmtBudget(value,cur);
}

function decisionText(intent:any, cur?:Cur) {
  const target = intent.target_id || intent.campaign_id || "";
  const lines = [
    "SID "+intent.sid+" · "+(intent.delivery?.label || "未指定通道"),
    [intent.target_name, target].filter(Boolean).join(" · "),
  ];
  if (intent.keyword_text) {
    lines.push([intent.op_label, "「"+intent.keyword_text+"」", matchLabel(intent.match_type),
      intent.ad_group_id && "广告组 "+intent.ad_group_id, intent.bid!=null && "竞价 "+fmtBudget(intent.bid,cur)].filter(Boolean).join(" · "));
  } else if (intent.op_type==="campaign_budget" && intent.change?.state==="enabled") {
    const amount = intent.change.daily_budget ?? intent.before?.daily_budget;
    lines.push("启用活动 · 日预算 "+campaignBudget(intent,amount,cur), "启用后可能立即产生广告花费。");
  } else {
    lines.push(fmtChange(intent.change,cur));
  }
  return lines.join("\n");
}

function undoText(ticket:any, cur?:Cur) {
  const i=ticket.intent;
  if (i?.op_type==="campaign_budget" && i.change?.state==="paused" && ticket.snapshot?.state==="enabled") {
    return decisionText({...i,change:ticket.snapshot},cur);
  }
  return "回滚到执行前的快照状态？";
}

function fmtChange(c: any, cur?: Cur) {
  if (!c) return "—";
  const a = []; const [lbl, v] = numField(c);
  if (v != null) a.push(`${lbl} → ${fmtBudget(v, cur)}`);
  if (c.state) a.push(`状态 → ${c.state === "paused" ? "暂停" : c.state === "enabled" ? "开启" : c.state}`);
  return a.join(" / ") || "—";
}
/** 改动拆成一行一个字段：标签 / 原值 / 新值 / 涨跌幅。 */
function changeRows(before: any, change: any, cur?: Cur): { label: string; from: string; to: string; pct: number | null }[] {
  if (!change) return [{ label: "改动", from: "—", to: "—", pct: null }];
  const rows: { label: string; from: string; to: string; pct: number | null }[] = [];
  const [lbl, v] = numField(change);
  if (v != null) {
    const [, old] = numField(before || {});
    const o = old != null ? Number(old) : NaN, n = Number(v);
    rows.push({ label: lbl, from: old != null ? fmtBudget(old, cur) : "—", to: fmtBudget(v, cur),
                pct: Number.isFinite(o) && o > 0 && Number.isFinite(n) ? (n - o) / o * 100 : null });
  }
  if (change.state) {
    const st = (x: any) => (x === "paused" ? "暂停" : x === "enabled" ? "开启" : x || "—");
    rows.push({ label: "状态", from: st(before?.state), to: st(change.state), pct: null });
  }
  return rows.length ? rows : [{ label: "改动", from: "—", to: "—", pct: null }];
}
