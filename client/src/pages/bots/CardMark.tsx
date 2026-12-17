/**
 * 卡片上「谁在做」的标：智能体卡用它家的头像（BotMark）；程序卡按它调的 ops 功能给一个带颜色的图标
 * （市场是蓝的柱子、关键词是紫的、竞品是橙的、评论是玫红的……），白板和流程不再一排灰色方块。
 *
 * 认的是功能名（数据），不是「哪一家智能体」：一张表从上往下匹配，第一条命中的算。
 * 颜色只是色位（t-blue …），真颜色在 CSS 里由数据色令牌调出来，各主题自己有一套。
 */
import Icon from "../../components/Icon";
import type { Bot, MissionCard } from "../../api/bots";
import BotMark from "./BotMark";

export type Tone = "green" | "blue" | "orange" | "violet" | "teal" | "rose";

const TOOL_GLYPHS: [RegExp, string, Tone][] = [
  [/keyword/, "an-keyword", "violet"],
  [/competitor|asin|listing_scrape/, "an-competitor", "orange"],
  [/review/, "an-reviews", "rose"],
  [/traffic/, "an-traffic", "teal"],
  [/launch|selection/, "an-selection", "green"],
  [/^ad_|adterm|audit/, "an-audit", "orange"],
  [/image/, "imagegen", "rose"],
  [/listing/, "listing", "teal"],
  [/^bi_|profit|margin|store|inventory/, "bi", "green"],
  [/lingxing/, "lingxing", "blue"],
  [/market|playbook|report|deep_/, "market", "blue"],
  [/monitor|home/, "monitor", "teal"],
];

export function toolGlyph(tool: string): { icon: string; tone: Tone } {
  const hit = TOOL_GLYPHS.find(([re]) => re.test(tool));
  return hit ? { icon: hit[1], tone: hit[2] } : { icon: "all-tools", tone: "green" };
}

/** 程序卡：带颜色的小方块 + 功能图标 */
export function ToolMark({ tool, size = 22 }: { tool: string; size?: number }) {
  const g = toolGlyph(tool);
  return (
    <span className={"bw-tool t-" + g.tone} style={{ width: size, height: size }} aria-hidden title={tool}>
      <Icon name={g.icon} size={Math.round(size * 0.6)} />
    </span>
  );
}

export default function CardMark({ card, who, bot, size = 22 }: {
  card: MissionCard; who: string[]; bot: (id: string) => Bot | undefined; size?: number;
}) {
  if (card.program?.tool) return <ToolMark tool={card.program.tool} size={size} />;
  return <>{who.slice(0, 3).map((b) => <BotMark key={b} bot={bot(b)} id={b} size={size} />)}</>;
}
