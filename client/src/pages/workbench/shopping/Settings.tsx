import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Button, Notice, Pill, Skeleton } from "../../../components/ds";
import { shopping, type Settings } from "../../../api/shopping";
import { useConfirm } from "../../../components/ConfirmDialog";
import { errText } from "../../../lib/errText";
import "./shopping.css";

export default function ShoppingSettings() {
  const [settings,set] = useState<Settings>();
  const [limit,setLimit] = useState("");
  const [reserve,setReserve] = useState("");
  const [pending,wait] = useState("");
  const [message,info] = useState("");
  const [error,fail] = useState("");
  const token = useRef<HTMLInputElement>(null);
  const confirm = useConfirm();
  const [dirty,edit] = useState(false);

  function load(next: Settings) {
    set(next);
    setLimit(String(next.daily_limit));
    setReserve(String(next.reserve));
    edit(false);
  }
  useEffect(() => {
    let current = true;
    shopping.settings().then(o => { if(current) load(o); }).catch(e => { if(current) fail(errText(e)); });
    return () => { current=false; };
  }, []);

  async function request(action: "check" | "save" | "clear") {
    if (pending) return;
    if(action==="clear" && !await confirm({title:"清除本机密钥？",message:"清除后无法继续采集。已保存的任务、计划和历史记录会保留。",confirmText:"清除密钥",danger:true}))return;
    wait(action); info(""); fail("");
    const key = token.current?.value.trim();
    try {
      const next = action === "check" ? await shopping.check() :
        await shopping.saveSettings({daily_limit:Number(limit),reserve:Number(reserve),...(action==="clear"?{api_key:""}:key && !settings?.env ? {api_key:key} : {})});
      load(next);
      if (token.current) token.current.value="";
      info(action==="clear"?"密钥已清除":action === "save" ? "设置已保存" : "连接成功，已更新余额");
      window.dispatchEvent(new Event("shopping-settings"));
    } catch(e) {
      fail(key ? "保存失败，请检查密钥和预算数值后重试。" : errText(e));
    } finally { wait(""); }
  }

  if (!settings) return error ? <Notice tone="bad">{error}</Notice> : <Skeleton/>;
  return <div className="shp-settings shp-stack">
    <div className="shp-row">
      <Pill dot tone={settings.configured ? "good" : "warn"}>{settings.env ? "已由环境变量配置" : settings.configured ? "已配置" : "未配置"}</Pill>
      <b>可用 {settings.balance ?? "—"} 积分</b>
      <span>今日已占用 {settings.today} · 累计消耗 {settings.spent} 积分</span>
      {!!settings.checked && <small>上次查询 {new Date(settings.checked*1000).toLocaleString("zh-CN")}</small>}
    </div>
    <form autoComplete="off" className="shp-stack" onSubmit={e=>{e.preventDefault();void request("save");}}>
      <fieldset className="shp-settings-fields" disabled={!!pending}>
        <label>Pangolinfo API Key
          <input ref={token} autoComplete="new-password" spellCheck={false} disabled={settings.env} type="password"
            placeholder={settings.env ? "使用服务器环境变量" : settings.configured ? "留空保留当前密钥" : "粘贴 API Key"}
            onChange={()=>edit(true)} />
        </label>
        <label>每日上限（积分）<input type="number" value={limit} min="0" step="1" required onChange={e=>{edit(true);setLimit(e.target.value);}}/></label>
        <label>保留积分<input type="number" value={reserve} min="0" step="1" required onChange={e=>{edit(true);setReserve(e.target.value);}}/></label>
      </fieldset>
      <small>每次 Alexa 采集预计 {settings.unit_cost} 积分。每日预算按 UTC 重置，上限为 0 时暂停采集。测试连接只查询余额。定时监测在各任务内单独开启。</small>
      {settings.warning && <Notice tone="warn">{settings.warning}</Notice>}
      {error && <Notice tone="bad">{error}</Notice>}
      {message && !dirty && <span role="status">{message}</span>}
      <div className="shp-row">
        <Button type="submit" disabled={!!pending || !dirty} kind="primary">{pending==="save"?"保存中…":"保存设置"}</Button>
        <Button disabled={!!pending || dirty || !settings.configured} onClick={()=>void request("check")}>{pending==="check"?"正在查询…":"测试连接并查余额"}</Button>
        {settings.configured&&!settings.env&&<Button disabled={dirty||!!pending} kind="ghost" onClick={()=>void request("clear")}>清除密钥</Button>}
        <Link to="/shopping" className="shp-link">打开监测看板</Link>
      </div>
    </form>
  </div>;
}
