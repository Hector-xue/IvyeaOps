// 任务台：会话列表与工作区、文件夹选择、预设、审批记录、产物文件。
import { api } from "./client";
import type { SheetData, SlideData } from "../lib/artifactPreview";

// ── 任务台会话与工作区 ──────────────────────────────────────────────────────
export type ConsoleSessionRow = {
  id: string;
  title: string;
  preview: string;
  turns: number;
  updated: number;
  workspace: string;
  owner: string;
  /** 会话开在哪个板块：任务台 / AI 问答 / 知识库 / 终端。空 = 未登记的历史会话。 */
  source?: ConsoleSource | "";
  /** false = agent 那边有正文但 ops 没登记归属（悬浮球/终端开的，仅管理员可见）。 */
  indexed: boolean;
  /** 这条会话此刻有没有一轮在跑（agent ≥ v1.16.0）。左栏据此打闪烁标记。 */
  running?: boolean;
  /** 终端会话开在哪个目录（agent 落盘的 cwd）。**只是展示标签，不是工作区**。 */
  cwd?: string;
  /** 外部智能体（Claude Code / Codex …）跑的会话：那一家的名字。空 = IvyeaAgent。 */
  agent?: string;
};

/**
 * 共用 agent 会话库的各个入口，靠这个字段区分来源。
 *
 * 前三个是 ops 自己的网页板块，会话开出来时就登记了归属；`cli` 不一样 ——
 * 那是有人在终端里敲 `ivyea chat` 开的，ops 只是从 agent 的共享会话库里读到，
 * 索引表里多半没有行，来源是服务端按 agent 给的 origin 现推的。
 */
export type ConsoleSource = "console" | "assistant" | "brain" | "cli";

export const SOURCE_LABEL: Record<ConsoleSource, string> = {
  console: "任务台",
  assistant: "AI 问答",
  brain: "知识库",
  cli: "终端",
};

/**
 * 各来源的归属页面 —— 左栏点一条会话回到它本来的板块。
 *
 * assistant 指向任务台：AI 问答那一页已经并进任务台，但**来源标记要留着** ——
 * 历史会话是按来源筛选的，把 assistant 从类型里删掉等于让那些老对话在左栏里
 * 筛不出来。会话本身一条没动，只是都在任务台里打开。
 */
export const SOURCE_PATH: Record<ConsoleSource, string> = {
  console: "/console",
  assistant: "/console",
  brain: "/brain",
  // 终端会话就是带工具的 agent 会话，和任务台的完全同构，所以在任务台里打开。
  cli: "/console",
};

export type ConsoleWorkspace = {
  name: string; path: string; builtin: boolean;
  /** 该工作区的**真实**会话数（服务端在分页前数的）。别拿当前页里的条数当计数 ——
   *  只加载了 60 条时，一个有 211 条的工作区会显示成 60，看着像会话丢了。 */
  count?: number;
};

/** 目录浏览（给「新建工作区」选绑定目录用）。走 agents 那套 /browse-filesystem，
 *  **仅管理员**可用（后端 require_admin_actor），非管理员会 403 —— 调用方要退回手填。 */
export type FolderEntry = { path: string; name: string; type: "directory" };

export async function browseFolders(path?: string) {
  const { data } = await api.get<{
    path: string; parent: string; suggestions: FolderEntry[]; isDrives?: boolean;
  }>("/agents/browse-filesystem", { params: path ? { path } : {} });
  return data;
}

export async function createFolder(path: string) {
  const { data } = await api.post<{ success: boolean; path: string }>(
    "/agents/create-folder", { path });
  return data;
}

export async function consoleSessions(
  workspace = "", limit = 60, source = "", q = "", offset = 0,
) {
  const { data } = await api.get<{
    ok: boolean; sessions: ConsoleSessionRow[]; workspaces: ConsoleWorkspace[];
    /** false = agent 读不到，列表是空的但不代表会话没了。 */
    agent_available?: boolean;
    /** 过滤后的总条数（不是本页条数）。 */
    total?: number;
    offset?: number;
    /** 服务端算好的，前端别自己推 —— 推错就是"加载更多"点了没反应。 */
    has_more?: boolean;
  }>("/ivyea-agent/console/sessions", { params: { workspace, limit, source, q, offset } });
  return data;
}

export async function consoleSessionPatch(
  sessionId: string, patch: { title?: string; workspace?: string },
) {
  const { data } = await api.patch<{ ok: boolean }>(
    `/ivyea-agent/console/sessions/${encodeURIComponent(sessionId)}`, patch);
  return data;
}

export async function consoleSessionDelete(sessionId: string) {
  const { data } = await api.delete<{ ok: boolean }>(
    `/ivyea-agent/console/sessions/${encodeURIComponent(sessionId)}`);
  return data;
}

/** path 可选，且**仅管理员**能绑目录 —— 绑了它就是 Agent 文件工具的工作目录。 */
/** 工作区列表。后端 GET /console/workspaces 一直都在，只是前端此前都从会话列表里顺带取。 */
export async function consoleWorkspaces() {
  const { data } = await api.get<{ ok: boolean; workspaces: ConsoleWorkspace[] }>(
    "/ivyea-agent/console/workspaces");
  return data.workspaces || [];
}

export async function consoleWorkspaceCreate(name: string, path = "") {
  const { data } = await api.post<{ ok: boolean; workspace: ConsoleWorkspace }>(
    "/ivyea-agent/console/workspaces", { name, path });
  return data;
}

export async function consoleWorkspaceDelete(name: string) {
  const { data } = await api.delete<{ ok: boolean; sessions_moved: number }>(
    `/ivyea-agent/console/workspaces/${encodeURIComponent(name)}`);
  return data;
}

/** 左栏需要刷新会话列表时广播它（发完一轮、改名、删除…）。 */
export const CONSOLE_SESSIONS_CHANGED = "ivyea-ops:console-sessions-changed";

/**
 * @param expectId 期望这一次刷新之后能在列表里看到的会话 id。会话是 agent 侧落库的，
 *   「开始」事件到得比落库早一拍 —— 左栏取回来没看见它，就按这个 id 再补取一次，
 *   而不是让用户去刷新整页。
 */
export function notifyConsoleSessionsChanged(expectId?: string) {
  window.dispatchEvent(new CustomEvent(CONSOLE_SESSIONS_CHANGED, { detail: { expectId } }));
}

/** 把外部会话（旧 localStorage 历史等）搬进 agent 会话库。按 id 幂等，重复调用是覆盖。 */
export async function consoleSessionImport(
  source: "assistant" | "brain",
  sessions: { id: string; created?: number; messages: { role: "user" | "assistant"; content: string }[] }[],
) {
  const { data } = await api.post<{ ok: boolean; imported: string[]; count: number; skipped: number }>(
    "/ivyea-agent/console/sessions/import", { source, sessions });
  return data;
}

/** 智能体预设：一套"这类活按这么跑"的设置（技能 + 审批档位 + 工作区）。按用户隔离。 */
export type ConsolePreset = {
  name: string; skill: string;
  /** 线上语义的审批档位，见 lib/approvalModes。 */
  approval: "none" | "remote" | "auto";
  workspace: string;
  /** 人设/判断标准。套用时整段并进这一轮的系统提示。 */
  system: string;
  note: string; created: number;
};

export async function consolePresets() {
  const { data } = await api.get<{ ok: boolean; presets: ConsolePreset[] }>("/ivyea-agent/console/presets");
  return data.presets || [];
}

export async function consolePresetSave(p: Omit<ConsolePreset, "created">) {
  const { data } = await api.post<{ ok: boolean; preset: ConsolePreset }>("/ivyea-agent/console/presets", p);
  return data.preset;
}

export async function consolePresetDelete(name: string) {
  const { data } = await api.delete<{ ok: boolean }>(
    `/ivyea-agent/console/presets/${encodeURIComponent(name)}`);
  return data;
}

/** 预设变了 → 任务台的下拉要跟着变。和会话列表用同一套广播机制。 */
export const CONSOLE_PRESETS_CHANGED = "ivyea-ops:console-presets-changed";

export function notifyConsolePresetsChanged() {
  window.dispatchEvent(new Event(CONSOLE_PRESETS_CHANGED));
}

/** 一条会话的审批留痕（谁在什么时候批了/拒了哪一步写操作）。 */
export type ConsoleApproval = {
  request_id: string; session_id: string; principal: string;
  title: string; op_type: string;
  /** "" = 还没决定（页面中途关掉）；timeout = 超时自动拒。 */
  decision: "" | "approve" | "session" | "deny" | "abort" | "timeout" | string;
  requested_at: number; decided_at: number;
};

export async function consoleSessionApprovals(sessionId: string) {
  const { data } = await api.get<{ ok: boolean; approvals: ConsoleApproval[] }>(
    `/ivyea-agent/console/sessions/${encodeURIComponent(sessionId)}/approvals`);
  return data.approvals || [];
}

// ── 任务台产物文件 ──────────────────────────────────────────────────────────
//
// 「跑完了，把东西拿走」是任务的最后一步。列表落在服务端，所以**刷新、隔天回来
// 都还在** —— file_change 事件只活在跑那一轮的标签页内存里，靠它撑不起下载。

export type ConsoleFile = {
  /** 下载 / 预览的唯一寻址方式。服务端按它查路径，路径永不来自前端。 */
  id: string;
  name: string;
  path: string;
  action: string;
  changes: number;
  last_seen: number;
  /** 渲染器选择（服务端 file_preview.KIND_BY_EXT 判定）：markdown | csv | text | html | mermaid | image | pdf |
   *  video | audio | sheet | slides | doc | binary。 */
  kind: string;
  /** 现场 stat 的结果 —— 文件后来被删了这里就是 false。 */
  exists: boolean;
  size: number;
  mtime: number;
  previewable: boolean;
};

export async function consoleSessionFiles(sessionId: string) {
  const { data } = await api.get<{ ok: boolean; files: ConsoleFile[] }>(
    `/ivyea-agent/console/sessions/${encodeURIComponent(sessionId)}/files`);
  return data.files || [];
}

export async function consoleFileText(fileId: string) {
  const { data } = await api.get<{
    ok: boolean; name: string; path: string; kind: string;
    text: string; truncated: boolean; size: number;
    sheets?: SheetData[]; slides?: SlideData[];
  }>(`/ivyea-agent/console/files/${encodeURIComponent(fileId)}/text`);
  return data;
}

/**
 * 文件本体的地址。
 *
 * 直接给 `<a href>` / `<img src>` 用 —— 鉴权是 cookie，同源请求自动带上，
 * 不需要前端先取 blob 再造 objectURL（那样大文件会整个进内存）。
 */
export function consoleFileRawUrl(fileId: string, download = true) {
  return `/api/ivyea-agent/console/files/${encodeURIComponent(fileId)}/raw?download=${download ? 1 : 0}`;
}

// ── 记忆管理 ────────────────────────────────────────────────────────────────
//
// 记忆里装的是"我是谁、我定过什么规矩、agent 从我身上推断出了什么"。
// 读只要登录，写要管理员 —— 写入会直接改变 agent 以后的行为。
