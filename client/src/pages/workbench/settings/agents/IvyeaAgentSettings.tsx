import { useState } from "react";
import { probeAgent } from "../../../../api/globalAgent";
import type { HubSettings } from "../../../../api/settings";
import SubscriptionLogin from "../../../../components/settings/SubscriptionLogin";
import { errText } from "../../../../lib/errText";
import type { AgentPanelProps, SettingsSaver } from "./registry";
import AgentUpdateRow from "../AgentUpdateRow";
import Fold from "../Fold";
import {
  Field, ModelNameInput, PROVIDERS, ProviderPicker, SecretInput, Section, Tag, TestButton, TxtInput,
} from "../fields";

/**
 * IvyeaAgent 设置：只属于 IvyeaAgent 的东西 —— 它用哪家模型（厂商 / API Key / 模型名）、它的服务、
 * 它的订阅登录。以前这些挂在「AI 模型」连接卡下面，卡片顶上却写着全局智能体（可能是 Claude Code）
 * 的状态，新用户分不清哪句说的是谁（2026-12-15 维护者点名）。现在全局智能体卡只管选谁，这一块
 * 只在用 IvyeaAgent 时才有意义，卡头写明它现在在不在用。
 *
 * 存储键一个没改（ivyea_agent_*），老配置原样显示在这里。
 */
export default function IvyeaAgentSettings({ vals, set, save, isAdmin, row, current, onChanged }: AgentPanelProps) {
  const inUse = !!row.selected;
  const afterSave: SettingsSaver = async (k, v) => { await save(k, v); onChanged?.(); };
  return (
    <div className="agp">
      {!inUse && (
        <div className="hs-hint agp-note">
          现在的全局智能体是 <b>{current?.label || "别家"}</b>，这里的设置只在把全局智能体切回 {row.label} 时生效；
          任务台直接用 Claude Code / Codex 这些命令行时不用管这里。
        </div>
      )}
      <Fold id="ivyea-model" title="模型" nav={false} sub defaultOpen={!row.ready}
        summary={[row.provider, row.model].filter(Boolean).join(" · ") || "还没配"}>
        <ModelForm vals={vals} set={set} save={afterSave} row={row} />
      </Fold>
      <Fold id="ivyea-service" title="服务" summary="服务地址 · 版本更新 · 自动启动" nav={false} sub>
        <Section title="IvyeaAgent 服务" keys={["ivyea_agent_url", "ivyea_agent_token", "ivyea_agent_auto_start"]}
          vals={vals} onSave={afterSave}>
          <div className="hs-agent-grid">
            <div className="hs-agent-card hs-agent-card-main">
              <div className="hs-agent-card-title">服务地址</div>
              <div className="hs-agent-card-desc">本机服务默认地址即可；远程部署时再修改。</div>
              <Field label="服务地址">
                <TxtInput value={vals.ivyea_agent_url} onChange={(v) => set("ivyea_agent_url", v)} placeholder="http://127.0.0.1:8765" />
                <TestButton settingKey="ivyea_agent_url" value={vals.ivyea_agent_url} label="测试" />
              </Field>
            </div>
            <AgentUpdateRow />
            <div className="hs-agent-card">
              <div className="hs-agent-card-title">运行方式</div>
              <div className="hs-agent-card-desc">服务未启动时，IvyeaOps 自动拉起本机 IvyeaAgent。</div>
              <label className="hs-toggle-line">
                <input type="checkbox" checked={!!vals.ivyea_agent_auto_start}
                  onChange={(e) => set("ivyea_agent_auto_start", e.target.checked)} />
                <span>{vals.ivyea_agent_auto_start ? "自动启动已开启" : "自动启动已关闭"}</span>
              </label>
            </div>
            <div className="hs-agent-card">
              <div className="hs-agent-card-title">访问认证</div>
              <div className="hs-agent-card-desc">本机 127.0.0.1 不需要；远程部署或开启认证时填写。</div>
              <Field label="IvyeaAgent Token">
                <SecretInput value={vals.ivyea_agent_token} onChange={(v) => set("ivyea_agent_token", v)} placeholder="留空 = 不带 Token" />
              </Field>
            </div>
          </div>
        </Section>
      </Fold>
      {isAdmin && (
        <Fold id="ivyea-oauth" title="订阅登录" summary="Claude 订阅 · Codex · Gemini · Qwen · Copilot" nav={false} sub>
          <div className="hs-hint" style={{ marginBottom: 10 }}>
            让 <b>IvyeaAgent</b> 用你已付费的订阅当模型（不填 API Key，走一次授权登录）。登录后出现在 IvyeaAgent
            模型选择器的「已配置」分组里。这和服务器上的 Claude Code / Codex 命令行是两回事：那些的登录和多账号切换在
            「服务器监控 → AI 额度」。
          </div>
          <SubscriptionLogin />
        </Fold>
      )}
    </div>
  );
}

/** 模型：只问厂商、API Key、模型（按厂商给默认值）。点「连接」保存并让外面重新探测。 */
function ModelForm({ vals, set, save, row }: {
  vals: HubSettings; set: AgentPanelProps["set"]; save: SettingsSaver; row: AgentPanelProps["row"];
}) {
  const [provider, setProvider] = useState(vals.ivyea_agent_provider || "");
  const [apiKey, setApiKey] = useState(vals.ivyea_agent_api_key || "");
  const [model, setModel] = useState(vals.ivyea_agent_model || "");
  const [baseUrl, setBaseUrl] = useState(vals.ivyea_agent_base_url || "");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const info = PROVIDERS.find((p) => p.id === provider);

  const connect = async () => {
    if (!provider) { setMsg({ ok: false, text: "先选一家模型厂商" }); return; }
    if (!apiKey.trim()) { setMsg({ ok: false, text: "先填 API Key" }); return; }
    if (provider === "custom" && !baseUrl.trim()) { setMsg({ ok: false, text: "自定义接口要填地址" }); return; }
    setBusy(true); setMsg(null);
    const m = model.trim() || info?.defaultModel || "";
    const next: Partial<HubSettings> = {
      ivyea_agent_provider: provider, ivyea_agent_api_key: apiKey.trim(),
      ivyea_agent_model: m, ivyea_agent_base_url: baseUrl.trim(),
    };
    try {
      await save(Object.keys(next) as (keyof HubSettings)[], next);
      for (const [k, v] of Object.entries(next)) set(k as keyof HubSettings, v as never);
      setModel(m);
      // 保存后真让它回一句（和「全局智能体 → 实测」同一个接口）：不管它现在是不是全局，都知道这套配置通不通
      setMsg({ ok: true, text: "已保存，正在让它回一句…" });
      const r = await probeAgent(row.id, false);
      setMsg(r.text.ok
        ? { ok: true, text: `已保存，模型回复正常（${r.text.seconds ?? "?"} 秒）` }
        : { ok: false, text: `已保存，但模型没通：${r.text.error || r.text.reply || "原因未知"}` });
    } catch (e: any) {
      setMsg({ ok: false, text: errText(e, "保存失败") });
    } finally { setBusy(false); }
  };

  return (
    <div className="cnx-form">
      {row.ready && !vals.ivyea_agent_provider && (
        <div className="hs-hint" style={{ marginBottom: 10 }}>
          模型已经在 IvyeaAgent 的命令行里配好了{row.model ? `（${[row.provider, row.model].filter(Boolean).join(" · ")}）` : ""}，
          不用再填。下面填了会换掉它。
        </div>
      )}
      <div className="hs-row2">
        <Field label={<><Tag kind="req">必填</Tag>模型厂商</>}>
          <ProviderPicker value={provider} onChange={(id, def) => { setProvider(id); setModel(def); if (id !== "custom") setBaseUrl(""); }} />
        </Field>
        <Field label={<><Tag kind="req">必填</Tag>API Key</>}>
          <SecretInput value={apiKey} onChange={setApiKey} placeholder={info?.envVar || "API Key"} />
        </Field>
        {provider && (
          <Field label="模型" hint={info?.defaultModel ? `不填就用 ${info.defaultModel}` : undefined}>
            <ModelNameInput slot="agent" provider={provider} baseUrl={baseUrl} apiKey={apiKey}
              value={model} onChange={setModel} placeholder={info?.defaultModel || "模型名"} />
          </Field>
        )}
        {(provider === "custom" || baseUrl) && (
          <Field label="接口地址" hint="OpenAI 兼容接口，到 /v1 为止">
            <TxtInput value={baseUrl} onChange={setBaseUrl} placeholder="https://api.example.com/v1" />
          </Field>
        )}
      </div>
      <div className="hs-hint">
        全局智能体是 IvyeaAgent 时，任务台、市场调研、写文案、自动化都用这个模型。连不上会直接说哪里坏了，
        不会悄悄换成别的模型。国内服务器推荐 DeepSeek 或硅基流动（直连、便宜）。
      </div>
      <div className="cnx-actions">
        <button className="dsx-btn sm primary" type="button" onClick={connect} disabled={busy}>
          {busy ? "保存并检查中…" : "保存并检查"}
        </button>
        {msg && <span className={"hs-test-result " + (msg.ok ? "ok" : "err")}>{msg.text}</span>}
      </div>
    </div>
  );
}
