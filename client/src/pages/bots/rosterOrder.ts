/**
 * 名册的展示顺序：全局智能体打头，其余智能体按名册顺序，每家后面紧跟跑在它上面的分身（缩进一级），程序垫底。
 * 分身的引擎不在名册里（被停用 / 卸了）的，挂在全局智能体下面 —— 后端也是这么解析的（personas.resolve）。
 * 总览页的「此刻」和侧栏的名册共用。
 */
import type { Bot } from "../../api/bots";

export type RosterRow = { bot: Bot; depth: 0 | 1 };

export function rosterTree(roster: Bot[]): RosterRow[] {
  const agents = roster.filter((b) => b.kind === "agent" && !b.persona);
  const personas = roster.filter((b) => !!b.persona);
  const programs = roster.filter((b) => b.kind === "program");
  agents.sort((a, b) => Number(b.primary) - Number(a.primary));
  const primary = agents.find((a) => a.primary)?.id || agents[0]?.id || "";
  const known = new Set(agents.map((a) => a.id));
  const home = (p: Bot) => (p.engine && known.has(p.engine) ? p.engine : primary);
  const out: RosterRow[] = [];
  for (const a of agents) {
    out.push({ bot: a, depth: 0 });
    for (const p of personas) if (home(p) === a.id) out.push({ bot: p, depth: 1 });
  }
  if (!agents.length) for (const p of personas) out.push({ bot: p, depth: 0 });
  for (const p of programs) out.push({ bot: p, depth: 0 });
  return out;
}

/** 一家 Bot 此刻的状态：停用 / 用不了 / 在干活 / 空闲 */
export function botState(b: Bot): "off" | "bad" | "busy" | "idle" {
  return !b.enabled ? "off" : !b.ready ? "bad" : b.busy ? "busy" : "idle";
}
