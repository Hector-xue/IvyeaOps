import { FormEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { login, me, register } from "../api/client";
import { errText } from "../lib/errText";

type Mode = "login" | "register";

export default function Login() {
  const [mode, setMode] = useState<Mode>("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const navigate = useNavigate();

  // 已经登录的人（书签、浏览器回退、别处的登出链接）打开 /login 时直接送回工作台，
  // 而不是再摆一个登录框让人以为自己被登出了。只认 me() 成功；失败一律留在这页。
  useEffect(() => {
    let cancelled = false;
    me().then(() => { if (!cancelled) navigate("/", { replace: true }); }).catch(() => { /* 没登录，正常显示登录框 */ });
    return () => { cancelled = true; };
  }, [navigate]);

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      if (mode === "login") {
        await login(username.trim(), password);
        navigate("/");
      } else {
        const r = await register(username.trim(), password);
        setNotice(r.message || "注册成功，待管理员审批");
        setMode("login");
        setPassword("");
      }
    } catch (err: any) {
      setError(errText(err, mode === "login" ? "登录失败" : "注册失败"));
    } finally {
      setLoading(false);
    }
  };

  const isReg = mode === "register";

  return (
    <div className="login-wrap">
      {/* 品牌区：只有常春藤主题、宽屏才显示（refine.css）。纯装饰，读屏跳过。 */}
      <aside className="login-art" aria-hidden>
        <div className="login-art-brand"><img src="/ivyea-logo.png" alt="" />IvyeaOps</div>
        <div className="login-art-copy">
          <div className="login-art-title">意念所至，行动随行</div>
          <div className="login-art-sub">亚马逊运营工作台</div>
        </div>
        <div className="login-art-viz">
          {[38, 52, 46, 64, 58, 76, 70, 88].map((h, i) => <i key={i} style={{ height: `${h}%` }} />)}
        </div>
      </aside>
      <form className="login-box" onSubmit={onSubmit}>
        <div className="login-brand">
          <img src="/ivyea-logo.png" alt="" className="login-logo" />
          <span>IvyeaOps</span>
        </div>
        <h1>{isReg ? "注册账号" : "欢迎回来"}</h1>
        <p className="login-sub">{isReg ? "注册后需要管理员审批才能登录。" : "亚马逊运营工作台"}</p>

        <label htmlFor="login-user">{isReg ? "邮箱" : "账号或邮箱"}</label>
        <input
          id="login-user"
          className="inp"
          autoFocus
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          placeholder={isReg ? "you@company.com" : ""}
          autoComplete={isReg ? "email" : "username"}
        />

        <label htmlFor="login-pass">密码{isReg && "（至少 8 位）"}</label>
        <input
          id="login-pass"
          className="inp"
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete={isReg ? "new-password" : "current-password"}
        />

        {error && <div className="err" role="alert">{error}</div>}
        {notice && <div className="login-notice" role="status">{notice}</div>}

        <button type="submit" disabled={loading || !username.trim() || !password}>
          {loading
            ? <><span className="spin" style={{ marginRight: 8 }} />{isReg ? "提交中…" : "登录中…"}</>
            : (isReg ? "注册" : "登录")}
        </button>

        <div className="login-switch">
          {isReg ? (
            <>已有账号？<a role="button" tabIndex={0} onClick={() => { setMode("login"); setError(null); }}>去登录</a></>
          ) : (
            <>没有账号？<a role="button" tabIndex={0} onClick={() => { setMode("register"); setError(null); setNotice(null); }}>注册一个</a></>
          )}
        </div>
      </form>
    </div>
  );
}
