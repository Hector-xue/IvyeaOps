/**
 * 任务台输入框上那枚模型芯片 —— 点一下就换主脑。
 *
 * ── 为什么是"本会话"而不是"全局" ──────────────────────────────────────────
 * agent 的主脑本来是一个全局设置。要是点一下芯片就去改它，IvyeaOps 的其他用户、
 * 正在跑的定时任务会跟着一起换掉模型 —— 一个人在输入框里随手试个模型不该有这种
 * 连带。所以这里选的模型是**逐轮下发**的（chat payload 的 model 字段），只影响
 * 这台浏览器的这条会话。想真的改全局有另一条明路：面板底部的「设为默认」。
 *
 * ── 为什么不复用 SheetSelect ──────────────────────────────────────────────
 * 那是个扁平列表。中转商一家就能列出 90+ 个模型，没有搜索和分组的话，找一个模型
 * 要滚十几屏。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Icon from "../Icon";
import ProviderMark from "../quota/ProviderMark";
import Pop from "../Pop";
import {
  ivyeaModelProviders,
  ivyeaProviderModels,
  providerKeyReady,
  type IvyeaProvider,
} from "../../api/ivyeaAgentAdmin";
import { errText } from "../../lib/errText";

/** `provider:model`。agent 的 models.by_id 认这个形态。 */
export function modelId(provider: string, model: string): string {
  return `${provider}:${model}`;
}

export function splitModelId(id: string): { provider: string; model: string } {
  const i = String(id || "").indexOf(":");
  if (i < 0) return { provider: "", model: String(id || "") };
  return { provider: id.slice(0, i), model: id.slice(i + 1) };
}

type Row = {
  id: string;
  provider: string;
  providerLabel: string;
  model: string;
  ready: boolean;
  keyEnv: string;
};

/**
 * provider 清单每次开面板都拉一遍太浪费（23 家 + 能力矩阵），进程内存一份。
 *
 * 但**不能一直用**：用户在这个面板里看到"未配置密钥"，点过去填好 key 再回来，
 * 缓存还说没配 —— 那是个死胡同。所以带一分钟保质期，过期就在后台重取（列表照旧
 * 先用旧的渲染，不闪一下空白）。
 */
let providerCache: IvyeaProvider[] | null = null;
let providerCacheAt = 0;
const PROVIDER_TTL_MS = 60_000;

function keyEnvOf(row: IvyeaProvider): string {
  const s = String(row.key_status || "");
  const i = s.indexOf(":");
  return i >= 0 ? s.slice(i + 1) : "";
}

export default function ModelPicker({
  currentLabel,
  value,
  onChange,
  switchable,
  onOpenSettings,
  onSetDefault,
  openSignal = 0,
  disabled,
  lockedHint = "当前 IvyeaAgent 版本不支持按会话切换",
}: {
  /** 当前**实际生效**的模型显示名（来自 /health 或本轮 start 事件）。 */
  currentLabel: string;
  /** 本会话选中的模型 id；"" = 跟随全局。 */
  value: string;
  onChange: (id: string) => void;
  /**
   * agent 支持按轮次切模型吗（≥ v1.15.4）。
   * 老 agent 会**忽略** model 字段 —— 那种情况下给个下拉框就是个假开关：
   * 用户选了别的模型，跑的还是老模型，且毫无提示。所以老版本只留「去系统配置」。
   */
  switchable: boolean;
  onOpenSettings: () => void;
  /** 把某个模型写成全局默认（写 ops 的系统配置再下推给 agent）。 */
  onSetDefault?: (id: string) => Promise<void>;
  /** 外部要求打开面板（`/model` 命令）。数字变化即触发。 */
  openSignal?: number;
  disabled?: boolean;
  /** switchable=false 时说明为什么不能在这里切（悬停提示里写给用户）。 */
  lockedHint?: string;
}) {
  const [open, setOpen] = useState(false);
  const [providers, setProviders] = useState<IvyeaProvider[]>(providerCache || []);
  const [loading, setLoading] = useState(false);
  const [loadErr, setLoadErr] = useState("");
  /** 某家 provider 现拉到的实时清单，覆盖内置那份。 */
  const [live, setLive] = useState<Record<string, string[]>>({});
  const [refreshing, setRefreshing] = useState("");
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  /** 「设为默认」的二次确认：全局的事不该点一下就生效。 */
  const [confirmDefault, setConfirmDefault] = useState("");
  const [savingDefault, setSavingDefault] = useState(false);

  const wrapRef = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);


  // `/model` 命令：外部信号打开面板。
  useEffect(() => {
    if (openSignal > 0) setOpen(true);
  }, [openSignal]);

  // ── provider 清单 ────────────────────────────────────────────────────────
  /*
   * **别把 loading 放进 effect 的依赖里，也别用 alive 标志守回调。**
   * 曾经这么写过，结果是面板永远停在"正在取模型清单…"：
   *   effect 里 setLoading(true) → 依赖变了 → React 先跑 cleanup（alive=false）
   *   → 请求回来时 setProviders / setLoading(false) 全被那个标志挡掉。
   * 假后端在微任务里就 resolve，抢在重渲染前面，所以验证台一路绿灯；真实网络
   * 有几十毫秒延迟，顺序反过来就死锁。取数据放事件驱动的函数里，用 ref 防重入。
   */
  const fetchingRef = useRef(false);

  const loadProviders = useCallback(async (force: boolean) => {
    if (fetchingRef.current) return;
    const fresh = !!providerCache && Date.now() - providerCacheAt < PROVIDER_TTL_MS;
    if (!force && fresh) return;
    fetchingRef.current = true;
    setLoading(true);
    setLoadErr("");
    try {
      const d = await ivyeaModelProviders();
      const rows = d?.providers || [];
      providerCache = rows;
      providerCacheAt = Date.now();
      setProviders(rows);
    } catch (e: any) {
      // 已经有一份（哪怕过期）就别把错误摆出来：列表照常能用，
      // 弹一句"取模型清单失败"只会让人以为面板坏了。
      if (!providerCache?.length) setLoadErr(errText(e, "取模型清单失败"));
    } finally {
      fetchingRef.current = false;
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) void loadProviders(false);
  }, [open, loadProviders]);

  useEffect(() => {
    if (open) setTimeout(() => (inputRef.current || listRef.current)?.focus(), 30);
    else { setQuery(""); setActive(0); setConfirmDefault(""); }
  }, [open]);

  const refreshProvider = async (pid: string) => {
    setRefreshing(pid);
    try {
      const d = await ivyeaProviderModels(pid, true);
      setLive((m) => ({ ...m, [pid]: d?.catalog?.models || [] }));
    } catch {
      // 拉不到就继续用内置清单 —— 面板绝不能因为一次取清单失败而变成空的。
    } finally {
      setRefreshing("");
    }
  };

  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const ready: { p: IvyeaProvider; rows: Row[] }[] = [];
    const notReady: IvyeaProvider[] = [];
    for (const p of providers) {
      const ok = providerKeyReady(String(p.key_status || ""));
      const plabel = String(p.label || p.id);
      if (!ok) {
        if (!q || plabel.toLowerCase().includes(q) || p.id.includes(q)) notReady.push(p);
        continue;
      }
      const models = live[p.id] || p.models || [];
      const rows: Row[] = models
        .map((m) => ({
          id: modelId(p.id, m), provider: p.id, providerLabel: plabel,
          model: m, ready: true, keyEnv: keyEnvOf(p),
        }))
        .filter((r) => !q || `${r.providerLabel} ${r.model}`.toLowerCase().includes(q));
      if (rows.length || (!q && models.length === 0)) ready.push({ p, rows });
    }
    return { ready, notReady };
  }, [providers, live, query]);

  /** 扁平化后的可选行，供上下键走位。 */
  const flat = useMemo(() => groups.ready.flatMap((g) => g.rows), [groups]);

  useEffect(() => { setActive(0); }, [query]);

  const close = useCallback(() => setOpen(false), []);

  const pick = (id: string) => {
    onChange(id);
    setOpen(false);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setActive((i) => Math.min(i + 1, flat.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((i) => Math.max(i - 1, 0)); }
    else if (e.key === "Enter") {
      e.preventDefault();
      if (flat[active]) pick(flat[active].id);
    }
  };

  const chosen = value ? splitModelId(value) : null;
  const chosenProvider = chosen ? providers.find((p) => p.id === chosen.provider) : undefined;
  const label = value ? (chosen?.model || value) : (currentLabel || "模型未配置");

  const doSetDefault = async () => {
    if (!value || !onSetDefault) return;
    if (confirmDefault !== value) { setConfirmDefault(value); return; }
    setSavingDefault(true);
    try {
      await onSetDefault(value);
      setConfirmDefault("");
      setOpen(false);
    } finally {
      setSavingDefault(false);
    }
  };

  return (
    <div className="mp-wrap">
      <button
        ref={wrapRef}
        type="button"
        className={"cc-chip cc-chip-model" + (value ? " mp-overridden" : "") + (open ? " is-open" : "")}
        onClick={() => { if (!disabled) (switchable ? setOpen((o) => !o) : onOpenSettings()); }}
        title={switchable
          ? "这条会话用哪个模型"
          : `当前模型 · 点击去「系统配置」切换（${lockedHint}）`}
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={disabled}
      >
        <Icon name="model" size={14} />
        <span className="cc-chip-label">{label}</span>
        {switchable && <Icon name="chev-down" size={12} className="cc-chip-chev" />}
      </button>

      <Pop anchor={wrapRef} open={open} onClose={close} align="end" width={340} maxHeight={440} label="选模型" title="这条会话用哪个模型"
           className="pop-model" onKeyDown={onKeyDown}>
        {(flat.length > 7 || query) && (
          <div className="pop-search">
            <Icon name="search" size={15} />
            <input ref={inputRef} value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜模型" spellCheck={false} aria-label="搜模型" />
          </div>
        )}
        <div className="pop-list" role="listbox" tabIndex={-1} ref={listRef}>
          {/* 跟随全局永远排第一：它是"回到默认"的那条路，找不到它的人只能重开页面。 */}
          {!query && (
            <button type="button" role="option" aria-selected={!value} className={"pop-row rich" + (value ? "" : " on")} onClick={() => pick("")}>
              <span className="pop-tx"><b>跟随主脑</b><small>{currentLabel || "还没配"}</small></span>
              {!value && <Icon name="step-ok" size={15} className="pop-ok" />}
            </button>
          )}
          {loading && providers.length === 0 && <div className="pop-note">正在取模型清单…</div>}
          {!loading && loadErr && <div className="pop-note bad">{loadErr}</div>}
          {groups.ready.map((g) => (
            <div key={g.p.id} className="pop-group">
              <div className="pop-hd">
                <span className="pop-hd-name"><ProviderMark id={g.p.id} label={String(g.p.label || g.p.id)} size={16} />{g.p.label || g.p.id}</span>
                <button type="button" title="重新拉取这家的模型清单" aria-label="重新拉取模型清单" disabled={refreshing === g.p.id}
                        className={refreshing === g.p.id ? "spin" : ""} onClick={() => void refreshProvider(g.p.id)}>
                  <Icon name="regenerate" size={13} />
                </button>
              </div>
              {g.rows.length === 0 && <div className="pop-note">点右边的刷新拉一次清单</div>}
              {g.rows.map((r) => {
                const idx = flat.indexOf(r);
                return (
                  <button key={r.id} type="button" role="option" aria-selected={r.id === value}
                          className={"pop-row" + (r.id === value ? " on" : "") + (idx === active ? " cursor" : "")}
                          onClick={() => pick(r.id)} onMouseEnter={() => setActive(idx)}>
                    <span className="pop-tx"><b>{r.model}</b></span>
                    {r.id === value && <Icon name="step-ok" size={15} className="pop-ok" />}
                  </button>
                );
              })}
            </div>
          ))}
          {!loading && !!query && !flat.length && <div className="pop-note">没有叫这个的</div>}
        </div>
        <div className="pop-foot split">
          <button type="button" className="pop-act" onClick={() => { close(); onOpenSettings(); }}>
            <Icon name="settings" size={14} />{groups.notReady.length ? "连接别家模型" : "模型设置"}
          </button>
          {value && onSetDefault && (
            <button type="button" className={"pop-act" + (confirmDefault === value ? " sure" : "")} onClick={() => void doSetDefault()}
                    disabled={savingDefault || !!(chosenProvider && !providerKeyReady(String(chosenProvider.key_status || "")))}
                    title="把它设成主脑：对所有人和定时任务生效">
              {savingDefault ? "保存中…" : confirmDefault === value ? "确定？全局生效" : "设为主脑"}
            </button>
          )}
        </div>
      </Pop>
    </div>
  );
}
