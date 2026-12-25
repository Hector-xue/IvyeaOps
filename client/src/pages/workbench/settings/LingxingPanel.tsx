import { Link } from "react-router-dom";
import { Suspense, useEffect, useState } from "react";
import { lazyRetry } from "../../../lib/lazyRetry";
import { getSettings, patchSettings, type HubSettings } from "../../../api/settings";
import { checkConnection, getConnections, type ConnItem } from "../../../api/connections";
import { errText } from "../../../lib/errText";
import { Field, SecretInput, Tag, TxtInput } from "./fields";
import Fold from "./Fold";
import { ConnStatusBar } from "./ConnStatus";

const LingXingConfig = lazyRetry(() => import("../LingXingConfig"));
const LingxingAccounts = lazyRetry(() => import("./LingxingAccounts"));

/**
 * 领星连接：只问 AppID + AppSecret，点「连接」就真去读一次店铺列表。
 *
 * 两处用到同一个组件 —— 系统配置的「领星」连接卡、我的店铺里齿轮弹窗的「配置」页。
 * 以前那两处各一份表单（凭据填两处、测试按钮两处），改了一处另一处还显示旧值。
 *
 * 连上之后如果领星的数据总开关还关着，就顺手打开（只读）：用户来这里填凭据就是为了
 * 看到数据，连上了还要再去找一个「总开关」是第二个陷阱。只读开关不动任何店铺数据；
 * 写操作仍然另有开关、默认关。已经连着的老用户不经过这条路，开关状态不会被改。
 *
 * @param item / onItem 嵌在连接卡里时由外面传进来；单独用（我的店铺弹窗）时自己去取。
 */
export default function LingxingPanel({ item, onItem }: {
  item?: ConnItem; onItem?: (it: ConnItem) => void;
}) {
  const [own, setOwn] = useState<ConnItem | undefined>(item);
  const cur = item ?? own;
  const setItem = (it: ConnItem) => { setOwn(it); onItem?.(it); };

  const [cfg, setCfg] = useState<Record<string, any> | null>(null);
  const [appid, setAppid] = useState("");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const loadCfg = async () => {
    const s = (await getSettings()).settings || {};
    setCfg(s);
    setAppid(s.lingxing_openapi_appid || "");
  };
  useEffect(() => {
    void loadCfg().catch((e) => setMsg({ ok: false, text: errText(e, "读取配置失败") }));
    if (!item) {
      getConnections()
        .then((r) => setOwn(r.items.find((x) => x.id === "lingxing")))
        .catch(() => undefined);
    }
  }, []);

  const hasSecret = !!cfg?.lingxing_openapi_secret;

  const connect = async () => {
    if (!appid.trim()) { setMsg({ ok: false, text: "先填 AppID" }); return; }
    if (!secret.trim() && !hasSecret) { setMsg({ ok: false, text: "先填 AppSecret" }); return; }
    setBusy("connect"); setMsg(null);
    try {
      const patch: Partial<HubSettings> = { lingxing_openapi_appid: appid.trim() };
      if (secret.trim()) patch.lingxing_openapi_secret = secret.trim();
      await patchSettings(patch);
      setSecret("");
      let it = await checkConnection("lingxing", true);
      if (it.state === "ok" && !cfg?.lingxing_enabled) {
        await patchSettings({ lingxing_enabled: true });
        it = await checkConnection("lingxing", false);
        setMsg({ ok: true, text: "已连上，并打开了只读数据。写操作仍然关着。" });
      }
      setItem(it);
      await loadCfg();
    } catch (e: any) {
      setMsg({ ok: false, text: errText(e, "连接失败") });
    } finally { setBusy(""); }
  };

  const recheck = async () => {
    setBusy("check");
    try { setItem(await checkConnection("lingxing", true)); }
    catch (e: any) { setMsg({ ok: false, text: errText(e, "检查失败") }); }
    finally { setBusy(""); }
  };

  // 单独用的时候外面没有系统配置页的 .hs-page，连接卡那套样式（状态条、折叠项）是挂在
  // 它下面的 —— 自己包一层，不然状态条和「高级设置」都是裸的。
  const body = (
    <div className="cnx-form">
      {/* 嵌在连接卡里时，状态栏由卡片面板画；单独用的时候自己画一条 */}
      {!item && cur && <ConnStatusBar item={cur} busy={busy === "check"} onCheck={recheck} />}
      <div className="cnx-actions">
        <Link className="dsx-btn sm" to="/store?source=web">用本机账号登录领星</Link>
        <span className="hs-hint">查商品库存、销量和售价，无需填写接口凭据。</span>
      </div>
      <strong>领星 API · 广告、利润和完整库存</strong>
      <div className="hs-row2">
        <Field label={<><Tag kind="req">必填</Tag>AppID</>}>
          <TxtInput value={appid} onChange={setAppid} placeholder="领星开放接口的 AppID" />
        </Field>
        <Field label={<><Tag kind="req">必填</Tag>AppSecret</>}>
          <SecretInput value={secret} onChange={setSecret} placeholder={hasSecret ? "已保存，留空不改" : "AppSecret"} />
        </Field>
      </div>
      <div className="hs-hint">
        领星 ERP → 设置 → 开放接口 → 创建应用后拿到这两个值；同一页把本机公网 IP 加进白名单。
      </div>
      <div className="cnx-actions">
        <button className="dsx-btn sm primary" type="button" onClick={connect} disabled={!!busy}>
          {busy === "connect" ? "连接中…" : "连接"}
        </button>
        {msg && <span className={"hs-test-result " + (msg.ok ? "ok" : "err")}>{msg.text}</span>}
      </div>

      {/* 多个领星账号：另一家公司 / 另一个品牌的领星。只有主账号配好之后才有意义 */}
      {hasSecret && (
        <Fold id="lingxing-accounts" title="更多领星账号" summary="另一家公司或品牌的领星，店铺会合并到各板块"
          nav={false} sub>
          <Suspense fallback={<div className="skeleton line lg" />}>
            <LingxingAccounts />
          </Suspense>
        </Fold>
      )}

      {/* 单独用（我的店铺齿轮弹窗）时默认展开：去那里的人多半就是来调执行档位、预热这些的 */}
      <Fold id="lingxing-advanced" title="高级设置" summary="数据开关 · 执行档位 · 预热 · 优化参数 · 复核模型"
        nav={false} sub defaultOpen={!item}>
        <Suspense fallback={<div className="skeleton line lg" />}>
          <LingXingConfig embedded />
        </Suspense>
      </Fold>
    </div>
  );
  return item ? body : <div className="hs-page lx-connect">{body}</div>;
}
