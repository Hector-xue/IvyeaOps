/**
 * 悬浮球上方的 AI 额度小标：平时显示最紧的那一家「5 小时 / 本周」各用了多少（和官方一样看已用），
 * 点开是一张小卡 —— 每家一块：标志 + 名字，下面每个窗口一条（已用 % + 斜纹进度条 + 多久后重置），
 * 底下「刷新」和「看详情」。数据和服务器监控那块是同一份（useQuota）。
 * 存了多个账号时（管理员）：那家的标题旁写当前是哪个号；快用完了直接给一个「切到 xx」，点一下就切。
 *
 * 小标显示谁见 format.pickChip（全局智能体在用且有额度的优先，用完的那家不霸着小标）；列表顺序见
 * format.rankProviders（能用的在上，没登录 / 登录失效的收成一行一家沉到最下面，没装没配的不列）。
 * 按量计费的（DeepSeek）没有窗口，写余额和现在是高峰还是空闲时段。
 */
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import Icon from "../Icon";
import type { QuotaProvider } from "../../api/quota";
import { ago, levelOf, money, resetIn, sessionWindow, tariffText, tightest, usedText, weeklyWindow } from "./format";
import ProviderMark from "./ProviderMark";
import { useAccounts } from "./useAccounts";
import { useQuota } from "./useQuota";
import { useFabPos } from "../../lib/fabPosition";
import "../../styles/quota.css";

const POP_W = 320;

/** 弹出卡的位置（纯函数）：跟着小标走 —— 小标在屏幕右半边就和它右边对齐、往左展开，在左半边就左边对齐、
 *  往右展开；优先开在上方，上方放不下就开在下方；不出左右边界。
 *  以前永远右对齐、而且只在打开那一刻算一次：浮标拖到左边后弹窗还留在右边（2026-12-10 用户截图）。 */
export function popStyle(r: Pick<DOMRect, "left" | "right" | "top" | "bottom">, vw: number, vh: number): CSSProperties {
  const maxEdge = Math.max(8, vw - POP_W - 8);
  const onRight = (r.left + r.right) / 2 >= vw / 2;
  const x: CSSProperties = onRight
    ? { right: Math.min(Math.max(8, vw - r.right), maxEdge) }
    : { left: Math.min(Math.max(8, r.left), maxEdge) };
  return r.top > 340 ? { ...x, bottom: vh - r.top + 8 } : { ...x, top: r.bottom + 8 };
}

export default function QuotaFab() {
  const q = useQuota();
  const [open, setOpen] = useState(false);
  // 只在小卡打开时读账号（不是管理员时接口 403，hidden 后什么都不显示）
  const acc = useAccounts(open);
  const [switched, setSwitched] = useState("");
  const [pos, setPos] = useState<CSSProperties>({});
  const btn = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();
  // 浮标的位置（球和小标共用一份）：打开着的时候拖走，弹窗跟着重新摆
  const fabPos = useFabPos();

  useLayoutEffect(() => {
    if (!open) return;
    const place = () => { if (btn.current) setPos(popStyle(btn.current.getBoundingClientRect(), window.innerWidth, window.innerHeight)); };
    place();
    // 小标在上 / 在下的切换、窗口尺寸变化都会挪按钮：下一帧再量一次，量的是落定后的位置
    const raf = requestAnimationFrame(place);
    window.addEventListener("resize", place);
    return () => { cancelAnimationFrame(raf); window.removeEventListener("resize", place); };
  }, [open, fabPos]);
  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => {
      if (!pop.current?.contains(e.target as Node) && !btn.current?.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [open]);

  // 接口不通（比如不是管理员、或后端没这个接口）就不露面：小标不该变成一个报错按钮
  if (!q.view && q.err) return null;
  const worst = q.chip;
  const ww = worst ? tightest(worst.windows) : null;
  const level = levelOf(ww?.left_pct, q.thresholds);
  const providers = q.ranked.filter((p) => p.status !== "error");
  const broken = q.ranked.filter((p) => p.status === "error");
  // 小标上的两个数：这一家的 5 小时、本周；某一档没有就只显示另一档，都没有就显示最紧的那档
  const sw = worst ? sessionWindow(worst.windows) : null;
  const wk = worst ? weeklyWindow(worst.windows) : null;
  const chips = [sw && { k: "5h", w: sw }, wk && { k: "周", w: wk }].filter(Boolean) as { k: string; w: typeof ww }[];
  if (!chips.length && ww) chips.push({ k: "AI", w: ww });

  return (
    <>
      <button ref={btn} type="button" className={`qfab lv-${level}${open ? " on" : ""}`}
              onClick={() => setOpen((o) => !o)} aria-expanded={open}
              title={worst ? `AI 额度（已用）：${worst.label} ` + chips.map((c) => `${c.w!.label} ${usedText(c.w!)}`).join("，") : "AI 额度"}>
        {worst ? <ProviderMark id={worst.id} label={worst.label} size={18} /> : <i className="qfab-dot" />}
        {chips.length ? chips.map((c, i) => (
          <span key={c.k} className={"qfab-chip lv-" + levelOf(c.w!.left_pct, q.thresholds)}>
            {i > 0 && <i className="qfab-sep" />}<span className="qfab-k">{c.k}</span><b>{usedText(c.w!)}</b>
          </span>
        )) : <><span className="qfab-k">AI</span><b>—</b></>}
      </button>
      {/* 单独挂到 body：小标的容器带 transform，fixed 子元素会相对它定位，弹出卡就跑偏了 */}
      {open && createPortal(
        <div ref={pop} className="qpop qp" style={pos} role="dialog" aria-label="AI 额度">
          <div className="qpop-hd">
            <b>AI 额度</b>
            <span>{q.view?.refreshed_at ? `${ago(q.view.refreshed_at)}更新` : "还没读过"}</span>
          </div>
          {q.err && <div className="qp-alert">{q.err}</div>}
          {acc.err && !acc.hidden && <div className="qp-alert">{acc.err}</div>}
          {switched && <div className="acx-done"><span>{switched}</span></div>}
          <ul className="qpop-list">
            {providers.map((p) => {
              const lv = levelOf(p.status === "ok" ? tightest(p.windows)?.left_pct : null, q.thresholds);
              return (
                <li key={p.id} className={`qpop-row lv-${lv}`}>
                  <div className="qpop-row-hd">
                    <ProviderMark id={p.id} label={p.label} size={20} />
                    <span className="qpop-name">{p.label}</span>
                    {p.in_use && <span className="qpop-use" title="全局智能体现在用的就是它">在用</span>}
                    {p.plan && <span className="qpop-plan">{p.plan}</span>}
                  </div>
                  {(() => {
                    const ap = acc.hidden ? null : acc.view?.providers.find((x) => x.id === p.id);
                    if (!ap || ap.accounts.length < 2) return null;
                    const cur = ap.accounts.find((a) => a.active);
                    const sug = ap.accounts.find((a) => a.id === ap.suggest);
                    return (
                      <>
                        {cur && <span className="qpop-acct">当前账号：{cur.label}</span>}
                        {sug && (
                          <div className="qpop-switch">
                            <span>{sug.label} 还剩 {Math.round(sug.usable_left ?? 0)}%</span>
                            <button type="button" className="qp-btn primary" disabled={!!acc.busy}
                                    onClick={async () => {
                                      if (await acc.switchTo(p.id, sug.id)) {
                                        setSwitched(`已切到 ${sug.label}，正在跑的会话下一条消息起生效`);
                                        window.setTimeout(q.reload, 4000); window.setTimeout(q.reload, 12000);
                                      }
                                    }}>
                              {acc.busy === "switch:" + sug.id ? "切换中…" : `切到 ${sug.label}`}
                            </button>
                          </div>
                        )}
                      </>
                    );
                  })()}
                  {p.status === "ok" && p.windows.length ? p.windows.map((w) => {
                    const wl = levelOf(w.left_pct, q.thresholds);
                    return (
                      <div key={w.key} className={`qpop-win lv-${wl}`}>
                        <div className="qpop-win-top"><span>{w.label}</span><b className="qpop-pct">{usedText(w)}</b></div>
                        <div className={`qp-bar lv-${wl}`}><i style={{ width: `${Math.max(0, Math.min(100, w.used_pct))}%` }} /></div>
                        <div className="qpop-sub">剩 {Math.round(w.left_pct)}% · {resetIn(w.resets_at)}</div>
                      </div>
                    );
                  }) : p.balance?.length ? <BalanceLines p={p} /> : (
                    <div className="qpop-sub">{p.status === "no_quota" ? "按量计费，没有订阅额度" : p.status === "pending" ? "还没读过" : (p.error || "没读到")}</div>
                  )}
                </li>
              );
            })}
            {!providers.length && !broken.length && <li className="qpop-sub">{q.view ? "没检测到 AI 命令行" : "读取中…"}</li>}
          </ul>
          {broken.length > 0 && (
            <ul className="qpop-broken" aria-label="没登录或读不到的">
              {broken.map((p) => (
                <li key={p.id} title={p.next_step || p.error || ""}>
                  <ProviderMark id={p.id} label={p.label} size={16} />
                  <span className="qpop-name">{p.label}</span>
                  <span className="qpop-why">{shortWhy(p)}</span>
                </li>
              ))}
            </ul>
          )}
          <div className="qpop-ft">
            <button type="button" className="qp-btn" onClick={() => void q.refresh()} disabled={q.busy}>
              <Icon name="regenerate" size={13} className={q.busy ? "qp-spin" : ""} />{q.busy ? "正在读…" : "刷新"}
            </button>
            <button type="button" className="qp-btn" onClick={() => { setOpen(false); navigate("/servmon#quota"); }}>
              看详情<Icon name="arrow-right" size={13} />
            </button>
          </div>
        </div>,
        document.body,
      )}
    </>
  );
}

/** 按量计费那几家：余额（多币种各一行）+ 现在是高峰还是空闲时段。 */
function BalanceLines({ p }: { p: QuotaProvider }) {
  const t = p.tariff ? tariffText(p.tariff) : null;
  return (
    <div className={"qpop-bal" + (p.balance_ok === false ? " lv-bad" : "")}>
      <div className="qpop-win-top">
        <span>余额</span>
        <b className="qpop-pct">{(p.balance || []).map(money).join(" · ")}</b>
      </div>
      {p.balance_ok === false && <div className="qpop-sub">余额不够调用了，先去充值</div>}
      {t && <div className={"qpop-sub qpop-tariff" + (t.peak ? " is-peak" : "")} title={p.tariff?.note || ""}>{t.text}</div>}
    </div>
  );
}

/** 一行说清是哪种问题（细节在悬停提示里）。 */
function shortWhy(p: QuotaProvider): string {
  switch (p.error_kind) {
    case "not_logged_in": return "没登录";
    case "auth_expired": return "登录失效";
    case "bad_key": return "Key 失效";
    case "timeout": return "没回答";
    case "unsupported": return "版本读不了额度";
    case "network": return "连不上";
    default: return "读不到";
  }
}
