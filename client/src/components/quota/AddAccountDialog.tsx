/**
 * 添加 / 重新登录一个 AI 命令行账号：服务器在单独的临时目录里起官方的 login 命令，
 * 这里把授权链接给用户，用户在自己浏览器里登录后把验证码贴回来。当前在用的账号全程不受影响。
 *
 * 关掉弹窗 = 放弃这次登录（后端杀掉登录进程、删临时目录）。
 */
import { useEffect, useRef, useState } from "react";
import AppDialog from "../AppDialog";
import Icon from "../Icon";
import { cancelLogin, finishLogin, startLogin, type AccountsView } from "../../api/accounts";
import { errText } from "../../lib/errText";

type Step = "starting" | "code" | "submitting" | "failed";

export default function AddAccountDialog({ provider, label, relogin, onDone, onClose }: {
  provider: string;
  label: string;
  /** 重新登录某个已有账号时给它的显示名（只影响文案） */
  relogin?: string;
  onDone: (v: AccountsView) => void;
  onClose: () => void;
}) {
  const [step, setStep] = useState<Step>("starting");
  const [login, setLogin] = useState<{ login_id: string; url: string } | null>(null);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [err, setErr] = useState("");
  const live = useRef<string>("");          // 还没结束的 login_id：关弹窗 / 卸载时要取消它

  const begin = async () => {
    setStep("starting"); setErr(""); setCode("");
    try {
      const l = await startLogin(provider);
      live.current = l.login_id;
      setLogin(l); setStep("code");
    } catch (e) { setErr(errText(e, "没拿到登录链接")); setStep("failed"); }
  };

  useEffect(() => {
    void begin();
    return () => { if (live.current) void cancelLogin(live.current).catch(() => {}); };
  }, []);

  const submit = async () => {
    if (!login || !code.trim()) return;
    setStep("submitting"); setErr("");
    try {
      const v = await finishLogin(provider, login.login_id, code.trim(), relogin ? "" : name.trim());
      live.current = "";
      onDone(v);
    } catch (e) {
      // 验证码只能用一次，登录进程也已经退出：要重新拿链接
      live.current = "";
      setErr(errText(e, "登录没成功")); setStep("failed");
    }
  };

  return (
    <AppDialog title={relogin ? `重新登录 ${relogin}` : `添加 ${label} 账号`} width={540} onClose={onClose}>
      <div className="acx-dlg">
        <ol className="acx-steps">
          <li className={step === "starting" ? "on" : "done"}>
            <b>打开登录页</b>
            {step === "starting" ? <p>正在服务器上准备登录链接…</p> : login ? (
              <>
                <p>先在浏览器里<strong>退出当前登录的 {label} 账号</strong>（或开一个无痕窗口），再用{relogin ? "这个账号" : "要添加的账号"}登录。</p>
                <a className="qp-btn primary acx-open" href={login.url} target="_blank" rel="noreferrer noopener">
                  打开登录页<Icon name="external" size={13} />
                </a>
              </>
            ) : null}
          </li>
          <li className={step === "code" || step === "submitting" ? "on" : step === "failed" && login ? "on" : ""}>
            <b>贴回验证码</b>
            <p>登录并授权后，页面上会给一串验证码，复制贴到这里。</p>
            <input className="acx-in" value={code} onChange={(e) => setCode(e.target.value)} placeholder="粘贴验证码"
                   disabled={step !== "code"} autoComplete="off" spellCheck={false}
                   onKeyDown={(e) => { if (e.key === "Enter") void submit(); }} />
            {!relogin && (
              <input className="acx-in" value={name} onChange={(e) => setName(e.target.value)} maxLength={40}
                     placeholder="备注名（可不填，比如「二号」）" disabled={step !== "code"} />
            )}
          </li>
        </ol>

        {err && <div className="qp-alert">{err}</div>}
        <p className="acx-note">登录在服务器上单独的临时目录里进行，当前在用的账号和正在跑的任务都不受影响。</p>

        <div className="acx-foot">
          <button type="button" className="qp-btn" onClick={onClose}>取消</button>
          {step === "failed" ? (
            <button type="button" className="qp-btn primary" onClick={() => void begin()}>
              <Icon name="regenerate" size={13} />重新获取登录链接
            </button>
          ) : (
            <button type="button" className="qp-btn primary" disabled={step !== "code" || !code.trim()} onClick={() => void submit()}>
              {step === "submitting" ? <><Icon name="regenerate" size={13} className="qp-spin" />正在登录…</> : "完成"}
            </button>
          )}
        </div>
      </div>
    </AppDialog>
  );
}
