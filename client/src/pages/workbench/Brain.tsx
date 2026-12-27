import Icon from "../../components/Icon";
import { Button, Card, EmptyState, MetaItem, Notice, PageHeader, Pill, Segmented } from "../../components/ds";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { useConfirm } from "../../components/ConfirmDialog";
import BrainMarkdown from "./BrainMarkdown";
import SheetSelect from "../../components/SheetSelect";
import KnowledgeGovernancePanel from "./KnowledgeGovernance";
import MemoryPanel from "./MemoryPanel";
import {
  brainChatStatus,
  brainChatMigrateToAgent,
  brainDoctor,
  brainFileRead,
  brainFileWrite,
  brainFileDelete,
  brainFiles,
  brainGetPage,
  brainImport,
  brainIngestText,
  brainIngestUrl,
  brainOverview,
  brainSearch,
  brainUpload,
  brainUploads,
  type BrainChatStatus,
  type BrainFileItem,
  type BrainOverview,
  type BrainSearchItem,
  type BrainUploadItem,
  type BrainUploadResponse,
} from "../../api/client";
import {
  answerResetDiscards,
  ivyeaAgentChatStream,
  ivyeaAwaitSessionAnswer,
  ivyeaChatSession,
  ivyeaChatSessionDelete,
  ivyeaChatSessions,
} from "../../api/ivyeaAgent";
import { errText } from "../../lib/errText";

// Unified chat store = the agent's native session library (shared with the
// floating dock). These lightweight shapes normalize the agent responses for
// this page's UI.
type ChatSession = { id: string; title: string; updated?: number };
type ChatMsg = { id: string; role: string; content: string };

const CHAT_ROLES = new Set(["user", "assistant"]);
function sessionTitle(preview?: string): string {
  return (preview || "").trim().replace(/\s+/g, " ").slice(0, 50) || "新对话";
}
function toChatMessages(sid: string, messages: { role: string; content: string }[]): ChatMsg[] {
  return (messages || [])
    .filter((m) => CHAT_ROLES.has(m.role) && (m.content || "").trim())
    .map((m, i) => ({ id: `${sid}-${i}`, role: m.role, content: m.content || "" }));
}

type Tab = "governance" | "upload" | "search" | "pages" | "templates" | "settings" | "memory";

// 按**来这一页要干什么**排，不按功能清单排：
//   搜索 = 找一条知识（最高频，多数人来就是为了这个）
//   页面 = 看 / 改
//   上传 = 新增
//   治理 = 审核·覆盖·时效·冲突（低频，但漏了会出事）
// 「对话」已删：它和任务台是同一个引擎、同样注入知识检索，却少了工具、审批、
// 步骤时间线和引证渲染 —— 想问知识库在任务台问就行，这一页专心管知识本身。
// 「概览」那四个统计数字并进了页头一行，不值一个标签；「设置」收进右上角齿轮。
const PRIMARY_TABS: { key: Tab; label: string }[] = [
  { key: "search", label: "搜索" },
  { key: "pages", label: "页面" },
  { key: "upload", label: "上传" },
  { key: "governance", label: "治理中心" },
  // 记忆和知识是两回事，但都属于"这个大脑里装了什么"，所以同页而不同标签：
  // 知识是**外部事实**（有来源、要引证），记忆是**关于你的事**（有溯源、要你确认）。
  { key: "memory", label: "记忆" },
];

// 空状态的 Amazon 运营快捷提问（点击直接发送）

const CATEGORIES = [
  ["inbox", "收件箱"],
  ["amazon", "Amazon"],
  ["products", "产品"],
  ["market", "市场"],
  ["ads", "广告"],
  ["compliance", "合规"],
  ["suppliers", "供应商"],
];

const TEMPLATES = [
  { key: "product", label: "产品页", path: "amazon/products/new-product.md", content: `# 产品页：待命名\n\n## 基础信息\n- ASIN：\n- 站点：US\n- 品牌：\n- 产品阶段：新品 / 盈利 / 重推 / 清货\n\n## 核心卖点\n- \n\n## 配置差异\n- 4G：\n- WiFi：\n- 电池/太阳能：\n\n## Listing 注意事项\n- 主图：\n- A+：\n- 合规风险：\n` },
  { key: "keyword", label: "关键词分析", path: "amazon/keywords/new-keyword.md", content: `# 关键词分析：待命名\n\n## 词根 / 精准词\n- 关键词：\n- 站点：US\n\n## 需求判断\n- 搜索量：\n- 季节性：\n- 进入时机：\n\n## 竞争判断\n- Top ASIN：\n- 集中度：\n- 差异化切口：\n\n## 广告动作\n- 精准：\n- 词组 / 广泛：\n- 否词：\n` },
  { key: "ad", label: "广告报告", path: "amazon/ads/new-ad-report.md", content: `# 广告报告：待命名\n\n## 背景\n- ASIN / SKU：\n- 目标：盈利 / 冲量 / 重推 / 清货\n- 时间范围：\n\n## 关键发现\n- CTR：\n- CVR：\n- ACOS：\n- 花费黑洞：\n\n## 动作清单\n1. \n2. \n3. \n` },
  { key: "message", label: "买家消息/合规", path: "amazon/messages/new-buyer-message.md", content: `# 买家消息模板：待命名\n\n## 场景\n- 售后问题：\n- 客户情绪：\n- 风险点：不索评、不站外引流、不用好评换补偿\n\n## 英文模板\nDear Customer,\n\n\nBest regards,\nCustomer Support\n\n## 德文模板\nGuten Tag,\n\n\nMit freundlichen Grüßen\nCustomer Support\n` },
  { key: "supplier", label: "供应商/1688 笔记", path: "amazon/suppliers/new-supplier-note.md", content: `# 供应商笔记：待命名\n\n## 产品\n- 名称：\n- 1688 链接：\n- 目标成本：\n\n## 规格\n- \n\n## 风险\n- 质量：\n- 认证：\n- 包装：\n- 交期：\n` },
];

function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function Stat({ label, value, tone }: { label: string; value: string | number; tone?: string }) {
  return <div className="met"><div className="ml">{label}</div><div className="mv" style={{ color: tone ?? "var(--t)" }}>{value}</div></div>;
}

function MiniAlert({ kind, children }: { kind: "ok" | "warn" | "bad" | "info"; children: React.ReactNode }) {
  return <Notice tone={kind === "ok" ? "good" : kind === "info" ? "neutral" : kind}>{children}</Notice>;
}

function ResultCard({ item, onOpen }: { item: BrainSearchItem; onOpen: (slug: string) => void }) {
  return (
    <button className="dsx-card brx-hit" onClick={() => onOpen(item.slug)}>
      <span className="brx-hit-hd">
        <Icon name="file" size={15} />
        <span className="brx-hit-slug">{item.slug}</span>
        <span className="brx-hit-score dsx-num" title="相关度">{Number(item.score || 0).toFixed(3)}</span>
      </span>
      <span className="brx-hit-snip">{item.snippet}</span>
    </button>
  );
}

function safePathFromSlug(slug: string): string {
  const s = slug.replace(/^page:/, "").replace(/^\/+/, "");
  return s.endsWith(".md") ? s : `${s}.md`;
}

const ALL_TABS = PRIMARY_TABS;

function getInitialTab(): Tab {
  const p = new URLSearchParams(window.location.search);
  const t = p.get("tab") as Tab | null;
  return ALL_TABS.some((x) => x.key === t) ? (t as Tab) : "search";
}

export default function Brain() {
  const confirm = useConfirm();
  const location = useLocation();
  const [tab, setTabState] = useState<Tab>(getInitialTab);

  // 路由导航（点侧边栏「知识库工作台」）时按导航目标的 query 重置 tab：无 ?tab=
  // 就回到「对话」。此前 setTab 用 replaceState 把 ?tab=governance 写进地址栏，
  // 刷新/重进都会带着它，"点进来就是治理中心"。页内切 tab 走 replaceState，
  // 不触发 router location 变化，所以不会跟这里打架；深链 ?tab=xxx 仍然尊重。
  useEffect(() => {
    const t = new URLSearchParams(location.search).get("tab") as Tab | null;
    setTabState(ALL_TABS.some((x) => x.key === t) ? (t as Tab) : "search");
  }, [location.key]); // eslint-disable-line react-hooks/exhaustive-deps
  const [overview, setOverview] = useState<BrainOverview | null>(null);
  const [files, setFiles] = useState<BrainFileItem[]>([]);
  const [collapsedCats, setCollapsedCats] = useState<Record<string, boolean>>({});
  // 旧请求不能覆盖之后的选择或尚未保存的编辑。
  const editorVersion = useRef(0);
  const [selectedPath, setSelectedPath] = useState<string>("");
  const [content, setContent] = useState("");
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<"search" | "query">("search");
  const [results, setResults] = useState<BrainSearchItem[]>([]);
  const [rawResult, setRawResult] = useState("");
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);

  const [chatStatus, setChatStatus] = useState<BrainChatStatus | null>(null);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeSession, setActiveSession] = useState<ChatSession | null>(null);
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [sending, setSending] = useState(false);
  const [liveStatus, setLiveStatus] = useState("");
  const [savingKb, setSavingKb] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [sessionFilter, setSessionFilter] = useState("");
  const [isMobile, setIsMobile] = useState(() => window.innerWidth <= 760);
  const [sessionSheetOpen, setSessionSheetOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);

  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadCategory, setUploadCategory] = useState("inbox");
  const [uploadTitle, setUploadTitle] = useState("");
  const [pasteText, setPasteText] = useState("");
  const [uploadMode, setUploadMode] = useState<"paste" | "file" | "url">("paste");
  const [urlInput, setUrlInput] = useState("");
  const [uploadResult, setUploadResult] = useState<BrainUploadResponse | null>(null);
  const [uploadHistory, setUploadHistory] = useState<BrainUploadItem[]>([]);

  const setTab = useCallback((next: Tab) => {
    editorVersion.current++;
    setTabState(next);
    const url = new URL(window.location.href);
    url.searchParams.set("tab", next);
    url.searchParams.delete("session");   // 对话已移到任务台，这一页不再有会话概念
    window.history.replaceState({}, "", url.toString());
  }, []);

  const setActiveSessionUrl = useCallback((sessionId: string) => {
    localStorage.setItem("brain.lastSessionId", sessionId);
    const url = new URL(window.location.href);
    url.searchParams.set("tab", "chat");
    url.searchParams.set("session", sessionId);
    window.history.replaceState({}, "", url.toString());
  }, []);

  const loadOverview = useCallback(async () => {
    setErr(null);
    try {
      const [o, status] = await Promise.all([brainOverview(), brainChatStatus()]);
      setOverview(o);
      setChatStatus(status);
    } catch (e: any) {
      setErr(errText(e, "概览加载失败"));
    }
  }, []);

  const loadFiles = useCallback(async () => {
    editorVersion.current++;
    try {
      const r = await brainFiles();
      // `?? []` 不是防御性编程的形式主义：这几个字段一旦是 undefined，
      // 下面 files.length / files.map 就会抛，而 React 的错误边界会把**整页**
      // 换成"页面渲染出错"，只能刷新。一个字段缺失不该让整页消失。
      setFiles(r.files ?? []);
    } catch (e: any) {
      setErr(errText(e, "文件列表加载失败"));
    }
  }, []);

  const loadUploads = useCallback(async () => {
    try {
      const r = await brainUploads();
      setUploadHistory(r.uploads ?? []);
    } catch {
      // non-critical
    }
  }, []);

  const refreshSessions = useCallback(async (): Promise<ChatSession[]> => {
    const list = await ivyeaChatSessions(50);
    const normalized = (list.sessions || []).map((s) => ({ id: s.id, title: sessionTitle(s.preview), updated: s.updated }));
    setSessions(normalized);
    return normalized;
  }, []);


  useEffect(() => {
    loadOverview();
    loadFiles();
    loadUploads();
  }, [loadOverview, loadFiles, loadUploads]);

  useEffect(() => {
    const check = () => setIsMobile(window.innerWidth <= 760);
    window.addEventListener("resize", check);
    return () => window.removeEventListener("resize", check);
  }, []);

  const selectedFile = useMemo(() => files.find((f) => f.path === selectedPath), [files, selectedPath]);
  const stats = overview?.stats;
  // The front door is IvyeaAgent; the legacy GBrain readiness/embedding notices
  // (Ollama, gbrain bin, version-compat) only matter when we've degraded to it.
  const legacyGbrainMode = !chatStatus?.home;

  const openFile = useCallback(async (path: string) => {
    if (!path) return;
    const version = ++editorVersion.current;
    setLoading(true);
    setErr(null);
    try {
      const r = await brainFileRead(path);
      if (version !== editorVersion.current) return;
      if (r?.path !== path || typeof r.content !== "string") {
        throw new Error("知识正文未返回，请刷新或检查原文件");
      }
      setSelectedPath(path);
      setContent(r.content);
      setTab("pages");
    } catch (e: any) {
      if (version === editorVersion.current) setErr(errText(e, "读取失败"));
    } finally {
      setLoading(false);
    }
  }, [setTab]);

  useEffect(() => {
    // 默认卡片也必须读到匹配的正文才能成为保存目标，不能把空白草稿直接写入第一项。
    if (tab === "pages" && !selectedPath && !content && files[0]?.path) openFile(files[0].path);
  }, [tab, selectedPath, content, files, openFile]);

  const doSearch = async () => {
    const q = query.trim();
    if (!q) return;
    setLoading(true);
    setErr(null);
    try {
      const r = await brainSearch(q, mode);
      setResults(r.items ?? []);
      setRawResult(r.raw);
      if (r.items.length === 0 && r.raw) setFlash("没有解析到标准结果，已显示原始输出。");
    } catch (e: any) {
      setErr(errText(e, "搜索失败"));
    } finally {
      setLoading(false);
    }
  };

  const openSlug = async (slug: string) => {
    const path = safePathFromSlug(slug);
    const version = ++editorVersion.current;
    setLoading(true);
    setErr(null);
    try {
      const r = await brainGetPage(slug);
      if (version !== editorVersion.current) return;
      if (typeof r?.content !== "string") throw new Error("知识正文未返回，请刷新或检查原文件");
      setSelectedPath(path);
      setContent(r.content);
      setTab("pages");
    } catch (e: any) {
      if (version === editorVersion.current) setErr(errText(e, "页面打开失败"));
    } finally {
      setLoading(false);
    }
  };

  const save = async (importAfter = false) => {
    if (!selectedPath.trim()) {
      setErr("请先选择或输入 .md 路径");
      return;
    }
    setSaving(true);
    setErr(null);
    try {
      setFlash(null);
      const r = await brainFileWrite(selectedPath.trim(), content);
      if (r?.ok !== true || r.path !== selectedPath.trim()) {
        throw new Error("未确认保存，请检查原文件后再试");
      }
      if (importAfter) {
        const imp = await brainImport();
        setFlash(`已保存并导入：${imp.raw || "OK"}`);
        await loadOverview();
      } else {
        setFlash('已保存到知识库目录；如需进入 GBrain 索引，请点击「保存并导入」。');
      }
      await loadFiles();
    } catch (e: any) {
      setErr(errText(e, "保存失败"));
    } finally {
      setSaving(false);
    }
  };

  const createTemplate = async (tpl: (typeof TEMPLATES)[number]) => {
    setSelectedPath(tpl.path);
    setContent(tpl.content);
    setTab("pages");
    setFlash(`已载入模板：${tpl.label}。检查路径后保存。`);
  };

  const runDoctor = async () => {
    setLoading(true);
    setErr(null);
    try {
      const d = await brainDoctor();
      setFlash(JSON.stringify(d, null, 2));
    } catch (e: any) {
      setErr(errText(e, "Doctor 失败"));
    } finally {
      setLoading(false);
    }
  };


  const deleteSession = async (sessionId: string) => {
    const ok = await confirm({ title: "删除该会话", message: "删除后无法恢复，浮标里的这条历史也会一并删除。", confirmText: "删除", danger: true });
    if (!ok) return;
    try {
      await ivyeaChatSessionDelete(sessionId);
      if (activeSession?.id === sessionId) {
        setActiveSession(null);
        setMessages([]);
      }
      await refreshSessions();
    } catch (e: any) {
      setErr(errText(e, "删除失败"));
    }
  };

const copyMessage = (m: ChatMsg) => {
    navigator.clipboard?.writeText(m.content).then(() => {
      setCopiedId(m.id);
      setTimeout(() => setCopiedId((id) => (id === m.id ? null : id)), 1500);
    });
  };


  const saveAsKnowledge = async (m: ChatMsg) => {
    if (savingKb) return;
    setSavingKb(m.id);
    setErr(null);
    try {
      const r = await brainIngestText(m.content, true);
      setFlash(`已存入知识库：${r.saved_path || "已保存"}`);
      await Promise.all([loadFiles(), loadOverview()]);
    } catch (e: any) {
      setErr(errText(e, "存入知识库失败"));
    } finally {
      setSavingKb(null);
    }
  };

  const doUpload = async () => {
    if (!uploadFile) {
      setErr("请先选择文件");
      return;
    }
    setSaving(true);
    setErr(null);
    setUploadResult(null);
    try {
      const r = await brainUpload(uploadFile, uploadCategory, uploadTitle || uploadFile.name, true);
      setUploadResult(r);
      setFlash(`已保存知识：${r.saved_path}`);
      await Promise.all([loadFiles(), loadOverview(), loadUploads()]);
    } catch (e: any) {
      setErr(errText(e, "上传失败"));
    } finally {
      setSaving(false);
    }
  };

  const doIngestText = async () => {
    const text = pasteText.trim();
    if (!text) {
      setErr("请先粘贴要入库的文本内容");
      return;
    }
    setSaving(true);
    setErr(null);
    setUploadResult(null);
    try {
      const r = await brainIngestText(text, true);
      setUploadResult(r);
      setFlash(`已自动分析并保存知识：${r.saved_path}`);
      setPasteText("");
      await Promise.all([loadFiles(), loadOverview(), loadUploads()]);
    } catch (e: any) {
      setErr(errText(e, "粘贴入库失败"));
    } finally {
      setSaving(false);
    }
  };

  const doIngestUrl = async () => {
    const url = urlInput.trim();
    if (!url) return;
    setSaving(true);
    setErr(null);
    setUploadResult(null);
    try {
      const r = await brainIngestUrl(url, true);
      setUploadResult(r);
      setFlash(`已抓取并保存：${r.saved_path}`);
      setUrlInput("");
      await Promise.all([loadFiles(), loadOverview(), loadUploads()]);
    } catch (e: any) {
      setErr(errText(e, "URL抓取失败"));
    } finally {
      setSaving(false);
    }
  };

  const catCount = new Set(files.map((f) => String((f as any).category || "其他"))).size;
  return (
    <div className="brx dsx-enter">
      {/* 页头一行说清"这个库现在什么样" —— 原来这四个数字自己占一个「概览」标签，
          而看一眼数字不值得切一次标签。设置收进右边的齿轮，它是最低频的那个。 */}
      <PageHeader<Tab>
        title="知识库"
        meta={<>
          <MetaItem><b className="dsx-num">{files.length}</b> 张知识卡</MetaItem>
          <MetaItem><b className="dsx-num">{catCount || "-"}</b> 个分类</MetaItem>
          <MetaItem tone={chatStatus?.configured ? "good" : "warn"}>
            {chatStatus?.label || chatStatus?.provider || "引擎未知"}{chatStatus?.configured ? " 已接入" : " 不可用"}
          </MetaItem>
        </>}
        actions={<>
          {tab !== "governance" && tab !== "memory" && <Button icon="regenerate" onClick={() => { loadOverview(); loadFiles(); loadUploads(); }}>刷新</Button>}
          <Button kind="ghost" icon="settings" onClick={() => setTab("settings")} title="知识库设置">设置</Button>
        </>}
        tabs={PRIMARY_TABS} tab={PRIMARY_TABS.some((t) => t.key === tab) ? tab : undefined} onTab={setTab}
      />

      {err && tab !== "governance" && <div className="brx-gap"><MiniAlert kind="bad">{err}</MiniAlert></div>}
      {legacyGbrainMode && tab !== "governance" && overview?.ready && overview.ready.version_compatible === false && (
        <div className="brx-gap"><MiniAlert kind="bad">{overview.ready.hint || "GBrain 版本不兼容，知识库未就绪。"}请到「系统配置 → 系统状态」对 GBrain 执行「安装/修复」（会清掉旧版本并装回兼容版）。</MiniAlert></div>
      )}
      {legacyGbrainMode && tab !== "governance" && overview?.ready && overview.ready.db_ready && overview.ready.actions?.length > 0 && (
        <div className="brx-gap"><MiniAlert kind="ok">已自动配置：{overview.ready.actions.join("；")}。</MiniAlert></div>
      )}
      {legacyGbrainMode && tab !== "governance" && overview?.ready && overview.ready.db_ready && !overview.ready.embed_ready && overview.ready.hint && (
        <div className="brx-gap"><MiniAlert kind="info">{overview.ready.hint}</MiniAlert></div>
      )}
      {flash && tab !== "governance" && <div className="brx-gap"><MiniAlert kind="ok"><span className="brx-pre">{flash}</span></MiniAlert></div>}

      {tab === "governance" && <KnowledgeGovernancePanel />}

      {tab === "memory" && <MemoryPanel />}


      {tab === "upload" && (
        <div className="brx-split">
          <Card title="添加知识" desc="后端会自动识别标题、目录、标签和摘要；目录不存在会在知识库根目录下安全新建">
            <div className="brx-form">
              <Segmented<string> value={uploadMode} onChange={(v) => setUploadMode(v as typeof uploadMode)} options={[
                { value: "paste", label: "粘贴文本" }, { value: "file", label: "上传文件" }, { value: "url", label: "抓取网页" },
              ]} />
              {uploadMode === "paste" ? (
                <>
                  <textarea className="dsx-input brx-paste" value={pasteText} onChange={(e) => setPasteText(e.target.value)}
                            placeholder="粘贴运营笔记、售后模板、供应商信息、广告复盘等正文…" />
                  <div className="brx-form-foot">
                    <span className="dsx-num brx-dim">{pasteText.trim().length.toLocaleString()} 字</span>
                    <Button kind="primary" onClick={doIngestText} disabled={saving || !pasteText.trim()}>{saving ? "分析入库中…" : "自动分析并入库"}</Button>
                  </div>
                </>
              ) : uploadMode === "url" ? (
                <>
                  <label className="brx-field"><span>网页链接</span>
                    <input className="dsx-input" value={urlInput} onChange={(e) => setUrlInput(e.target.value)} placeholder="https://…" /></label>
                  <div className="brx-dim">会自动抓取网页、提取正文、分析整理后入库。</div>
                  <div className="brx-form-foot"><span /><Button kind="primary" onClick={doIngestUrl} disabled={saving || !urlInput.trim()}>{saving ? "抓取分析中…" : "抓取并入库"}</Button></div>
                </>
              ) : (
                <>
                  <label className="brx-pick">
                    <Icon name="attach" size={18} />
                    <span>{uploadFile ? uploadFile.name : "选择文件：md / txt / csv / json / xlsx / pdf，单个不超过 10MB"}</span>
                    <input type="file" accept=".md,.txt,.csv,.json,.xlsx,.pdf" onChange={(e) => setUploadFile(e.target.files?.[0] || null)} />
                  </label>
                  <label className="brx-field"><span>标题</span>
                    <input className="dsx-input" value={uploadTitle} onChange={(e) => setUploadTitle(e.target.value)} placeholder="可留空，用文件名" /></label>
                  <label className="brx-field"><span>分类</span>
                    <SheetSelect className="inp" value={uploadCategory} onChange={setUploadCategory} title="选择分类"
                      options={CATEGORIES.map(([k, v]) => ({ value: k, label: v }))} /></label>
                  <div className="brx-form-foot"><span className="brx-dim">上传后转成 Markdown 再入库</span><Button kind="primary" onClick={doUpload} disabled={saving}>{saving ? "上传导入中…" : "上传并导入"}</Button></div>
                </>
              )}
            </div>
          </Card>
          <Card title="入库结果" desc="自动识别的结果和 Markdown 预览">
            {uploadResult ? (
              <div className="brx-result">
                <MiniAlert kind={uploadResult.import_status === "ok" ? "ok" : "warn"}>保存到 {uploadResult.saved_path}，导入状态 {uploadResult.import_status}</MiniAlert>
                {uploadResult.analysis && (
                  <div className="brx-analysis">
                    <div className="brx-analysis-title">{uploadResult.analysis.title}</div>
                    <div className="brx-dim">目录 {uploadResult.analysis.directory} · 类型 {uploadResult.analysis.content_type} · 来源 {uploadResult.analysis.source} · 置信度 {Math.round((uploadResult.analysis.confidence || 0) * 100)}%</div>
                    <div className="brx-tags">{uploadResult.analysis.tags?.map((tag) => <Pill key={tag} tone="brand">{tag}</Pill>)}</div>
                    <div className="brx-summary">{uploadResult.analysis.summary}</div>
                  </div>
                )}
                {(uploadResult.warnings?.length ?? 0) > 0 && <MiniAlert kind="warn">{uploadResult.warnings!.join("；")}</MiniAlert>}
                {uploadResult.markdown_preview && <pre className="brx-preview">{uploadResult.markdown_preview}</pre>}
              </div>
            ) : <EmptyState compact icon="file" title="还没有入库记录" desc="左边加一条知识，结果会显示在这里。" />}
            {uploadHistory.length > 0 && (
              <div className="brx-history">
                <div className="brx-sub-hd">最近入库</div>
                {uploadHistory.slice(0, 8).map((u) => (
                  <button key={u.id} className="brx-history-item" onClick={() => openFile(u.saved_path)}>
                    <span className="brx-history-path">{u.saved_path}</span>
                    <span className="brx-dim dsx-num">{fmtBytes(u.size)}</span>
                    <Pill tone={u.import_status === "ok" ? "good" : "warn"}>{u.import_status}</Pill>
                  </button>
                ))}
              </div>
            )}
          </Card>
        </div>
      )}


      {tab === "search" && (
        <div className="dsx-stack">
          <section className="dsx-card brx-searchbar">
            <span className="dsx-search brx-q">
              <Icon name="search" size={16} />
              <input className="dsx-input" value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === "Enter" && doSearch()} placeholder="搜运营知识、ASIN 笔记、广告策略…" />
            </span>
            <Segmented<string> value={mode} onChange={(v) => setMode(v as "search" | "query")} options={[
              { value: "search", label: "关键词检索" }, { value: "query", label: "语义问答" },
            ]} />
            <Button kind="primary" onClick={doSearch} disabled={loading}>{loading ? "搜索中…" : "搜索"}</Button>
          </section>
          <div className="brx-hits">
            {results.map((r, i) => <ResultCard key={`${r.slug}-${i}`} item={r} onOpen={openSlug} />)}
            {!results.length && rawResult && <Card><pre className="brx-preview">{rawResult}</pre></Card>}
            {!results.length && !rawResult && (
              <Card><EmptyState icon="brain" title="想查什么？" desc="关键词检索按字面匹配知识卡；语义问答会理解你的问题，再从知识卡里找答案和出处。" /></Card>
            )}
          </div>
        </div>
      )}

      {tab === "pages" && (
        <div className="brx-pages">
          <section className="dsx-card brx-files">
            {(() => {
              const grouped: Record<string, typeof files> = {};
              files.forEach((f) => { (grouped[f.category] ??= []).push(f); });
              const cats = Object.keys(grouped).sort((a, b) => a.localeCompare(b));
              const allCollapsed = cats.length > 0 && cats.every((c) => collapsedCats[c]);
              return (
                <>
                  <div className="brx-files-hd">
                    <span className="brx-files-title">知识卡 <span className="dsx-num brx-dim">{files.length}</span></span>
                    {cats.length > 1 && (
                      <Button size="sm" kind="ghost" onClick={() => {
                        const next: Record<string, boolean> = {};
                        if (!allCollapsed) cats.forEach((c) => { next[c] = true; });
                        setCollapsedCats(next);
                      }}>{allCollapsed ? "全部展开" : "全部收起"}</Button>
                    )}
                  </div>
                  <span className="dsx-search brx-filter">
                    <Icon name="search" size={14} />
                    <input className="dsx-input" placeholder="筛选文件名" id="brain-filter" onChange={(e) => { e.target.closest('.brx-files')?.querySelectorAll('[data-file]').forEach((el: any) => { el.style.display = el.dataset.file.includes(e.target.value) ? '' : 'none'; }); }} />
                  </span>
                  <div className="brx-tree">
                  {cats.map((cat) => {
                    const items = grouped[cat];
                    const collapsed = !!collapsedCats[cat];
                    return (
                      <div key={cat} className="brx-cat">
                        <button className="brx-cat-hd" onClick={() => setCollapsedCats((m) => ({ ...m, [cat]: !m[cat] }))} aria-expanded={!collapsed}>
                          <Icon name={collapsed ? "chev-down" : "chev-up"} size={13} />
                          <span>{cat}</span>
                          <span className="dsx-num brx-dim">{items.length}</span>
                        </button>
                        {!collapsed && (
                          // minmax(0,1fr)：默认的 auto 轨道会按行的 max-content 定宽，文件名都是 nowrap，
                          // 手机端会把卡片撑破、文件名被挤出屏幕。
                          <div className="brx-cat-items">
                            {items.map((f) => (
                              <div key={f.path} data-file={f.path + " " + f.name} className={"brx-file" + (f.path === selectedFile?.path ? " on" : "")}>
                                <button className="brx-file-main" onClick={() => openFile(f.path)}>
                                  <span className="brx-file-name">{f.name}</span>
                                  {f.summary && <span className="brx-file-sum">{f.summary}</span>}
                                </button>
                                <button className="ac-icon brx-file-del" title="删除" aria-label={`删除 ${f.name}`} onClick={async () => { if (!await confirm({ title: "删除文件", message: `确定删除 ${f.path}？\n此操作不可恢复。`, confirmText: "删除", danger: true })) return; try { await brainFileDelete(f.path); await loadFiles(); setFlash("已删除"); if (selectedFile?.path === f.path) { setContent(""); setSelectedPath(""); } } catch (e: any) { setErr(errText(e, "删除失败")); } }}>
                                  <Icon name="close" size={13} />
                                </button>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
                  </div>
                </>
              );
            })()}
          </section>
          <section className="dsx-card brx-editor">
            <div className="brx-editor-hd">
              <span className="brx-editor-path">{selectedFile?.path ?? (selectedPath || "没有选中知识卡")}</span>
              <Button onClick={() => save(false)} disabled={saving}>{saving ? "保存中…" : "保存"}</Button>
              <Button kind="primary" onClick={() => save(true)} disabled={saving}>{saving ? "导入中…" : "保存并导入"}</Button>
            </div>
            <textarea className="brx-md" value={content} onChange={(e) => { editorVersion.current++; setContent(e.target.value); }} placeholder="# 在左边选一张知识卡，或者直接写 Markdown" />
            <div className="brx-prev">
              <div className="brx-sub-hd">预览</div>
              {/* 预览要渲染出来：原样再显示一遍 Markdown 源码，和上面的编辑框一模一样，等于没有预览。
                  开头的 --- frontmatter 是给入库用的元数据，预览里不显示。 */}
              {content.trim()
                ? <div className="brx-preview brx-preview-md">
                    <BrainMarkdown>{content.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/, "")}</BrainMarkdown>
                  </div>
                : <div className="brx-preview">暂无内容</div>}
            </div>
          </section>
        </div>
      )}

      {tab === "templates" && <div className="g3">{TEMPLATES.map((tpl) => <div key={tpl.key} className="card"><div style={{ fontSize: "var(--fs-13)", color: "var(--t)", marginBottom: 8 }}>{tpl.label}</div><div style={{ color: "var(--t3)", fontSize: "var(--fs-10)", lineHeight: 1.6, marginBottom: 10 }}>{tpl.path}</div><button className="tbtn" onClick={() => createTemplate(tpl)}>使用模板</button></div>)}</div>}

      {tab === "settings" && (
        <div className="g2">
          <div className="card"><div className="ct">知识引擎</div><table className="dsx-table"><tbody>
            <tr><td>前门</td><td>{chatStatus?.home
              ? <span className="cell-good">{chatStatus.label || "内置知识库"}</span>
              : <span className="cell-warn">回退：{chatStatus?.label || chatStatus?.provider || "未就绪"}</span>}</td></tr>
            <tr><td>对话 / 检索模型</td><td>{chatStatus?.model || "-"}</td></tr>
            <tr><td>知识卡片</td><td>{files.length} 张</td></tr>
            <tr><td>状态</td><td>{chatStatus?.configured ? <span className="cell-good">已接入</span> : <span className="cell-warn">不可用</span>}</td></tr>
          </tbody></table></div>
          <div className="card"><div className="ct">治理与迁移</div>
            <div style={{ color: "var(--t3)", fontSize: "var(--fs-11)", lineHeight: 1.8, marginBottom: 10 }}>
              知识卡的审核、覆盖、时效与冲突治理请到「治理中心」。旧 <code>~/brain</code> 内容可在右下角 IvyeaAgent 面板一键迁移进统一知识库。
            </div>
            <button className="tbtn" onClick={() => setTab("governance")}>前往治理中心</button>
          </div>
        </div>
      )}

      <style>{`@media (max-width: 760px) { .brain-chat-grid { grid-template-columns: 1fr !important; } }`}</style>
    </div>
  );
}
