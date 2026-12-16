/**
 * 全局只挂一份的预览弹层：订阅 lib/artifactPreview，谁 `openArtifact(...)` 就画谁。
 * 挂在 MainLayout 里（工作台这棵树），对话正文、Bot 工作单都从这里开。
 */
import { useEffect, useState } from "react";
import { closeArtifact, subscribeArtifact, type ArtifactSource } from "../../lib/artifactPreview";
import ArtifactDrawer from "./ArtifactDrawer";

export default function PreviewHost() {
  const [src, setSrc] = useState<ArtifactSource | null>(null);
  useEffect(() => subscribeArtifact(setSrc), []);
  if (!src) return null;
  return <ArtifactDrawer key={src.key} src={src} onClose={closeArtifact} />;
}
