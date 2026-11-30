import { useEffect, useState, type ReactNode } from "react";

/** 系统配置对话框左栏点了某一项时派发：对应的折叠块要先展开，滚动才有目标。 */
export const HS_FOLD_OPEN_EVENT = "ivyea-ops:hs-fold-open";

/**
 * 一行可展开的设置项。
 *
 * 系统配置原来是一整页长滚动（11 个区块、57 个输入项），常用和几乎用不到的挤在一起。
 * 现在首屏只有连接卡，其余每个区块收成这样一行：标题 + 一句摘要，点开才渲染内容。
 *
 * `nav` 为 true 时它会出现在对话框左栏的目录里（目录按 `[data-nav]` 扫出来）。
 * 面板内部的小折叠（「高级设置」这类）不进目录。
 */
export default function Fold({
  id, title, summary, children, defaultOpen = false, nav = true, sub = false,
}: {
  id: string;
  title: ReactNode;
  summary?: ReactNode;
  children: ReactNode;
  defaultOpen?: boolean;
  nav?: boolean;
  /** 面板里的小折叠：更轻的样式。 */
  sub?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  useEffect(() => { if (defaultOpen) setOpen(true); }, [defaultOpen]);
  useEffect(() => {
    const onOpen = (e: Event) => {
      if ((e as CustomEvent<string>).detail === id) setOpen(true);
    };
    window.addEventListener(HS_FOLD_OPEN_EVENT, onOpen);
    return () => window.removeEventListener(HS_FOLD_OPEN_EVENT, onOpen);
  }, [id]);
  return (
    <div className={"hsf" + (sub ? " hsf-sub" : "") + (open ? " open" : "")} id={id}
      data-nav={nav && typeof title === "string" ? title : undefined}>
      <button type="button" className="hsf-hd" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="hsf-title">{title}</span>
        {summary && <span className="hsf-sum">{summary}</span>}
        <svg className="hsf-chev" width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
          <path d="M6 4l4 4-4 4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      {open && <div className="hsf-bd">{children}</div>}
    </div>
  );
}

/** 一组折叠项的小标题（「更多设置」「旧兼容与运维」）。 */
export function FoldGroup({ id, title, children, nav = false }: {
  id: string; title: string; children: ReactNode; nav?: boolean;
}) {
  return (
    <section className="hsf-group" id={id} data-nav={nav ? title : undefined}>
      <h3 className="hsf-group-title">{title}</h3>
      <div className="hsf-list">{children}</div>
    </section>
  );
}
