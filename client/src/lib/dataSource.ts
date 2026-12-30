import { readPreference, writePreference } from "./devicePrefs";
// Shared market-data source selection, used by 首页 / 市场调研 / 打法推荐.
// Availability is surface-specific so unsupported providers can never fall
// through to a different backend silently.
//
// 内置三家写死在这里（它们各有专用的后端服务模块）；用户自建的 MCP 数据源
// 从 /api/data-sources 拉，id 一律带 `custom:` 前缀，与内置 id 永不撞名。
import { useEffect, useRef, useSyncExternalStore } from "react";
import { listConfiguredSources, listDataSources, lookupData } from "../api/dataSources";
import { errText } from "./errText";
import { wordReport } from "../api/warehouseOps";

export type BuiltinDataSourceId = "sorftime" | "sif" | "sellersprite";
export type CustomDataSourceId = `custom:${string}`;
export type DataSourceId = BuiltinDataSourceId | CustomDataSourceId | "web:sellersprite" | "web:helium10";
export type DataSourceSurface = "market" | "playbook" | "home";

export type DataSourceMeta = {
  id: DataSourceId;
  name: string;
  ready: boolean;
  note?: string;
  surfaces: DataSourceSurface[];
  custom?: boolean;
  onDemand?: boolean;
  direct?: boolean;
  historyOnly?: boolean;
  /** 自定义源已配好的能力名（用来说明缺什么） */
  caps?: string[];
};

export const DATA_SOURCES: DataSourceMeta[] = [
  { id: "sorftime", name: "Sorftime", ready: true, surfaces: ["market", "playbook", "home"] },
  { id: "sellersprite", name: "卖家精灵", ready: true, surfaces: ["market", "playbook", "home"] },
  // SIF：IvyeaOps 自己没写过它的取数（分析工具里叫 sif_service 的模块实际调的是 Sorftime）。
  // 填了 SIF Key 只会同步给 IvyeaAgent，任务台 / ASIN 审计里由 Agent 自己调。看板、调研、打法用不了。
  { id: "sif", name: "SIF", ready: false, surfaces: [], note: "还没填 Key：填了会自动接成数据源" },
];

const KEY = "ivyea-ops-data-source";
const CACHE_KEY = "ivyea-ops-custom-data-sources";

// ── 自定义源的本地快照 ──────────────────────────────────────────────────────
//
// 缓存到 localStorage 的原因：刷新后第一帧就要能把 `custom:myerp` 显示成
// 「我的源」。不缓存的话，接口回来之前下拉框和标题会先闪一下裸 id，看起来像
// 出了错。缓存只用于显示，可用性仍以后端返回为准。

let customs: DataSourceMeta[] = readCache();
let loaded = false;
const listeners = new Set<() => void>();

function readCache(): DataSourceMeta[] {
  try {
    const raw = localStorage.getItem(CACHE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    // 网页授权与登录身份有关。旧快照不能决定本次操作能否派发电脑。
    return Array.isArray(parsed) ? parsed.filter((s) => s && typeof s.id === "string" && !s.id.startsWith("web:")) : [];
  } catch {
    return [];
  }
}

function writeCache(list: DataSourceMeta[]): void {
  try {
    localStorage.setItem(CACHE_KEY, JSON.stringify(list.filter(s=>!s.id.startsWith("web:"))));
  } catch {
    /* 隐私模式下写不了，纯显示优化，忽略 */
  }
}

function emit(): void {
  for (const fn of listeners) fn();
}

/** 后端返回的一条自定义源配置 → 选择器要的元数据。 */
/** 自定义源要在某个页面出现，至少得配好哪几项能力（后端 SURFACE_REQUIRES 的中文版）。 */
const SURFACE_LABEL: Record<DataSourceSurface, string> = { home: "市场看板", market: "市场调研", playbook: "打法推荐" };
const CAP_LABEL: Record<string, string> = {
  home_asin_pulse: "ASIN 卡片", keyword_pipeline: "关键词调研", asin_pipeline: "ASIN 调研",
  home_keyword_pulse: "关键词卡片", home_market_metrics: "大盘指标",
};
let surfaceRequires: Record<string, string[]> = { home: ["home_asin_pulse"], market: ["keyword_pipeline"], playbook: ["keyword_pipeline"] };

/** 内置源有没有填 Key（以后端为准）。null = 还没问到，先按可用显示，别把页面挡住。 */
let builtinConfigured: Set<string> | null = null;

export function toMeta(source: {
  id: string;
  name?: string;
  enabled?: boolean;
  surfaces?: string[];
  note?: string;
  capabilities?: Record<string, unknown>;
}): DataSourceMeta {
  const surfaces = (source.surfaces || []).filter(
    (s): s is DataSourceSurface => s === "market" || s === "playbook" || s === "home",
  );
  return {
    id: `custom:${source.id}` as CustomDataSourceId,
    name: source.name || source.id,
    ready: source.enabled !== false && surfaces.length > 0,
    surfaces,
    note: source.enabled === false ? "已停用" : surfaces.length ? source.note : "未启用任何板块",
    custom: true,
    caps: Object.keys(source.capabilities || {}),
  };
}

/** 自定义源在这个页面为什么用不了：缺哪项能力、去哪补。 */
function missingNote(source: DataSourceMeta, surface: DataSourceSurface): string {
  const need = (surfaceRequires[surface] || []).filter((c) => !(source.caps || []).includes(c));
  const what = need.map((c) => `「${CAP_LABEL[c] || c}」`).join("");
  return `没接${SURFACE_LABEL[surface]}${what ? `：缺${what}能力` : ""}。到 系统配置 → 市场数据 补上`;
}

export function setCustomDataSources(list: DataSourceMeta[]): void {
  customs = list;
  loaded = true;
  writeCache(list);
  emit();
}

let inflight: Promise<DataSourceMeta[]> | null = null;
let version = 0;

/** 拉一次自定义源清单。失败时保留上一次的快照，不要把已配好的源从下拉里抹掉。 */
export function loadCustomDataSources(force = false): Promise<DataSourceMeta[]> {
  if (loaded && !force) return Promise.resolve(customs);
  // 同步的在途去重：StrictMode 下同一次挂载会渲染两遍，`loaded` 要等 fetch
  // 回来才置位，光靠它挡不住第二发请求。
  if (inflight && !force) return inflight;
  const current = ++version;
  inflight = (async () => {
    try {
      const body = await listDataSources();
      if (current !== version) return customs;
      if (body.surface_requires && typeof body.surface_requires === "object") surfaceRequires = body.surface_requires;
      // 内置源有没有填 Key：没填的在下拉里灰掉并说明，而不是选了之后满屏报错
      try {
        const builtins = await listConfiguredSources("market");
        if (current === version) builtinConfigured = new Set(builtins.map((x) => x.id));
      } catch { /* 问不到就当都可用，别挡页面 */ }
      if (current !== version) return customs;
      const stored = (body.member_views || []).filter(x=>["web:sellersprite","web:helium10"].includes(x.id))
        .map((x): DataSourceMeta => x.history_only || x.requires_login ? {
          id:x.id as DataSourceId, name:x.name, custom:true, ready:!!x.history_only && !x.requires_login,
          surfaces:["home"], historyOnly:!!x.history_only,
          note:x.requires_login ? "无法核对原账号或数据仓已关闭，请在管理数据源中检查并重新登录。" :
            x.history_reason==="review" ? "市场看板可查看本机历史，更新数据时需重新登录。" :
            "网页登录已过期，仅可在市场看板查看原账号已保存的记录。",
        } : ({id:x.id as DataSourceId,name:x.name,custom:true,ready:true,
          surfaces:["home","market","playbook"],onDemand:!!x.on_demand||!!x.direct,direct:!!x.direct,
          note:x.direct?"先读本机，缺失或过期时自动查卖家精灵网页并保存。":
            x.on_demand ? "先读数据仓。手动查单条时，缺数据才打开已授权网页" : "仅读取已入库的单品和关键词",
          caps:["home_asin_pulse","home_keyword_pulse","keyword_pipeline","asin_pipeline"]}));
      setCustomDataSources([...(body.sources || []).map(toMeta),...stored]);
    } catch {
      if (current === version) setCustomDataSources(customs.filter(s=>!s.id.startsWith("web:")));
    } finally {
      if (current === version) inflight = null;
    }
    return customs;
  })();
  return inflight;
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

let snapshot: DataSourceMeta[] = [...DATA_SOURCES, ...customs];
let snapshotFor = customs;

function getSnapshot(): DataSourceMeta[] {
  // useSyncExternalStore 要求快照引用稳定，每次新建数组会导致无限重渲染。
  if (snapshotFor !== customs) {
    snapshotFor = customs;
    // SIF 填了 Key 后会被自动接成自定义源（custom:sif-mcp）：那时就不再显示内置那个灰着的占位项
    const sifWired = customs.some((c) => c.id === "custom:sif-mcp");
    snapshot = [...DATA_SOURCES.filter((d) => !(sifWired && d.id === "sif")), ...customs];
  }
  return snapshot;
}

export function allDataSources(): DataSourceMeta[] {
  return getSnapshot();
}

/** 选择器用：内置 + 自定义，且自定义源清单变化时会触发重渲染。 */
export function useDataSources(): DataSourceMeta[] {
  const list = useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
  useEffect(() => {
    void loadCustomDataSources();
  }, []);
  return list;
}

export function getDataSource(): DataSourceId {
  const v = readPreference(KEY) as DataSourceId | null;
  // 缺失或已暂停的来源也保留选择，以免刷新时改用有费用的来源。
  return v && (v.startsWith("web:") || v.startsWith("custom:") || allDataSources().some((s) => s.id === v)) ? v : "sorftime";
}

export function setDataSource(id: DataSourceId): void {
  writePreference(KEY, id);
  if (id.startsWith("web:") || id.startsWith("custom:")) {
    for (const surface of ["market","playbook"]) writePreference("ivyea-ops.source-all."+surface,"0");
  }
}

const WEB_CHOICE = "ivyea-ops:warehouse-source";

export function chooseWebsite(value: string) {
  if (value !== "web:sellersprite" && value !== "web:helium10") return;
  setDataSource(value);
  window.dispatchEvent(new CustomEvent(WEB_CHOICE, {detail:value}));
  void loadCustomDataSources(true);
}

// 报告页面切走后仍在运行。显式设置工作台来源时，不修改正在生成的那一份。
export function useWebsiteChoice(set: (id:DataSourceId)=>void, running=false) {
  const pending = useRef<DataSourceId|null>(null);
  useEffect(()=>{
    function changed(evt:Event) {
      const value=(evt as CustomEvent).detail;
      if (value!=="web:sellersprite" && value!=="web:helium10") return;
      if (running) pending.current=value;
      else set(value);
    }
    if (!running && pending.current) {
      set(pending.current);pending.current=null;
    }
    window.addEventListener(WEB_CHOICE,changed);
    return ()=>window.removeEventListener(WEB_CHOICE,changed);
  },[set,running]);
}

export function dataSourceMeta(id: DataSourceId, surface?: DataSourceSurface): DataSourceMeta {
  const source =
    allDataSources().find((s) => s.id === id) ??
    // 清单还没加载完时，至少把名字显示成 id 后半段而不是整串 `custom:xxx`
    (typeof id === "string" && (id.startsWith("custom:") || id.startsWith("web:"))
      ? { id, name: id === "web:sellersprite" ? "卖家精灵网页" : id === "web:helium10" ? "Helium 10 网页" : id.split(":")[1],
          note:"当前来源未启用，请到系统配置的本机数据仓检查授权或重新选择", ready: false, surfaces: [] as DataSourceSurface[], custom: true }
      : DATA_SOURCES[0]);
  if (!surface) return source;
  const onSurface = source.surfaces.includes(surface);
  const noKey = !source.custom && source.id !== "sif" && builtinConfigured !== null && !builtinConfigured.has(source.id);
  return {
    ...source,
    ready: source.ready && onSurface && !noKey,
    note: noKey ? "没填 Key：到 系统配置 → 市场数据"
      : source.custom && source.ready && !onSurface && !source.historyOnly ? missingNote(source, surface)
      : source.note,
  };
}

/** 仅从用户主动的单条操作调用。普通页面预览、批量刷新和后台任务不能派发。 */
export async function workbenchCard(id: DataSourceId, mode: "asin"|"keyword", query: string, site: string,
                                    options: {batch?: boolean; force?:boolean; signal?: AbortSignal} = {}) {
  if (!id.startsWith("web:")) return null;
  const live = !!dataSourceMeta(id).onDemand && !options.batch;
  try {
    const result = await lookupData(mode === "asin" ? "home_asin_pulse" : "home_keyword_pulse", {
      [mode]: query.trim(), site, source: id, cache_only: !live, ...(live ? {workbench:true} : {}),
      ...(live && options.force && dataSourceMeta(id).direct ? {force:true} : {}),
    }, options.signal);
    if (!result.persisted) throw new Error("本次未能入库。请检查数据仓开关和可用空间后重试");
    return result;
  } catch (err) {
    if (options.signal?.aborted) throw new DOMException("已停止等待", "AbortError");
    throw new Error(errText(err, "读取本机数据仓失败，请在「我的账号」检查连接"));
  }
}

/** 词表是附加证据。补录失败时只复用当前授权的资料，不重复发起网页查询。 */
export async function researchCards(id: DataSourceId, mode: "asin"|"keyword", query: string, site: string,
                                    signal: AbortSignal, progress: (value:{step:string;done:number;total:number})=>void) {
  const words = id==="web:sellersprite" && dataSourceMeta(id).direct;
  const notes:string[] = [];
  async function readWords(reverse:boolean) {
    progress({step:reverse?"核对卖家精灵反查词和自然排名":"核对卖家精灵关键词和拓展词",done:reverse?1:0,total:2});
    try {
      const result = await wordReport(query.trim(),site,reverse);
      if (!result.complete) notes.push("本次词表样本 "+result.rows.length+" / "+(result.total??"未知")+" 条");
      return true;
    } catch(e) {
      notes.push("未能补齐"+(reverse?"反查词":"拓展词")+"，沿用当前账号已保存的资料。"+errText(e,"可稍后刷新词表"));
      return false;
    }
  }
  const failed = words && mode==="keyword" && !await readWords(false);
  if (signal.aborted) return [];
  const card = await workbenchCard(id,mode,query,site,{signal,batch:failed}).catch(e=>{
    if (failed) throw new Error(notes.join(" ")+" "+errText(e));
    throw e;
  });
  if (words && mode==="asin" && !signal.aborted) await readWords(true);
  if (card) notes.unshift((card.cached?"复用数据仓":card.coalesced?"合并查询":"已查询并入库")+" · "+card.source_name+" · "+new Date(card.fetched_at).toLocaleString());
  return notes;
}
