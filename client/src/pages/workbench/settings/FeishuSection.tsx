import { useCallback, useEffect, useState } from "react";
import SheetSelect from "../../../components/SheetSelect";
import {
  getFeishuStatus, feishuAction,
  type HubSettings, type FeishuStatus, type FeishuPatrolJob,
} from "../../../api/settings";
import { errText } from "../../../lib/errText";
import { Dot, Field, NumInput, Section, SecretInput, Tag, TestButton, TxtInput } from "./fields";

/** 飞书 / Lark —— 一处配置，四条链路。
 *
 *  以前这里叫「飞书通知」，实际只喂 CPU 告警一条链路；店铺巡检卡片、审批按钮、
 *  飞书对话那三条各自读 IvyeaAgent 和 relay 的配置文件，界面上完全看不见。
 *  结果是同一个飞书应用要在三个地方各填一遍，任何一处漏填的表现都是
 *  「保存成功，但就是收不到消息」——没有任何报错。
 *
 *  现在凭据只填一次：存进 hub settings（服务器告警那条链路自己用，agent 挂了
 *  它照样报警），保存时后端顺手下推给 IvyeaAgent（巡检 / 审批 / 对话共用）。
 *  白名单和巡检任务只存 agent 一份，这里直接读写，不在 ops 侧留副本。
 */
/** 这一档用分钟还是小时做单位：按默认值定，不随当前值变。 */
function unitOf(defaultMinutes: number): number {
  return defaultMinutes >= 120 ? 60 : 1;
}

/** 间隔的人话。60→「每小时」、720→「每 12 小时」、10080→「每周」。 */
function fmtEvery(minutes: number): string {
  if (minutes % 43200 === 0) return minutes === 43200 ? "每月" : `每 ${minutes / 43200} 个月`;
  if (minutes % 10080 === 0) return minutes === 10080 ? "每周" : `每 ${minutes / 10080} 周`;
  if (minutes % 1440 === 0) return minutes === 1440 ? "每天" : `每 ${minutes / 1440} 天`;
  if (minutes % 60 === 0) return minutes === 60 ? "每小时" : `每 ${minutes / 60} 小时`;
  return `每 ${minutes} 分钟`;
}

export default function FeishuSection({ vals, set, save: rawSave, onSaved }: {
  vals: Partial<HubSettings>;
  set: <K extends keyof HubSettings>(k: K, v: HubSettings[K]) => void;
  save: (keys: (keyof HubSettings)[], vals: Partial<HubSettings>) => Promise<void>;
  /** 存完之后调用：连接卡据此重新检查一次，卡片上的状态才跟得上。 */
  onSaved?: () => Promise<void> | void;
}) {
  const save = async (keys: (keyof HubSettings)[], v: Partial<HubSettings>) => {
    await rawSave(keys, v);
    await onSaved?.();
  };
  const [st, setSt] = useState<FeishuStatus | null>(null);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [chats, setChats] = useState<{ chat_id: string; name: string }[] | null>(null);
  const [members, setMembers] = useState<{ open_id: string; name: string }[] | null>(null);
  const [senders, setSenders] = useState<string[]>([]);
  // 档位不再写死三个：agent 的 patrol.defaults 给出有哪些档、默认多久一次、
  // 以及每一档在管什么。前端再写一份默认值的话，实际生效的永远是小的那个。
  const [patrol, setPatrol] = useState<{
    tiers: Record<string, { enabled: boolean; minutes: number }>;
    scope: string; sids: string;
  }>({ tiers: {}, scope: "all", sids: "" });

  const reload = useCallback(async (probe = false) => {
    try {
      const s = await getFeishuStatus(probe);
      setSt(s);
      setSenders(s.gates?.allowed_senders || []);
      const jobs = s.patrol?.jobs || [];
      const defaults = s.patrol?.defaults || {};
      const tiers: Record<string, { enabled: boolean; minutes: number }> = {};
      let any: FeishuPatrolJob | undefined;
      for (const [key, def] of Object.entries(defaults)) {
        const job = jobs.find((j) => j.task === def.task);
        if (job) any = any || job;
        tiers[key] = {
          enabled: !!job?.enabled,
          minutes: Math.round(job?.every_minutes || def.every_minutes),
        };
      }
      setPatrol({
        tiers,
        scope: any?.scope === "all" ? "all" : (any ? "sids" : "all"),
        // 旧的单店任务用的是 sid 单数，界面统一按列表展示
        sids: (any?.scope === "all" ? [] : [...(any?.sids || []), any?.sid || ""])
          .filter(Boolean).join(","),
      });
    } catch (e: any) {
      setSt({ ok: false, error: errText(e, "读取失败") });
    }
  }, []);
  useEffect(() => { void reload(); }, [reload]);

  const run = async (name: string, fn: () => Promise<void>) => {
    setBusy(name); setMsg(null);
    try { await fn(); } catch (e: any) { setMsg({ ok: false, text: errText(e, "操作失败") }); }
    finally { setBusy(""); }
  };

  const flash = (ok: boolean, text: string) => {
    setMsg({ ok, text });
    if (ok) setTimeout(() => setMsg(null), 8000);
  };

  const doChats = () => run("chats", async () => {
    const r = await feishuAction({ action: "chats" });
    setChats(r.chats || []);
    if (!r.ok) flash(false, r.error || "列群失败");
    else if (r.note) flash(true, r.note);
  });

  const doMembers = () => run("members", async () => {
    const r = await feishuAction({ action: "members", chat_id: vals.alert_chat_id || "" });
    setMembers(r.members || []);
    if (!r.ok) flash(false, r.error || "列成员失败（多半是缺 im:chat:readonly 权限）");
  });

  const doWhitelist = () => run("whitelist", async () => {
    const r = await feishuAction({ action: "whitelist", allowed_senders: senders });
    flash(!!r.ok, r.ok ? `审批白名单已更新：${senders.length} 人` : (r.error || "保存失败"));
    await reload();
  });

  const doPatrol = () => run("patrol", async () => {
    const sids = patrol.sids.split(/[,\s]+/).filter(Boolean);
    const tiers: Record<string, unknown> = {};
    for (const [key, t] of Object.entries(patrol.tiers)) {
      tiers[key] = { enabled: t.enabled, every_minutes: t.minutes };
    }
    const r = await feishuAction({
      action: "patrol",
      scope: patrol.scope, sids,
      channel: "feishu_app",
      ...tiers,
    });
    if (!r.ok) { flash(false, r.error || "巡检设置失败"); return; }
    const replaced = (r.replaced || []).length
      ? `；已收编旧任务 ${(r.replaced || []).join("、")}` : "";
    flash(true, ((r.created || []).length
      ? `已启用 ${(r.created || []).length} 条巡检任务` : "已关闭全部巡检任务") + replaced);
    await reload();
  });

  // 网页用户没有终端。"请自行 pip install / 写 systemd 单元"对他等于
  // "这个功能你用不了" —— 所以装接收端、装触发器都得能从界面点。
  const doInstall = (what: "install_relay" | "install_timer") => run(what, async () => {
    const r = await feishuAction({ action: what });
    const label = what === "install_relay" ? "飞书接收端" : "巡检触发器";
    flash(!!r.ok, r.ok ? `${label}已安装并启动`
      : (r.hint || r.error || `${label}安装未完成`));
    await reload();
  });

  const doTest = () => run("test", async () => {
    // 先把输入框里的凭据存下来再测：不然改完直接点测试，测的还是旧凭据，
    // 结果对不上会让人以为是飞书坏了。
    await save(["alert_app_id", "alert_app_secret", "alert_chat_id",
      "alert_feishu_domain", "alert_webhook"], vals);
    const r = await feishuAction({ action: "test", chat_id: vals.alert_chat_id || "" });
    flash(!!r.ok, r.ok ? "已发出，去飞书里看看收到没有" : (r.error || "发送失败"));
    await reload();
  });

  const toggleSender = (id: string) =>
    setSenders((cur) => cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]);

  const CH_LABEL: [string, string][] = [
    ["text_alert", "文本告警"], ["cards", "交互卡片"],
    ["approval", "点按钮改领星"], ["chat", "在飞书里对话"],
    ["patrol_push", "店铺巡检推送"],
  ];

  return (
    <Section
      title="飞书 / Lark"
      desc="一处配置，四件事共用：服务器告警 · 店铺巡检卡片 · 点按钮直接改领星 · 在飞书里和 AI 对话。"
      keys={["alert_webhook", "alert_app_id", "alert_app_secret", "alert_chat_id",
        "alert_feishu_domain", "alert_threshold", "alert_sustain", "alert_cooldown"]}
      vals={vals} onSave={save}
    >
      {/* 向导：每一步的 ✓ 都由真实状态决定，不由「点过下一步」决定 */}
      {st?.steps && (
        <div className="hs-steps">
          {st.steps.map((s, i) => (
            <div key={s.key} className={"hs-step" + (s.done ? " hs-step-done" : "")}>
              <span className="hs-step-no">{s.done ? "✓" : i + 1}</span>
              <div className="hs-step-body">
                <div className="hs-step-title">{s.title}</div>
                <div className="hs-step-detail">{s.detail || s.hint}</div>
              </div>
            </div>
          ))}
        </div>
      )}
      {st && st.ok === false && (
        <div className="hs-hint" style={{ color: "var(--red)" }}>
          {st.error}{st.hint ? ` —— ${st.hint}` : ""}
        </div>
      )}

      {st?.relay && st.relay.running === false && st.relay.can_install && (
        <div className="hs-callout">
          <div>
            <b>卡片按钮现在点了没反应</b> —— 接收端没装。
            <span className="hs-hint">
              {st.relay.sdk === false ? "点一下会先装飞书 SDK（约 42MB），再写服务并启动。"
                : "点一下写服务并启动。"}
            </span>
          </div>
          <button className="hs-test-btn" type="button" disabled={!!busy}
            onClick={() => doInstall("install_relay")}>
            {busy === "install_relay" ? "安装中…" : "一键安装接收端"}
          </button>
        </div>
      )}

      {/* 能力矩阵：webhook 能发文本但永远点不了按钮，这条差别必须写明 */}
      {st?.channels && (
        <div className="hs-caps">
          {CH_LABEL.map(([k, label]) => {
            const c = st.channels?.[k];
            if (!c) return null;
            return (
              <div key={k} className={"hs-cap" + (c.ready ? " hs-cap-ok" : "")}
                title={c.blockers.join("；") || c.note}>
                <Dot ok={c.ready} />
                <span>{label}</span>
                {!c.ready && <em>{c.blockers[0]}</em>}
              </div>
            );
          })}
        </div>
      )}

      <div className="hs-field-group-title">应用凭据（发卡片、收按钮、对话都靠它）</div>
      {/* 两处各存一份是有意的（看门狗不能依赖 agent），但"agent 那边配了、这边空着"
          必须说出来 —— 否则用户看着满屏 ✓，却收不到任何 CPU 告警，且毫无线索。 */}
      {st?.app?.configured && !vals.alert_app_id && (
        <div className="hs-hint" style={{ color: "var(--red)" }}>
          IvyeaAgent 侧已有凭据 <code>{st.app.app_id_masked}</code>，但这里是空的。
          巡检卡片和审批照常工作，<b>服务器 CPU 告警发不出去</b> —— 它是独立进程跑的看门狗，
          只读这一份（agent 挂了它还要能报警）。把同一个应用填进来即可。
          <button className="hs-test-btn" type="button" style={{ marginLeft: 8 }}
            onClick={() => set("alert_app_id", st.app?.app_id || "")}>
            带入 App ID
          </button>
        </div>
      )}
      <div className="hs-row3">
        <Field label={<><Tag kind="req">必填</Tag>App ID</>} hint="cli_ 开头">
          <TxtInput value={vals.alert_app_id || ""} onChange={(v) => set("alert_app_id", v)} placeholder="cli_xxx" />
        </Field>
        <Field label={<><Tag kind="req">必填</Tag>App Secret</>} hint="换应用后旧 token 会自动作废">
          <SecretInput value={vals.alert_app_secret || ""} onChange={(v) => set("alert_app_secret", v)} placeholder="App Secret" />
        </Field>
        <Field label="域名" hint="国内飞书 / 国际 Lark">
          <SheetSelect value={vals.alert_feishu_domain || "feishu"}
            onChange={(v) => set("alert_feishu_domain", v)}
            options={[{ value: "feishu", label: "飞书 open.feishu.cn" },
            { value: "lark", label: "Lark open.larksuite.com" }]} />
        </Field>
      </div>
      <div className="hs-hint">
        飞书开放平台 → 创建企业自建应用 → 「凭证与基础信息」拿这两个值。权限至少要
        <code>im:message</code>、<code>im:message:send_as_bot</code>、<code>im:chat:readonly</code>，
        <b>改完权限记得发布版本</b>，否则调用会一直报 99991672。
      </div>

      <div className="hs-field-group-title">接收会话</div>
      <Field label="Chat ID" hint={<>
        把机器人拉进群后，群设置里能看到会话 ID（<code>oc_</code> 开头）。
        下面的「列出机器人所在的群」<b>列不出来是正常的</b> —— 飞书只列应用可管理的群，
        直接粘 ID 一样能用。
      </>}>
        <div className="hs-test-row" style={{ gap: 8 }}>
          <TxtInput value={vals.alert_chat_id || ""} onChange={(v) => set("alert_chat_id", v)} placeholder="oc_..." />
          <button className="hs-test-btn" type="button" onClick={doChats} disabled={!!busy}>
            {busy === "chats" ? "查询中…" : "列出机器人所在的群"}
          </button>
        </div>
        {chats && chats.length > 0 && (
          <div className="hs-pick">
            {chats.map((c) => (
              <button key={c.chat_id} type="button" className="hs-pick-item"
                onClick={() => set("alert_chat_id", c.chat_id)}>
                {c.name || "(未命名群)"}<em>{c.chat_id}</em>
              </button>
            ))}
          </div>
        )}
      </Field>

      <div className="hs-field-group-title">谁能点审批按钮</div>
      <Field label="审批白名单" hint={<>
        卡片上的「批准执行」会<b>真的去改领星</b>。<b>留空不是所有人都能点，是所有人都不能点</b> ——
        改钱的权限不设默认放行。这一项存在 IvyeaAgent 侧，保存后 relay 立即生效，不用重启。
      </>}>
        <div className="hs-test-row" style={{ gap: 8 }}>
          <button className="hs-test-btn" type="button" onClick={doMembers}
            disabled={!!busy || !vals.alert_chat_id}>
            {busy === "members" ? "查询中…" : "从群里选人"}
          </button>
          <button className="hs-test-btn" type="button" onClick={doWhitelist} disabled={!!busy}>
            {busy === "whitelist" ? "保存中…" : `保存白名单（${senders.length} 人）`}
          </button>
        </div>
        {members && (
          <div className="hs-pick">
            {members.length === 0 && <span className="hs-hint">没列到成员，多半是缺 im:chat:readonly 权限。</span>}
            {members.map((m) => (
              <label key={m.open_id} className="hs-toggle-line" style={{ marginRight: 12 }}>
                <input type="checkbox" checked={senders.includes(m.open_id)}
                  onChange={() => toggleSender(m.open_id)} />
                <span>{m.name || m.open_id}</span>
              </label>
            ))}
          </div>
        )}
        {senders.length > 0 && (
          <div className="hs-hint">当前放行：{senders.map((s) => s.slice(0, 12) + "…").join("、")}</div>
        )}
      </Field>

      <div className="hs-field-group-title">店铺巡检推送</div>
      <Field label="定时巡检" hint={<>
        库存断货、活动被暂停、预算被外部改动、ACOS 超标… 异常推成卡片发到上面那个群。
        {st?.patrol?.timer?.running === false && <b style={{ color: "var(--red)" }}>
          {" "}触发器没启用，任务注册了也不会跑。</b>}
      </>}>
        {st?.patrol?.timer?.running === false && st.patrol.timer.can_install && (
          <div className="hs-callout">
            <div>
              <b>下面这些开关现在不会生效</b> —— 触发器没启用。
              <span className="hs-hint">点一下装上，每 5 分钟唤醒一次问「谁到点了」。</span>
            </div>
            <button className="hs-test-btn" type="button" disabled={!!busy}
              onClick={() => doInstall("install_timer")}>
              {busy === "install_timer" ? "安装中…" : "一键启用触发器"}
            </button>
          </div>
        )}
        <div className="hs-tiers">
          {Object.entries(st?.patrol?.defaults || {}).map(([key, def]) => {
            const tier = patrol.tiers[key] || { enabled: false, minutes: def.every_minutes };
            const setTier = (patch: Partial<typeof tier>) => setPatrol({
              ...patrol, tiers: { ...patrol.tiers, [key]: { ...tier, ...patch } },
            });
            return (
              <div key={key} className={"hs-tier" + (tier.enabled ? " hs-tier-on" : "")}>
                <label className="hs-toggle-line">
                  <input type="checkbox" checked={tier.enabled}
                    onChange={(e) => setTier({ enabled: e.target.checked })} />
                  <span>{def.label}</span>
                </label>
                <div className="hs-tier-desc">{def.desc}</div>
                <div className="hs-tier-every">
                  {/* 分钟级的两档才给输入框改；日报/周报/月报的周期改起来没意义，
                      写成文字反而一眼看清各档节奏差多少。
                      单位按**这一档的默认值**定死，不看当前值 —— 看当前值的话，
                      把 12 小时改成 1 小时的瞬间输入框会跳成「60 分钟」。 */}
                  {def.every_minutes < 1440 ? (
                    <NumInput value={Math.round(tier.minutes / unitOf(def.every_minutes))}
                      onChange={(v) => setTier({ minutes: v * unitOf(def.every_minutes) })}
                      min={1} max={999}
                      unit={unitOf(def.every_minutes) === 60 ? "小时一次" : "分钟一次"} />
                  ) : (
                    <span className="hs-hint">{fmtEvery(tier.minutes)}一次</span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "center", marginTop: 6 }}>
          <SheetSelect value={patrol.scope} onChange={(v) => setPatrol({ ...patrol, scope: v })}
            options={[{ value: "all", label: "全部店铺" }, { value: "sids", label: "指定店铺" }]} />
          {patrol.scope === "sids" && (
            <TxtInput value={patrol.sids} onChange={(v) => setPatrol({ ...patrol, sids: v })}
              placeholder="店铺 SID，逗号分隔，如 1863,1872" />
          )}
          <button className="hs-test-btn" type="button" onClick={doPatrol} disabled={!!busy}>
            {busy === "patrol" ? "应用中…" : "应用巡检设置"}
          </button>
        </div>
      </Field>

      <div className="hs-field-group-title">兜底与自检</div>
      <Field label={<><Tag kind="opt">可选</Tag>群机器人 Webhook</>} hint={<>
        应用发不出去时的兜底通道（纯文本）。<b>它没有回调，永远点不了按钮</b> ——
        只配它的话，卡片和审批都不会有。群机器人要设关键词 “IvyeaOps” 或 “CPU”。
      </>}>
        <SecretInput value={vals.alert_webhook || ""} onChange={(v) => set("alert_webhook", v)}
          placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..." />
        <TestButton settingKey="alert_webhook" value={vals.alert_webhook} label="发测试消息" />
      </Field>
      <div className="hs-test-row" style={{ gap: 8 }}>
        <button className="hs-test-btn" type="button" onClick={doTest} disabled={!!busy}>
          {busy === "test" ? "发送中…" : "保存并发一张测试卡片"}
        </button>
        <button className="hs-test-btn" type="button" onClick={() => run("probe", () => reload(true))}
          disabled={!!busy}>
          {busy === "probe" ? "检测中…" : "重新检测"}
        </button>
        {msg && (
          <span className={"hs-test-result " + (msg.ok ? "ok" : "err")}>
            {msg.ok ? "✓" : "✗"} {msg.text}
          </span>
        )}
      </div>

      <div className="hs-field-group-title">服务器 CPU 告警阈值</div>
      <div className="hs-hint">
        这三项只管本机 CPU 看门狗（<code>scripts/cpu_alert.py</code>，独立进程跑）。
        它<b>不经过 IvyeaAgent</b> —— agent 挂了、8765 不通了，它还得能把消息发出来。
      </div>
      <div className="hs-row3">
        <Field label="触发阈值">
          <NumInput value={vals.alert_threshold ?? 80} onChange={(v) => set("alert_threshold", v)} min={10} max={9999} unit="%" />
        </Field>
        <Field label="持续时长">
          <NumInput value={vals.alert_sustain ?? 5} onChange={(v) => set("alert_sustain", v)} min={1} max={60} unit="分钟" />
        </Field>
        <Field label="冷却时间">
          <NumInput value={vals.alert_cooldown ?? 30} onChange={(v) => set("alert_cooldown", v)} min={1} max={1440} unit="分钟" />
        </Field>
      </div>
    </Section>
  );
}
