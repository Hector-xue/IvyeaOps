/**
 * 悬浮球上方的 AI 额度小标：平时只显示「最紧的那一家还剩多少」，点开是一张小卡 ——
 * 每家一行（最紧的窗口 + 斜纹进度条 + 多久后重置），底下「刷新」和「看详情」。
 * 不用再专门打开服务器监控。数据和服务器监控那块是同一份（useQuota）。
 */
import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import Icon from "../Icon";
import { ago, levelOf, resetIn, tightest } from "./format";
import { useQuota } from "./useQuota";
import "../../styles/quota.css";

const POP_W = 300;

/** 弹出卡的位置：优先开在小标上方、右边对齐；上方放不下就开在下方；不出左右边界。纯函数。 */
export function popStyle(r: DOMRect, vw: number, vh: number): CSSProperties {
  const right = Math.min(Math.max(8, vw - r.right), vw - POP_W - 8);
  return r.top > 340 ? { right, bottom: vh - r.top + 8 } : { right, top: r.bottom + 8 };
}

export default function QuotaFab() {
  const q = useQuota();
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<CSSProperties>({});
  const btn = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();

  useLayoutEffect(() => {
    if (open && btn.current) setPos(popStyle(btn.current.getBoundingClientRect(), window.innerWidth, window.innerHeight));
  }, [open]);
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
  const worst = q.live[0] || null;
  const ww = worst ? tightest(worst.windows) : null;
  const level = levelOf(ww?.left_pct, q.thresholds);
  const providers = q.view?.providers || [];

  return (
    <>
      <button ref={btn} type="button" className={`qfab lv-${level}${open ? " on" : ""}`}
              onClick={() => setOpen((o) => !o)} aria-expanded={open}
              title={worst && ww ? `AI 额度：${worst.label} ${ww.label}剩 ${Math.round(ww.left_pct)}%` : "AI 额度"}>
        <i className="qfab-dot" />
        <span className="qfab-k">AI</span>
        <b>{ww ? `${Math.round(ww.left_pct)}%` : "—"}</b>
      </button>
      {/* 单独挂到 body：小标的容器带 transform，fixed 子元素会相对它定位，弹出卡就跑偏了 */}
      {open && createPortal(
        <div ref={pop} className="qpop qp" style={pos} role="dialog" aria-label="AI 额度">
          <div className="qpop-hd">
            <b>AI 额度</b>
            <span>{q.view?.refreshed_at ? `${ago(q.view.refreshed_at)}更新` : "还没读过"}</span>
          </div>
          {q.err && <div className="qp-alert">{q.err}</div>}
          <ul className="qpop-list">
            {providers.map((p) => {
              const w = p.status === "ok" ? tightest(p.windows) : null;
              const lv = levelOf(w?.left_pct, q.thresholds);
              return (
                <li key={p.id} className={`qpop-row lv-${lv}`}>
                  <div className="qpop-row-hd">
                    <span className="qpop-name">{p.label}</span>
                    <b className="qpop-pct">{w ? `${Math.round(w.left_pct)}%` : "—"}</b>
                  </div>
                  {w ? (
                    <>
                      <div className={`qp-bar lv-${lv}`}><i style={{ width: `${Math.max(0, Math.min(100, w.left_pct))}%` }} /></div>
                      <div className="qpop-sub">{w.label} · {resetIn(w.resets_at)}</div>
                    </>
                  ) : (
                    <div className="qpop-sub">{p.status === "no_quota" ? "按量计费，没有订阅额度" : p.status === "pending" ? "还没读过" : (p.error || "没读到")}</div>
                  )}
                </li>
              );
            })}
            {!providers.length && <li className="qpop-sub">{q.view ? "没检测到 AI 命令行" : "读取中…"}</li>}
          </ul>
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
