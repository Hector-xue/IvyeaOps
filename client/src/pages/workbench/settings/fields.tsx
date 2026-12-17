import Icon from "../../../components/Icon";
import ProviderMark from "../../../components/quota/ProviderMark";
/**
 * 系统配置的表单零件：分区、字段、密钥框、模型选择……
 *
 * 从 HubSettings.tsx 拆出来，是因为连接中心的各张卡（settings/ConnectionCenter）也要用
 * 同一套零件 —— 两边各抄一份，迟早一边修了 bug 另一边没修。
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { slotModelCatalog, testSetting, type HubSettings, type TestResult } from "../../../api/settings";
import { lockBodyScroll } from "../../../lib/scrollLock";
import { errText } from "../../../lib/errText";

export type SaveStatus = "idle" | "saving" | "ok" | "error";

// ── Tiny UI building blocks ───────────────────────────────────────────────────

export function Dot({ ok, loading }: { ok?: boolean; loading?: boolean }) {
  if (loading) return <span className="hs-dot hs-dot-loading">…</span>;
  return <span className={"hs-dot " + (ok ? "hs-dot-ok" : "hs-dot-err")}>{ok ? "✓" : "✗"}</span>;
}

export function Section({
  title, desc, children, keys, vals, onSave, dataTour, actions,
}: {
  title: React.ReactNode; desc?: React.ReactNode; children: React.ReactNode;
  keys: (keyof HubSettings)[]; vals: Partial<HubSettings>;
  onSave: (keys: (keyof HubSettings)[], vals: Partial<HubSettings>) => Promise<void>;
  dataTour?: string;
  /** 和「保存」并排放在底部的次要按钮（「测试连通」这类）。 */
  actions?: React.ReactNode;
}) {
  const [status, setStatus] = useState<SaveStatus>("idle");
  const save = async () => {
    setStatus("saving");
    try { await onSave(keys, vals); setStatus("ok"); setTimeout(() => setStatus("idle"), 2200); }
    catch { setStatus("error"); setTimeout(() => setStatus("idle"), 3000); }
  };
  return (
    <div className="hs-section" data-tour={dataTour}>
      <div className="hs-section-hd">
        <div>
          <div className="hs-section-title">{title}</div>
          {desc && <div className="hs-section-desc">{desc}</div>}
        </div>
      </div>
      <div className="hs-fields">{children}</div>
      {/* 保存放在填完的地方：以前挂在说明文字右边，离字段一屏远，填完要回头找 */}
      <div className="hs-section-ft">
        {actions}
        <button type="button" className={"hs-save-btn" + (status !== "idle" ? " hs-save-" + status : "")}
          onClick={save} disabled={status === "saving"}>
          {status === "saving" ? "保存中…" : status === "ok" ? "✓ 已保存" : status === "error" ? "× 失败" : "保存"}
        </button>
      </div>
    </div>
  );
}

export function Field({ label, hint, children }: { label: React.ReactNode; hint?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="hs-field">
      <label className="hs-label">{label}</label>
      {children}
      {/* 提示放在输入框下面：放上面时两栏里一边有长提示，两个输入框就上下错开 */}
      {hint && <div className="hs-hint">{hint}</div>}
    </div>
  );
}

export function Tag({ kind, children }: { kind: "req" | "opt" | "rec"; children: React.ReactNode }) {
  return <span className={`hs-tag hs-tag-${kind}`}>{children}</span>;
}

export function TestButton({ settingKey, value, label = "测试" }: {
  settingKey: keyof HubSettings;
  value: string | undefined;
  label?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<TestResult | null>(null);
  const run = async () => {
    setBusy(true); setResult(null);
    try { setResult(await testSetting(settingKey, value)); }
    catch (e: any) { setResult({ ok: false, detail: errText(e, "请求失败") }); }
    finally { setBusy(false); setTimeout(() => setResult(null), 12000); }
  };
  return (
    <div className="hs-test-row">
      <button className="hs-test-btn" onClick={run} disabled={busy} type="button">
        {busy ? "测试中…" : label}
      </button>
      {result && (
        <span className={"hs-test-result " + (result.ok ? "ok" : "err")}>
          {result.ok ? "✓" : "✗"} {result.detail}
        </span>
      )}
    </div>
  );
}

export function TxtInput({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder?: string }) {
  return <input className="hs-input" type="text" value={value} onChange={e => onChange(e.target.value)}
    placeholder={placeholder} spellCheck={false} autoComplete="off" />;
}

export function NumInput({ value, onChange, min, max, unit }: { value: number; onChange: (v: number) => void; min?: number; max?: number; unit?: string }) {
  return (
    <div className="hs-num-wrap">
      <input className="hs-input hs-input-num" type="number" value={value} min={min} max={max}
        onChange={e => onChange(Number(e.target.value))} />
      {unit && <span className="hs-unit">{unit}</span>}
    </div>
  );
}

export function SecretInput({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder?: string }) {
  const [show, setShow] = useState(false);
  return (
    <div className="hs-secret-row">
      <input className="hs-input" type={show ? "text" : "password"} value={value}
        onChange={e => onChange(e.target.value)} placeholder={placeholder || "未配置"}
        spellCheck={false} autoComplete="new-password" />
      <button className="hs-eye" onClick={() => setShow(s => !s)} title={show ? "隐藏" : "显示"}>
        {show ? "●" : "○"}
      </button>
    </div>
  );
}

// ── 模型名：从"背默写"变成"挑一个" ────────────────────────────────────────────
//
// 这三个槽位的模型名此前都是自由文本框：用户得自己记住
// "Qwen/Qwen3-VL-30B-A3B-Instruct" 这种字符串，记错了还要等到真调用时才报错。
// 现在按槽位去问那个端点支持哪些模型，挑一个就行。
//
// **手输必须留着**：中转商的 /models 会因为余额不足（实测有平台返回 402）、
// 网络不通、或者压根没有这个接口而拉不到清单。那种时候下拉是空的，输入框是唯一出路。

/** 视觉 / 生图模型的名字特征。用来把长清单收窄到"可能能用的那几个"。 */
const MODEL_HINTS: Record<string, RegExp> = {
  vision: /(vl|vision|visual|omni|gpt-4o|gpt-5|claude|gemini|glm-4v|qwen-vl|internvl|llava)/i,
  image: /(image|img|flux|dall-?e|sd[-_.]?\d|stable-?diffusion|seedream|z-image|imagen|kolors|playground)/i,
};

export function ModelNameInput({
  slot, provider, baseUrl, apiKey, value, onChange, placeholder, hintKind, fallbackModels,
}: {
  /** 后端按它解析去问哪个端点：agent | vision | image。 */
  slot: string;
  provider: string; baseUrl: string; apiKey: string;
  value: string; onChange: (v: string) => void;
  placeholder?: string;
  /** 给了就先按这类模型的名字特征过滤，可一键切回全部。 */
  hintKind?: "vision" | "image";
  /**
   * 端点拉不到清单时的候选。生图这一档几乎必然走到这里 —— 实测有平台的
   * `/models` 在余额不足时返回 402，清单就是空的，而空下拉等于这个功能不存在。
   * 只是**常见名字**，不保证对方平台支持，所以文案上要说清楚。
   */
  fallbackModels?: string[];
}) {
  const [open, setOpen] = useState(false);
  const [models, setModels] = useState<string[] | null>(null);
  const [source, setSource] = useState("");
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(false);
  const [onlyHinted, setOnlyHinted] = useState(!!hintKind);
  const [popStyle, setPopStyle] = useState<CSSProperties>({});
  const boxRef = useRef<HTMLDivElement>(null);
  const popRef = useRef<HTMLDivElement>(null);

  const load = useCallback(async (refresh: boolean) => {
    setLoading(true); setErr("");
    try {
      const d = await slotModelCatalog({ slot, provider, base_url: baseUrl, api_key: apiKey, refresh });
      setModels(d?.catalog?.models || []);
      setSource(String(d?.catalog?.source || ""));
      setErr(String(d?.catalog?.error || ""));
    } catch (e: any) {
      setModels([]);
      setErr(errText(e, "取模型清单失败"));
    } finally {
      setLoading(false);
    }
  }, [slot, provider, baseUrl, apiKey]);

  // 换了 provider / 地址 / 密钥，上一份清单就不作数了 —— 留着它会让人从 A 家的
  // 清单里挑一个模型填进 B 家的槽位。
  useEffect(() => { setModels(null); setOpen(false); }, [provider, baseUrl, apiKey]);

  /*
   * 清单 **portal 到 body**，而不是留在这张卡片里。
   * 外层 `.hs-section` 是 `overflow:hidden`（它靠这个把圆角内的内容裁齐），
   * 留在里面的绝对定位浮层会被整块切掉 —— 实测这里的清单被拦腰截断，只剩标题栏
   * 和半行模型名，看着像"下拉坏了"。和 ContextMeter / SheetSelect 同一条路数：
   * 量触发行的位置，用 fixed 摆上去，滚动和缩放时重量一次。
   */
  const place = useCallback(() => {
    const el = boxRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    // 清单最高 = 列表 220 + 标题栏/边框余量。空间不够就翻到上面开 ——
    // 这一项常常正好在卡片底部，永远朝下开等于永远只露出个头。
    const maxH = 268;
    const below = window.innerHeight - r.bottom - 12;
    const above = r.top - 12;
    const flipUp = below < Math.min(maxH, 160) && above > below;
    const width = Math.round(r.width);
    const left = Math.max(8, Math.min(Math.round(r.left), window.innerWidth - width - 8));
    setPopStyle(flipUp
      ? { position: "fixed", left, width, bottom: Math.round(window.innerHeight - r.top + 4),
          maxHeight: Math.max(120, Math.round(above)) }
      : { position: "fixed", left, width, top: Math.round(r.bottom + 4),
          maxHeight: Math.max(120, Math.round(below)) });
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    place();
    const onMove = () => place();
    // capture=true：页面在 `.content` 里滚，滚动事件不冒泡到 window。
    window.addEventListener("scroll", onMove, true);
    window.addEventListener("resize", onMove);
    return () => {
      window.removeEventListener("scroll", onMove, true);
      window.removeEventListener("resize", onMove);
    };
  }, [open, place, models, loading, err]);   // 清单到货后高度会变，重量一次

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      // 浮层已经不在 boxRef 里了：少了 popRef 这一半，mousedown 会先把它收起来，
      // 选项的 onClick 根本轮不到触发 —— 点了等于没点。
      if (!boxRef.current?.contains(t) && !popRef.current?.contains(t)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next && models === null && !loading) void load(false);
  };

  const usingFallback = !!(models && models.length === 0 && fallbackModels?.length);
  const shown = (usingFallback ? fallbackModels! : (models || [])).filter((m) => {
    if (!onlyHinted || !hintKind || usingFallback) return true;
    return MODEL_HINTS[hintKind].test(m);
  });

  return (
    <div className="hs-model-pick" ref={boxRef}>
      <div className="hs-model-row">
        <input className="hs-input" type="text" value={value} onChange={e => onChange(e.target.value)}
          placeholder={placeholder} spellCheck={false} autoComplete="off" />
        <button type="button" className="hs-model-btn" onClick={toggle}
          title="列出这套账号支持的模型" aria-label="列出可用模型" aria-expanded={open}>
          {loading ? "…" : (
            <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true" style={{ transform: open ? "rotate(180deg)" : undefined }}>
              <path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          )}
        </button>
      </div>
      {open && createPortal((
        <div className="hs-model-dd" ref={popRef} style={popStyle}>
          <div className="hs-model-dd-hd">
            <span>
              {loading ? "正在取清单…"
                : usingFallback ? "常见模型名（没能问到这个平台）"
                : source === "live" ? "实时清单"
                : source === "cache" ? "缓存清单"
                : models?.length ? "内置清单" : "没取到清单"}
            </span>
            <span className="hs-model-dd-acts">
              {hintKind && !usingFallback && (
                <button type="button" onClick={() => setOnlyHinted(v => !v)}>
                  {onlyHinted ? "显示全部" : (hintKind === "vision" ? "只看视觉" : "只看生图")}
                </button>
              )}
              <button type="button" onClick={() => void load(true)} disabled={loading}>刷新</button>
            </span>
          </div>
          {err && (
            <div className="hs-model-dd-err">
              {err}<br />
              {usingFallback
                ? "下面是常见的模型名，不保证你这个平台支持；也可以直接把模型名填进上面的输入框。"
                : "拉不到清单不影响使用：直接把模型名填进上面的输入框即可。"}
            </div>
          )}
          {!loading && shown.length === 0 && !err && (
            <div className="hs-model-dd-err">没有可选项{onlyHinted ? "（试试「显示全部」）" : ""}。</div>
          )}
          <div className="hs-model-dd-list">
            {shown.map(m => (
              <button key={m} type="button"
                className={"hs-model-opt" + (m === value ? " active" : "")}
                onClick={() => { onChange(m); setOpen(false); }}>{m}</button>
            ))}
          </div>
        </div>
      ), document.body)}
    </div>
  );
}

// ── LLM model block ───────────────────────────────────────────────────────────

export type ProviderDef = { id: string; label: string; defaultModel: string; envVar: string; hint?: string; examples?: string };

export const PROVIDERS: ProviderDef[] = [
  { id: "deepseek",   label: "DeepSeek",   defaultModel: "deepseek-chat",                      envVar: "DEEPSEEK_API_KEY",            hint: "国内可直连，性价比高", examples: "deepseek-chat / deepseek-reasoner" },
  { id: "xiaomi",     label: "MiMo",        defaultModel: "mimo-v2.5-pro",                      envVar: "XIAOMI_API_KEY",              hint: "小米大模型，国内可用" },
  { id: "anthropic",  label: "Anthropic",  defaultModel: "claude-sonnet-4-6",                  envVar: "ANTHROPIC_API_KEY",           hint: "Claude 系列" },
  { id: "openai",     label: "OpenAI",     defaultModel: "gpt-4o",                             envVar: "OPENAI_API_KEY" },
  { id: "openrouter", label: "OpenRouter", defaultModel: "anthropic/claude-sonnet-4-6",        envVar: "OPENROUTER_API_KEY",          hint: "聚合多家，一个 key 换模型" },
  { id: "google",     label: "Google",     defaultModel: "gemini-2.0-flash",                   envVar: "GOOGLE_GENERATIVE_AI_API_KEY" },
  { id: "kimi",       label: "Kimi",       defaultModel: "kimi-k2.5",                          envVar: "KIMI_API_KEY",                hint: "国内可用" },
  { id: "groq",       label: "Groq",       defaultModel: "llama-3.3-70b-versatile",            envVar: "GROQ_API_KEY",                hint: "超快推理速度" },
  { id: "together",   label: "Together",   defaultModel: "meta-llama/Llama-3.3-70B-Instruct-Turbo", envVar: "TOGETHER_API_KEY" },
  { id: "siliconflow", label: "硅基流动",  defaultModel: "deepseek-ai/DeepSeek-V3.2",          envVar: "SILICONFLOW_API_KEY",         hint: "国内直连，有免费档，含 Qwen-VL 视觉", examples: "deepseek-ai/DeepSeek-V3.2 / Qwen/Qwen3-VL-30B-A3B-Instruct" },
  { id: "dashscope",  label: "阿里云百炼", defaultModel: "qwen-plus",                          envVar: "DASHSCOPE_API_KEY",           hint: "国内直连，qwen-vl 系列可做视觉" },
  { id: "zhipu",      label: "智谱",       defaultModel: "glm-4-plus",                         envVar: "ZHIPUAI_API_KEY",             hint: "GLM-4V-Flash 视觉免费" },
  // GLM Coding Plan（订阅）单列两条：它的地址和普通 API **不是一个** ——
  // 官方要求 coding 专用端点 /api/coding/paas/v4，填成通用端点不通，而报错完全
  // 指不到"地址错了"上。把它做成可选项，用户就不必自己去翻文档拼地址。
  { id: "zai-coding", label: "GLM Coding Plan · Z.AI", defaultModel: "glm-5.3",                envVar: "ZAI_API_KEY",                 hint: "订阅制套餐（海外站），走 coding 专用地址", examples: "glm-5.3 / glm-5.2 / glm-4.7" },
  { id: "glm-coding", label: "GLM Coding Plan · 智谱", defaultModel: "glm-5.3",                envVar: "ZHIPUAI_API_KEY",             hint: "订阅制套餐（国内站），走 coding 专用地址", examples: "glm-5.3 / glm-5.2 / glm-4.7" },
  { id: "custom",     label: "自定义",     defaultModel: "",                                   envVar: "",                            hint: "OpenAI 兼容接口" },
];

export function ProviderPicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (id: string, defaultModel: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [hovered, setHovered] = useState<string | null>(null);
  const selected = PROVIDERS.find(p => p.id === value);

  // Lock body scroll while the modal is open.
  useEffect(() => {
    if (!open) return;
    const releaseScroll = lockBodyScroll();
    const onEsc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("keydown", onEsc);
    return () => {
      releaseScroll();
      document.removeEventListener("keydown", onEsc);
    };
  }, [open]);

  return (
    <>
      <button type="button" className={"hs-pp" + (open ? " open" : "") + (selected ? "" : " empty")} onClick={() => setOpen(true)}>
        {selected && <ProviderMark id={selected.id} label={selected.label} size={20} />}
        <span className="hs-pp-main">
          <span className="hs-pp-name">{selected ? selected.label : "选择服务商"}</span>
          {selected?.hint && <span className="hs-pp-hint">{selected.hint}</span>}
        </span>
        <svg className="hs-pp-chev" width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
          <path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>

      {/* centered modal — overlay + dialog */}
      {open && (
        <div
          onClick={() => setOpen(false)}
          style={{
            position: "fixed", inset: 0, zIndex: 9999,
            background: "rgba(0,0,0,.5)",
            display: "flex", alignItems: "center", justifyContent: "center",
            padding: 16,
          }}
        >
          <div
            onClick={e => e.stopPropagation()}
            style={{
              width: "min(420px, 100%)", maxHeight: "70vh", display: "flex", flexDirection: "column",
              background: "var(--bg1, var(--bg2))",
              border: "1px solid var(--b)", borderRadius: 12,
              boxShadow: "0 16px 48px rgba(0,0,0,.5)",
              overflow: "hidden",
            }}
          >
            <div style={{
              display: "flex", alignItems: "center", justifyContent: "space-between",
              padding: "14px 16px", borderBottom: "1px solid var(--b)",
            }}>
              <span style={{ fontSize: "var(--fs-13)", fontWeight: 600, color: "var(--t)" }}>选择服务商</span>
              <span onClick={() => setOpen(false)} style={{ cursor: "pointer", color: "var(--t3)", display: "inline-grid" }} aria-label="关闭"><Icon name="x" size={16} /></span>
            </div>
            <div style={{ overflowY: "auto", WebkitOverflowScrolling: "touch", padding: 6 }}>
              {PROVIDERS.map(p => {
                const isSel = value === p.id;
                const isHover = hovered === p.id;
                return (
                  <div
                    key={p.id}
                    role="button"
                    tabIndex={0}
                    onClick={() => { onChange(p.id, p.defaultModel); setOpen(false); }}
                    onMouseEnter={() => setHovered(p.id)}
                    onMouseLeave={() => setHovered(h => (h === p.id ? null : h))}
                    style={{
                      display: "flex", alignItems: "center", gap: 8,
                      padding: "11px 12px", borderRadius: 8, marginBottom: 2,
                      background: isSel
                        ? "color-mix(in srgb, var(--acc) 16%, transparent)"
                        : isHover
                        ? "color-mix(in srgb, var(--t) 7%, transparent)"
                        : "transparent",
                      color: isSel ? "var(--acc)" : "var(--t)",
                      fontSize: "var(--fs-13)", fontFamily: "var(--font)", cursor: "pointer",
                      userSelect: "none", transition: "background .1s",
                    }}
                  >
                    <ProviderMark id={p.id} label={p.label} size={22} />
                    <span style={{ flex: 1, fontWeight: isSel ? 500 : 400 }}>{p.label}</span>
                    {p.hint && (
                      <span style={{ color: isSel ? "color-mix(in srgb, var(--acc) 70%, var(--t3))" : "var(--t3)", fontSize: "var(--fs-11)" }}>
                        {p.hint}
                      </span>
                    )}
                    <span style={{ width: 12, textAlign: "center", color: "var(--acc)", fontSize: "var(--fs-12)", flexShrink: 0 }}>
                      {isSel ? "✓" : ""}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}
    </>
  );
}

export function LLMModelBlock({
  title, hint,
  providerKey, modelKey, apiKeyKey, baseUrlKey,
  slot, hintKind, inherit,
  vals, set,
}: {
  /** 一般不给：外层折叠已经有标题了，再写一遍就重复。 */
  title?: string; hint?: string;
  providerKey: keyof HubSettings; modelKey: keyof HubSettings;
  apiKeyKey: keyof HubSettings; baseUrlKey: keyof HubSettings;
  /** 给了就把模型名换成可选清单（后端按 slot 解析去问哪个端点）。 */
  slot?: string;
  hintKind?: "vision" | "image";
  /** 「沿用某某账号」：一键把 provider + 地址 + 密钥抄过来，只剩挑一个模型。 */
  inherit?: { label: string; title?: string; run: () => void }[];
  vals: HubSettings;
  set: <K extends keyof HubSettings>(k: K, v: HubSettings[K]) => void;
}) {
  const provider = (vals[providerKey] as string) || "";
  const model    = (vals[modelKey]    as string) || "";
  const apiKey   = (vals[apiKeyKey]   as string) || "";
  const baseUrl  = (vals[baseUrlKey]  as string) || "";
  const info     = PROVIDERS.find(p => p.id === provider);

  return (
    <div className="hs-llm">
      {(title || hint) && (
        <div className="hs-llm-hd">
          {title && <b>{title}</b>}
          {hint && <span className="hs-hint">{hint}</span>}
        </div>
      )}

      {inherit && inherit.length > 0 && (
        /*
         * 每个槽位都要填 provider + 模型 + key + 地址四样，是"配置复杂"的大头。
         * 大多数人其实就是想用和主脑同一套账号 —— 那就给一键抄过来。
         */
        <div className="hs-inherit">
          <span>快速配置：</span>
          {inherit.map(it => (
            <button key={it.label} type="button" className="hs-inherit-btn"
              title={it.title} onClick={it.run}>{it.label}</button>
          ))}
        </div>
      )}

      <div className="hs-label" style={{ marginBottom: 6 }}>服务商</div>
      <ProviderPicker
        value={provider}
        onChange={(id, defaultModel) => {
          set(providerKey, id as HubSettings[typeof providerKey]);
          if (!model && defaultModel)
            set(modelKey, defaultModel as HubSettings[typeof modelKey]);
        }}
      />

      {provider && (
        /* 用 .hs-row2 而不是内联 grid：这一页别处的两列都靠它，而它带着
           `@media(max-width:600px)` 收成单列的规则 —— 内联样式媒体查询管不着，
           手机上就会挤成一个 70px 宽的模型名输入框。 */
        <div className="hs-row2" style={{ marginTop: 10 }}>
          {/* 有清单可挑时不再列「可用：……」——那串名字比输入框还长，右边的按钮就是清单 */}
          <Field label="模型名称" hint={slot ? undefined : info?.examples ? `可用：${info.examples}` : (info?.defaultModel ? `推荐：${info.defaultModel}` : undefined)}>
            {slot ? (
              <ModelNameInput
                slot={slot}
                provider={provider} baseUrl={baseUrl} apiKey={apiKey}
                value={model}
                onChange={v => set(modelKey, v as HubSettings[typeof modelKey])}
                placeholder={info?.defaultModel || "模型名称"}
                hintKind={hintKind}
              />
            ) : (
              <TxtInput
                value={model}
                onChange={v => set(modelKey, v as HubSettings[typeof modelKey])}
                placeholder={info?.defaultModel || "模型名称"}
              />
            )}
          </Field>
          <Field label="API Key">
            <SecretInput
              value={apiKey}
              onChange={v => set(apiKeyKey, v as HubSettings[typeof apiKeyKey])}
              placeholder={apiKey ? "" : "粘贴密钥"}
            />
          </Field>
          {(provider === "custom" || baseUrl) && (
            <Field label="Base URL" hint="自定义地址才需要填，其他服务商留空">
              <TxtInput
                value={baseUrl}
                onChange={v => set(baseUrlKey, v as HubSettings[typeof baseUrlKey])}
                placeholder="https://api.example.com/v1"
              />
            </Field>
          )}
        </div>
      )}
    </div>
  );
}
