/**
 * 任务台产物文件的预览 —— 「先看一眼，再决定下不下」。
 *
 * 只是一层适配：把任务台的文件记录（`ConsoleFile`）换成通用的 {@link ArtifactSource}，
 * 画法、沙箱、下载都在 components/preview（Bot 工作单的产出共用同一套）。
 * 类型判定在服务端 `file_preview.KIND_BY_EXT`，这里不再写一份。
 */
import { useMemo } from "react";
import ArtifactDrawer, { fmtSize, fmtTime } from "../preview/ArtifactDrawer";
import type { ArtifactSource } from "../../lib/artifactPreview";
import { consoleFileRawUrl, consoleFileText, type ConsoleFile } from "../../api/consoleSessions";

export { fmtSize, fmtTime };

export function consoleFileSource(file: ConsoleFile): ArtifactSource {
  return {
    key: `console:${file.id}:${file.mtime}`,
    name: file.name,
    kind: file.kind,
    path: file.path,
    size: file.size,
    mtime: file.mtime,
    exists: file.exists,
    rawUrl: (download) => consoleFileRawUrl(file.id, download),
    load: () => consoleFileText(file.id),
  };
}

export default function FilePreview({ file, onClose }: { file: ConsoleFile; onClose: () => void }) {
  const src = useMemo(() => consoleFileSource(file), [file]);
  return <ArtifactDrawer key={src.key} src={src} onClose={onClose} />;
}
