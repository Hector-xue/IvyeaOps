/**
 * 门道社区市场 —— 「能力市场」的第一个子页，也是默认打开的那个。
 *
 * 为什么排第一：打开「能力市场」看到的第一屏，应该是"我能拿到什么新东西"，
 * 而不是"我本地已经有什么" —— 后者用户本来就知道。社区是这个产品唯一的外部
 * 供给来源，把它排在最前面，顺带也给门道社区带流量。
 *
 * ``embedded`` 为真时不画自己的大标题（外层 tab 已经有了），只留一行统计与
 * 去社区的入口。
 *
 * 三个刻意的取舍
 * --------------
 * * **B 类（含可执行代码）照常列出，但不给安装按钮。** 之前的做法是干脆过滤掉，
 *   结果是用户以为社区里根本没有代码类技能 —— 而那恰恰是最有价值的一批。现在
 *   列出来并写清楚"为什么现在还装不了"，比假装它不存在诚实。
 * * **中文简介优先。** 技能库里绝大多数 SKILL.md 本来就带 description_zh，
 *   只显示英文等于把已经写好的中文丢掉。
 * * **下载量摆在卡片上。** 在一个陌生目录里，"多少人装过"是普通用户唯一能用的
 *   信号。
 */
import Icon from "../../components/Icon";
import { Notice } from "../../components/ds";
import { useCallback, useEffect, useState } from "react";
import {
  marketBrowse, marketDetail, marketDownloadUrl, marketInstall, marketPreview,
  marketStatus, marketUninstall,
  type MarketDetail, type MarketItem, type MarketStatus,
} from "../../api/client";
import { errText } from "../../lib/errText";
import { lockBodyScroll } from "../../lib/scrollLock";

const MENDAO_URL = "https://mendao.ivyea.com";

function Badge({ children, tone = "" }: { children: React.ReactNode; tone?: string }) {
  return <span className={"mk-badge" + (tone ? " mk-badge-" + tone : "")}>{children}</span>;
}

export default function CommunityMarket({ embedded = false }: { embedded?: boolean }) {
  const [status, setStatus] = useState<MarketStatus | null>(null);
  const [items, setItems] = useState<MarketItem[]>([]);
  const [total, setTotal] = useState(0);
  const [q, setQ] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<MarketDetail | null>(null);
  const [installing, setInstalling] = useState("");
  const [uninstalling, setUninstalling] = useState("");

  const load = useCallback(async (query = "") => {
    setBusy(true);
    try {
      const st = await marketStatus();
      setStatus(st);
      if (!st.enabled) return;
      const res = await marketBrowse({ q: query, sort: "hot" });
      setItems(res.items || []);
      setTotal(res.total || 0);
      setErr("");
    } catch (e) {
      setErr(errText(e, "连不上门道社区"));
    } finally { setBusy(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  // 弹层开着的时候：锁掉背景滚动（否则滚轮会穿透到底下那一长列卡片），
  // 并让 Esc 能关 —— 一个只能靠点空白关闭的弹层，在键盘上是死的。
  useEffect(() => {
    if (!open) return;
    const unlock = lockBodyScroll();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(null); };
    document.addEventListener("keydown", onKey);
    return () => { unlock(); document.removeEventListener("keydown", onKey); };
  }, [open]);

  const install = async (item: MarketItem) => {
    setInstalling(item.slug);
    setErr("");
    try {
      const version = item.latest || "";
      const pv = await marketPreview(item.slug, version);
      if (!pv.manifest.installable) {
        setErr(`这个技能没通过本地安全检查：${pv.manifest.blockers.join("；")}`);
        return;
      }
      await marketInstall(item.slug, version, pv.confirm_token);
      await load(q);
    } catch (e) {
      setErr(errText(e, "安装失败"));
    } finally { setInstalling(""); }
  };

  const uninstall = async (slug: string) => {
    if (uninstalling || installing) return;
    setUninstalling(slug);
    setErr("");
    try {
      const receipt = await marketUninstall(slug);
      if (receipt?.ok !== true || receipt.slug !== slug) throw new Error("未收到对应技能的卸载回执");
      await load(q);
    } catch (e) {
      setErr("卸载结果未确认，请刷新核对后再试。" + errText(e, "无法获取卸载回执"));
    } finally {
      setUninstalling("");
    }
  };

  if (status && !status.enabled) {
    return (
      <div className={embedded ? "mk-wrap mk-wrap-embed" : "mk-wrap"}>
        <div className="mk-empty">
          <b>门道社区市场还没开启</b>
          <p>
            它会向门道社区发起请求，而 IvyeaOps 的默认立场是<b>数据不出你的机器</b>，
            所以不替你打开。开启后也只在你主动浏览或安装时联网 —— 请求匿名、
            不带机器标识、不回传任何使用统计。
          </p>
          <a className="mk-btn mk-btn-primary" href="/hub-settings">去系统配置开启</a>
        </div>
      </div>
    );
  }

  return (
    <div className={embedded ? "mk-wrap mk-wrap-embed" : "mk-wrap"}>
      <div className="mk-head">
        <div>
          {!embedded && <h2>门道社区市场</h2>}
          <p>
            {total} 个技能
            <a href={MENDAO_URL} target="_blank" rel="noreferrer"> · 去门道社区看看</a>
          </p>
        </div>
        <span className="dsx-search">
          <Icon name="search" size={14} />
          <input className="dsx-input" placeholder="搜索技能，回车" value={q}
                 onChange={(e) => setQ(e.target.value)}
                 onKeyDown={(e) => { if (e.key === "Enter") void load(q); }} />
        </span>
      </div>

      {/* 免责声明。**社区内容没有经过官方审计**，这件事必须写在用户看得见的地方，
          而不是埋在某个协议页里 —— 静态检查挡得住直接调用，挡不住足够绕的写法。
          说清楚边界，比让人以为「上架 = 已审核」安全得多。 */}
      <Notice tone="warn">社区技能<b>未经官方审计</b>。安装前会列出它要的权限，请自行判断。</Notice>

      {err && <div className="mk-err" role="alert">{err}</div>}
      {busy && items.length === 0 && <div className="mk-empty">加载中…</div>}

      <div className="mk-grid">
        {items.map((s) => {
          const isB = s.class === "B";
          const installed = status?.installed?.[s.slug];
          return (
            <div className={"mk-card" + (isB ? " mk-card-b" : "")} key={s.slug}>
              <div className="mk-card-top">
                <i className="capx-ic"><Icon name="skill" size={15} /></i>
                <b>{s.title || s.slug}</b>
                {s.origin === "shared" && <Badge>社区分享</Badge>}
                {isB && <Badge tone="warn">含可执行代码</Badge>}
                {installed && <Badge tone="ok">已安装</Badge>}
              </div>
              {/* 中文优先，没有才退回英文 */}
              <div className="mk-card-desc">{s.summary_zh || s.summary || s.slug}</div>
              <div className="mk-card-meta">
                <span title="有多少人装过 —— 在一个陌生目录里，这是普通用户唯一能用的信号">
                  <Icon name="download" size={12} /> {s.install_count ?? 0}
                </span>
                {s.category && <span>{s.category}</span>}
                {s.original_author && <span title="原作者">{s.original_author.slice(0, 26)}</span>}
              </div>
              <div className="mk-card-actions">
                <button className="mk-btn" onClick={async () => {
                  try { setOpen(await marketDetail(s.slug)); }
                  catch (e) { setErr(errText(e, "读不到详情")); }
                }}>看详情</button>
                {/* 安装包直链对所有技能都给。**"不一键装"不等于"不能用"** ——
                    下下来自己看一眼脚本、自己放进技能库，这条路必须留着，
                    否则"出于安全考虑不支持"就成了纯粹的功能缺失。 */}
                <a className="mk-btn" download
                   href={marketDownloadUrl(s.slug, s.latest || "1.0.0")}
                   title="下载安装包，可自行审阅后手动放入技能库">下载</a>
                {isB && !status?.allow_class_b ? (
                  <span className="mk-note"
                        title="含可执行脚本。默认不给一键安装；在「系统配置 → 能力市场」里可以打开，打开后每次安装仍会逐条列出脚本让你确认">
                    需手动安装
                  </span>
                ) : installed ? (
                  <button className="mk-btn" disabled={!!uninstalling || !!installing}
                          aria-busy={uninstalling === s.slug} onClick={() => uninstall(s.slug)}>卸载</button>
                ) : (
                  <button className="mk-btn mk-btn-primary" disabled={!!uninstalling || !!installing}
                          onClick={() => install(s)}>
                    {installing === s.slug ? "安装中…" : "安装"}
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {open && (
        <div className="mk-modal" role="dialog" aria-modal="true"
             onClick={() => setOpen(null)}>
          <div className="mk-modal-body" onClick={(e) => e.stopPropagation()}>
            {/* 头部钉住不滚：正文可能很长，滚下去之后还要能一眼找到关闭 */}
            <div className="mk-modal-head">
              <b>{open.title || open.slug}</b>
              <button className="mk-btn" onClick={() => setOpen(null)}>关闭</button>
            </div>
            <div className="mk-modal-scroll">
            <div className="mk-modal-meta">
              <span>↓ {open.install_count ?? 0} 次安装</span>
              <span>{open.class === "B" ? "含可执行代码" : "纯提示词"}</span>
              {open.license && <span>{open.license}</span>}
              {open.original_author && <span>作者：{open.original_author}</span>}
              {open.source_url && open.source_url.startsWith("http") && (
                <a href={open.source_url} target="_blank" rel="noreferrer">出处</a>
              )}
            </div>
            {open.summary_zh && <p className="mk-modal-sum">{open.summary_zh}</p>}
            {/* 正文原样显示。**不把可执行脚本铺出来** —— 详情页只回答"这东西是
                干什么的"；把代码贴上去会给人一种"我已经审过了"的错觉。 */}
            <pre className="mk-modal-md">{open.body_md || "（这个技能没有提供说明正文）"}</pre>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
