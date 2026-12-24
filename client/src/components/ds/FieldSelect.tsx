import { Fragment, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown, X, type LucideIcon } from "lucide-react";
import { COUNTRY_NAME, FLAG_CODES, FLAG_URL } from "../../lib/marketplaces";
import "./field-select.css";

export type FieldOption = {
  value: string;
  label: string;
  sub?: string;
  group?: string;
  flag?: string;
  icon?: LucideIcon;
};

export function siteOptions(sites: string[]): FieldOption[] {
  return sites.map(value => ({
    value, label: COUNTRY_NAME[value] || value, sub: value,
    flag: FLAG_CODES.has(value === "UK" ? "gb" : value.toLowerCase()) ? FLAG_URL(value) : undefined,
  }));
}

type Props = {
  title: string;
  value: string;
  options: FieldOption[];
  onChange: (next: string) => void;
  className?: string;
  disabled?: boolean;
  placeholder?: string;
  /** 仍可自由输入。建议列表在软键盘上方或输入框旁展开。 */
  editable?: boolean;
  maxLength?: number;
};

/** 表单里的主题选择器。沿用 dsx 菜单，浮层放到 body，避开卡片裁切和容器叠放。 */
export default function FieldSelect({ title, value, options, onChange, className = "", disabled,
  placeholder = "请选择", editable = false, maxLength }: Props) {
  const id = useId();
  const anchor = useRef<HTMLInputElement | HTMLButtonElement | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [cursor, setCursor] = useState(-1);
  const current = options.find(o => o.value === value);
  const items = editable && value && !current
    ? options.filter(o => (o.value + " " + o.label).toLowerCase().includes(value.trim().toLowerCase()))
    : options;
  const show = !!(open && !disabled && items.length);
  const index = cursor < items.length ? cursor : -1;

  function expand() {
    setCursor(editable ? -1 : Math.max(0, items.findIndex(o => o.value === value)));
    setOpen(true);
  }
  function pick(option: FieldOption) {
    setOpen(false);
    if (anchor.current?.matches(":disabled")) return;
    anchor.current?.focus({ preventScroll: true });
    if (option.value !== value) onChange(option.value);
  }
  function keys(e: KeyboardEvent<HTMLElement>) {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "Tab") { setOpen(false); return; }
    if (["ArrowDown", "ArrowUp"].includes(e.key)) {
      e.preventDefault();
      if (!show) expand();
      else setCursor(e.key === "ArrowDown" ? Math.min(index + 1, items.length - 1)
        : index < 0 ? items.length - 1 : Math.max(0, index - 1));
    } else if (show && !editable && (e.key === "Home" || e.key === "End")) {
      e.preventDefault();
      setCursor(e.key === "Home" ? 0 : items.length - 1);
    } else if (show && index >= 0 && (e.key === "Enter" || (!editable && e.key === " "))) {
      e.preventDefault();
      pick(items[index]);
    }
  }

  useLayoutEffect(() => {
    const button = anchor.current;
    if (!open || !button) return;
    if (disabled) { setOpen(false); return; }
    const involves = (e: Event) => button.contains(e.target as Node) || panel.current?.contains(e.target as Node);
    const outside = (e: Event) => { if (!involves(e)) setOpen(false); };
    const escape = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape" || e.isComposing) return;
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
      button.focus({ preventScroll: true });
    };
    // 空间小就向上展开。浏览器缩放、侧栏收起和软键盘都可能改变锚点。
    const viewport = window.visualViewport;
    const position = () => {
      const menu = panel.current;
      if (!menu) return;
      const r = button.getBoundingClientRect();
      const top = viewport?.offsetTop ?? 0;
      const height = viewport?.height ?? innerHeight;
      const vw = document.documentElement.clientWidth;
      if (!r.width || r.bottom < top || r.top > top + height || button.matches(":disabled")) {
        setOpen(false);
        return;
      }
      const w = Math.min(vw - 20, Math.max(r.width, 240));
      const below = top + height - r.bottom - 12;
      const above = r.top - top - 12;
      const up = below < 252 && above > below;
      Object.assign(menu.style, {
        width: w + "px",
        left: Math.max(10, Math.min(r.left, vw - w - 10)) + "px",
        top: up ? "auto" : r.bottom + 6 + "px",
        bottom: up ? innerHeight - r.top + 6 + "px" : "auto",
        maxHeight: Math.max(72, Math.min(398, up ? above : below)) + "px",
      });
    };
    position();
    const resize = new ResizeObserver(position);
    resize.observe(button);
    // 主题切换会改变页头和侧栏的留白，按钮本身可能没有变大或变小。
    const theme = new MutationObserver(position);
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-skin", "data-family"] });
    window.addEventListener("resize", position);
    window.addEventListener("scroll", position, true);
    viewport?.addEventListener("resize", position);
    viewport?.addEventListener("scroll", position);
    window.addEventListener("keydown", escape, true);
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("focusin", outside);
    return () => {
      resize.disconnect();
      theme.disconnect();
      window.removeEventListener("resize", position);
      window.removeEventListener("scroll", position, true);
      viewport?.removeEventListener("resize", position);
      viewport?.removeEventListener("scroll", position);
      window.removeEventListener("keydown", escape, true);
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("focusin", outside);
    };
  }, [open, show, disabled]);
  useLayoutEffect(() => {
    if (show && index >= 0) document.getElementById(id + "-" + index)?.scrollIntoView({ block: "nearest" });
  }, [id, index, show]);

  const attrs = {
    role: "combobox", "aria-label": title, "aria-expanded": show, "aria-controls": show ? id : undefined,
    "aria-activedescendant": show && index >= 0 ? id + "-" + index : undefined,
    disabled, value, onKeyDown: keys,
  };
  return <>
    {editable ? <input {...attrs} className={className} aria-autocomplete="list" autoComplete="off"
      placeholder={placeholder} maxLength={maxLength} ref={el => { anchor.current = el; }}
      spellCheck={false} onClick={expand} onChange={e => { setCursor(-1); setOpen(true); onChange(e.target.value); }}/>
      : <button {...attrs} type="button" ref={el => { anchor.current = el; }}
          className={"dsx-picker dsx-field-select " + className + (show ? " open" : "")}
          onClick={e => { e.stopPropagation(); if (open) setOpen(false); else expand(); }}>
          {current?.flag && <img src={current.flag} alt=""/>}
          <span className="dsx-picker-label">{current?.label ?? placeholder}</span>
          <ChevronDown className="dsx-picker-chev" size={15}/>
        </button>}
    {show && createPortal(<>
      {!editable && <div className="dsx-field-shade" aria-hidden onClick={e => e.stopPropagation()}/>}
      <div ref={panel} className={"dsx-pop dsx-menu dsx-field-popup" + (editable ? " editable" : "")}
        onMouseDown={e => e.preventDefault()} onClick={e => e.stopPropagation()}>
        {!editable && <div className="dsx-field-head"><strong>{title}</strong>
          <button type="button" tabIndex={-1} aria-label="关闭选项" onClick={() => setOpen(false)}><X size={18}/></button>
        </div>}
        <div role="listbox" id={id} aria-label={title} className="dsx-field-list">
          {items.map((item, i) => <Fragment key={item.value}>
            {item.group && item.group !== items[i-1]?.group &&
              <div className="dsx-menu-group" role="presentation">{item.group}</div>}
            <button type="button" role="option" id={id + "-" + i} tabIndex={-1} value={item.value}
              className={"dsx-menu-item" + (item.value === value ? " on" : "")}
              aria-selected={item.value === value} data-cursor={i === index} onClick={() => pick(item)}>
              {item.icon && <item.icon size={17} aria-hidden/>}
              {item.flag && <img src={item.flag} alt=""/>}
              <span className="dsx-menu-text">{item.label}{item.sub && <small>{item.sub}</small>}</span>
              {item.value === value && <Check size={16} aria-hidden/>}
            </button>
          </Fragment>)}
        </div>
      </div>
    </>, document.body)}
  </>;
}
