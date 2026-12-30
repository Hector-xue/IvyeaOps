import { useCallback, useLayoutEffect, useRef } from "react";
import { useLocation } from "react-router-dom";

/** 请求可以收尾，但只允许发起它的那次访问更新地址。侧栏切走、后退或改筛选后旧回调失效。 */
export function useCurrentEntry() {
  const entry = useLocation();
  const active = useRef<typeof entry | null>(null);
  useLayoutEffect(() => {
    active.current = entry;
    return () => { active.current = null; };
  }, [entry]);
  return useCallback(() => active.current === entry &&
    window.location.pathname === entry.pathname && window.location.search === entry.search, [entry]);
}
