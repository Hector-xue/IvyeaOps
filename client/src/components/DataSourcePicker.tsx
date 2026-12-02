import Icon from "./Icon";
import { keepInView } from "../lib/keepInView";
import { useEffect, useRef, useState } from "react";
import { useDataSources, dataSourceMeta, type DataSourceId, type DataSourceSurface } from "../lib/dataSource";

// Shared market-data source dropdown for 首页 / 市场调研 / 打法推荐.
// Availability is evaluated per surface so a source can never appear active on
// a page whose backend would silently use a different provider.
export default function DataSourcePicker({
  value,
  onChange,
  disabled,
  surface = "market",
}: {
  value: DataSourceId;
  onChange: (id: DataSourceId) => void;
  disabled?: boolean;
  surface?: DataSourceSurface;
}) {
  const [open, setOpen] = useState(false);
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

  const sources = useDataSources();
  const cur = dataSourceMeta(value, surface);

  return (
    <div className="dsx-pop-wrap" ref={ref}>
      <button type="button" className={"dsx-picker" + (open ? " open" : "")} disabled={disabled}
              onClick={() => setOpen((o) => !o)} title="选择数据源">
        <Icon name="report" size={15} />
        <span className="dsx-picker-label"><span className="dsx-picker-cap">数据源</span>{cur.name}</span>
        <Icon name="chev-down" size={14} className="dsx-picker-chev" />
      </button>
      {open && (
        <div ref={keepInView} className="dsx-pop dsx-menu" role="listbox">
          {sources.map((source) => {
            const s = dataSourceMeta(source.id, surface);
            return (
              <button key={s.id} role="option" aria-selected={value === s.id}
                      className={"dsx-menu-item" + (value === s.id ? " on" : "")}
                      disabled={!s.ready}
                      onClick={() => { onChange(s.id); setOpen(false); }}>
                <span className="dsx-menu-text">
                  {s.name}
                  {!s.ready && <small>{s.note || "当前页面暂不支持"}</small>}
                </span>
                {value === s.id && <Icon name="step-ok" size={14} />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
