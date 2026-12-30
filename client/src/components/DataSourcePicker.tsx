import Icon from "./Icon";
import { keepInView } from "../lib/keepInView";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useDataSources, dataSourceMeta, type DataSourceId, type DataSourceSurface } from "../lib/dataSource";
import { ALL_SOURCES_LABEL } from "../lib/sourceScope";
import type { InsightChoice } from "../api/insight";
import { openSettings } from "../lib/settingsNav";
import { useAuth } from "../App";
import { useNavigate } from "react-router-dom";
import { spriteHistoryOption } from "../lib/spriteHistory";

// Shared market-data source dropdown for 首页 / 市场调研 / 打法推荐.
// Availability is evaluated per surface so a source can never appear active on
// a page whose backend would silently use a different provider.
export default function DataSourcePicker({
  value,
  onChange,
  disabled,
  surface = "market",
  all,
}: {
  value: DataSourceId;
  onChange: (id: DataSourceId) => void;
  disabled?: boolean;
  surface?: DataSourceSurface;
  /** 第一项「全部已接的」（lib/sourceScope，ADR-0072）。不给 = 没有这一项（市场看板） */
  all?: { on: boolean; choice: InsightChoice; onPick: () => void };
}) {
  const [open, setOpen] = useState(false);
  const navigate = useNavigate();
  const {role} = useAuth();
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", h);
    document.addEventListener("keydown", k);
    return () => { document.removeEventListener("mousedown", h); document.removeEventListener("keydown", k); };
  }, [open]);

  useLayoutEffect(() => {
    const wrap = ref.current;
    const menu = wrap?.querySelector<HTMLElement>(".dsx-source-menu");
    if (!open || !wrap || !menu) return;
    function fit() {
      if (!wrap || !menu) return;
      const box = wrap.getBoundingClientRect();
      const below = window.innerHeight - box.bottom - 16;
      const above = box.top - 16;
      const up = below < 260 && above > below;
      menu.classList.toggle("above", up);
      menu.style.maxHeight = Math.max(112, Math.min(410, up ? above : below)) + "px";
    }
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [open]);

  const sources = useDataSources();
  const cur = dataSourceMeta(value, surface);

  return (
    <div className="dsx-pop-wrap" ref={ref}>
      <button type="button" className={"dsx-picker" + (open ? " open" : "")} disabled={disabled}
              onClick={() => setOpen((o) => !o)} title="选择数据源" aria-expanded={open} aria-haspopup="listbox">
        <Icon name="report" size={15} />
        <span className="dsx-picker-label"><span className="dsx-picker-cap">数据源</span>{all?.on ? ALL_SOURCES_LABEL : cur.name}</span>
        <Icon name="chev-down" size={14} className="dsx-picker-chev" />
      </button>
      {open && (
        <div ref={keepInView} className="dsx-pop dsx-menu dsx-source-menu">
          <div role="listbox" aria-label="选择数据源" className="dsx-source-options">
            {all && (
              <button role="option" aria-selected={all.on} className={"dsx-menu-item" + (all.on ? " on" : "")}
                      disabled={!all.choice.ready} onClick={() => { all.onPick(); setOpen(false); }}>
                <span className="dsx-menu-text">
                  {all.choice.label}
                  {(all.choice.ready ? all.choice.sub : all.choice.note) && <small>{all.choice.ready ? all.choice.sub : all.choice.note}</small>}
                </span>
                {all.on && <Icon name="step-ok" size={14} />}
              </button>
            )}
            {sources.map((source) => {
              const s = dataSourceMeta(source.id, surface);
              const history = surface !== "home" && source.id === "web:sellersprite" && source.historyOnly && source.ready
                ? spriteHistoryOption() : null;
              const sel = !history && value === s.id && !all?.on;
              return (
                <button type="button" key={s.id} role="option" aria-selected={sel}
                        className={"dsx-menu-item" + (sel ? " on" : "")}
                        disabled={!s.ready && !history}
                        onClick={() => {
                          setOpen(false);
                          if (history) navigate(history.value);
                          else onChange(s.id);
                        }}>
                  <span className="dsx-menu-text">
                    {history?.label ?? s.name}
                    {(!s.ready || s.id.startsWith("web:")) && <small>{history?.sub || s.note || "当前页面暂不支持"}</small>}
                  </span>
                  {history && <Icon name="arrow-right" size={14} />}
                  {sel && <Icon name="step-ok" size={14} />}
                </button>
              );
            })}
          </div>
          {role === "admin" && <button className="dsx-menu-item dsx-source-settings" type="button"
            onClick={() => { setOpen(false); openSettings("market-gateway"); }}>
            <Icon name="settings" size={15} />
            <span className="dsx-menu-text">管理数据源<small>网页登录、连接设置和本机记录</small></span>
          </button>}
        </div>
      )}
    </div>
  );
}
