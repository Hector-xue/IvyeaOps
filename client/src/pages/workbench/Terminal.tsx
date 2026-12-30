import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

const ANSI_RE = /(\x9B|\x1B\[)[0-?]*[ -/]*[@-~]|\x1B(?:[^[\]]|\][^\x07\x1B]*(?:\x07|\x1B\\))/g;
function stripAnsi(s: string): string {
  return s.replace(ANSI_RE, "").replace(/\r\n?/g, "\n");
}
import {
  LegacySnapshot,
  LegacyTtydStatus,
  LiveSnapshot,
  TerminalHistoryItem,
  TerminalSession,
  closeTerminalSession,
  createTerminalSession,
  deleteTerminalSession,
  getLegacyTtydStatus,
  getTerminalHistory,
  listTerminalSessions,
  startLegacyTtyd,
  stopLegacyTtyd,
  updateTerminalSession,
  uploadTerminalFile,
} from "../../api/terminalLive";
import TerminalLivePane from "../../components/TerminalLivePane";
import TerminalToolbar from "../../components/TerminalToolbar";
import { useConfirm } from "../../components/ConfirmDialog";
import { getSettings } from "../../api/settings";
import { errText } from "../../lib/errText";
import { TopbarActions } from "../../lib/uiSlots";
import { useLocation } from "react-router-dom";
import Icon from "../../components/Icon";
import { copyFilePath, fileSize } from "../../api/fileTransfer";
import { Button, Switch } from "../../components/ds";

const LEGACY_SESSION_ID = "__legacy_ttyd__";
const STORAGE_KEY = "ivyea-ops-terminal-current-session";
const HISTORY_INITIAL_LIMIT = 300;
const HISTORY_LOAD_MORE_LIMIT = 400;
const LEGACY_SNAPSHOT_REFRESH_MS = 30_000;
const LEGACY_SNAPSHOT_LIST_LIMIT = 80;

function fmtBytes(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/**
 * 终端标题是后端按「MM-DD HH:mm」生成的，这里原来用 toLocaleString()，于是同一个
 * 时间在一行里出现两种写法（「08-09 23:32」和「8/9/2026, 8:32:45 AM」，英文系统上
 * 还是 12 小时制）。统一成同一种：今年省略年份，24 小时制。
 */
function fmtTime(v?: string | null) {
  if (!v) return "-";
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  const p = (n: number) => String(n).padStart(2, "0");
  const md = `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  return d.getFullYear() === new Date().getFullYear() ? md : `${d.getFullYear()}-${md}`;
}

function mergeHistory(prev: TerminalHistoryItem[], incoming: TerminalHistoryItem[]) {
  const map = new Map<number, TerminalHistoryItem>();
  for (const item of prev) map.set(item.id, item);
  for (const item of incoming) map.set(item.id, item);
  return Array.from(map.values()).sort((a, b) => a.seq - b.seq);
}

function normalizeHistoryText(content: string): string {
  return stripAnsi(content || "").replace(/\r\n?/g, "\n");
}

function isMeaningfulInput(content: string): boolean {
  return normalizeHistoryText(content).trim().length > 0;
}

// 「会话内容快照」已移除（2026-08-17）：终端会话的留存归「外部智能体」板块管，
// 这里再存一份 tmux 面板截图既重复又没人看。后台每 5 分钟一次的自动采集也一并停了。
function buildTranscript(history: TerminalHistoryItem[]): string {
  const chunks: string[] = [];
  for (const item of history) {
    const normalized = normalizeHistoryText(item.content);
    if (!normalized.trim()) continue;
    if (item.stream === "input") {
      if (!isMeaningfulInput(item.content)) continue;
      chunks.push(`$ ${normalized.trim()}`);
      continue;
    }
    if (item.stream === "system") {
      chunks.push(`[${normalized.trim()}]`);
      continue;
    }
    chunks.push(normalized.replace(/\n+$/g, ""));
  }
  return chunks.join("\n\n").trim();
}

function observedTtyd(data: LegacyTtydStatus | null) {
  if (data?.active === true && data.status === "active") return data;
  if (data?.active === false && (data.status === "inactive" || data.status === "failed")) return data;
  return null;
}

export default function Terminal() {
  const confirm = useConfirm();
  const fileRef = useRef<HTMLInputElement>(null);
  const historyScrollRef = useRef<HTMLDivElement>(null);
  const paneWrapRef = useRef<HTMLDivElement>(null);
  const legacyFrameRef = useRef<HTMLIFrameElement>(null);
  const liveOutputTimerRef = useRef<number | null>(null);
  const liveOutputCatchupTimerRef = useRef<number | null>(null);
  const historyRef = useRef<TerminalHistoryItem[]>([]);
  const [sessions, setSessions] = useState<TerminalSession[]>([]);
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [history, setHistory] = useState<TerminalHistoryItem[]>([]);
  const [historyTotal, setHistoryTotal] = useState(0);
  // 终端是**常驻挂载**的板块：切走只是隐藏，组件还活着。而 portal 出去的内容不受
  // 那个隐藏样式管 —— 不显式判断"当前是不是这一页"，你在任务台也会看到终端的按钮
  // 挂在顶栏上、终端列表占着侧栏。
  const isActiveBoard = useLocation().pathname === "/terminal";
  const [showSessionList, setShowSessionList] = useState(true);
  const [listOpen, setListOpen] = useState(false);   // 顶栏的终端选择器下拉
  const pickerBtnRef = useRef<HTMLButtonElement>(null);
  const [pickerRect, setPickerRect] = useState<{ bottom: number; left: number } | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  const [showMobileActionSheet, setShowMobileActionSheet] = useState(false);
  const [isMobileLayout, setIsMobileLayout] = useState(false);
  const [isPaneFullscreen, setIsPaneFullscreen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyLoadingMore, setHistoryLoadingMore] = useState(false);
  const [uploaded, setUploaded] = useState<{ name: string; path: string; size: number } | null>(null);
  const [transfer, setTransfer] = useState<{ name: string; percent: number } | null>(null);
  const [copied, setCopied] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [ttydStatus, setTtydStatus] = useState<LegacyTtydStatus | null>(null);
  const [ttydBusy, setTtydBusy] = useState(false);
  const ttydRead = useRef(false);
  const ttydWriting = useRef(false);
  const ttydVersion = useRef(0);
  const ttydLabel = !ttydStatus ? "状态未知" : ttydStatus.active ? "运行中" :
    ttydStatus.status === "failed" ? "服务异常" : "已停止";
  // Configured ttyd URL ("新窗口" button target when legacy status has no URL).
  const [externalTtydUrl, setExternalTtydUrl] = useState<string>("");
  useEffect(() => {
    getSettings()
      .then((r) => setExternalTtydUrl(r.settings.terminal_url || ""))
      .catch(() => {});
  }, []);

  const activeIsLegacy = currentId === LEGACY_SESSION_ID;
  const current = useMemo(
    () => (activeIsLegacy ? null : sessions.find((s) => s.id === currentId) || null),
    [activeIsLegacy, sessions, currentId],
  );

  const closeMobileSheets = useCallback(() => {
    setShowMobileActionSheet(false);
    setShowSessionList(false);
  }, []);

  const syncSessions = useCallback(async (preferredId?: string | null) => {
    const list = await listTerminalSessions(showArchived);
    setSessions(list);
    const saved = preferredId ?? localStorage.getItem(STORAGE_KEY);
    const nextCurrent =
      saved === LEGACY_SESSION_ID
        ? LEGACY_SESSION_ID
        : (saved && list.find((s) => s.id === saved)?.id) || list[0]?.id || null;
    setCurrentId(nextCurrent);
    if (nextCurrent) localStorage.setItem(STORAGE_KEY, nextCurrent);
    else localStorage.removeItem(STORAGE_KEY);
    return list;
  }, [showArchived]);

  const loadLegacyStatus = useCallback(async () => {
    // 轮询不叠加，启停前已发出的读取不得覆盖新的操作结果。
    if (ttydRead.current || ttydWriting.current) return;
    ttydRead.current = true;
    const version = ttydVersion.current;
    try {
      const data = await getLegacyTtydStatus();
      if (version === ttydVersion.current) setTtydStatus(observedTtyd(data));
    } catch {
      if (version === ttydVersion.current) setTtydStatus(null);
    } finally {
      ttydRead.current = false;
    }
  }, []);

  const loadHistory = useCallback(async (sessionId: string, beforeSeq?: number) => {
    if (!sessionId || sessionId === LEGACY_SESSION_ID) {
      setHistory([]);
      setHistoryTotal(0);
      return;
    }
    if (beforeSeq) setHistoryLoadingMore(true);
    else setHistoryLoading(true);
    try {
      const data = await getTerminalHistory(sessionId, {
        limit: beforeSeq ? HISTORY_LOAD_MORE_LIMIT : HISTORY_INITIAL_LIMIT,
        beforeSeq,
      });
      setHistory((prev) => (beforeSeq ? mergeHistory(data.items, prev) : data.items));
      setHistoryTotal(data.total);
    } finally {
      if (beforeSeq) setHistoryLoadingMore(false);
      else setHistoryLoading(false);
    }
  }, []);

  useEffect(() => {
    historyRef.current = history;
  }, [history]);

  const pollHistoryTail = useCallback(async (sessionId: string) => {
    if (!sessionId || sessionId === LEGACY_SESSION_ID) return;
    const lastSeq = historyRef.current[historyRef.current.length - 1]?.seq ?? 0;
    if (!lastSeq) {
      await loadHistory(sessionId);
      return;
    }
    const data = await getTerminalHistory(sessionId, { afterSeq: lastSeq, limit: HISTORY_INITIAL_LIMIT });
    if (data.items.length) {
      setHistory((prev) => mergeHistory(prev, data.items));
    }
    setHistoryTotal(data.total);
  }, [loadHistory]);

  const handleLiveOutput = useCallback(() => {
    if (!currentId || currentId === LEGACY_SESSION_ID) return;
    if (liveOutputTimerRef.current === null) {
      liveOutputTimerRef.current = window.setTimeout(() => {
        liveOutputTimerRef.current = null;
        pollHistoryTail(currentId).catch(() => void 0);
      }, 120);
    }
    if (liveOutputCatchupTimerRef.current !== null) {
      window.clearTimeout(liveOutputCatchupTimerRef.current);
    }
    liveOutputCatchupTimerRef.current = window.setTimeout(() => {
      liveOutputCatchupTimerRef.current = null;
      pollHistoryTail(currentId).catch(() => void 0);
    }, 420);
  }, [currentId, pollHistoryTail]);

  useEffect(() => {
    const media = window.matchMedia("(max-width: 760px)");
    const apply = (matches: boolean) => {
      setIsMobileLayout(matches);
      if (matches) {
        closeMobileSheets();
      } else {
        setShowSessionList(true);
        setShowMobileActionSheet(false);
      }
    };
    apply(media.matches);
    const onChange = (event: MediaQueryListEvent) => apply(event.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    const handleFullscreenChange = () => {
      setIsPaneFullscreen(document.fullscreenElement === paneWrapRef.current);
    };
    document.addEventListener("fullscreenchange", handleFullscreenChange);
    return () => document.removeEventListener("fullscreenchange", handleFullscreenChange);
  }, []);

  useEffect(() => {
    return () => {
      if (liveOutputTimerRef.current !== null) {
        window.clearTimeout(liveOutputTimerRef.current);
      }
      if (liveOutputCatchupTimerRef.current !== null) {
        window.clearTimeout(liveOutputCatchupTimerRef.current);
      }
    };
  }, []);

  // Auto-scroll history panel to bottom when new items arrive
  useEffect(() => {
    const el = historyScrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  }, [history]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        setLoading(true);
        setError(null);
        const list = await listTerminalSessions(showArchived);
        if (cancelled) return;
        if (!list.length && !showArchived) {
          const created = await createTerminalSession({ title: "默认终端" });
          if (cancelled) return;
          setSessions([created]);
          setCurrentId(created.id);
          localStorage.setItem(STORAGE_KEY, created.id);
        } else {
          setSessions(list);
          const saved = localStorage.getItem(STORAGE_KEY);
          const nextCurrent =
            saved === LEGACY_SESSION_ID
              ? LEGACY_SESSION_ID
              : (saved && list.find((s) => s.id === saved)?.id) || list[0]?.id || null;
          setCurrentId(nextCurrent);
          if (nextCurrent) localStorage.setItem(STORAGE_KEY, nextCurrent);
        }
        await loadLegacyStatus();
      } catch (e: any) {
        if (!cancelled) setError(errText(e, "终端会话加载失败"));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [loadLegacyStatus, showArchived]);

  useEffect(() => {
    if (!currentId || currentId === LEGACY_SESSION_ID) {
      setHistory([]);
      setHistoryTotal(0);
      return;
    }
    loadHistory(currentId).catch(() => void 0);
  }, [currentId, loadHistory]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      syncSessions(currentId).catch(() => void 0);
      if (currentId && currentId !== LEGACY_SESSION_ID) pollHistoryTail(currentId).catch(() => void 0);
      loadLegacyStatus().catch(() => void 0);
    }, 1500);
    return () => window.clearInterval(timer);
  }, [currentId, loadLegacyStatus, pollHistoryTail, syncSessions]);

  async function handleUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || transfer) return;
    setTransfer({ name: file.name, percent: 0 });
    setUploaded(null);
    setCopied(false);
    setUploadError("");
    try {
      const result = await uploadTerminalFile(file, percent => setTransfer({ name: file.name, percent }));
      if (!result.ok || !result.path || result.size !== file.size) throw new Error(result.error || "未能确认文件完整上传");
      setUploaded(result);
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "文件上传失败");
    } finally {
      setTransfer(null);
    }
  }

  async function handleCreate() {
    try {
      setCreating(true);
      const title = window.prompt("新终端标题（可选）", `终端 ${sessions.length + 1}`) || undefined;
      const workdir = window.prompt("工作目录（可选）", current?.workdir || "/root") || undefined;
      const created = await createTerminalSession({ title, workdir });
      await syncSessions(created.id);
      await loadHistory(created.id);
    } catch (e: any) {
      alert(errText(e, "创建终端失败"));
    } finally {
      setCreating(false);
    }
  }

  async function handleRename() {
    if (!current) return;
    const title = window.prompt("修改终端标题", current.title);
    if (!title || title === current.title) return;
    try {
      const updated = await updateTerminalSession(current.id, { title });
      setSessions((prev) => prev.map((s) => (s.id === updated.id ? updated : s)));
    } catch (e: any) {
      alert(errText(e, "修改标题失败"));
    }
  }

  async function handleClose() {
    if (!current) return;
    const ok = await confirm({
      title: "关闭当前终端",
      message: `确认关闭终端「${current.title}」？\n历史记录会保留，但当前 shell 进程会结束。`,
      confirmText: "关闭终端",
      cancelText: "取消",
      danger: true,
    });
    if (!ok) return;
    try {
      await closeTerminalSession(current.id);
      await syncSessions(current.id);
      await loadHistory(current.id);
    } catch (e: any) {
      alert(errText(e, "关闭终端失败"));
    }
  }

  async function handleDelete() {
    if (!current) return;
    const ok = await confirm({
      title: "删除终端记录",
      message: `确认删除终端「${current.title}」？\n这会同时删除该终端的历史记录。`,
      confirmText: "删除",
      cancelText: "取消",
      danger: true,
    });
    if (!ok) return;
    try {
      const deletingId = current.id;
      await deleteTerminalSession(deletingId);
      const remaining = sessions.filter((s) => s.id !== deletingId);
      setSessions(remaining);
      const nextId = remaining[0]?.id || null;
      setCurrentId(nextId);
      if (nextId) {
        localStorage.setItem(STORAGE_KEY, nextId);
        await loadHistory(nextId);
      } else {
        localStorage.removeItem(STORAGE_KEY);
        setHistory([]);
        setHistoryTotal(0);
      }
      if (!remaining.length && !showArchived) {
        const created = await createTerminalSession({ title: "默认终端" });
        setSessions([created]);
        setCurrentId(created.id);
        localStorage.setItem(STORAGE_KEY, created.id);
        await loadHistory(created.id);
      }
    } catch (e: any) {
      alert(errText(e, "删除终端失败"));
    }
  }

  async function handleToggleArchive() {
    if (!current) return;
    const nextArchived = !current.archived;
    try {
      await updateTerminalSession(current.id, { archived: nextArchived });
      await syncSessions(nextArchived && !showArchived ? null : current.id);
      if (nextArchived && !showArchived) {
        setHistory([]);
        setHistoryTotal(0);
      }
    } catch (e: any) {
      alert(errText(e, nextArchived ? "归档失败" : "取消归档失败"));
    }
  }

  async function handleLoadOlderHistory() {
    if (!current || !history.length) return;
    const firstSeq = history[0]?.seq;
    if (!firstSeq || firstSeq <= 1) return;
    try {
      await loadHistory(current.id, firstSeq);
    } catch (e: any) {
      alert(errText(e, "加载更早历史失败"));
    }
  }

  async function handleLegacyAction(action: "start" | "stop") {
    if (!ttydStatus || ttydWriting.current || ttydStatus.active === (action === "start")) return;
    ttydWriting.current = true;
    ttydVersion.current++;
    try {
      setTtydBusy(true);
      const data = action === "start" ? await startLegacyTtyd() : await stopLegacyTtyd();
      setTtydStatus(observedTtyd(data));
    } catch (e: any) {
      setTtydStatus(null);
      alert(errText(e, "主终端操作结果未确认，请刷新状态"));
    } finally {
      ttydWriting.current = false;
      setTtydBusy(false);
    }
  }

  async function handleTogglePaneFullscreen() {
    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen();
        return;
      }
      await paneWrapRef.current?.requestFullscreen?.();
    } catch (e: any) {
      alert(e?.message || "切换全屏失败");
    }
  }

  const historyLoaded = history.length;
  const hasOlderHistory = !!current && historyLoaded < historyTotal && (history[0]?.seq ?? 1) > 1;
  const transcript = activeIsLegacy ? "" : buildTranscript(history);
  const visibleHistoryCount = activeIsLegacy ? 0 : history.filter((item) => {
    if (item.stream === "input") return isMeaningfulInput(item.content);
    return normalizeHistoryText(item.content).trim().length > 0;
  }).length;

  // 终端列表的内容只写一份：桌面走顶栏下拉，移动端走底部抽屉。
  const terminalList = (
    <div className="terminal-session-scroll">
      <div
        className={`terminal-session-item${activeIsLegacy ? " active" : ""}`}
        onClick={() => {
          setCurrentId(LEGACY_SESSION_ID);
          localStorage.setItem(STORAGE_KEY, LEGACY_SESSION_ID);
          if (isMobileLayout) setShowSessionList(false);
        }}
        style={{ cursor: "pointer" }}
      >
        {/* 一行就够：状态点 + 名字 + 状态词。
            原来这张卡有 177px：状态徽标下面又写一遍「服务 active / running」、
            一段每次都一样的固定说明、外加三个和主区头部重复的按钮。
            选中某个终端后，它的操作在主区头部（新窗打开/启动/停止服务），
            列表只负责"有哪些、哪个在跑、切到哪个"。 */}
        <span className={`term-dot ${ttydStatus?.active ? "live" : "closed"}`} />
        <span className="terminal-session-name" title="长期常驻的 tmux 主会话，多设备复用同一画面">主终端</span>
        <span className={`terminal-session-state ${ttydStatus?.active ? "live" : "closed"}`}>
          {ttydLabel}
        </span>
      </div>
  
      {sessions.map((session) => (
        <button
          key={session.id}
          className={`terminal-session-item${session.id === currentId ? " active" : ""}`}
          onClick={() => {
            setCurrentId(session.id);
            localStorage.setItem(STORAGE_KEY, session.id);
            if (isMobileLayout) setShowSessionList(false);
          }}
        >
          {/* 同上：一行。工作目录几乎永远是 /root、最后一条输出多半是
              「[terminal closed] reason=shutdown」、更新时间占一整行 ——
              这三样都进 title，需要时悬停能看到，不占版面。 */}
          <span className={`term-dot ${session.archived ? "closed" : session.status}`} />
          <span className="terminal-session-name"
                title={`${session.workdir || "/root"}\n${session.last_preview || "暂无历史"}\n更新于 ${fmtTime(session.updated_at)}`}>
            {session.title}
          </span>
          <span className={`terminal-session-state ${session.status}`}>
            {session.archived ? "已归档"
              : session.status === "live" ? "运行中"
              : session.status === "idle" ? "空闲" : "已停止"}
          </span>
        </button>
      ))}
    </div>
  );

  return (
    <div className={`terminal-workbench-page${isMobileLayout ? " terminal-workbench-mobile" : ""}`}>
      {isMobileLayout ? (
        /* Mobile: single unified control bar — replaces the page title + old two-row mobile bar */
        <div className="terminal-unified-bar">
          <button
            className={`tbtn terminal-unified-chip${showSessionList ? " active" : ""}`}
            onClick={() => {
              setShowMobileActionSheet(false);
                        setShowSessionList((prev) => !prev);
            }}
          >
            ≡
          </button>
          <div className="terminal-unified-session-info">
            <span className="terminal-unified-session-name">
              {activeIsLegacy ? "主终端" : current?.title || "未选择"}
            </span>
            <span className="terminal-unified-session-state">
              {activeIsLegacy
                ? (ttydStatus?.active ? "运行中 · 多设备共用" : ttydLabel)
                : current
                  ? (current.archived ? "已归档" : current.status === "live" ? "运行中" : current.status === "idle" ? "空闲" : "已停止")
                  : "未选择"}
            </span>
          </div>
          <button className="tbtn terminal-unified-chip" onClick={handleCreate} disabled={creating}>
            +
          </button>
          <button
            className={`tbtn terminal-unified-chip${showMobileActionSheet ? " active" : ""}`}
            onClick={() => {
              setShowSessionList(false);
                        setShowMobileActionSheet((prev) => !prev);
            }}
          >
            ⋯
          </button>
          <input ref={fileRef} type="file" disabled={!!transfer} style={{ display: "none" }} onChange={handleUpload} />
        </div>
      ) : (
        /* 桌面：这一页的动作**挂进顶栏**（lib/uiSlots）。
           以前这里自己画一行标题栏，把"服务器终端"这个名字在顶栏下面再写一遍，
           白占 44px；而顶栏那一行只有六个字，空着。 */
        <TopbarActions active={isActiveBoard}>
          <span className="tb-actions tmx-tb">
            {/* 终端列表收进这个下拉 —— 它是"切换到哪个终端"用的，一天点几次，
                却常年占着一整列。按钮上显示当前终端，不用打开也知道自己在哪。 */}
            <span className="term-picker">
              <button
                ref={pickerBtnRef}
                className={"dsx-btn sm tmx-picker" + (listOpen ? " on" : "")}
                onClick={() => {
                  const r = pickerBtnRef.current?.getBoundingClientRect();
                  setPickerRect(r ? { bottom: r.bottom, left: r.left } : null);
                  setListOpen((v) => !v);
                }}
                title="切换终端"
              >
                <Icon name="terminal" size={14} />
                <span className="tmx-picker-name">{activeIsLegacy ? "主终端" : current?.title || "未选择"}</span>
                <span className="tmx-picker-n dsx-num">{loading ? "…" : sessions.length + 1}</span>
                <Icon name="chev-down" size={13} />
              </button>
              {/* **必须 portal 到 body。** 这个按钮挂在顶栏的插槽里，而顶栏只有 40px 高、
                  .tb-actions 上还有 overflow-x:auto（一轴 auto 另一轴也会变成 auto），
                  绝对定位的菜单会被整块裁掉 —— DOM 里查得到，屏幕上一片空白。 */}
              {listOpen && pickerRect && createPortal(
                <>
                  <div className="term-picker-backdrop" onClick={() => setListOpen(false)} />
                  <div
                    className="term-picker-menu"
                    style={{ top: pickerRect.bottom + 6, left: pickerRect.left }}
                    onClick={() => setListOpen(false)}
                  >
                    {terminalList}
                  </div>
                </>,
                document.body,
              )}
            </span>
            <label className="tmx-arch" title="列表里也列出已归档的终端">
              <Switch checked={showArchived} onChange={setShowArchived} />显示已归档
            </label>
            <span className="tmx-sep" />
            <Button size="sm" kind="ghost" icon="regenerate" onClick={() => syncSessions(currentId).catch(() => void 0)}>刷新</Button>
            <Button size="sm" kind="ghost" icon="attach" onClick={() => fileRef.current?.click()} disabled={!!transfer} title="上传任意格式的文件并复制服务器路径，单个最大 300 MB">上传文件</Button>
            <Button size="sm" kind="primary" icon="plus" onClick={handleCreate} disabled={creating}>新终端</Button>
            <input ref={fileRef} type="file" disabled={!!transfer} style={{ display: "none" }} onChange={handleUpload} />
          </span>
        </TopbarActions>
      )}
      {isMobileLayout && showMobileActionSheet && (
        <>
          <div className="terminal-sheet-backdrop" onClick={() => setShowMobileActionSheet(false)} />
          <div className="terminal-mobile-sheet card compact" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <div className="terminal-section-title">操作</div>
            <button
              className="tbtn"
              onClick={() => { setShowMobileActionSheet(false); handleTogglePaneFullscreen().catch(() => void 0); }}
            >
              {isPaneFullscreen ? "退出全屏" : "全屏"}
            </button>
            <button
              className="tbtn"
              onClick={() => { setShowMobileActionSheet(false); syncSessions(currentId).catch(() => void 0); loadLegacyStatus().catch(() => void 0); }}
            >
              刷新
            </button>
            {activeIsLegacy && (
              <>
                <button className="tbtn" onClick={(e) => { e.stopPropagation(); window.open(ttydStatus?.url || externalTtydUrl, "_blank", "noopener,noreferrer"); setShowMobileActionSheet(false); }}>
                  新窗打开
                </button>
                <button className="tbtn" disabled={ttydBusy || !ttydStatus || ttydStatus.active} onClick={() => { setShowMobileActionSheet(false); handleLegacyAction("start").catch(() => void 0); }}>
                  启动主终端
                </button>
                <button className="tbtn" disabled={ttydBusy || !ttydStatus?.active} onClick={() => { setShowMobileActionSheet(false); handleLegacyAction("stop").catch(() => void 0); }} style={{ color: "var(--red)", borderColor: "rgba(248,113,113,.35)" }}>
                  停止主终端
                </button>
              </>
            )}
            {!activeIsLegacy && current && (
              <>
                <div style={{ height: 1, background: "var(--b)", margin: "2px 0" }} />
                <button className="tbtn" onClick={() => { setShowMobileActionSheet(false); handleRename(); }}>重命名</button>
                <button className="tbtn" onClick={() => { setShowMobileActionSheet(false); handleToggleArchive(); }}>
                  {current.archived ? "取消归档" : "归档会话"}
                </button>
                <button className="tbtn" onClick={() => { setShowMobileActionSheet(false); handleClose(); }}>关闭 shell</button>
                <button className="tbtn danger" onClick={() => { setShowMobileActionSheet(false); handleDelete(); }}>删除记录</button>
              </>
            )}
            <div style={{ height: 1, background: "var(--b)", margin: "2px 0" }} />
            <label className="terminal-mobile-menu-check">
              <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} style={{ accentColor: "var(--acc)" }} />
              <span>显示已归档</span>
            </label>
            <button className="tbtn" disabled={!!transfer} onClick={() => { fileRef.current?.click(); setShowMobileActionSheet(false); }}>
              上传文件
            </button>
          </div>
        </>
      )}

      {transfer && (
        <div className="th-upload-toast" role="status">
          <span className="th-file-name">{transfer.name}</span>
          <progress max={100} value={transfer.percent} aria-label="文件上传进度" />
          <span>{transfer.percent < 100 ? transfer.percent + "%" : "正在保存"}</span>
        </div>
      )}
      {uploadError && (
        <div className="th-upload-toast" role="alert">
          <span>{uploadError}</span>
          <button className="th-del" onClick={() => setUploadError("")} aria-label="关闭"><Icon name="x" size={13} /></button>
        </div>
      )}
      {uploaded && (
        <div className="th-upload-toast" role="status">
          <span className="th-file-name" title={uploaded.name}>已上传 {uploaded.name}</span>
          <span>{fileSize(uploaded.size)}</span>
          <code onClick={async () => setCopied(await copyFilePath(uploaded.path))}>{uploaded.path}</code>
          <button className="cc-doc-keep" onClick={async () => setCopied(await copyFilePath(uploaded.path))}>{copied ? "已复制" : "复制路径"}</button>
          <button className="th-del" onClick={() => setUploaded(null)} aria-label="关闭"><Icon name="x" size={13} /></button>
        </div>
      )}

      {error ? (
        <div className="card" style={{ color: "var(--red)", lineHeight: 1.8 }}>{error}</div>
      ) : (
        // 终端列表就在这一页里，**不进主侧边栏** —— 主侧边栏是全局导航，让它在不同
        // 板块下变成不同东西，全局导航就不再是全局的了。列表项已压成一行，这一列很窄。
        <div className="terminal-workbench terminal-workbench-solo">
          {/* 移动端保留底部抽屉；桌面版这个列表已经收进顶栏的汉堡下拉，
              页面里不再占一列。 */}
          {isMobileLayout && showSessionList && (
            <>
              <div className="terminal-sheet-backdrop" onClick={() => setShowSessionList(false)} />
              <aside className="terminal-session-list card terminal-mobile-sheet terminal-mobile-sheet-list">
                <div className="terminal-section-title">终端列表</div>
                {terminalList}
              </aside>
            </>
          )}
  
          <section className="terminal-main card">
            <div className={`terminal-main-toolbar${isMobileLayout ? " terminal-main-toolbar-mobile-hidden" : ""}`}>
              <div>
                <span className={`term-dot ${activeIsLegacy ? (ttydStatus?.active ? "live" : "closed") : current ? (current.archived ? "closed" : current.status) : "closed"}`} />
                <div className="terminal-current-title">{activeIsLegacy ? "主终端" : current?.title || "未选择终端"}</div>
                <div className="terminal-current-meta">
                  {activeIsLegacy
                    ? `状态 ${ttydStatus?.status || "未知"} · ${ttydStatus?.substate || "-"}`
                    : current
                      ? `${current.archived ? "已归档" : current.status === "live" ? "运行中" : current.status === "idle" ? "空闲" : "已停止"} · 创建于 ${fmtTime(current.created_at)}`
                      : "请选择左侧终端"}
                </div>
              </div>
              <div className="terminal-inline-actions">
                {activeIsLegacy ? (
                  <>
                    <Button size="sm" kind="ghost" icon="regenerate" onClick={() => loadLegacyStatus().catch(() => void 0)}>刷新状态</Button>
                    <Button size="sm" kind="ghost" icon="preview" onClick={() => window.open(ttydStatus?.url || externalTtydUrl, "_blank", "noopener,noreferrer")}>新窗打开</Button>
                    <Button size="sm" disabled={ttydBusy || !ttydStatus || ttydStatus.active} onClick={() => handleLegacyAction("start").catch(() => void 0)}>启动服务</Button>
                    <Button size="sm" kind="ghost" className="tmx-danger" disabled={ttydBusy || !ttydStatus?.active} onClick={() => handleLegacyAction("stop").catch(() => void 0)}>停止服务</Button>
                  </>
                ) : (
                  <>
                    <Button size="sm" kind="ghost" onClick={handleRename} disabled={!current}>重命名</Button>
                    <Button size="sm" kind="ghost" onClick={handleToggleArchive} disabled={!current}>{current?.archived ? "取消归档" : "归档"}</Button>
                    <Button size="sm" kind="ghost" onClick={handleClose} disabled={!current}>关闭 shell</Button>
                    <Button size="sm" kind="ghost" className="tmx-danger" onClick={handleDelete} disabled={!current}>删除记录</Button>
                  </>
                )}
              </div>
            </div>
            <div className="terminal-pane-wrap" ref={paneWrapRef}>
              {activeIsLegacy ? (
                ttydStatus?.active ? (
                  <div className="terminal-legacy-shell">
                    <TerminalToolbar iframeRef={legacyFrameRef} iframeUrl={ttydStatus.url} />
                    <iframe
                      ref={legacyFrameRef}
                      title="主终端"
                      src={ttydStatus.url}
                      className="terminal-legacy-frame"
                      style={{ width: "100%", height: "100%", border: "none", background: "#000" }}
                    />
                    <TerminalToolbar iframeRef={legacyFrameRef} iframeUrl={ttydStatus.url} variant="bottom" />
                  </div>
                ) : (
                  <div className="terminal-empty" style={{ gap: 10, padding: 24, textAlign: "center" }}>
                    {ttydStatus ? (
                      <>
                        <div>{ttydStatus.status === "failed" ? "主终端服务异常。" : "主终端当前未运行。"}</div>
                        <button className="tbtn" disabled={ttydBusy} onClick={() => handleLegacyAction("start").catch(() => void 0)}>
                          启动主终端
                        </button>
                      </>
                    ) : (
                      <>
                        <div role="status">主终端状态未知，请重新检查。</div>
                        <button className="tbtn" disabled={ttydBusy} onClick={loadLegacyStatus}>重新检查</button>
                      </>
                    )}
                  </div>
                )
              ) : current ? (
                <TerminalLivePane
                  session={current}
                  onExit={() => {
                    syncSessions(current.id).catch(() => void 0);
                    loadHistory(current.id).catch(() => void 0);
                  }}
                  onLiveOutput={handleLiveOutput}
                />
              ) : (
                <div className="terminal-empty">暂无终端</div>
              )}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
