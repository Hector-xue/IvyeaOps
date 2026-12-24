import { useEffect, useState } from "react";
import * as lx from "../../api/lingxing";
import { getSettings, patchSettings, type HubSettings } from "../../api/settings";
import SheetSelect from "../../components/SheetSelect";
import LingXingHelp from "./LingXingHelp";
import { errText } from "../../lib/errText";
import { fetchCockpitStatus, syncNow, type CockpitStatus } from "../../api/cockpit";
// 按钮用板块共享的那一个 —— 这里本来另抄了一份实心亮绿的 primary，并进驾驶舱之后
// 它和旁边的 .cp-btn 并排出现，看着就是两个界面拼在一起。
import { Btn } from "./lingxingUi";

const inputStyle: React.CSSProperties = {
  background: "var(--bg1)", border: "1px solid var(--b)", borderRadius: 3,
  padding: "6px 8px", fontSize: "var(--fs-11)", color: "var(--t)", outline: "none", fontFamily: "inherit", boxSizing: "border-box",
};
const CIRCLED = "①②③④⑤⑥⑦⑧⑨";
/** 配置的一步：编号圆点 + 标题 + 括号里的补充说明拆成副标题。 */
function Card({ title, children }: any) {
  const t = String(title);
  const n = CIRCLED.indexOf(t[0]);
  const rest = n >= 0 ? t.slice(1).trim() : t;
  const m = rest.match(/^(.*?)（(.*)）$/);
  return (
    <section className="dsx-card lxc-card">
      <div className="lxc-hd">
        {n >= 0 && <span className="lxc-n dsx-num">{n + 1}</span>}
        <div>
          <h3>{m ? m[1] : rest}</h3>
          {m && <p>{m[2]}</p>}
        </div>
      </div>
      <div className="lxc-bd">{children}</div>
    </section>
  );
}
function Field({ label, children }: any) {
  return <div style={{ display: "grid", gap: 3, fontSize: "var(--fs-10)", color: "var(--t3)" }}><span>{label}</span>{children}</div>;
}

/**
 * @param embedded 嵌在连接中心「领星」卡里时为 true：AppID / AppSecret 和「测试连接」已经在
 *   卡片上方的连接表单里了，这里只留接口地址、MCP key 和后面那些高级设置 —— 同一组凭据
 *   两处各一个输入框，改了一处另一处还显示旧值，是最容易让人以为没保存上的情形。
 */
/** 老配置里的复核人名 → 现在的 id：几个下线的槽意思都是「主脑」= 跟随全局；ivyea-agent 是 IvyeaAgent。 */
function reviewerId(raw: string): string {
  const x = String(raw || "").trim();
  if (["assistant", "deepseek", "apimart", ""].includes(x)) return "global";
  return x === "ivyea-agent" ? "ivyea" : x;
}

export default function LingXingConfig({ embedded = false }: { embedded?: boolean } = {}) {
  const [st, setStatus] = useState<any>(null);
  const [s, setS] = useState<Record<string, any>>({});      // non-secret settings
  const [secrets, setSecrets] = useState<string[]>([]);
  const [host, setHost] = useState(""); const [appid, setAppid] = useState("");
  const [secret, setSecret] = useState(""); const [mcp, setMcp] = useState("");
  const [probe, setProbe] = useState<any>(null);
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  const [avail, setAvail] = useState<any[]>([]); const [personas, setPersonas] = useState<string[]>([]);
  const [provs, setProvs] = useState<string[]>(["global", "global", "global"]);
  const [analysisProv, setAnalysisProv] = useState("global");
  const [models, setModels] = useState<any[]>([]); const [cm, setCm] = useState<any>({});
  const [rules, setRules] = useState(""); const [rulesDefault, setRulesDefault] = useState("");
  const [showHelp, setShowHelp] = useState(false);
  // 驾驶舱预热的运行状态（上次什么时候跑的、拿到多少、错在哪）。取不到不算错：
  // 它只影响这张卡片的说明文字，不该把整个配置页拖红。
  const [cockpit, setCockpit] = useState<CockpitStatus | null>(null);
  const [syncing, setSyncing] = useState(false);

  useEffect(() => { void load(); }, []);
  async function load() {
    try {
      const [stat, set, rp] = await Promise.all([lx.getStatus(), getSettings(), lx.getReviewProviders()]);
      setStatus(stat); setSecrets(set.secret_keys || []);
      const cfg = set.settings || {}; setS(cfg);
      setHost(cfg.lingxing_openapi_host || ""); setAppid(cfg.lingxing_openapi_appid || "");
      setAvail(rp.available || []); setPersonas(rp.personas || []);
      setProvs(String(rp.review_providers || "global,global,global").split(",").map(reviewerId));
      setAnalysisProv(reviewerId(rp.analysis_provider || "global"));
      try { setModels(JSON.parse(cfg.lingxing_custom_models || "[]")); } catch { setModels([]); }
      setRules(rp.rules_doc || ""); setRulesDefault(rp.rules_doc_default || "");
    } catch (e: any) { setMsg(humanErr(e)); }
    // 旁路：不进上面的 Promise.all，预热状态取不到不该把整个配置页判成加载失败。
    void loadCockpit();
  }
  async function loadCockpit() {
    try { setCockpit(await fetchCockpitStatus()); } catch { setCockpit(null); }
  }
  async function runSync() {
    setSyncing(true); setMsg("");
    try {
      const r = await syncNow();
      setMsg(r.ok ? `预热完成，用时 ${r.seconds}s` : `预热失败：${r.error || "未知错误"}`);
    } catch (e: any) { setMsg(humanErr(e)); }
    finally { setSyncing(false); await loadCockpit(); }
  }
  async function saveProvs(next: string[]) { setProvs(next); await patch({ lingxing_review_providers: next.join(",") }, "复核模型已保存"); }
  async function saveModels(next: any[]) { setModels(next); await patch({ lingxing_custom_models: JSON.stringify(next) }, "自定义模型已保存"); }
  async function patch(updates: Partial<HubSettings>, okMsg = "已保存") {
    setBusy(true); setMsg("");
    try { await patchSettings(updates); setMsg(okMsg); await load(); }
    catch (e: any) { setMsg(humanErr(e)); } finally { setBusy(false); }
  }
  async function saveCreds() {
    const u: Partial<HubSettings> = { lingxing_openapi_host: host, lingxing_openapi_appid: appid };
    if (secret) u.lingxing_openapi_secret = secret;
    if (mcp) u.lingxing_mcp_key = mcp;
    // 密钥不回显，保存后清空输入框；提示里要说明这不是没存上
    const what = [secret && "AppSecret", mcp && "MCP key"].filter(Boolean).join(" 与 ");
    await patch(u, what ? `凭证已保存（${what} 已加密存库，输入框按惯例清空）` : "凭证已保存");
    setSecret(""); setMcp("");
  }
  async function test() {
    setBusy(true); setMsg(""); setProbe(null);
    try { setProbe(await lx.probe()); setMsg("测试完成"); }
    catch (e: any) { setMsg(humanErr(e)); } finally { setBusy(false); }
  }
  const setN = (k: string, v: any) => setS((o) => ({ ...o, [k]: v }));

  return (
    <div className={"lxc" + (embedded ? " lxc-embedded" : "")}>
      {!embedded && <div className="dsx-notice neutral lxc-intro">
        <span className="lxc-intro-text">三步接上：填 OpenAPI 凭证 → 测试连接 → 打开总开关。之后「广告看板 / 优化建议 / 数据浏览」就有数；写操作另有独立的「操作开关」和三重复核。</span>
        <Btn onClick={() => setShowHelp((v) => !v)}>{showHelp ? "收起帮助" : "帮助文档"}</Btn>
      </div>}

      {showHelp && <div className="dsx-enter lxc-help"><LingXingHelp /></div>}

      {/* ① credentials */}
      <Card title={embedded ? "接口地址与 MCP（一般不用改）" : "① 领星 OpenAPI 凭证（领星 ERP → 开放接口）"}>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "flex-end" }}>
          <Field label="API 域名"><input value={host} onChange={(e) => setHost(e.target.value)} style={{ ...inputStyle, width: 280 }} placeholder="https://openapi.lingxing.com" /></Field>
          {!embedded && <Field label="AppID"><input value={appid} onChange={(e) => setAppid(e.target.value)} style={{ ...inputStyle, width: 200 }} /></Field>}
          {!embedded && <Field label={`AppSecret ${s.lingxing_openapi_secret ? "（已配置，留空不改）" : "（未配置）"}`}>
            <input type="password" value={secret} onChange={(e) => setSecret(e.target.value)} style={{ ...inputStyle, width: 220 }} placeholder={s.lingxing_openapi_secret ? "••••••••" : "填入"} /></Field>}
          {/* 与 AppSecret 同一套措辞：密钥保存后输入框会清空、只留"已配置"，
              不写清"留空不改"的话，看起来像是保存失败又把已有的值弄丢了。 */}
          <Field label={`MCP key（可选）${s.lingxing_mcp_key ? "（已配置，留空不改）" : "（未配置）"}`}>
            <input type="password" value={mcp} onChange={(e) => setMcp(e.target.value)} style={{ ...inputStyle, width: 200 }} placeholder={s.lingxing_mcp_key ? "••••••••（已保存）" : "可不填"} /></Field>
          <Btn primary onClick={saveCreds} disabled={busy}>保存凭证</Btn>
        </div>
      </Card>

      {/* ② test —— 嵌在连接卡里时由卡片的「连接 / 重新检查」代替 */}
      {!embedded && <Card title="② 测试连接">
        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          <Btn onClick={test} disabled={busy}>测试连接（probe）</Btn>
          {probe?.openapi && <span style={{ fontSize: "var(--fs-11)", color: probe.openapi.ok ? "var(--acc)" : "var(--red)" }}>
            OpenAPI：{probe.openapi.ok ? `✓ 已连通，店铺 ${probe.openapi.probe_seller_count ?? "?"} 个` : `✗ ${probe.openapi.error}`}</span>}
          {probe?.mcp && <span style={{ fontSize: "var(--fs-11)", color: "var(--t3)" }}>MCP：{probe.mcp.ok === false ? "未连通" : `工具 ${probe.mcp.tool_count ?? "?"} 个`}</span>}
        </div>
      </Card>}

      {/* ③ switches */}
      <Card title="③ 总开关">
        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          <span style={{ fontSize: "var(--fs-12)", color: st?.master_enabled ? "var(--acc)" : "var(--t3)" }}>数据总开关：{st?.master_enabled ? "已启用" : "关闭"}</span>
          {st?.master_enabled
            ? <Btn onClick={() => patch({ lingxing_enabled: false }, "已关闭")} disabled={busy}>关闭</Btn>
            : <Btn primary onClick={() => patch({ lingxing_enabled: true }, "已启用")} disabled={busy}>启用数据（只读）</Btn>}
          <span style={{ fontSize: "var(--fs-10)", color: "var(--t3)" }}>写操作的「操作开关」在「工单」tab，默认关、带自动失效。</span>
        </div>

        {/* 执行档位。**它决定 Agent 能不能自己动手**，所以放在总开关旁边而不是埋进高级项。
            原来这个设置（lingxing_operate_require_human）只在状态接口里显示、从来没被
            执行过 —— 一个写着"需要人工确认"却不生效的开关，比没有更危险。现在它是真的。 */}
        <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--b)",
                      display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          <span style={{ fontSize: "var(--fs-11)", color: "var(--t2)" }}>Agent 执行档位</span>
          <SheetSelect
            value={s.lingxing_operate_require_human === false ? "auto" : "confirm"}
            onChange={(v) => patch(
              { lingxing_operate_require_human: v === "confirm" },
              v === "confirm" ? "已切到逐项确认" : "已切到自主执行"
            )}
            title="Agent 执行档位"
            style={{ ...inputStyle, width: 200 }}
            options={[
              { value: "confirm", label: "逐项确认（推荐）", sub: "Agent 只建工单，人点了才执行" },
              { value: "auto", label: "自主执行", sub: "只执行本店已授权且达标的数值规则" },
            ]}
          />
          <span style={{ fontSize: "var(--fs-10)", color: s.lingxing_operate_require_human === false ? "var(--amber)" : "var(--t3)" }}>
            {s.lingxing_operate_require_human === false
              ? "需在「广告 → 起步与规则」逐店授权，连续对账 14 天且复盘达标后才会自动执行。其他工单仍要人确认。"
              : "当前：在任务台让它改广告，它会建一张工单等你确认。"}
          </span>
        </div>

        {/* 快车道。**必须紧挨执行档位**：它的三条硬约束之一就是"只在逐项确认档生效"，
            分到别的卡片去讲，用户读到这句话还得跨卡片找档位在哪。
            后端（lingxing_operate.fast_lane_decision）一直在读这两个键，以前只是
            没有任何界面能打开它 —— 而 USAGE.md 还写着入口在"系统配置"。 */}
        <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--b)" }}>
          <div style={{ display: "flex", gap: 10, alignItems: "flex-end", flexWrap: "wrap" }}>
            <span style={{ fontSize: "var(--fs-11)", color: "var(--t2)", paddingBottom: 6 }}>小幅止血快车道</span>
            <SheetSelect
              value={s.lingxing_fast_lane_enabled ? "on" : "off"}
              onChange={(v) => patch({ lingxing_fast_lane_enabled: v === "on" },
                v === "on" ? "快车道已开启" : "快车道已关闭")}
              title="小幅止血快车道"
              style={{ ...inputStyle, width: 200 }}
              options={[
                { value: "off", label: "关闭（默认）", sub: "所有调整都等三重复核" },
                { value: "on", label: "开启", sub: "小幅止血跳过 AI 复核，直接等你确认" },
              ]}
            />
            <Field label="幅度上限%">
              <input value={s.lingxing_fast_lane_max_pct ?? ""} onChange={(e) => setN("lingxing_fast_lane_max_pct", e.target.value)}
                style={{ ...inputStyle, width: 80 }} />
            </Field>
            <Btn onClick={() => patch({ lingxing_fast_lane_max_pct: Number(s.lingxing_fast_lane_max_pct) || 15 }, "幅度上限已保存")} disabled={busy}>保存上限</Btn>
          </div>
          <div style={{ fontSize: "var(--fs-10)", color: "var(--t3)", marginTop: 6, lineHeight: 1.6 }}>
            开启后，<b>只有同时满足三条</b>的调整才免 AI 复核：① 方向是止血（数值只能调小、状态只能转暂停）；
            ② 幅度 ≤ 上限；③ 当前是「逐项确认」档。提预算 / 加 bid / 启用 / 大幅调整<b>永远</b>走全复核。
            省掉的只有那十几秒的复核 —— 确定性护栏、人工确认、回滚快照一道没少。
          </div>
        </div>
      </Card>

      {/* ④ 驾驶舱预热 */}
      <Card title="④ 驾驶舱预热（广告看板 / 促销日历打开就有数）">
        <div style={{ display: "flex", gap: 10, alignItems: "flex-end", flexWrap: "wrap" }}>
          <SheetSelect
            value={s.cockpit_sync_enabled ? "on" : "off"}
            onChange={(v) => patch({ cockpit_sync_enabled: v === "on" },
              v === "on" ? "预热已开启" : "预热已关闭")}
            title="后台预热"
            style={{ ...inputStyle, width: 180 }}
            options={[
              { value: "off", label: "关闭（默认）", sub: "页面每次现拉，较慢" },
              { value: "on", label: "开启", sub: "后台周期取数，页面读缓存" },
            ]}
          />
          <Field label="间隔(分钟)">
            <input value={s.cockpit_sync_minutes ?? ""} onChange={(e) => setN("cockpit_sync_minutes", e.target.value)} style={{ ...inputStyle, width: 90 }} /></Field>
          <Field label="预热天数">
            <input value={s.cockpit_sync_days ?? ""} onChange={(e) => setN("cockpit_sync_days", e.target.value)} style={{ ...inputStyle, width: 90 }} /></Field>
          <Btn primary onClick={() => patch({
            cockpit_sync_minutes: Math.max(5, Number(s.cockpit_sync_minutes) || 30),
            cockpit_sync_days: Number(s.cockpit_sync_days) || 7,
          }, "预热参数已保存")} disabled={busy}>保存</Btn>
          <Btn onClick={runSync} disabled={syncing || !st?.master_enabled}>
            {syncing ? "预热中…（首次可能几分钟）" : "立即预热一次"}</Btn>
        </div>
        <div style={{ fontSize: "var(--fs-10)", color: "var(--t3)", marginTop: 6, lineHeight: 1.6 }}>
          广告报表要向领星逐店逐天取，且接口限流（约 340ms/次）—— 实测 9 个店 × 1 天冷启动约 25 秒，
          7 天窗口是分钟级。开启预热后由后台提前取好，页面永远读缓存。
          <b>默认关</b>：预热会持续消耗领星接口配额，装上不动它就什么都不会发生。
          {cockpit && (
            <>
              <br />
              上次预热：{cockpit.sync.last_finished_at
                ? `${new Date(cockpit.sync.last_finished_at).toLocaleString("zh-CN")}（${cockpit.sync.age_minutes ?? "?"} 分钟前）`
                : "从未跑过"}
              {cockpit.sync.running && " · 正在跑"}
              {cockpit.sync.last_result && !cockpit.sync.last_result.ok && (
                <span style={{ color: "var(--amber)" }}> · 上次失败：{cockpit.sync.last_result.error}</span>
              )}
            </>
          )}
        </div>
      </Card>

      {/* ④ optimization params */}
      <Card title="⑤ 优化参数（保守默认；目标 ACOS 自动按毛利推）">
        <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "flex-end" }}>
          {([
            ["lingxing_target_acos_factor", "目标ACOS系数(×毛利)", 90],
            ["lingxing_max_change_pct", "单步幅度上限%", 90],
            ["lingxing_bid_step_pct", "bid步长%", 80],
            ["lingxing_neg_min_clicks", "否词最小点击", 90],
            ["lingxing_cooldown_days", "冷却天数", 80],
            ["lingxing_opt_window_days", "分析窗口天", 90],
          ] as const).map(([k, lbl, w]) => (
            <Field key={k} label={lbl}><input value={s[k] ?? ""} onChange={(e) => setN(k, e.target.value)} style={{ ...inputStyle, width: w }} /></Field>
          ))}
          <Field label="写白名单店铺SID(逗号)"><input value={s.lingxing_scope_stores ?? ""} onChange={(e) => setN("lingxing_scope_stores", e.target.value)} style={{ ...inputStyle, width: 180 }} placeholder="空=禁止所有写" /></Field>
          <Btn primary onClick={() => patch({
            lingxing_target_acos_factor: Number(s.lingxing_target_acos_factor),
            lingxing_max_change_pct: Number(s.lingxing_max_change_pct), lingxing_bid_step_pct: Number(s.lingxing_bid_step_pct),
            lingxing_neg_min_clicks: Number(s.lingxing_neg_min_clicks), lingxing_cooldown_days: Number(s.lingxing_cooldown_days),
            lingxing_opt_window_days: Number(s.lingxing_opt_window_days), lingxing_scope_stores: s.lingxing_scope_stores || "",
          }, "参数已保存")} disabled={busy}>保存参数</Btn>
        </div>
        <div style={{ fontSize: "var(--fs-10)", color: "var(--t3)", marginTop: 6 }}>白名单为空时，任何写操作都会被护栏拦截（fail-closed）；只放你确认要自动优化的店铺。</div>
      </Card>

      {/* ⑤ review models */}
      <Card title="⑥ 复核模型（三重复核每位可用不同模型/智能体）">
        <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
          {personas.map((pn, i) => (
            <Field key={i} label={`复核${i + 1}：${pn}`}>
              <SheetSelect value={provs[i] || "global"} onChange={(v) => { const n = [...provs]; n[i] = v; void saveProvs(n); }} title="选择模型" style={{ ...inputStyle, minWidth: 170 }}
                options={avail.map((a) => ({ value: a.id, label: a.label + (a.ok ? "" : "（未配置/未装）"), disabled: !a.ok }))} />
            </Field>
          ))}
          <Field label="自动化建议·分析模型">
            <SheetSelect value={analysisProv} onChange={(v) => { setAnalysisProv(v); void patch({ lingxing_analysis_provider: v }, "分析模型已保存"); }} title="分析模型" style={{ ...inputStyle, minWidth: 170 }}
              options={avail.map((a) => ({ value: a.id, label: a.label + (a.ok ? "" : "（未配置/未装）"), disabled: !a.ok }))} />
          </Field>
        </div>
        <div style={{ fontSize: "var(--fs-10)", color: "var(--t3)", marginTop: 6 }}>
          三位复核默认都跟随全局智能体（系统配置 → 智能体）；要做真异构复核，给「魔鬼代言人」换成本机装好的另一家智能体，或下方自定义的模型。
          某位的模型连不上时，那一位按<b>不通过</b>处理，不会换别的模型顶替。「分析模型」是自动化建议用的（优化引擎是纯规则，不用模型）。
        </div>

        <div style={{ marginTop: 10, paddingTop: 10, borderTop: "1px solid var(--b)" }}>
          <div style={{ fontSize: "var(--fs-11)", color: "var(--t3)", marginBottom: 6 }}>自定义模型（OpenAI 兼容）</div>
          {models.map((m, i) => (
            <div key={i} style={{ display: "flex", gap: 8, alignItems: "center", fontSize: "var(--fs-11)", marginBottom: 4 }}>
              <b>{m.label || m.id}</b><span style={{ color: "var(--t3)" }}>{m.model} @ {m.base_url}</span>
              <span style={{ color: "var(--t3)" }}>引用名 custom:{m.id}</span>
              <Btn onClick={() => saveModels(models.filter((_, j) => j !== i))}>删除</Btn>
            </div>
          ))}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "flex-end", marginTop: 6 }}>
            <Field label="id"><input value={cm.id || ""} onChange={(e) => setCm({ ...cm, id: e.target.value })} style={{ ...inputStyle, width: 80 }} /></Field>
            <Field label="名称"><input value={cm.label || ""} onChange={(e) => setCm({ ...cm, label: e.target.value })} style={{ ...inputStyle, width: 110 }} /></Field>
            <Field label="base_url"><input value={cm.base_url || ""} onChange={(e) => setCm({ ...cm, base_url: e.target.value })} style={{ ...inputStyle, width: 220 }} placeholder="https://openrouter.ai/api/v1" /></Field>
            <Field label="model"><input value={cm.model || ""} onChange={(e) => setCm({ ...cm, model: e.target.value })} style={{ ...inputStyle, width: 180 }} /></Field>
            <Field label="api_key"><input type="password" value={cm.api_key || ""} onChange={(e) => setCm({ ...cm, api_key: e.target.value })} style={{ ...inputStyle, width: 150 }} /></Field>
            <Btn primary disabled={!cm.id || !cm.base_url || !cm.model} onClick={() => { void saveModels([...models.filter((x) => x.id !== cm.id), cm]); setCm({}); }}>添加</Btn>
          </div>
        </div>
      </Card>

      {/* ⑥ rules doc */}
      <Card title="⑦ 优化规则文档（展示 + 可编辑；作为 LLM 复核/分析的方法论依据注入）">
        <textarea value={rules} onChange={(e) => setRules(e.target.value)} rows={14}
          style={{ ...inputStyle, width: "100%", resize: "vertical", lineHeight: 1.5, fontFamily: "inherit" }} />
        <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
          <Btn primary onClick={() => patch({ lingxing_rules_doc: rules }, "规则文档已保存")} disabled={busy}>保存规则文档</Btn>
          <Btn onClick={() => setRules(rulesDefault)} disabled={busy}>恢复默认</Btn>
        </div>
        <div style={{ fontSize: "var(--fs-10)", color: "var(--t3)", marginTop: 6 }}>
          确定性阈值（否词点击数/步长/冷却等）在「⑤ 优化参数」里调；这里改的是 LLM 复核与分析所遵循的方法论叙述。
        </div>
      </Card>

      {msg && <div style={{ fontSize: "var(--fs-11)", color: "var(--t3)" }}>{msg}</div>}
    </div>
  );
}
function humanErr(e: any): string { return errText(e, "请求失败"); }
