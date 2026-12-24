import { useCallback, useEffect, useState } from "react";
import SheetSelect from "../../../components/SheetSelect";
import {
  getAmazonStatus, saveAmazonConfig, amazonAction,
  type AmazonStatus, type AmazonMarketplace, type AmazonVerifyResp,
} from "../../../api/settings";
import { errText } from "../../../lib/errText";
import { Field, SecretInput, Tag, TxtInput } from "./fields";
import Fold from "./Fold";
import Flag from "../../../components/Flag";

/** 亚马逊官方 API（SP-API + Ads API）—— 连接中心「亚马逊官方 API」卡的表单。
 *
 *  为什么在"这台机器没有卖家账号"的情况下也要有这一块：用这套系统的人有账号。
 *  凭据能填、数据源能接、规则能吃到官方数据，不该等某台机器恰好有账号才开始做。
 *
 *  凭据只存 IvyeaAgent 一侧（~/.ivyea/.env），ops 不留副本 —— 与飞书那组不同，
 *  这里没有"agent 挂了也要能用"的场景，取数本来就是 agent 干的活。
 *
 *  首屏只放连上必需的：三样 LWA 凭据 + 站点。Seller ID、广告用另一套应用、列广告档案
 *  收进「高级」—— 大多数卖家一辈子不用碰它们。
 *
 *  @param onSaved 保存成功后调用；连接卡据此做一次深查（真打一次接口），结果和逐步明细
 *    显示在卡片上方，这里不再自带一份「自检」按钮和结果列表。
 */
export default function AmazonSection({ onSaved }: { onSaved?: () => Promise<void> | void }) {
  const [st, setSt] = useState<AmazonStatus | null>(null);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [profiles, setProfiles] = useState<AmazonVerifyResp["profiles"]>(undefined);
  const [cred, setCred] = useState({ client_id: "", client_secret: "", refresh_token: "" });
  const [adsCred, setAdsCred] = useState({ ads_client_id: "", ads_client_secret: "", ads_refresh_token: "" });
  const [sellerId, setSellerId] = useState("");
  const [rows, setRows] = useState<AmazonMarketplace[]>([]);
  const [adsOwnApp, setAdsOwnApp] = useState(false);

  const reload = useCallback(async () => {
    try {
      const s = await getAmazonStatus();
      setSt(s);
      const ms = s.marketplaces || [];
      // 一行都没有时先给一个空行：「+ 加一个站点」藏在下面，第一次来的人找不到要填哪儿。
      setRows(ms.length ? ms : [{ sid: "", marketplace_id: "", name: "", ads_profile_id: "" }]);
      setSellerId(s.seller_id || "");
      setAdsOwnApp(!!s.ads_uses_own_app);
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

  const save = () => run("save", async () => {
    const filled = rows.filter((r) => r.marketplace_id);
    if (!st?.configured && !(cred.client_id && cred.client_secret && cred.refresh_token)) {
      setMsg({ ok: false, text: "三样凭据都要填：Client ID、Client Secret、Refresh Token" });
      return;
    }
    if (!filled.length) {
      setMsg({ ok: false, text: "至少选一个站点" });
      return;
    }
    if (new Set(filled.map(r => (r.sid || r.marketplace_id).trim())).size !== filled.length) {
      setMsg({ ok: false, text: "每个店铺和站点组合需要唯一的 SID，请在高级设置里核对。" });
      return;
    }
    // 密钥留空 = 不改（agent 侧同样按"空 = 不动"处理）：
    // 打开配置页什么都没干、保存一下就把凭据清空，是最不能容忍的一种"顺手"。
    const body: Record<string, unknown> = {
      ...Object.fromEntries(Object.entries(cred).filter(([, v]) => v)),
      ...Object.fromEntries(Object.entries(adsCred).filter(([, v]) => v)),
      seller_id: sellerId,
      // SID 是和领星共用的连接键；只用亚马逊的人不知道该填什么，没填就按站点 ID 给一个稳定值。
      marketplaces: filled.map((r) => ({ ...r, sid: r.sid || r.marketplace_id })),
    };
    const r = await saveAmazonConfig(body);
    if (r.ok === false) { setMsg({ ok: false, text: r.error || "保存失败" }); return; }
    setCred({ client_id: "", client_secret: "", refresh_token: "" });
    setAdsCred({ ads_client_id: "", ads_client_secret: "", ads_refresh_token: "" });
    await reload();
    setMsg({ ok: true, text: "已保存，正在真打一次接口检查…" });
    await onSaved?.();
    setMsg(null);
  });

  const loadProfiles = () => run("profiles", async () => {
    const r = await amazonAction("profiles");
    setProfiles(r.profiles || []);
    if (!r.ok) setMsg({ ok: false, text: r.error || "取广告档案失败" });
  });

  const setRow = (i: number, patch: Partial<AmazonMarketplace>) =>
    setRows(rows.map((r, idx) => (idx === i ? { ...r, ...patch } : r)));
  const addRow = () => setRows([...rows, { sid: "", marketplace_id: "", name: "", ads_profile_id: "" }]);
  const dropRow = (i: number) => setRows(rows.filter((_, idx) => idx !== i));

  const catalog = (st?.catalog || []).map((c) => ({
    value: c.marketplace_id, label: `${c.country}（${c.region.toUpperCase()}）`,
  }));

  if (st && st.ok === false) {
    return (
      <div className="cnx-form">
        <div className="hs-hint" style={{ color: "var(--x-bad)" }}>
          {st.error}{st.hint ? ` —— ${st.hint}` : ""}
        </div>
      </div>
    );
  }

  const keep = st?.configured ? "已配置，留空不改" : undefined;
  return (
    <div className="cnx-form">
      <div className="hs-row3">
        <Field label={<><Tag kind="req">必填</Tag>Client ID</>} hint={keep}>
          <TxtInput value={cred.client_id} onChange={(v) => setCred({ ...cred, client_id: v })}
            placeholder={st?.configured ? "已保存" : "amzn1.application-oa2-client..."} />
        </Field>
        <Field label={<><Tag kind="req">必填</Tag>Client Secret</>} hint={keep}>
          <SecretInput value={cred.client_secret} onChange={(v) => setCred({ ...cred, client_secret: v })}
            placeholder={st?.configured ? "••••••••（已保存）" : "amzn1.oa2-cs..."} />
        </Field>
        <Field label={<><Tag kind="req">必填</Tag>Refresh Token</>} hint={keep}>
          <SecretInput value={cred.refresh_token} onChange={(v) => setCred({ ...cred, refresh_token: v })}
            placeholder={st?.configured ? "••••••••（已保存）" : "Atzr|..."} />
        </Field>
      </div>
      <div className="hs-hint">
        三样都来自你自己的 SP-API 应用（Seller Central → 应用与服务 → 开发应用）：Client ID / Secret 在应用详情里，
        Refresh Token 是给自己店铺授权后拿到的那串。<b>需要先有开发者账号并通过 SP-API 应用审批</b>（可能要几周）。
      </div>

      <div className="cnx-sub-title">站点</div>
      {rows.map((r, i) => (
        <div key={i} className="hs-mkt-row cnx-mkt-row">
          <SheetSelect className="hs-input" value={r.marketplace_id} onChange={(v) => setRow(i, { marketplace_id: v })}
            options={catalog} placeholder="选站点" />
          <TxtInput value={r.name} onChange={(v) => setRow(i, { name: v })} placeholder="显示名（可不填）" />
          {rows.length > 1 && <button className="dsx-btn sm" type="button" onClick={() => dropRow(i)}>删除</button>}
        </div>
      ))}
      <div className="cnx-actions">
        <button className="dsx-btn sm" type="button" onClick={addRow}>+ 加一个站点</button>
        <button className="dsx-btn sm primary" type="button" onClick={save} disabled={!!busy}>
          {busy === "save" ? "连接中…" : "保存并连接"}
        </button>
        {msg && <span className={"hs-test-result " + (msg.ok ? "ok" : "err")}>{msg.text}</span>}
      </div>

      <Fold id="amazon-advanced" title="高级" summary="Seller ID · 广告档案 · 与领星对应" nav={false} sub>
        <Field label={<><Tag kind="opt">可选</Tag>Seller ID</>} hint="卖家编号（Merchant Token）。刊登时必填。保存后会对已有商品的原始标题做预校验，不会修改店铺。">
          <TxtInput value={sellerId} onChange={setSellerId} placeholder="A23SU2M9XL8R0O" />
        </Field>

        <div className="cnx-sub-title">每个站点的 SID 与广告档案</div>
        <div className="hs-hint">
          <b>SID 是与领星共用的连接键</b>：两边都用时，同一个站点填领星里的那个 SID，规则拿到的就是同一家店
          （官方优先、领星兜底）。只用亚马逊可以不填。广告档案 ID 点下面「列出广告档案」查。
        </div>
        {rows.map((r, i) => (
          <div key={i} className="hs-mkt-row cnx-mkt-row">
            <span className="cnx-mkt-name">{(() => { const cty = (st?.catalog || []).find((c) => c.marketplace_id === r.marketplace_id)?.country; return <>{cty && <Flag code={cty} />}{cty || r.marketplace_id || "未选站点"}</>; })()}</span>
            <TxtInput value={r.sid} onChange={(v) => setRow(i, { sid: v })} placeholder="SID（与领星对应）" />
            <TxtInput value={r.seller_id || ""} onChange={(v) => setRow(i, { seller_id: v })} placeholder="卖家 ID（留空沿用上方）" />
            <TxtInput value={r.ads_profile_id} onChange={(v) => setRow(i, { ads_profile_id: v })} placeholder="广告档案 ID" />
          </div>
        ))}

        <label className="hs-toggle-line">
          <input type="checkbox" checked={adsOwnApp} onChange={(e) => setAdsOwnApp(e.target.checked)} />
          <span>广告 API 用另一套应用</span>
        </label>
        <div className="hs-hint">
          不勾就与上面共用 —— 大多数卖家两边是同一个应用。广告 API 通常<b>单独审批</b>，没批下来也不影响库存那部分先跑起来。
        </div>
        {adsOwnApp && (
          <div className="hs-row3">
            <Field label="广告 Client ID">
              <TxtInput value={adsCred.ads_client_id} onChange={(v) => setAdsCred({ ...adsCred, ads_client_id: v })} placeholder="amzn1.application-oa2-client..." />
            </Field>
            <Field label="广告 Client Secret">
              <SecretInput value={adsCred.ads_client_secret} onChange={(v) => setAdsCred({ ...adsCred, ads_client_secret: v })} placeholder="留空不改" />
            </Field>
            <Field label="广告 Refresh Token">
              <SecretInput value={adsCred.ads_refresh_token} onChange={(v) => setAdsCred({ ...adsCred, ads_refresh_token: v })} placeholder="留空不改" />
            </Field>
          </div>
        )}
        <div className="cnx-actions">
          <button className="dsx-btn sm" type="button" onClick={loadProfiles} disabled={!!busy}>
            {busy === "profiles" ? "查询中…" : "列出广告档案"}
          </button>
          <button className="dsx-btn sm" type="button" onClick={save} disabled={!!busy}>
            {busy === "save" ? "保存中…" : "保存"}
          </button>
        </div>
        {profiles && (
          <div className="hs-pick">
            {profiles.length === 0 && <span className="hs-hint">没有广告档案。多半是这套凭据还没开广告权限。</span>}
            {profiles.map((p) => (
              <div key={p.profile_id} className="hs-pick-item">
                {p.country} · {p.name || p.type}<em>profileId {p.profile_id}</em>
              </div>
            ))}
          </div>
        )}
      </Fold>
    </div>
  );
}
