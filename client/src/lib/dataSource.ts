// Shared market-data source selection, used by 首页 / 市场调研 / 打法推荐.
// Availability is surface-specific so unsupported providers can never fall
// through to a different backend silently.
//
// 内置三家写死在这里（它们各有专用的后端服务模块）；用户自建的 MCP 数据源
// 从 /api/data-sources 拉，id 一律带 `custom:` 前缀，与内置 id 永不撞名。
import { useEffect, useSyncExternalStore } from "react";
import { listConfiguredSources, listDataSources } from "../api/dataSources";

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
    return Array.isArray(parsed) ? parsed.filter((s) => s && typeof s.id === "string") : [];
  } catch {
    return [];
  }
}

function writeCache(list: DataSourceMeta[]): void {
  try {
    localStorage.setItem(CACHE_KEY, JSON.stringify(list));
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

/** 拉一次自定义源清单。失败时保留上一次的快照，不要把已配好的源从下拉里抹掉。 */
export function loadCustomDataSources(force = false): Promise<DataSourceMeta[]> {
  if (loaded && !force) return Promise.resolve(customs);
  // 同步的在途去重：StrictMode 下同一次挂载会渲染两遍，`loaded` 要等 fetch
  // 回来才置位，光靠它挡不住第二发请求。
  if (inflight && !force) return inflight;
  inflight = (async () => {
    try {
      const body = await listDataSources();
      if (body.surface_requires && typeof body.surface_requires === "object") surfaceRequires = body.surface_requires;
      // 内置源有没有填 Key：没填的在下拉里灰掉并说明，而不是选了之后满屏报错
      try {
        builtinConfigured = new Set((await listConfiguredSources("market")).map((x) => x.id));
      } catch { /* 问不到就当都可用，别挡页面 */ }
      const stored = (body.member_views || []).filter(x=>["web:sellersprite","web:helium10"].includes(x.id))
        .map((x): DataSourceMeta => ({id:x.id as DataSourceId,name:x.name,custom:true,ready:true,
          surfaces:["home","market","playbook"],note:"只读已入库的单品和关键词，缺数据时不会自动派发任务",
          caps:["home_asin_pulse","home_keyword_pulse","keyword_pipeline","asin_pipeline"]}));
      setCustomDataSources([...(body.sources || []).map(toMeta),...stored]);
    } catch {
      loaded = true; // 拉失败也别每次渲染都重试，交给显式 force 刷新
    } finally {
      inflight = null;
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
  const v = (typeof localStorage !== "undefined" ? localStorage.getItem(KEY) : null) as DataSourceId | null;
  // 自定义源被删掉后，存在 localStorage 里的旧选择会变成一个不存在的 id ——
  // 落回 sorftime，而不是让页面一直请求一个后端会 400 的数据源。
  return v && allDataSources().some((s) => s.id === v) ? v : "sorftime";
}

export function setDataSource(id: DataSourceId): void {
  localStorage.setItem(KEY, id);
}

export function dataSourceMeta(id: DataSourceId, surface?: DataSourceSurface): DataSourceMeta {
  const source =
    allDataSources().find((s) => s.id === id) ??
    // 清单还没加载完时，至少把名字显示成 id 后半段而不是整串 `custom:xxx`
    (typeof id === "string" && id.startsWith("custom:")
      ? { id, name: id.slice(7), ready: false, surfaces: [] as DataSourceSurface[], custom: true }
      : DATA_SOURCES[0]);
  if (!surface) return source;
  const onSurface = source.surfaces.includes(surface);
  const noKey = !source.custom && source.id !== "sif" && builtinConfigured !== null && !builtinConfigured.has(source.id);
  return {
    ...source,
    ready: source.ready && onSurface && !noKey,
    note: noKey ? "没填 Key：到 系统配置 → 市场数据"
      : source.custom && source.ready && !onSurface ? missingNote(source, surface)
      : source.note,
  };
}
