/**
 * 结果里提到的网址：点「快照」由服务器用无头 Chrome 打开截一张图（用户这边打不开、或者想看智能体当时看到的样子），
 * 在产物预览里看。内网地址只有管理员能截（服务端判，见 services/web_snapshot）。
 */
import { useMemo, useState } from "react";
import Icon from "../../components/Icon";
import { errText } from "../../lib/errText";
import { openArtifact } from "../../lib/artifactPreview";
import { webSnapshot } from "../../api/bots";

const URL_RE = /https?:\/\/[^\s<>()"'`，。；、）】]+/g;

export function findUrls(text: string, max = 8): string[] {
  const out: string[] = [];
  for (const m of (text || "").match(URL_RE) || []) {
    const u = m.replace(/[.,;:!?)\]]+$/, "");
    if (!out.includes(u)) out.push(u);
    if (out.length >= max) break;
  }
  return out;
}

export default function WebLinks({ text }: { text: string }) {
  const urls = useMemo(() => findUrls(text), [text]);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  if (!urls.length) return null;
  const shoot = async (url: string) => {
    setBusy(url);
    setErr("");
    try {
      const s = await webSnapshot(url);
      openArtifact({
        key: `web:${s.id}`, name: `${s.title || new URL(url).hostname}.png`, kind: "image", path: url, size: 0,
        rawUrl: () => s.image,
      });
    } catch (e) {
      setErr(errText(e, "截不了这个网页"));
    }
    setBusy("");
  };
  return (
    <section className="bx-sec">
      <h3>结果里的网页</h3>
      <ul className="bx-links">
        {urls.map((u) => (
          <li key={u}>
            <a href={u} target="_blank" rel="noreferrer" title={u}>{u}</a>
            <button type="button" className="bx-link" disabled={!!busy} onClick={() => void shoot(u)}>
              {busy === u ? <><span className="spin" />截图中…</> : <><Icon name="image" size={12} />快照</>}
            </button>
          </li>
        ))}
      </ul>
      {err && <p className="bx-err">{err}</p>}
    </section>
  );
}
