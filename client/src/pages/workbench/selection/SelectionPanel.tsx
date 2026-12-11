/* 分析工具 → 选品分析。
   SOP 两段：先「找机会」出一池细分市场（每页 1 点，几秒），再对勾中的做「深度评估」（后台跑，几十点）。
   评估出来的报告留在记录里，最多勾 3 份并排对比。 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import Icon from "../../../components/Icon";
import { Button, Notice, Pill, Segmented } from "../../../components/ds";
import { useConfirm } from "../../../components/ConfirmDialog";
import SheetSelect from "../../../components/SheetSelect";
import { marketplaceOptions } from "../../../lib/marketplaces";
import { errText } from "../../../lib/errText";
import { AgentPicker, SourcePicker, useInsightOptions } from "../../../components/insight/AnalysisPickers";
import {
  selectionCancel, selectionConfig, selectionDelete, selectionDiscover, selectionJob, selectionJobs, selectionStart,
  type Candidate, type DiscoverMode, type DiscoverResp, type JobFull, type JobMeta, type Profile, type SelectionConfig,
} from "../../../api/selection";
import Report, { ReportPlaceholder } from "./Report";
import Compare from "./Compare";
import { JobStatusPill, StepDots, VerdictPill, fmtInt, fmtNum, fmtPct, scoreTone } from "./ui";
import { ALL_SOURCES, allSourcesChoice } from "../../../lib/sourceScope";

const MODES: { value: DiscoverMode; label: string; ph: string }[] = [
  { value: "name", label: "品类词", ph: "比如 silicone baking mat、yoga mat" },
  { value: "top", label: "大类", ph: "亚马逊大类名，比如 Kitchen & Dining、Sports & Outdoors" },
  { value: "filter", label: "条件海选", ph: "" },
  { value: "asin", label: "从 ASIN", ph: "输入一个竞品 ASIN，反查它所在的细分类目" },
];
const MAX_PICK = 3;
const POLL_MS = 3000;

/** 画像里能在「高级」里改的项：键、标签、单位、最小、最大、步长。 */
const PROFILE_FIELDS: { key: keyof Profile; label: string; unit?: string; step?: number; hint?: string }[] = [
  { key: "price", label: "计划售价", unit: "站点币", step: 0.01, hint: "空着 = 用主攻价格带的中位价" },
  { key: "price_min", label: "售价下限", unit: "站点币", step: 0.01 },
  { key: "price_max", label: "售价上限", unit: "站点币", step: 0.01 },
  { key: "purchase_cny", label: "采购价", unit: "元", step: 0.01, hint: "空着 = 用 1688 同款中位价" },
  { key: "freight", label: "头程 / 件", unit: "站点币", step: 0.01, hint: "空着 = FBA 费 × 头程系数" },
  { key: "freight_ratio", label: "头程系数", step: 0.05 },
  { key: "target_margin", label: "目标毛利率", unit: "%", step: 1 },
  { key: "referral_rate", label: "佣金率", unit: "%", step: 0.5 },
  { key: "ad_share", label: "广告单占比", unit: "%", step: 5 },
  { key: "stock_months", label: "首批备货", unit: "个月", step: 0.5 },
  { key: "voc_top", label: "取买家声音的竞品数", unit: "个", step: 1, hint: "每个竞品取一次" },
  { key: "red_amazon_share", label: "红线：自营占比 >", unit: "%", step: 1 },
  { key: "red_top3_share", label: "红线：头部 3 品 >", unit: "%", step: 1 },
  { key: "red_min_margin", label: "红线：毛利率 <", unit: "%", step: 1 },
  { key: "red_return_rate", label: "红线：退货率 >", unit: "%", step: 0.5 },
];
const PROFILE_KEY = "ivyea-ops.selection.profile";

function loadProfile(): Partial<Profile> {
  try {
    const raw = localStorage.getItem(PROFILE_KEY);
    const v = raw ? JSON.parse(raw) : null;
    return v && typeof v === "object" ? v : {};
  } catch {
    return {};
  }
}

export default function SelectionPanel() {
  const confirm = useConfirm();
  const [cfg, setCfg] = useState<SelectionConfig | null>(null);
  const [cfgErr, setCfgErr] = useState("");
  const [mode, setMode] = useState<DiscoverMode>("name");
  const [query, setQuery] = useState("");
  const [site, setSite] = useState("US");
  const [preset, setPreset] = useState("");
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [pages, setPages] = useState(1);
  const [over, setOver] = useState<Partial<Profile>>(loadProfile);
  const [advOpen, setAdvOpen] = useState(false);
  const [finding, setFinding] = useState(false);
  const [findErr, setFindErr] = useState("");
  const [pool, setPool] = useState<(DiscoverResp & { site: string }) | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [keyword, setKeyword] = useState("");
  const [agent, setAgent] = useState("");              // 写解读的智能体；"" = 跟随全局
  const [sourcePick, setSourcePick] = useState("");    // 主数据源；"" = 后端默认那家（cfg.primary）
  // 勾上的附加项（这家登记的、要额外花钱的数据，cfg.options）；换数据源清空 —— 附加项是各家自己的
  const [opts, setOpts] = useState<string[]>([]);
  const agentOpts = useInsightOptions();
  const [starting, setStarting] = useState(false);
  const [startErr, setStartErr] = useState("");
  const [jobs, setJobs] = useState<JobMeta[]>([]);
  const [view, setView] = useState<{ kind: "home" } | { kind: "job"; id: string } | { kind: "compare"; ids: string[] }>({ kind: "home" });
  const [job, setJob] = useState<JobFull | null>(null);
  const [cmp, setCmp] = useState<string[]>([]);
  const timer = useRef<number | null>(null);

  const loadJobs = useCallback(async () => {
    try { setJobs(await selectionJobs()); } catch { /* 记录列表刷新失败不打断当前操作 */ }
  }, []);

  useEffect(() => { loadJobs(); }, [loadJobs]);

  // 换数据源要重取配置：额度、单位、扣费规则、能做哪几步都跟着这家走
  useEffect(() => {
    let alive = true;
    setCfgErr("");
    selectionConfig(sourcePick || undefined).then((c) => {
      if (!alive) return;
      setCfg(c);
      setSite((s) => (c.sites.includes(s) ? s : c.sites[0] || "US"));
    }).catch((e) => { if (alive) setCfgErr(errText(e, "选品配置没取到")); });
    return () => { alive = false; };
  }, [sourcePick]);

  useEffect(() => {
    try { localStorage.setItem(PROFILE_KEY, JSON.stringify(over)); } catch { /* 隐私模式存不了就算了 */ }
  }, [over]);

  // 有任务在跑时，记录列表也跟着刷新（看得到进度点在走）
  const anyRunning = jobs.some((j) => j.status === "queued" || j.status === "running");
  useEffect(() => {
    if (!anyRunning || view.kind === "job") return;
    const t = window.setInterval(loadJobs, POLL_MS * 2);
    return () => window.clearInterval(t);
  }, [anyRunning, view.kind, loadJobs]);

  // 打开一份报告：在跑就轮询，跑完停
  useEffect(() => {
    if (view.kind !== "job") { setJob(null); return; }
    let alive = true;
    const tick = async () => {
      try {
        const j = await selectionJob(view.id);
        if (!alive) return;
        setJob(j);
        if (j.status === "queued" || j.status === "running") {
          timer.current = window.setTimeout(tick, POLL_MS);
        } else {
          loadJobs();
        }
      } catch (e) {
        if (!alive) return;
        setStartErr(errText(e, "报告没取到"));
        setView({ kind: "home" });
      }
    };
    tick();
    return () => { alive = false; if (timer.current) window.clearTimeout(timer.current); };
  }, [view, loadJobs]);

  const profile: Profile | null = useMemo(() => (cfg ? { ...cfg.profile, ...over } : null), [cfg, over]);
  const estimate = useMemo(() => {
    if (!cfg || !profile) return null;
    const can = (k: string) => cfg.capabilities.some((x) => x.key === k && x.ok);
    const extra = (cfg.options ?? []).filter((o) => opts.includes(o.key)).reduce((n, o) => n + o.cost, 0);
    return cfg.cost.base + extra + (can("voc") ? (profile.voc_top || 0) * cfg.cost.voc_each : 0)
      + (profile.patents && can("patents") ? cfg.cost.patents : 0);
  }, [cfg, profile, opts]);
  const cur = cfg?.currencies[site] || "";
  const changed = Object.keys(over).length;

  const activeFilters = (): Record<string, number> => {
    const out: Record<string, number> = {};
    for (const [k, v] of Object.entries(filters)) {
      if (v.trim() !== "" && !Number.isNaN(Number(v))) out[k] = Number(v);
    }
    return out;
  };

  const find = async () => {
    setFindErr("");
    if (mode !== "filter" && !query.trim()) { setFindErr(mode === "asin" ? "先输入 ASIN" : "先输入要找的品类"); return; }
    if (mode === "filter" && Object.keys(activeFilters()).length === 0) { setFindErr("选一个预设，或至少填一个条件"); return; }
    setFinding(true);
    try {
      const r = await selectionDiscover({ mode, query: query.trim(), site, filters: mode === "filter" ? activeFilters() : {},
                                          pages: mode === "filter" || mode === "top" ? pages : 1, profile: over,
                                          source: source || undefined });
      setPool({ ...r, site });
      setPicked(r.items.length === 1 ? [r.items[0].node_id] : []);
      setKeyword(r.keyword);
    } catch (e) {
      setFindErr(errText(e, "没找到"));
    } finally {
      setFinding(false);
    }
  };

  const start = async (rows: Candidate[]) => {
    if (!pool || rows.length === 0) return;
    setStarting(true);
    setStartErr("");
    try {
      const made: JobMeta[] = [];
      for (const c of rows) {
        made.push(await selectionStart({ node_id: c.node_id, name: c.name, keyword: keyword.trim(), site: pool.site,
                                         profile: { ...over, options: opts }, candidate: c, agent,
                                         // 「全部已接的」照传：后端据此决定做不做交叉验证（出报告的还是这一池的那家）
                                         source: source === ALL_SOURCES ? ALL_SOURCES : (pool.source || undefined) }));
      }
      await loadJobs();
      setPicked([]);
      if (made.length === 1) setView({ kind: "job", id: made[0].id });
    } catch (e) {
      setStartErr(errText(e, "评估没发起"));
    } finally {
      setStarting(false);
    }
  };

  const remove = async (m: JobMeta) => {
    if (!await confirm({ title: "删除记录", message: `删除「${m.title}」这份选品报告？`, confirmText: "删除", danger: true })) return;
    try {
      await selectionDelete(m.id);
      setCmp((c) => c.filter((x) => x !== m.id));
      loadJobs();
    } catch (e) {
      setStartErr(errText(e, "删除失败"));
    }
  };

  const setProfileField = (key: keyof Profile, raw: string | boolean) => {
    setOver((o) => {
      const next = { ...o };
      if (typeof raw === "boolean") (next as Record<string, unknown>)[key] = raw;
      else if (raw.trim() === "") delete next[key];
      else (next as Record<string, unknown>)[key] = Number(raw);
      return next;
    });
  };

  // ── 报告 / 对比视图 ──
  if (view.kind === "job") {
    const back = () => setView({ kind: "home" });
    return (
      <section className="sel" id="selection">
        {!job ? <div className="dsx-card sel-wait"><StepDots steps={[]} /><span className="sel-muted">读取中…</span></div>
          : job.status === "done" && job.result ? <Report job={job} onBack={back} />
          : <ReportPlaceholder job={job} onBack={back} onCancel={async () => {
              try { await selectionCancel(job.id); } catch (e) { setStartErr(errText(e, "停止失败")); }
            }} />}
      </section>
    );
  }
  if (view.kind === "compare") {
    return <section className="sel" id="selection"><Compare ids={view.ids} onBack={() => setView({ kind: "home" })}
                                                          onOpen={(id) => setView({ kind: "job", id })} /></section>;
  }

  const noSource = cfg && !cfg.primary;
  const unit = cfg?.unit || "点";
  const canVoc = !!cfg?.capabilities.some((x) => x.key === "voc" && x.ok);
  const canPatents = !!cfg?.capabilities.some((x) => x.key === "patents" && x.ok);
  // 第一项「全部已接的」（默认那家出报告 + 其余已接的交叉验证，ADR-0072）。没手动选过：能选就是它 —— 和加这一项之前
  // 「默认那家 + 自动交叉验证」完全一样；凑不够两家就是默认那家。这一池机会是哪家出的，深度评估就用哪家（pool.source）
  const allRow = cfg?.sources?.find((s) => s.id === ALL_SOURCES);
  const srcList = cfg?.sources?.map((s) => s.id === ALL_SOURCES ? allSourcesChoice(s.primary_label || "", s.cross ?? 0) : s);
  const source = sourcePick || (allRow?.ready ? ALL_SOURCES : cfg?.primary) || "";
  const pickedRows = pool ? pool.items.filter((c) => picked.includes(c.node_id)) : [];

  return (
    <section className="dsx-card tlx-card sel" id="selection">
      <div className="tlx-hd">
        <span className="tlx-ic"><Icon name="an-selection" size={20} /></span>
        <div className="tlx-titles">
          <h2>选品分析</h2>
          <p>从细分市场海选到立项结论：市场、竞争、需求、差异化、利润、风险逐项打分</p>
        </div>
        {/* 只写查得到的事实（剩多少点）。以前还写「交叉验证 N 家」—— N 是配了几家，不是这份报告真比对了几家
            （只有主关键词那一步会比，结果在报告「交叉验证」一节里照实写取到几家），挂在页头像是整份都交叉验证过，是不实的。 */}
        {cfg?.primary && cfg.credit_left != null && (
          <span className="sel-src-tag" title={cfg.capabilities.filter((x) => x.ok).map((x) => x.label).join("\n")}>
            {cfg.primary_label} 剩 <b className="dsx-num">{fmtInt(cfg.credit_left)}</b> {unit}
          </span>
        )}
      </div>

      {cfgErr && <Notice tone="bad">{cfgErr}</Notice>}
      {noSource && (
        <Notice tone="warn" action={<Link className="dsx-btn secondary sm" to="/hub-settings">去配置</Link>}>
          选品要一家有类目数据的数据源：Sorftime（系统配置 → 市场数据 填 Key），或在 系统配置 → 数据源 接入 Helium 10 / 西柚。
        </Notice>
      )}

      {!noSource && (
        <div className="sel-find">
          <div className="sel-find-row">
            <Segmented value={mode} onChange={(m) => { setMode(m); setFindErr(""); }} options={MODES.map((m) => ({ value: m.value, label: m.label }))} />
            <SheetSelect className="inp" value={site} onChange={setSite} style={{ width: 92 }} flags title="站点"
                         options={marketplaceOptions(cfg?.sites ?? ["US"])} />
            {srcList && <SourcePicker opts={null} list={srcList} value={source}
                                           onChange={(v) => { setSourcePick(v); setPool(null); setPicked([]); setOpts([]); }} />}
            <AgentPicker opts={agentOpts} value={agent} onChange={setAgent} />
          </div>
          {/* 换成 Helium 10 / 西柚时，和 Sorftime 口径不同、没有的项紧挨着下拉照实写（后端 sources.REGISTRY 的 notes） */}
          {cfg?.notes && cfg.notes.length > 0 && (
            <p className="sel-muted sel-src-notes">{cfg.primary_label}：{cfg.notes.join("；")}</p>
          )}
          {/* 附加项：这家要额外花钱、默认不取的数据（后端 sources.Option），勾上才算进估算、深度评估才取 */}
          {cfg?.options && cfg.options.length > 0 && (
            <div className="sel-src-opts">
              {cfg.options.map((o) => (
                <label key={o.key} className="sel-check sel-opt">
                  <input type="checkbox" checked={opts.includes(o.key)}
                         onChange={(e) => setOpts((cur) => e.target.checked ? [...cur, o.key] : cur.filter((k) => k !== o.key))} />
                  <span className="sel-opt-text">
                    <b>{o.label}</b><span className="sel-opt-cost">每个类目约 +{fmtInt(o.cost)} {unit}</span>
                    <span className="sel-muted sel-opt-desc">{o.desc}</span>
                  </span>
                </label>
              ))}
            </div>
          )}

          {mode !== "filter" ? (
            <div className="sel-find-row">
              <input className={"inp sel-q" + (mode === "asin" ? " tlx-asin" : "")} value={query} placeholder={MODES.find((m) => m.value === mode)?.ph}
                     onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !finding) find(); }}
                     maxLength={mode === "asin" ? 10 : 120} />
              {mode === "top" && <PagesPick pages={pages} setPages={setPages} />}
              <Button kind="primary" icon="search" onClick={find} disabled={finding || !cfg}>{finding ? "查找中…" : "找机会"}</Button>
            </div>
          ) : (
            <>
              <div className="sel-presets">
                {cfg?.presets.map((p) => (
                  <button key={p.key} type="button" className={"sel-preset" + (preset === p.key ? " on" : "")}
                          onClick={() => {
                            setPreset(p.key);
                            setFilters(Object.fromEntries(Object.entries(p.filters).map(([k, v]) => [k, String(v)])));
                          }}>
                    <b>{p.label}</b><span>{p.desc}</span>
                  </button>
                ))}
              </div>
              <div className="sel-filters">
                {cfg?.filter_fields.map((f) => (
                  <label key={f.key} className="tlx-f">
                    {f.label}
                    <input className="inp" inputMode="decimal" value={filters[f.key] ?? ""}
                           onChange={(e) => { setPreset(""); setFilters((x) => ({ ...x, [f.key]: e.target.value })); }} />
                  </label>
                ))}
              </div>
              <div className="sel-find-row">
                <PagesPick pages={pages} setPages={setPages} />
                <Button kind="primary" icon="search" onClick={find} disabled={finding || !cfg}>{finding ? "查找中…" : "海选"}</Button>
                <span className="sel-muted">每页 20 个细分市场，{cfg?.cost.discover_page ?? 1} {unit}</span>
              </div>
            </>
          )}

          <details className="sel-adv" open={advOpen} onToggle={(e) => setAdvOpen((e.target as HTMLDetailsElement).open)}>
            <summary>
              高级：售价、成本和红线{changed > 0 && <Pill tone="brand">改了 {changed} 项</Pill>}
            </summary>
            {profile && (
              <div className="sel-adv-bd">
                <div className="sel-filters">
                  {PROFILE_FIELDS.filter((f) => f.key !== "voc_top" || canVoc).map((f) => (
                    <label key={f.key} className="tlx-f" title={f.key === "voc_top" ? `每个竞品 ${cfg?.cost.voc_each ?? 1} ${unit}` : f.hint}>
                      <span>{f.label}{f.unit && <small>（{f.unit === "站点币" ? cur || "站点币种" : f.unit}）</small>}</span>
                      <input className="inp" type="number" step={f.step} value={over[f.key] == null ? "" : String(over[f.key])}
                             placeholder={profile[f.key] == null ? (f.hint ? "自动" : "不限") : String(cfg!.profile[f.key] ?? "")}
                             onChange={(e) => setProfileField(f.key, e.target.value)} />
                    </label>
                  ))}
                </div>
                <div className="sel-find-row">
                  {canPatents && (
                    <label className="sel-check">
                      <input type="checkbox" checked={!!profile.patents} onChange={(e) => setProfileField("patents", e.target.checked)} />
                      查专利（{cfg?.cost.patents ?? 60} {unit}）
                    </label>
                  )}
                  {changed > 0 && <Button kind="ghost" size="sm" onClick={() => setOver({})}>恢复默认</Button>}
                </div>
              </div>
            )}
          </details>

          {findErr && <Notice tone="bad">{findErr}</Notice>}
        </div>
      )}

      {pool && (
        <PoolTable pool={pool} picked={picked} setPicked={setPicked} keyword={keyword} setKeyword={setKeyword}
                   estimate={estimate} unit={unit} starting={starting} pickedRows={pickedRows} onStart={start} />
      )}
      {startErr && <Notice tone="bad">{startErr}</Notice>}

      {jobs.length > 0 && (
        <History jobs={jobs} cmp={cmp} setCmp={setCmp} onOpen={(id) => setView({ kind: "job", id })} onDelete={remove}
                 onCompare={() => setView({ kind: "compare", ids: cmp })} />
      )}
    </section>
  );
}

function PagesPick({ pages, setPages }: { pages: number; setPages: (n: number) => void }) {
  return (
    <label className="sel-pages">
      翻
      <select className="inp" value={pages} onChange={(e) => setPages(Number(e.target.value))}>
        {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
      </select>
      页
    </label>
  );
}

function PoolTable({ pool, picked, setPicked, keyword, setKeyword, estimate, unit, starting, pickedRows, onStart }: {
  pool: DiscoverResp & { site: string }; picked: string[]; setPicked: (v: string[]) => void;
  keyword: string; setKeyword: (v: string) => void; estimate: number | null; unit: string; starting: boolean;
  pickedRows: Candidate[]; onStart: (rows: Candidate[]) => void;
}) {
  const toggle = (id: string) => {
    if (picked.includes(id)) setPicked(picked.filter((x) => x !== id));
    else if (picked.length < MAX_PICK) setPicked([...picked, id]);
  };
  return (
    <div className="sel-pool">
      <div className="sel-pool-hd">
        <b>机会池</b>
        <span className="sel-muted">{pool.items.length} 个细分市场 · {pool.site} · 本次扣 {pool.spent} {pool.unit || unit} · 按机会分排序，勾选最多 {MAX_PICK} 个做深度评估</span>
      </div>
      {pool.warnings.length > 0 && <Notice tone="warn">{pool.warnings.join("；")}</Notice>}
      {pool.items.length === 0 ? <div className="sel-muted sel-pad">没找到符合的细分市场，换个词或放宽条件。</div> : (
        <div className="dsx-table-wrap">
          <table className="dsx-table sel-pool-tbl">
            <thead>
              <tr>
                <th aria-label="选择" />
                <th>细分市场</th>
                <th className="num">机会分</th>
                <th className="num">{pool.units_label || "Top100 月销"}</th>
                <th className="num">均价</th>
                <th className="num">头部 3 品</th>
                <th className="num">自营</th>
                <th className="num">新品占比</th>
                <th className="num">平均评论</th>
              </tr>
            </thead>
            <tbody>
              {pool.items.map((c) => {
                const on = picked.includes(c.node_id);
                return (
                  <tr key={c.node_id} className={on ? "is-on" : ""} onClick={() => toggle(c.node_id)}>
                    <td className="c-pick"><input type="checkbox" checked={on} readOnly disabled={!on && picked.length >= MAX_PICK} aria-label={`选择 ${c.name}`} /></td>
                    <td className="c-name">
                      <div className="sel-cat-line">
                        <span className="sel-cat">{c.name || c.node_id}</span>
                        {c.flags?.map((f) => <Pill key={f} tone="bad">{f}</Pill>)}
                      </div>
                      <div className="sel-muted sel-sub-wide">{[c.node_id, ...(c.notes ?? [])].join(" · ")}</div>
                    </td>
                    <td className="num c-score"><span className={"sel-score is-" + scoreTone(c.score)}>{c.score ?? "—"}</span></td>
                    <td className="num c-meta"><span className="sel-mlbl">月销 </span>{fmtInt(c.top100_units)}</td>
                    <td className="num c-meta"><span className="sel-mlbl">均价 </span>{fmtNum(c.avg_price)}</td>
                    <td className="num c-meta"><span className="sel-mlbl">头部 3 品 </span>{fmtPct(c.top3_product_share)}</td>
                    <td className="num c-meta"><span className="sel-mlbl">自营 </span>{fmtPct(c.amazon_share)}</td>
                    <td className="num c-meta"><span className="sel-mlbl">新品 </span>{fmtPct(c.new3m_share)}</td>
                    <td className="num c-meta"><span className="sel-mlbl">评论 </span>{fmtInt(c.avg_reviews)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {pool.items.length > 0 && (
        <div className="sel-go">
          <label className="tlx-f">
            主关键词
            <input className="inp" value={keyword} onChange={(e) => setKeyword(e.target.value)} placeholder="空着 = 用类目搜索量最大的词" maxLength={120} />
          </label>
          <Button kind="primary" icon="analysis" disabled={starting || pickedRows.length === 0} onClick={() => onStart(pickedRows)}>
            {starting ? "发起中…" : pickedRows.length > 1 ? `深度评估 ${pickedRows.length} 个` : "深度评估"}
          </Button>
          {estimate != null && (
            <span className="sel-muted">每个约 {estimate} {unit}{pickedRows.length > 1 ? `，共约 ${estimate * pickedRows.length} ${unit}` : ""}，后台跑 1~3 分钟</span>
          )}
        </div>
      )}
    </div>
  );
}

function History({ jobs, cmp, setCmp, onOpen, onDelete, onCompare }: {
  jobs: JobMeta[]; cmp: string[]; setCmp: (v: string[]) => void;
  onOpen: (id: string) => void; onDelete: (m: JobMeta) => void; onCompare: () => void;
}) {
  const toggle = (id: string) => {
    if (cmp.includes(id)) setCmp(cmp.filter((x) => x !== id));
    else if (cmp.length < MAX_PICK) setCmp([...cmp, id]);
  };
  return (
    <div className="sel-pool">
      <div className="sel-pool-hd">
        <b>评估记录</b>
        <span className="sel-muted">勾 2~{MAX_PICK} 份完成的报告可以并排对比</span>
        {cmp.length >= 2 && <Button kind="secondary" size="sm" icon="diff" onClick={onCompare}>对比 {cmp.length} 份</Button>}
      </div>
      <div className="dsx-table-wrap">
        <table className="dsx-table sel-hist">
          <thead>
            <tr><th aria-label="对比" /><th>细分市场</th><th>结论</th><th className="num">总分</th><th className="num">花费</th><th className="num">时间</th><th aria-label="操作" /></tr>
          </thead>
          <tbody>
            {jobs.map((m) => {
              const done = m.status === "done";
              return (
                <tr key={m.id} onClick={() => onOpen(m.id)}>
                  <td className="c-pick" onClick={(e) => e.stopPropagation()}>
                    <input type="checkbox" checked={cmp.includes(m.id)} disabled={!done || (!cmp.includes(m.id) && cmp.length >= MAX_PICK)}
                           onChange={() => toggle(m.id)} aria-label={`对比 ${m.title}`} />
                  </td>
                  <td className="c-name"><div className="sel-cat">{m.title}</div><div className="sel-muted sel-sub">{m.input.site} · {m.input.keyword || "自动选词"}</div></td>
                  {/* 状态和结论合一列：完成了只看结论，没完成看进度；失败原因悬停看、点开看全文 */}
                  <td className="c-meta">{done ? <VerdictPill verdict={m.verdict} />
                    : m.status === "running" || m.status === "queued" ? <StepDots steps={m.steps} />
                    : <span title={m.error || undefined}><JobStatusPill status={m.status} /></span>}</td>
                  <td className="num c-meta">{m.total != null && <span className="sel-mlbl">总分 </span>}{m.total ?? <span className="sel-dsk">—</span>}</td>
                  <td className="num c-meta">{m.spent ? <><span className="sel-mlbl">扣 </span>{m.spent}<small className="sel-unit"> {m.unit || "点"}</small></> : <span className="sel-dsk">—</span>}</td>
                  <td className="num c-meta sel-muted-m">{new Date(m.created_at).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false })}</td>
                  <td className="c-act" onClick={(e) => e.stopPropagation()}>
                    <button type="button" className="sel-icon-btn" title="删除" aria-label={`删除 ${m.title}`} onClick={() => onDelete(m)}>
                      <Icon name="close" size={14} />
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
