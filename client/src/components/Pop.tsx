/**
 * 从一个按钮长出来的浮层：桌面贴着按钮开，哪边地方大往哪边开；手机是底部抽屉。
 * 点外面、按 Esc 关，关了焦点还给按钮。任务台芯片、模型选择、收起侧栏后的板块目录共用它。
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";

const MOBILE = "(max-width: 640px)";

export default function Pop({ anchor, open, onClose, width = 320, maxHeight = 460, align = "start", side = "auto", title, label, className = "", children, onKeyDown }: {
  anchor: RefObject<HTMLElement | null>;
  open: boolean;
  onClose: () => void;
  width?: number;
  maxHeight?: number;
  /** 和按钮的左边还是右边对齐。 */
  align?: "start" | "end";
  /** right = 开在按钮右侧（侧栏用）。 */
  side?: "auto" | "right";
  /** 手机抽屉顶上的标题；桌面不显示。 */
  title?: string;
  label: string;
  className?: string;
  children: ReactNode;
  onKeyDown?: (e: React.KeyboardEvent) => void;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const [st, setSt] = useState<CSSProperties>({ visibility: "hidden" });
  const [up, setUp] = useState(false);
  const [sheet, setSheet] = useState(() => window.matchMedia(MOBILE).matches);

  const place = useCallback(() => {
    const el = anchor.current;
    if (!el) return;
    setSheet(window.matchMedia(MOBILE).matches);
    // 全局字号是 #root 的 zoom，浮层挂在 body 上：按钮量到的已经是屏幕坐标，直接用
    const r = el.getBoundingClientRect();
    const vw = window.innerWidth, vh = window.innerHeight, gap = 8, pad = 12;
    const w = Math.min(width, vw - pad * 2);
    if (side === "right") {
      const h = Math.min(maxHeight, vh - pad * 2);
      const real = Math.min(panel.current?.scrollHeight || h, h);
      setUp(false);
      setSt({ position: "fixed", left: Math.round(r.right + gap), top: Math.round(Math.max(pad, Math.min(r.top - 12, vh - real - pad))), width: w, maxHeight: h });
      return;
    }
    const above = r.top - gap - pad, below = vh - r.bottom - gap - pad;
    const goUp = below < Math.min(maxHeight, 300) && above > below;
    const left = Math.max(pad, Math.min(Math.round(align === "end" ? r.right - w : r.left), vw - w - pad));
    setUp(goUp);
    setSt({ position: "fixed", left, width: w, maxHeight: Math.max(160, Math.min(maxHeight, goUp ? above : below)),
      ...(goUp ? { bottom: Math.round(vh - r.top + gap) } : { top: Math.round(r.bottom + gap) }) });
  }, [anchor, width, maxHeight, align, side]);

  useLayoutEffect(() => {
    if (!open) return;
    place();
    const on = () => place();
    window.addEventListener("resize", on);
    window.addEventListener("scroll", on, true);
    return () => { window.removeEventListener("resize", on); window.removeEventListener("scroll", on, true); };
  }, [open, place]);

  useEffect(() => {
    if (!open) return;
    const down = (e: MouseEvent) => {
      const t = e.target as Node;
      if (!panel.current?.contains(t) && !anchor.current?.contains(t)) onClose();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      onClose();
      anchor.current?.focus?.();
    };
    document.addEventListener("mousedown", down);
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("mousedown", down); document.removeEventListener("keydown", key); };
  }, [open, onClose, anchor]);

  if (!open) return null;
  const inner = (
    <div ref={panel} className={`pop ${className}${sheet ? " is-sheet" : ""}${up ? " is-up" : ""}${side === "right" ? " is-side" : ""}`}
         style={sheet ? undefined : st} role="dialog" aria-label={label} onKeyDown={onKeyDown} onMouseDown={(e) => e.stopPropagation()}>
      {sheet && <><i className="pop-grip" />{title && <div className="pop-sheet-t">{title}</div>}</>}
      {children}
    </div>
  );
  return createPortal(sheet ? <div className="pop-back" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>{inner}</div> : inner, document.body);
}
