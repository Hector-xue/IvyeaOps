import { ImageNotice, useImageStatus } from "../../components/ImageSource";
import Icon from "../../components/Icon";
import { Button, EmptyState, MetaItem, Notice, PageHeader } from "../../components/ds";
import { FLAG_URL } from "../../lib/marketplaces";
import { useEffect, useRef, useState } from "react";
import {
  listLangs, listWorkspace, uploadToWorkspace, deleteWorkspaceImage, translateImage,
  listFolders, createFolder, renameFolder, deleteFolder, moveImage,
} from "../../api/imageTranslate";
import { lockBodyScroll } from "../../lib/scrollLock";
import { errText } from "../../lib/errText";

interface Lang { code: string; lang: string; locale: string; label: string; }
interface Img {
  id: string; url: string; source: string; lang: string;
  parent_id: string; project_id: string; original_name: string; folder_id: string; created_at: number;
}
interface Folder { id: string; name: string; count: number; }
interface TResult { code: string; id?: string; url?: string; error?: string; }
interface BatchGroup { sourceId: string; sourceUrl: string; results: TResult[]; }

const ALL = "ALL", UNFILED = "UNFILED";
// 来源角标：压在图片上，一律深色半透明小胶囊，靠文字区分来源。
// 原来是蓝 / Tailwind 绿 / 紫三种实色块，每张图左上角一块大色斑，整片网格花成一团。
const SOURCE_BADGE: Record<string, string> = { upload: "上传", listing: "Listing", translation: "翻译" };

// 服务端的语言标签带国旗 emoji（「德国 🇩🇪」）—— Windows 不画国旗 emoji，只显示两个字母。
// 这里剥掉 emoji，国旗改用本地打包的 PNG（lib/marketplaces 的 FLAG_URL）。
const stripFlagEmoji = (label: string) => label.replace(/[\u{1F1E6}-\u{1F1FF}]/gu, "").trim();

export default function ImageTranslate() {
  const drawing = useImageStatus();
  const [langs, setLangs] = useState<Lang[]>([]);
  const [workspace, setWorkspace] = useState<Img[]>([]);
  const [folders, setFolders] = useState<Folder[]>([]);
  const [unfiledCount, setUnfiledCount] = useState(0);
  const [activeFolder, setActiveFolder] = useState<string>(ALL);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [translating, setTranslating] = useState(false);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [uploading, setUploading] = useState(false);
  const [batches, setBatches] = useState<BatchGroup[]>([]);
  const [msg, setMsg] = useState<string>("");
  const [preview, setPreview] = useState<string>("");
  const [dragId, setDragId] = useState<string>("");
  const [dropKey, setDropKey] = useState<string>("");
  const fileRef = useRef<HTMLInputElement>(null);
  const controlsRef = useRef<HTMLDivElement>(null);

  const langOf = (code: string) => langs.find((l) => l.code === code);

  async function refreshWorkspace() { try { setWorkspace((await listWorkspace()) ?? []); } catch { /* ignore */ } }
  async function refreshFolders() {
    try { const d = await listFolders(); setFolders(d?.folders ?? []); setUnfiledCount(d?.unfiled_count ?? 0); } catch { /* ignore */ }
  }

  useEffect(() => {
    (async () => {
      try { setLangs(await listLangs()); } catch { /* ignore */ }
      await Promise.all([refreshWorkspace(), refreshFolders()]);
    })();
  }, []);

  // Lightbox: lock background scroll + Esc to close.
  useEffect(() => {
    if (!preview) return;
    const release = lockBodyScroll();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setPreview(""); };
    window.addEventListener("keydown", onKey);
    return () => { release(); window.removeEventListener("keydown", onKey); };
  }, [preview]);

  const visible = workspace.filter((w) =>
    activeFolder === ALL ? true : activeFolder === UNFILED ? !w.folder_id : w.folder_id === activeFolder);

  async function onUpload(files: FileList | null) {
    if (!files || files.length === 0) return;
    setUploading(true); setMsg("");
    try {
      for (const f of Array.from(files)) {
        const item = await uploadToWorkspace(f);
        // If filtering a real folder, move the new upload into it so it shows up there.
        if (activeFolder !== ALL && activeFolder !== UNFILED) {
          try { await moveImage(item.id, activeFolder); } catch { /* ignore */ }
        }
      }
      await Promise.all([refreshWorkspace(), refreshFolders()]);
    } catch (e: any) {
      setMsg("上传失败：" + (errText(e, "未知错误")));
    }
    setUploading(false);
    if (fileRef.current) fileRef.current.value = "";
  }

  async function onDelete(id: string, e: React.MouseEvent) {
    e.stopPropagation();
    if (!confirm("删除这张图片？")) return;
    try {
      await deleteWorkspaceImage(id);
      setSelectedIds((p) => { const n = new Set(p); n.delete(id); return n; });
      await Promise.all([refreshWorkspace(), refreshFolders()]);
    } catch { /* ignore */ }
  }

  function toggleSelect(id: string) {
    setSelectedIds((p) => { const n = new Set(p); n.has(id) ? n.delete(id) : n.add(id); return n; });
  }
  function toggleLang(code: string) {
    setPicked((p) => { const n = new Set(p); n.has(code) ? n.delete(code) : n.add(code); return n; });
  }

  // ── Folders ──
  async function onNewFolder() {
    const name = prompt("新建文件夹名称：")?.trim();
    if (!name) return;
    try { const f = await createFolder(name); await refreshFolders(); setActiveFolder(f.id); } catch (e: any) { alert(errText(e, "创建失败")); }
  }
  async function onRenameFolder(f: Folder, e: React.MouseEvent) {
    e.stopPropagation();
    const name = prompt("重命名文件夹：", f.name)?.trim();
    if (!name || name === f.name) return;
    try { await renameFolder(f.id, name); await refreshFolders(); } catch { /* ignore */ }
  }
  async function onDeleteFolder(f: Folder, e: React.MouseEvent) {
    e.stopPropagation();
    if (!confirm(`删除文件夹「${f.name}」？里面的图片会移到「未分类」，不会被删除。`)) return;
    try {
      await deleteFolder(f.id);
      if (activeFolder === f.id) setActiveFolder(ALL);
      await Promise.all([refreshFolders(), refreshWorkspace()]);
    } catch { /* ignore */ }
  }

  // ── Drag image → folder ──
  async function onDropToFolder(folderId: string) {
    setDropKey("");
    const ids = dragId && selectedIds.has(dragId) ? Array.from(selectedIds) : (dragId ? [dragId] : []);
    setDragId("");
    if (ids.length === 0) return;
    try {
      for (const id of ids) await moveImage(id, folderId);
      await Promise.all([refreshWorkspace(), refreshFolders()]);
    } catch { /* ignore */ }
  }

  // 内置生图按语言逐张请求，已成功的结果在中断后也可查看。
  async function onTranslate() {
    const sources = Array.from(selectedIds);
    if (!drawing.info?.image_ready || sources.length === 0 || picked.size === 0) return;
    const route = drawing.info.image_source;
    setTranslating(true); setBatches([]); setMsg(""); setProgress({ done: 0, total: sources.length });
    const langArr = Array.from(picked);
    const acc: BatchGroup[] = [];
    let stopped = "";
    for (let i = 0; i < sources.length && !stopped; i++) {
      const sid = sources[i];
      const src = workspace.find((w) => w.id === sid);
      const results: TResult[] = [];
      const requests = route === "agent" ? langArr.map(code => [code]) : [langArr];
      for (const codes of requests) {
        try {
          results.push(...await translateImage(sid, codes, route));
        } catch (e: any) {
          const error = errText(e, "翻译失败");
          results.push(...codes.map(code => ({code, error})));
          if (route === "agent" || [409, 429].includes(e.response?.status)) stopped = error;
        }
        setBatches([...acc, { sourceId: sid, sourceUrl: src?.url || "", results: [...results] }]);
        if (stopped) break;
      }
      acc.push({ sourceId: sid, sourceUrl: src?.url || "", results });
      setProgress({ done: i + 1, total: sources.length });
    }
    await Promise.all([refreshWorkspace(), refreshFolders()]);
    const ok = acc.reduce((s, g) => s + g.results.filter((r) => r.url).length, 0);
    const tot = sources.length * langArr.length;
    setMsg(stopped ? `已停止，成功 ${ok}/${tot} 张。${stopped}` : `完成 ${ok}/${tot} 张（${sources.length} 源图 × ${langArr.length} 语言）`);
    setTranslating(false); setProgress(null);
  }

  const dropProps = (key: string, folderId: string) => ({
    onDragOver: (e: React.DragEvent) => { e.preventDefault(); setDropKey(key); },
    onDragLeave: () => setDropKey((k) => (k === key ? "" : k)),
    onDrop: () => onDropToFolder(folderId),
  });

  const folderChip = (key: string, label: string, count: number, opts?: { f?: Folder; droppable?: boolean }) => {
    const on = activeFolder === key, hot = dropKey === key;
    return (
      <div key={key} onClick={() => setActiveFolder(key)}
        {...(opts?.droppable ? dropProps(key, opts.f ? opts.f.id : "") : {})}
        className={"itx-folder" + (on ? " on" : "") + (hot ? " hot" : "")}>
        <span>{label}</span><span className="itx-folder-n">{count}</span>
        {opts?.f && (
          <>
            <span className="itx-folder-act" onClick={(e) => onRenameFolder(opts.f!, e)} title="重命名"><Icon name="edit" size={12} /></span>
            <span className="itx-folder-act" onClick={(e) => onDeleteFolder(opts.f!, e)} title="删除"><Icon name="x" size={12} /></span>
          </>
        )}
      </div>
    );
  };

  return (
    <div className="image-translate-page itx dsx-enter">
      <PageHeader title="图片翻译" meta={<MetaItem>多站点图片翻译，保留原图版式和配色</MetaItem>} />
      <ImageNotice {...drawing}/>

      <div className="image-translate-layout itx-layout">
        {/* ── 图片工作区 ── */}
        <div className="dsx-card itx-panel image-translate-workspace">
          <div className="itx-head">
            <div><h2>图片工作区</h2><p>点选源图，可多选</p></div>
            <Button icon="plus" disabled={uploading} onClick={() => fileRef.current?.click()}>
              {uploading ? "上传中…" : "上传图片"}
            </Button>
            <input ref={fileRef} type="file" accept="image/*" multiple style={{ display: "none" }} onChange={(e) => onUpload(e.target.files)} />
          </div>

          {/* Folder bar */}
          <div className="image-translate-folder-bar itx-folders">
            {folderChip(ALL, "全部", workspace.length)}
            {folderChip(UNFILED, "未分类", unfiledCount, { droppable: true })}
            {folders.map((f) => folderChip(f.id, f.name, f.count, { f, droppable: true }))}
            <button onClick={onNewFolder} title="新建文件夹"
              className="itx-newfolder"><Icon name="plus" size={13} />文件夹</button>
            <span className="image-translate-drag-hint itx-hint">拖图到文件夹可以移动</span>
          </div>

          <div className="image-translate-scroll itx-scroll">
            {visible.length === 0 ? (
              <EmptyState icon="translate" title="这里还没有图片"
                desc="上传图片，或者在 Listing 工作台生成图片，会自动进到这里。"
                action={<Button kind="primary" icon="plus" disabled={uploading} onClick={() => fileRef.current?.click()}>上传图片</Button>} />
            ) : (
              <div className="itx-grid" data-fab-clear>
                {visible.map((img) => {
                  const badge = SOURCE_BADGE[img.source] || img.source;
                  const isSel = selectedIds.has(img.id);
                  return (
                    <div key={img.id} draggable onDragStart={() => setDragId(img.id)} onClick={() => toggleSelect(img.id)}
                      title={img.source === "translation" ? `翻译结果（${stripFlagEmoji(langOf(img.lang)?.label || img.lang || "")}）` : (img.original_name || "")}
                      className={"itx-tile" + (isSel ? " on" : "")}>
                      <img src={img.url} alt="" loading="lazy" />
                      <span className="itx-tile-tag">
                        {badge}{img.source === "translation" && img.lang ? ` ${img.lang}` : ""}
                      </span>
                      {isSel && <span className="itx-tile-check"><Icon name="check" size={12} strokeWidth={2.5} /></span>}
                      <button className="itx-tile-act itx-tile-zoom" onClick={(e) => { e.stopPropagation(); setPreview(img.url); }} title="预览" aria-label="预览">
                        <Icon name="maximize" size={13} />
                      </button>
                      <button className="itx-tile-act itx-tile-del" onClick={(e) => onDelete(img.id, e)} title="删除" aria-label="删除">
                        <Icon name="x" size={13} />
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
          {selectedIds.size > 0 && <button type="button" className="itx-next"
            onClick={() => controlsRef.current?.scrollIntoView({block:"start"})}>
            已选 {selectedIds.size} 张，选择翻译语言 <Icon name="chev-down" size={15} />
          </button>}
        </div>

        {/* ── 翻译面板 ── */}
        <div ref={controlsRef} className="dsx-card itx-panel image-translate-controls">
          <div className="itx-head" data-fab-clear>
            <div><h2>翻译</h2><p>可一次翻译多种语言</p></div>
            <span className={"dsx-pill" + (selectedIds.size ? " brand" : "")}>已选 <b className="dsx-num">{selectedIds.size}</b> 张源图</span>
          </div>
          <div className="image-translate-scroll itx-scroll itx-ctrl">
            {/* selected sources strip */}
            <div>
              <div className="itx-label">源图</div>
              {selectedIds.size === 0 ? (
                <div className="itx-none">请先在图片工作区点选源图</div>
              ) : (
                <div className="itx-selected" data-fab-clear>
                  {Array.from(selectedIds).map((id) => {
                    const w = workspace.find((x) => x.id === id); if (!w) return null;
                    return <img key={id} src={w.url} alt="" onClick={() => setPreview(w.url)} style={{ width: 52, height: 52, objectFit: "cover", borderRadius: 4, border: "1px solid var(--b)", cursor: "zoom-in" }} />;
                  })}
                </div>
              )}
            </div>

            {/* target langs */}
            <div>
              <div className="itx-label">目标站点的语言 <span className="itx-none">可多选</span></div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                {langs.map((l) => {
                  const on = picked.has(l.code);
                  return (
                    <button key={l.code} onClick={() => toggleLang(l.code)} className={"itx-lang" + (on ? " on" : "")} aria-pressed={on}>
                      <img className="rf-flag" src={FLAG_URL(l.code)} alt="" width={18} height={12} />
                      {stripFlagEmoji(l.label)}
                      {on && <Icon name="check" size={13} />}
                    </button>
                  );
                })}
              </div>
            </div>

            <Button kind="primary" className="image-translate-primary-action itx-go" disabled={!drawing.info?.image_ready || selectedIds.size === 0 || picked.size === 0 || translating}
              onClick={onTranslate} icon="translate">
              {translating
                ? `翻译中… ${progress ? `${progress.done}/${progress.total} 张` : ""}`
                : <>一键翻译<span className="itx-go-n dsx-num">{selectedIds.size} 张 × {picked.size} 种语言 = {selectedIds.size * picked.size} 张</span></>}
            </Button>
            {translating && <Notice tone="neutral" icon="schedule">每张图大约 1–3 分钟，逐张处理中，先别关页面。</Notice>}
            {msg && <div className="itx-none">{msg}</div>}

            {/* results grouped by source */}
            {batches.map((g) => (
              <div key={g.sourceId} style={{ borderTop: "1px solid var(--b)", paddingTop: 10 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
                  {g.sourceUrl && <img src={g.sourceUrl} alt="" onClick={() => setPreview(g.sourceUrl)} style={{ width: 32, height: 32, objectFit: "cover", borderRadius: 4, border: "1px solid var(--b)", cursor: "zoom-in" }} />}
                  <span style={{ fontSize: "var(--fs-11)", color: "var(--t3)" }}>翻译结果（已自动存入工作区）</span>
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(110px, 1fr))", gap: 8 }}>
                  {g.results.map((r) => (
                    <div key={r.code} style={{ border: "1px solid var(--b)", borderRadius: 6, overflow: "hidden", background: "var(--bg2)" }}>
                      <div style={{ fontSize: "var(--fs-10)", padding: "4px 6px", color: "var(--t)", borderBottom: "1px solid var(--b)" }}>{stripFlagEmoji(langOf(r.code)?.label || r.code)}</div>
                      {r.url ? (
                        <>
                          <img src={r.url} alt="" onClick={() => setPreview(r.url!)} style={{ width: "100%", display: "block", aspectRatio: "1", objectFit: "cover", cursor: "zoom-in" }} />
                          <a href={r.url} download style={{ display: "block", fontSize: "var(--fs-10)", textAlign: "center", padding: "4px 0", color: "var(--acc)", textDecoration: "none" }}>下载</a>
                        </>
                      ) : (
                        <div style={{ fontSize: "var(--fs-10)", color: "#dc2626", padding: 8 }}>{r.error || "失败"}</div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Lightbox */}
      {preview && (
        <div onClick={() => setPreview("")}
          style={{ position: "fixed", inset: 0, zIndex: 9999, background: "rgba(0,0,0,.8)", display: "flex", alignItems: "center", justifyContent: "center", padding: 24 }}>
          <img src={preview} alt="" style={{ maxWidth: "92vw", maxHeight: "92vh", objectFit: "contain", borderRadius: 6, boxShadow: "0 8px 40px rgba(0,0,0,.5)" }} />
          <button onClick={() => setPreview("")} aria-label="关闭" style={{ position: "fixed", top: 16, right: 20, color: "#fff", background: "rgb(0 0 0 / .35)", border: "none", borderRadius: 8, width: 36, height: 36, display: "grid", placeItems: "center", cursor: "pointer" }}><Icon name="x" size={20} /></button>
        </div>
      )}
    </div>
  );
}
