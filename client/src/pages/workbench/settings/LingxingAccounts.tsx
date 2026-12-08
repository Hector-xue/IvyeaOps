import { useEffect, useState } from "react";
import { api } from "../../../api/client";
import { errText } from "../../../lib/errText";
import { Field, SecretInput, Tag, TxtInput } from "./fields";

/**
 * 多个领星账号（ADR-0057）。
 *
 * 一个领星账号下面本来就能挂很多卖家账号和站点 —— 这里加的是**另一个领星账号**：
 * 另一家公司、或者同一个老板分开注册的品牌。加上之后，经营分析、店铺、广告、工单、
 * Agent 看到的店铺清单都是所有账号合起来的，选择器按「账号 · 店铺 → 站点」分组。
 *
 * 主账号就是上面那组 AppID / AppSecret，这里只能改它的显示名。
 */

type Conn = { ok: boolean | null; error?: string; hint?: string; checked_at?: number };
type Account = {
  id: string; index: number; name: string; provider: string; host: string; appid: string;
  has_secret: boolean; enabled: boolean; primary: boolean; configured: boolean; connection: Conn;
};
type View = { accounts: Account[]; multi: boolean };
type Verify = { ok: boolean; error?: string; hint?: string; probe_seller_count?: number | null };

const EMPTY = { id: "", name: "", appid: "", secret: "", host: "", enabled: true };

function Dot({ c }: { c: Conn }) {
  const cls = c.ok === true ? "ok" : c.ok === false ? "err" : "idle";
  const title = c.ok === true ? "连接正常" : c.ok === false ? (c.error || "连不上") : "还没检查过";
  return <span className={"lxa-dot " + cls} title={title} />;
}

export default function LingxingAccounts() {
  const [view, setView] = useState<View | null>(null);
  const [form, setForm] = useState<typeof EMPTY | null>(null);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [primaryName, setPrimaryName] = useState("");

  const load = async () => {
    const r = await api.get<View>("/lingxing/accounts");
    setView(r.data);
    setPrimaryName(r.data.accounts.find((a) => a.primary)?.name || "");
  };
  useEffect(() => { void load().catch((e) => setMsg({ ok: false, text: errText(e, "读取账号失败") })); }, []);

  const report = (v: Verify | undefined, okText: string) => {
    if (!v) return;
    if (v.ok) setMsg({ ok: true, text: `${okText}，读到 ${v.probe_seller_count ?? 0} 个站点。各板块下次刷新就会带上它们。` });
    else setMsg({ ok: false, text: `${v.error || "连不上"}${v.hint ? "。" + v.hint : ""}` });
  };

  const save = async () => {
    if (!form) return;
    setBusy("save"); setMsg(null);
    try {
      const r = await api.post<View & { verify?: Verify }>("/lingxing/accounts", form);
      setView(r.data); setForm(null);
      report(r.data.verify, form.id ? "已保存并连上" : "已添加并连上");
    } catch (e: any) {
      setMsg({ ok: false, text: errText(e, "保存失败") });
    } finally { setBusy(""); }
  };

  const test = async (a: Account) => {
    setBusy("test:" + a.id); setMsg(null);
    try {
      const r = await api.post<View & { verify?: Verify }>(`/lingxing/accounts/${encodeURIComponent(a.id)}/test`);
      setView(r.data); report(r.data.verify, `「${a.name}」连接正常`);
    } catch (e: any) {
      setMsg({ ok: false, text: errText(e, "测试失败") });
    } finally { setBusy(""); }
  };

  const remove = async (a: Account) => {
    if (!window.confirm(`删除领星账号「${a.name}」？\n\n它下面的店铺会从各板块消失；经营分析里已经同步的历史数据保留，重新添加后会接上。`)) return;
    setBusy("del:" + a.id); setMsg(null);
    try {
      const r = await api.delete<View>(`/lingxing/accounts/${encodeURIComponent(a.id)}`);
      setView(r.data); setMsg({ ok: true, text: `已删除「${a.name}」` });
    } catch (e: any) {
      setMsg({ ok: false, text: errText(e, "删除失败") });
    } finally { setBusy(""); }
  };

  const toggle = async (a: Account) => {
    setBusy("tog:" + a.id); setMsg(null);
    try {
      const r = await api.post<View & { verify?: Verify }>("/lingxing/accounts",
        { id: a.id, name: a.name, appid: a.appid, host: a.host, secret: "", enabled: !a.enabled });
      setView(r.data);
      setMsg({ ok: true, text: a.enabled ? `已停用「${a.name}」，它的店铺暂时不再出现` : `已启用「${a.name}」` });
    } catch (e: any) {
      setMsg({ ok: false, text: errText(e, "操作失败") });
    } finally { setBusy(""); }
  };

  const savePrimaryName = async () => {
    setBusy("pname");
    try {
      const r = await api.post<View>("/lingxing/accounts/primary-name", { name: primaryName });
      setView(r.data);
    } catch (e: any) {
      setMsg({ ok: false, text: errText(e, "保存失败") });
    } finally { setBusy(""); }
  };

  if (!view) return <div className="skeleton line lg" />;
  const extras = view.accounts.filter((a) => !a.primary);
  const prim = view.accounts.find((a) => a.primary);

  return (
    <div className="lxa">
      <div className="hs-hint lxa-intro">
        另一家公司、或者另外注册的领星账号，加在这里。所有板块的店铺会合在一起，选择器按账号和店铺分组。
        同一个领星账号下的多个店铺、多个站点不用加，上面那组凭证已经全部包含。
      </div>

      {extras.length > 0 && (
        <ul className="lxa-list">
          {prim && (
            <li className="lxa-row">
              <Dot c={prim.connection} />
              <div className="lxa-main">
                <input className="hs-input lxa-name" value={primaryName} placeholder="主账号"
                       onChange={(e) => setPrimaryName(e.target.value)}
                       onBlur={() => { if (primaryName !== prim.name) void savePrimaryName(); }} />
                <span className="lxa-sub">主账号 · AppID {prim.appid || "未填"}</span>
              </div>
            </li>
          )}
          {extras.map((a) => (
            <li key={a.id} className={"lxa-row" + (a.enabled ? "" : " off")}>
              <Dot c={a.enabled ? a.connection : { ok: null }} />
              <div className="lxa-main">
                <span className="lxa-title">{a.name}{!a.enabled && <span className="lxa-off">已停用</span>}</span>
                <span className="lxa-sub">
                  AppID {a.appid}
                  {a.enabled && a.connection.ok === false && <> · <span className="lxa-err">{a.connection.error}</span></>}
                </span>
              </div>
              <div className="lxa-ops">
                <button type="button" className="dsx-btn sm" disabled={!!busy || !a.enabled} onClick={() => test(a)}>
                  {busy === "test:" + a.id ? "测试中…" : "测试"}
                </button>
                <button type="button" className="dsx-btn sm" disabled={!!busy}
                        onClick={() => { setMsg(null); setForm({ id: a.id, name: a.name, appid: a.appid, secret: "", host: a.host, enabled: a.enabled }); }}>
                  编辑
                </button>
                <button type="button" className="dsx-btn sm" disabled={!!busy} onClick={() => toggle(a)}>
                  {a.enabled ? "停用" : "启用"}
                </button>
                <button type="button" className="dsx-btn sm lxa-del" disabled={!!busy} onClick={() => remove(a)}>删除</button>
              </div>
            </li>
          ))}
        </ul>
      )}

      {form ? (
        <div className="lxa-form">
          <Field label={<><Tag kind="req">必填</Tag>账号名称</>} hint="界面上用来区分，比如公司名或品牌名">
            <TxtInput value={form.name} onChange={(v) => setForm({ ...form, name: v })} placeholder="例如：二号公司" />
          </Field>
          <div className="hs-row2">
            <Field label={<><Tag kind="req">必填</Tag>AppID</>}>
              <TxtInput value={form.appid} onChange={(v) => setForm({ ...form, appid: v })} placeholder="这个领星账号的 AppID" />
            </Field>
            <Field label={<><Tag kind="req">必填</Tag>AppSecret</>}>
              <SecretInput value={form.secret} onChange={(v) => setForm({ ...form, secret: v })}
                           placeholder={form.id ? "已保存，留空不改" : "AppSecret"} />
            </Field>
          </div>
          <div className="hs-hint">在那个领星账号里：设置 → 开放接口 → 创建应用，并把本机公网 IP 加进它的白名单。</div>
          <div className="cnx-actions">
            <button type="button" className="dsx-btn sm primary" disabled={!!busy} onClick={save}>
              {busy === "save" ? "连接中…" : form.id ? "保存并测试" : "添加并测试"}
            </button>
            <button type="button" className="dsx-btn sm" disabled={!!busy} onClick={() => setForm(null)}>取消</button>
          </div>
        </div>
      ) : (
        <div className="cnx-actions">
          <button type="button" className="dsx-btn sm" onClick={() => { setMsg(null); setForm({ ...EMPTY }); }}>
            添加领星账号
          </button>
        </div>
      )}
      {msg && <div className={"hs-test-result lxa-msg " + (msg.ok ? "ok" : "err")}>{msg.text}</div>}
    </div>
  );
}
