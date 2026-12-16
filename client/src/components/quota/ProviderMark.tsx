/**
 * 一家命令行的标志。注册表按额度接口返回的 provider id 查（加一家 = 放一个 svg + 这里一行）；
 * 查不到就退回首字母方块。用 <img> 引而不内联：几家的 svg 里带 mask id，内联多份会互相串。
 * 标志来源与许可见 logos/NOTICE.md。
 */
import antigravity from "./logos/antigravity.svg";
import claude from "./logos/claude.svg";
import codex from "./logos/codex.svg";
import deepseek from "./logos/deepseek.svg";
import grok from "./logos/grok.svg";

const LOGOS: Record<string, string> = { claude, codex, antigravity, grok, deepseek };

export default function ProviderMark({ id, label, size = 22 }: { id: string; label: string; size?: number }) {
  const src = LOGOS[id];
  return (
    <span className="qp-mark" style={{ width: size, height: size }} aria-hidden>
      {src ? <img src={src} alt="" width={size - 6} height={size - 6} draggable={false} />
           : <span className="qp-mark-txt">{label.slice(0, 1)}</span>}
    </span>
  );
}
