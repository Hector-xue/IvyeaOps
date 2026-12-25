import Icon from "./Icon";
import { useState, useCallback, useLayoutEffect, useRef, createContext, useContext } from "react";

type ConfirmOptions = { title?: string; message: string; confirmText?: string; cancelText?: string; danger?: boolean; icon?: string };
type ConfirmFn = (opts: ConfirmOptions) => Promise<boolean>;

const ConfirmContext = createContext<ConfirmFn>(() => Promise.resolve(false));

export function useConfirm() {
  return useContext(ConfirmContext);
}

export function ConfirmProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<(ConfirmOptions & { resolve: (v: boolean) => void }) | null>(null);

  const confirm: ConfirmFn = useCallback((opts) => {
    return new Promise<boolean>((resolve) => setState({ ...opts, resolve }));
  }, []);

  const close = useCallback((result: boolean) => { state?.resolve(result); setState(null); }, [state]);
  const cancel = useRef<HTMLButtonElement>(null);
  const accept = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    if (!state) return;
    const prev = document.activeElement as HTMLElement | null;
    cancel.current?.focus({preventScroll:true});
    function keys(event: KeyboardEvent) {
      if (event.isComposing || !["Escape","Tab"].includes(event.key)) return;
      event.stopPropagation();
      event.preventDefault();
      if (event.key === "Escape") close(false);
      else (document.activeElement === cancel.current ? accept : cancel).current?.focus();
    }
    window.addEventListener("keydown", keys, true);
    return () => {
      window.removeEventListener("keydown", keys, true);
      prev?.focus({preventScroll:true});
    };
  }, [state, close]);

  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      {state && (
        <div className="confirm-bd" onClick={() => close(false)}>
          <div className="confirm-card" role="alertdialog" aria-modal="true" aria-label={state.title || "确认操作"}
            aria-describedby="confirm-text" onClick={(e) => e.stopPropagation()}>
            <div className="confirm-body">
              <div className={`confirm-icon-ring ${state.danger ? "danger" : "normal"}`}>
                {/* 调用方传的是旧的字符图标（⚠ / 🗑），统一映射成线性图标；字符本身不再上屏 */}
                <Icon name={state.icon === "🗑" ? "trash" : state.danger || state.icon === "⚠" ? "alert" : "info"} size={20} />
              </div>
              {state.title && <div className="confirm-title">{state.title}</div>}
              <div id="confirm-text" className="confirm-msg">{state.message}</div>
            </div>
            <div className="confirm-foot">
              <button ref={cancel} type="button" className="tbtn" onClick={() => close(false)}>{state.cancelText || "取消"}</button>
              <button ref={accept} type="button"
                className={`tbtn ${state.danger ? "confirm-ok-danger" : "confirm-ok-normal"}`}
                onClick={() => close(true)}
              >
                {state.confirmText || "确认"}
              </button>
            </div>
          </div>
        </div>
      )}
    </ConfirmContext.Provider>
  );
}
