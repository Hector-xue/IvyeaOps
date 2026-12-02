/**
 * 多源交叉验证的选择（市场调研 / 打法推荐）。
 *
 * - 只配了一家：什么都不显示、什么都不问，和以前一模一样。
 * - 配了两家以上：点「生成」时先弹一个小窗问「只用一家」还是「交叉验证」，能勾比哪几家；
 *   勾了「记住」就不再弹，按钮旁边留一枚小标签写着当前方式，点它随时改。
 *
 * 「配了」以后端为准（/api/data-sources/configured）：内置源要填了密钥才算，
 * 不能只看前端写死的清单 —— 没填卖家精灵密钥的人不该被问要不要交叉验证。
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import Icon from "./Icon";

export type CrossSurface = "market" | "playbook";
type Src = { id: string; label: string; modes?: string[] };
type Plan = { cross: boolean; sources: string[] };

const keyOf = (surface: CrossSurface) => `ivyea-ops.crosscheck.${surface}`;

function readPlan(surface: CrossSurface): Plan | null {
  try {
    const raw = localStorage.getItem(keyOf(surface));
    const p = raw ? JSON.parse(raw) : null;
    return p && typeof p.cross === "boolean" && Array.isArray(p.sources) ? p : null;
  } catch {
    return null;
  }
}

function writePlan(surface: CrossSurface, plan: Plan | null) {
  try {
    if (plan) localStorage.setItem(keyOf(surface), JSON.stringify(plan));
    else localStorage.removeItem(keyOf(surface));
  } catch { /* 隐私模式写不了就每次都问 */ }
}

export function useCrossCheck(surface: CrossSurface, primary: string, primaryLabel: string,
                              mode: "keyword" | "asin" = "keyword") {
  const [configured, setConfigured] = useState<Src[]>([]);
  const [plan, setPlan] = useState<Plan | null>(() => readPlan(surface));
  const [asking, setAsking] = useState(false);
  const resolver = useRef<((v: string[] | null) => void) | null>(null);

  useEffect(() => {
    let alive = true;
    fetch(`/api/data-sources/configured?surface=${surface}`, { credentials: "include" })
      .then((r) => (r.ok ? r.json() : { sources: [] }))
      .then((d) => { if (alive) setConfigured(Array.isArray(d.sources) ? d.sources : []); })
      .catch(() => { if (alive) setConfigured([]); });
    return () => { alive = false; };
  }, [surface]);

  // 能比的：主数据源以外、已配置、且这个模式（关键词 / ASIN）下有统一指标接口的那几家。
  // 不按模式过滤的话，ASIN 模式下会列出只支持关键词的源，选了之后服务端又把它剔掉——用户以为在交叉验证
  const usable = configured.filter((s) => !s.modes || s.modes.includes(mode));
  const others = usable.filter((s) => s.id !== primary);
  const available = others.length > 0 && usable.some((s) => s.id === primary);
  /** 记住的方案落到当前主数据源上：主数据源换了，原来勾的那几家里去掉它自己。 */
  const effective = (p: Plan | null): string[] =>
    !p || !p.cross ? [] : p.sources.filter((id) => id !== primary && others.some((s) => s.id === id));

  const resolve = useCallback((): Promise<string[] | null> => {
    if (!available) return Promise.resolve([]);
    if (plan) {
      const picked = effective(plan);
      // 记住的是「交叉验证」但那几家现在都不可用了：别悄悄退回单一数据源，再问一次
      if (!plan.cross || picked.length) return Promise.resolve(picked);
    }
    setAsking(true);
    return new Promise((res) => { resolver.current = res; });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [available, plan, primary, configured, mode]);

  const finish = (v: string[] | null) => {
    setAsking(false);
    resolver.current?.(v);
    resolver.current = null;
  };

  const picked = effective(plan);
  const chip: ReactNode = available ? (
    <button type="button" className={"xc-chip" + (picked.length ? " on" : "")} onClick={() => setAsking(true)}
            title="点这里改：只用一家，还是多家交叉验证">
      <Icon name={picked.length ? "step-ok" : "report"} size={13} />
      {plan == null ? "可交叉验证" : picked.length ? `交叉验证 ${picked.length + 1} 家` : `只用 ${primaryLabel}`}
    </button>
  ) : null;

  const dialog: ReactNode = asking && available ? (
    <CrossDialog primaryLabel={primaryLabel} others={others}
                 initial={plan ? { cross: plan.cross, sources: picked.length ? picked : others.map((s) => s.id) }
                   : { cross: true, sources: others.map((s) => s.id) }}
                 rememberInit={plan != null}
                 onCancel={() => finish(null)}
                 onPick={(p, remember) => {
                   const next = remember ? p : null;
                   writePlan(surface, next);
                   setPlan(next);
                   finish(p.cross ? p.sources : []);
                 }} />
  ) : null;

  return { available, chip, dialog, resolve, configured };
}

function CrossDialog({ primaryLabel, others, initial, rememberInit, onCancel, onPick }: {
  primaryLabel: string; others: Src[]; initial: Plan; rememberInit: boolean;
  onCancel: () => void; onPick: (p: Plan, remember: boolean) => void;
}) {
  const [cross, setCross] = useState(initial.cross);
  const [sel, setSel] = useState<string[]>(initial.sources);
  const [remember, setRemember] = useState(rememberInit);
  const ok = !cross || sel.length > 0;

  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onCancel(); };
    document.addEventListener("keydown", k);
    return () => document.removeEventListener("keydown", k);
  }, [onCancel]);

  return createPortal(
    <div className="xc-bd" onClick={onCancel}>
      <div className="xc-card" role="dialog" aria-modal="true" aria-labelledby="xc-t" onClick={(e) => e.stopPropagation()}>
        <h3 id="xc-t">用几家数据源？</h3>
        <p className="xc-sub">你配了 {others.length + 1} 家市场数据源。交叉验证会让每一家都取一遍核心指标，对不上的地方报告里会写明。</p>

        <label className={"xc-opt" + (!cross ? " on" : "")}>
          <input type="radio" name="xc" checked={!cross} onChange={() => setCross(false)} />
          <span><b>只用 {primaryLabel}</b><em>和以前一样，最快</em></span>
        </label>
        <label className={"xc-opt" + (cross ? " on" : "")}>
          <input type="radio" name="xc" checked={cross} onChange={() => setCross(true)} />
          <span><b>交叉验证</b><em>报告仍以 {primaryLabel} 为主，开头多一张各家对比表；每家多花几次接口调用，慢十几秒</em></span>
        </label>
        {cross && (
          <div className="xc-srcs">
            <span className="xc-src fixed"><Icon name="step-ok" size={13} />{primaryLabel}<small>主</small></span>
            {others.map((s) => {
              const on = sel.includes(s.id);
              return (
                <button key={s.id} type="button" className={"xc-src" + (on ? " on" : "")} aria-pressed={on}
                        onClick={() => setSel((x) => (on ? x.filter((i) => i !== s.id) : [...x, s.id]))}>
                  {on && <Icon name="step-ok" size={13} />}{s.label}
                </button>
              );
            })}
          </div>
        )}
        <div className="xc-foot">
          <label className="xc-remember"><input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />记住，下次不再问</label>
          <button type="button" className="xc-btn" onClick={onCancel}>取消</button>
          <button type="button" className="xc-btn primary" disabled={!ok} onClick={() => onPick({ cross, sources: cross ? sel : [] }, remember)}>
            开始生成
          </button>
        </div>
        {cross && !ok && <div className="xc-warn">至少再勾一家，才谈得上交叉验证</div>}
      </div>
    </div>,
    document.body,
  );
}
