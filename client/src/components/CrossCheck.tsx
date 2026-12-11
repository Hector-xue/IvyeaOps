/**
 * 市场调研 / 打法推荐的「全部已接的」（数据源下拉第一项，ADR-0072）。
 *
 * 选它 = 第一家能用的出报告，其余已接的、这个模式（关键词 / ASIN）下有统一指标接口的每家取一遍核心指标交叉验证；
 * 选某一家 = 只用那一家。选择记在这台浏览器里（每个页面各记各的）。
 *
 * 以前是点「生成」时弹窗问「只用一家 / 交叉验证」，外加一枚小标签 —— 用户在下拉里找不到「全部」，以为没法交叉验证
 * （2026-12-10）。现在和选品、关键词策略、深度审计一样放进数据源下拉。旧的「记住交叉验证」照样认：记过就默认选中「全部已接的」。
 *
 * 「已接」以后端为准（/api/data-sources/configured）：内置源要填了密钥才算。
 */
import { useCallback, useEffect, useState } from "react";
import { listConfiguredSources, type ConfiguredSource } from "../api/dataSources";

export type CrossSurface = "market" | "playbook";

const keyOf = (surface: CrossSurface) => `ivyea-ops.source-all.${surface}`;
const legacyKeyOf = (surface: CrossSurface) => `ivyea-ops.crosscheck.${surface}`;   // 旧弹窗「记住」的方案

function readOn(surface: CrossSurface): boolean {
  try {
    const v = localStorage.getItem(keyOf(surface));
    if (v != null) return v === "1";
    const old = JSON.parse(localStorage.getItem(legacyKeyOf(surface)) || "null");
    return !!(old && old.cross === true && Array.isArray(old.sources) && old.sources.length > 0);
  } catch {
    return false;
  }
}

export function useAllSources(surface: CrossSurface, mode: "keyword" | "asin" = "keyword") {
  const [configured, setConfigured] = useState<ConfiguredSource[]>([]);
  const [on, setOnState] = useState(() => readOn(surface));

  useEffect(() => {
    let alive = true;
    listConfiguredSources(surface).then((l) => { if (alive) setConfigured(l); }).catch(() => undefined);
    return () => { alive = false; };
  }, [surface]);

  const setOn = useCallback((v: boolean) => {
    try { localStorage.setItem(keyOf(surface), v ? "1" : "0"); } catch { /* 隐私模式写不了就只管这一次 */ }
    setOnState(v);
  }, [surface]);

  /** 这个模式下能出可比数的已接数据源 */
  const usable = configured.filter((s) => !s.modes || s.modes.includes(mode));
  /** 出报告的是 primary 时，要拿来核对的其余几家 */
  const crossFor = (primary: string) => usable.filter((s) => s.id !== primary).map((s) => s.id);

  return { on, setOn, usable, crossFor };
}
