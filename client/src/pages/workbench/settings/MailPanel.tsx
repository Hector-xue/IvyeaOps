import { useEffect, useRef, useState } from "react";
import { api } from "../../../api/client";
import { checkConnection, type ConnItem } from "../../../api/connections";
import { detectMailProvider, syncMail, type MailProvider } from "../../../api/mail";
import { errText } from "../../../lib/errText";
import { Field, NumInput, SecretInput, Tag, TxtInput } from "./fields";
import Fold from "./Fold";

/**
 * 邮箱连接：只问邮箱地址 + 授权码，收发服务器按后缀 / MX 自动认（认不出来才在「高级」手填）。
 *
 * 连上之后才打开收信（mail_enabled），并立刻收第一轮（回看 7 天）。
 * 只处理亚马逊发来的邮件；其他邮件只记数量、不读正文 —— 这句话在表单上写明。
 */
export default function MailPanel({ item, onItem }: { item: ConnItem; onItem: (it: ConnItem) => void }) {
  const [cfg, setCfg] = useState<Record<string, any> | null>(null);
  const [address, setAddress] = useState("");
  const [code, setCode] = useState("");
  const [det, setDet] = useState<MailProvider | null>(null);
  const [detecting, setDetecting] = useState(false);
  const [adv, setAdv] = useState({ imap_host: "", imap_port: 0, smtp_host: "", smtp_port: 0, poll: 5, auto: false });
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const seq = useRef(0);

  const load = async () => {
    const r = await api.get("/settings");
    const s = r.data.settings || {};
    setCfg(s);
    setAddress(s.mail_address || "");
    setAdv({
      imap_host: s.mail_imap_host || "", imap_port: Number(s.mail_imap_port) || 0,
      smtp_host: s.mail_smtp_host || "", smtp_port: Number(s.mail_smtp_port) || 0,
      poll: Number(s.mail_poll_minutes) || 5, auto: !!s.mail_auto_draft,
    });
  };
  useEffect(() => { void load().catch((e) => setMsg({ ok: false, text: errText(e, "读取配置失败") })); }, []);

  // 地址一填完就去认是哪家，告诉用户授权码去哪拿 —— 这是最容易卡住的一步。
  useEffect(() => {
    const a = address.trim();
    if (!/^[^@\s]+@[^@\s]+\.[a-z]{2,}$/i.test(a)) { setDet(null); return; }
    const my = ++seq.current;
    setDetecting(true);
    const t = window.setTimeout(() => {
      detectMailProvider(a)
        .then((d) => { if (my === seq.current) setDet(d); })
        .catch(() => { if (my === seq.current) setDet(null); })
        .finally(() => { if (my === seq.current) setDetecting(false); });
    }, 500);
    return () => window.clearTimeout(t);
  }, [address]);

  const hasCode = !!cfg?.mail_password;
  const enabled = !!cfg?.mail_enabled;
  const needManual = det?.provider === "unknown";

  const connect = async () => {
    const a = address.trim();
    if (!a) { setMsg({ ok: false, text: "先填邮箱地址" }); return; }
    if (!code.trim() && !hasCode) { setMsg({ ok: false, text: "先填授权码" }); return; }
    if (det && !det.supported) { setMsg({ ok: false, text: det.hint }); return; }
    if (needManual && !(adv.imap_host && adv.smtp_host)) {
      setMsg({ ok: false, text: "认不出是哪家的邮箱：在下面「高级」里填上收信和发信服务器" });
      return;
    }
    setBusy("connect"); setMsg(null);
    try {
      const patch: Record<string, unknown> = {
        mail_address: a,
        mail_imap_host: adv.imap_host.trim(), mail_imap_port: adv.imap_port || 0,
        mail_smtp_host: adv.smtp_host.trim(), mail_smtp_port: adv.smtp_port || 0,
        mail_poll_minutes: Math.max(2, adv.poll || 5), mail_auto_draft: adv.auto,
      };
      if (code.trim()) patch.mail_password = code.trim();
      await api.patch("/settings", { settings: patch });
      setCode("");
      let it = await checkConnection("mail", true);
      onItem(it);
      if (it.state === "ok") {
        if (!enabled) await api.patch("/settings", { settings: { mail_enabled: true } });
        setBusy("sync");
        setMsg({ ok: true, text: "已连上，正在收第一轮（回看 7 天）…" });
        try {
          const r = await syncMail();
          setMsg({ ok: true, text: `已连上并开始收信：收到亚马逊来信 ${r.added ?? 0} 封，其他邮件 ${r.other ?? 0} 封只记了数量。` });
        } catch (e) {
          setMsg({ ok: false, text: errText(e, "连上了，但第一轮收信失败") });
        }
        it = await checkConnection("mail", false);
        onItem(it);
      }
      await load();
    } catch (e) {
      setMsg({ ok: false, text: errText(e, "连接失败") });
    } finally { setBusy(""); }
  };

  const toggle = async () => {
    setBusy("toggle");
    try {
      await api.patch("/settings", { settings: { mail_enabled: !enabled } });
      await load();
      onItem(await checkConnection("mail", false));
    } catch (e) { setMsg({ ok: false, text: errText(e, "操作失败") }); }
    finally { setBusy(""); }
  };

  const saveAdv = async () => {
    setBusy("adv");
    try {
      await api.patch("/settings", { settings: {
        mail_imap_host: adv.imap_host.trim(), mail_imap_port: adv.imap_port || 0,
        mail_smtp_host: adv.smtp_host.trim(), mail_smtp_port: adv.smtp_port || 0,
        mail_poll_minutes: Math.max(2, adv.poll || 5), mail_auto_draft: adv.auto,
      } });
      await load();
      setMsg({ ok: true, text: "已保存" });
    } catch (e) { setMsg({ ok: false, text: errText(e, "保存失败") }); }
    finally { setBusy(""); }
  };

  return (
    <div className="cnx-form">
      <div className="hs-row2">
        <Field label={<><Tag kind="req">必填</Tag>邮箱地址</>}>
          <TxtInput value={address} onChange={setAddress} placeholder="卖家中心里登记的那个邮箱" />
        </Field>
        <Field label={<><Tag kind="req">必填</Tag>授权码</>}>
          <SecretInput value={code} onChange={setCode} placeholder={hasCode ? "已保存，留空不改" : "不是登录密码"} />
        </Field>
      </div>
      {detecting && <div className="hs-hint">正在识别是哪家的邮箱…</div>}
      {!detecting && det && (
        <div className={"cnx-mail-det" + (det.supported ? "" : " bad")}>
          {det.supported && det.label && <b>{det.label}{det.via === "mx" ? "（按域名的 MX 记录认出）" : ""}</b>}
          <span>{det.hint}</span>
        </div>
      )}
      <div className="hs-hint">
        <b>只处理亚马逊发来的邮件</b>（买家消息、亚马逊通知）；其他邮件只记数量，不读正文、不保存。
        收信是只读的，不会把邮件标成已读。回复只有你在收件箱里点「发送」才会发出。
      </div>
      <div className="cnx-actions">
        <button className="dsx-btn sm primary" type="button" onClick={connect} disabled={!!busy}>
          {busy === "connect" ? "连接中…" : busy === "sync" ? "收信中…" : "连接"}
        </button>
        {item.state !== "off" && cfg?.mail_address && (
          <button className="dsx-btn sm" type="button" onClick={toggle} disabled={!!busy}>
            {enabled ? "停止收信" : "开始收信"}
          </button>
        )}
        {msg && <span className={"hs-test-result " + (msg.ok ? "ok" : "err")}>{msg.text}</span>}
      </div>

      <Fold id="mail-advanced" title="高级" summary="收发服务器 · 收信间隔 · 自动起草" nav={false} sub
        defaultOpen={needManual}>
        <div className="hs-hint">服务器留空就用自动认出来的；端口填 0 也是自动。</div>
        <div className="hs-row2">
          <Field label="收信服务器（IMAP）">
            <TxtInput value={adv.imap_host} onChange={(v) => setAdv({ ...adv, imap_host: v })}
              placeholder={det?.imap_host || "imap.example.com"} />
          </Field>
          <Field label="IMAP 端口">
            <NumInput value={adv.imap_port} onChange={(v) => setAdv({ ...adv, imap_port: v })} min={0} max={65535} />
          </Field>
          <Field label="发信服务器（SMTP）">
            <TxtInput value={adv.smtp_host} onChange={(v) => setAdv({ ...adv, smtp_host: v })}
              placeholder={det?.smtp_host || "smtp.example.com"} />
          </Field>
          <Field label="SMTP 端口" hint="465 / 994 走 SSL，587 走 STARTTLS">
            <NumInput value={adv.smtp_port} onChange={(v) => setAdv({ ...adv, smtp_port: v })} min={0} max={65535} />
          </Field>
        </div>
        <Field label="收信间隔">
          <NumInput value={adv.poll} onChange={(v) => setAdv({ ...adv, poll: v })} min={2} max={120} unit="分钟" />
        </Field>
        <label className="hs-toggle-line">
          <input type="checkbox" checked={adv.auto} onChange={(e) => setAdv({ ...adv, auto: e.target.checked })} />
          <span>新的买家消息自动起草回复（仍然要你点「发送」）</span>
        </label>
        <div className="cnx-actions">
          <button className="dsx-btn sm" type="button" onClick={saveAdv} disabled={!!busy}>
            {busy === "adv" ? "保存中…" : "保存"}
          </button>
        </div>
      </Fold>
    </div>
  );
}
