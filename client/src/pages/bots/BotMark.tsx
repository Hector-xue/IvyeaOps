/**
 * Bot 的头像：智能体用它家的标志（和额度面板同一套 ProviderMark），IvyeaAgent / 程序用 Ivyea 的叶子，
 * 分身用名字首字的圆形字标 + 右下角一个小标（它跑在哪家引擎上），一眼分得清「谁」和「借谁的登录」。
 *
 * 只认名册上的字段（engine / persona / kind），不按智能体名字写分支以外的逻辑。
 */
import ProviderMark from "../../components/quota/ProviderMark";
import Icon from "../../components/Icon";
import type { Bot } from "../../api/bots";

/** 分身字标的底色：按 id 落到 6 个色位里的一个（色位在 CSS 里由数据色令牌调出来） */
function hue(id: string): number {
  let h = 0;
  for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) >>> 0;
  return h % 6;
}

/** ProviderMark 的标志表里没有的、ops 自己的几家：查表，不按名字写分支（和 ProviderMark 同一种做法） */
const OWN_LOGOS: Record<string, string> = { ivyea: "/ivyea-logo.png" };

function EngineMark({ id, label, size, program }: { id: string; label: string; size: number; program?: boolean }) {
  if (program) return <span className="bw-mark-img prog" style={{ width: size, height: size }}><Icon name="all-tools" size={Math.round(size * 0.58)} /></span>;
  const own = OWN_LOGOS[id];
  if (own) return <span className="bw-mark-img" style={{ width: size, height: size }}><img src={own} alt="" width={size - 4} height={size - 4} draggable={false} /></span>;
  return <ProviderMark id={id} label={label} size={size} />;
}

export default function BotMark({ bot, id, label, size = 22 }: { bot?: Bot | null; id: string; label?: string; size?: number }) {
  const name = label || bot?.label || id;
  if (bot?.persona) {
    const engine = bot.engine || "";
    return (
      <span className={"bw-mark persona h" + hue(id)} style={{ width: size, height: size, fontSize: Math.round(size * 0.46) }} aria-hidden
        title={`${name}（分身，跑在 ${bot.persona.engine_label || engine}）`}>
        {Array.from(name)[0]}
        {engine && size >= 18 && (
          <span className="bw-mark-badge"><EngineMark id={engine} label={bot.persona.engine_label || engine} size={Math.max(12, Math.round(size * 0.5))} /></span>
        )}
      </span>
    );
  }
  return <span className="bw-mark" aria-hidden><EngineMark id={bot?.engine || id} label={name} size={size} program={bot?.kind === "program"} /></span>;
}
