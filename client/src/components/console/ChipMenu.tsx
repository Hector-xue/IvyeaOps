/** 输入框底栏的一颗芯片和它的菜单：工作区、审批档位。 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import Icon from "../Icon";
import Pop from "../Pop";

export type ChipOption = { value: string; label: string; sub?: string; icon?: string; tone?: "calm" | "warn" | "danger" };

export default function ChipMenu({ className = "", icon, label, title, value, options, onChange, footer, openSignal, width = 300 }: {
  className?: string;
  icon: string;
  label: string;
  title: string;
  value: string;
  options: ChipOption[];
  onChange: (v: string) => void;
  /** 列表下面单独的一项（新建工作区）：它是动作，不和选项混排。 */
  footer?: { icon: string; label: ReactNode; onClick: () => void };
  width?: number;
  openSignal?: number;
}) {
  const [open, setOpen] = useState(false);
  const [cursor, setCursor] = useState(0);
  const btn = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const close = useCallback(() => setOpen(false), []);
  const lastSignal = useRef(openSignal);
  useEffect(() => {
    if (lastSignal.current !== openSignal) setOpen(true);
    lastSignal.current = openSignal;
  }, [openSignal]);
  const count = options.length + (footer ? 1 : 0);

  useEffect(() => {
    if (!open) return;
    setCursor(Math.max(0, options.findIndex((o) => o.value === value)));
    const t = window.setTimeout(() => list.current?.focus(), 10);
    return () => window.clearTimeout(t);
    // 只在打开那一下定位；选项引用每次渲染都新，跟着它跑光标就回不来了
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const choose = (i: number) => {
    close();
    if (i < options.length) onChange(options[i].value);
    else footer?.onClick();
    btn.current?.focus();
  };

  return (
    <>
      <button ref={btn} type="button" className={`cc-chip cc-chip-menu ${className}${open ? " is-open" : ""}`} title={title}
              aria-haspopup="menu" aria-expanded={open} aria-label={title} onClick={() => setOpen((o) => !o)}>
        <Icon name={icon} size={14} />
        <span className="cc-chip-label">{label}</span>
        <Icon name="chev-down" size={12} className="cc-chip-chev" />
      </button>
      <Pop anchor={btn} open={open} onClose={close} width={width} label={title} title={title}>
        <div ref={list} className="pop-list" role="menu" tabIndex={-1} onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setCursor((c) => (c + 1) % count); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setCursor((c) => (c - 1 + count) % count); }
          else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choose(cursor); }
        }}>
          {options.map((o, i) => (
            <button key={o.value} type="button" role="menuitemradio" aria-checked={o.value === value} tabIndex={-1}
                    className={"pop-row" + (o.sub || o.icon ? " rich" : "") + (i === cursor ? " cursor" : "") + (o.value === value ? " on" : "") + (o.tone ? " tone-" + o.tone : "")}
                    onMouseEnter={() => setCursor(i)} onClick={() => choose(i)}>
              {o.icon && <span className="pop-ic"><Icon name={o.icon} size={16} /></span>}
              <span className="pop-tx"><b>{o.label}</b>{o.sub && <small>{o.sub}</small>}</span>
              {o.value === value && <Icon name="step-ok" size={15} className="pop-ok" />}
            </button>
          ))}
        </div>
        {footer && (
          <div className="pop-foot">
            <button type="button" className={"pop-row" + (cursor === options.length ? " cursor" : "")} tabIndex={-1}
                    onMouseEnter={() => setCursor(options.length)} onClick={() => choose(options.length)}>
              <span className="pop-ic plain"><Icon name={footer.icon} size={15} /></span>
              <span className="pop-tx"><b>{footer.label}</b></span>
            </button>
          </div>
        )}
      </Pop>
    </>
  );
}
