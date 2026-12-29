import { useCallback, useEffect, useRef, useState } from "react";
import { trackUnsavedReport } from "../../api/sessionContext";
import { Notice } from "../../components/ds";
import type { saved } from "../../api/historyReceipt";

type RecordBase = { id: string; report: string; version?: string };
type Write<T> = T & { expected_version?: string };

// getRandomValues 也可用于未启用 HTTPS 的本机部署。
export function newReportId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("");
}

export function useReportArchive<T extends RecordBase>(
  list: () => Promise<T[]>, save: (entry: Write<T>) => ReturnType<typeof saved>,
  showText: (text: string) => void,
) {
  const [rows, setRows] = useState<T[]>([]);
  const [active, setActive] = useState<T | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const [pending, setPending] = useState<Write<T> | null>(null);
  const [busy, setBusy] = useState(false);
  const [success, setSuccess] = useState(false);
  const [failure, setFailure] = useState("");
  const [listError, setListError] = useState("");
  const reads = useRef(0);
  const view = useRef(0);

  // 后发的读取优先，避免慢速首屏响应把刚确认的列表替换掉。
  const refresh = useCallback(async () => {
    const seq = ++reads.current;
    try {
      const next = await list();
      if (seq === reads.current) {
        setRows(next);
        setListError("");
      }
      return next;
    } catch {
      if (seq === reads.current) setListError("历史记录读取失败");
      return null;
    }
  }, [list]);
  useEffect(() => { void refresh(); }, [refresh]);

  const unsaved = !!pending || (draft !== null && draft !== active?.report);
  useEffect(() => {
    if (!unsaved) return;
    const release = trackUnsavedReport();
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = true; };
    window.addEventListener("beforeunload", warn);
    return () => { release(); window.removeEventListener("beforeunload", warn); };
  }, [unsaved]);

  function canLeave() {
    return !unsaved || window.confirm("还有未确认保存的正文。离开后将无法在此重试，仍要离开吗？");
  }

  function select(row: T | null) {
    view.current++;
    setActive(row);
    setSuccess(false);
    setDraft(null);
    setPending(null);
    setFailure("");
    setBusy(false);
  }

  async function persist(entry: Write<T>) {
    const seq = ++view.current;
    setSuccess(false);
    setFailure("");
    setBusy(true);
    setPending(entry);
    try {
      const receipt = await save(entry);
      const latest = await refresh();
      if (seq !== view.current) return;
      const confirmed = latest?.find(r => r.id === receipt.id);
      if (!confirmed || confirmed.version !== receipt.version || confirmed.report !== entry.report) {
        throw new Error("回读不一致，请核对历史记录");
      }
      setActive(confirmed);
      showText(confirmed.report);
      setDraft(null);
      setPending(null);
      setSuccess(true);
    } catch (e) {
      if (seq === view.current) setFailure(e instanceof Error ? e.message : "连接中断");
    } finally {
      if (seq === view.current) setBusy(false);
    }
  }

  async function remove(action: () => Promise<void>, id?: string) {
    const seq = view.current;
    const affectsCurrent = id === undefined || id === active?.id;
    if (affectsCurrent && !canLeave()) return false;
    try {
      await action();
    } catch {
      setListError("删除未确认，请重新读取历史记录");
      return false;
    }
    if (affectsCurrent && view.current === seq) select(null);
    setRows(prev => prev.filter(row => id !== undefined && row.id !== id));
    await refresh();
    return true;
  }

  const listNotice = listError && <Notice tone="bad" action={
    <button className="market-btn" onClick={refresh}>重新读取</button>
  }>{listError}</Notice>;

  const controls = <div aria-live="polite">
    {unsaved && <p className="cmx-sub">草稿仅留在本窗口。刷新、关闭、退出或在其他窗口换号前，请先保存。</p>}
    {busy && <span>正在保存…</span>}
    {success && <span className="cmx-sub">已保存到历史</span>}
    {failure && pending && <Notice tone="bad" action={
      <button className="market-btn" onClick={() => persist(pending)}>重试保存</button>
    }>未确认保存 · {failure}</Notice>}
    {active?.version && draft === null && !busy &&
      <button className="market-btn market-btn-copy" onClick={() => { view.current++; setSuccess(false); setDraft(active.report); }}>编辑正文</button>}
    {active?.version && draft !== null && <>
      <textarea aria-label="报告正文" rows={10} style={{ width: "100%", resize: "vertical" }}
        value={draft} disabled={busy} onChange={e => { view.current++; setDraft(e.target.value); setPending(null); setFailure(""); }} />
      <button className="market-btn" disabled={busy || !draft.trim()}
        onClick={() => persist({ ...active, report: draft, expected_version: active.version })}>保存修改</button>
      <button className="market-btn" disabled={busy}
        onClick={() => { if (canLeave()) select(active); }}>取消</button>
    </>}
  </div>;
  function watchView() {
    const seq = view.current;
    return () => seq === view.current;
  }

  return { rows, active, watchView, canLeave, untouched: () => view.current === 0, select, persist, remove, refresh, controls, listNotice };
}
