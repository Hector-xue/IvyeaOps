"""挑谁来做一张卡。**纯函数**：输入名册 + 卡 + 各家正在忙几张，输出 (bot id, 理由)。

不按「是哪一家」分叉：只看名册上的能力旗子、用户给的角色、忙不忙、拆解时的建议。
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from app.services.bots.model import PROGRAM_BOT


def _words(text: str) -> set[str]:
    """角色和卡片内容的粗匹配：英文按词，中文按两字片段（够用，不追求分词）。"""
    t = (text or "").lower()
    out = set(re.findall(r"[a-z0-9]{2,}", t))
    for run in re.findall(r"[一-鿿]+", t):
        out.update(run[i:i + 2] for i in range(len(run) - 1))
    return out


def can_do(bot: dict[str, Any], card: dict[str, Any]) -> tuple[bool, str]:
    """硬条件：能不能接这张卡。不能就说为什么（给「为什么没派给它」用）。"""
    if not bot.get("enabled", True):
        return False, "你在名册里停用了它"
    if not bot.get("ready"):
        return False, bot.get("problem") or "现在用不了"
    if card.get("program"):
        return (bot["id"] == PROGRAM_BOT), "程序活只交给 ops 程序"
    if bot.get("kind") != "agent":
        return False, "它只跑 ops 自己的功能"
    caps = bot.get("caps") or {}
    if not caps.get("tools"):
        return False, "它不能调工具干活"
    return True, ""


def choose(card: dict[str, Any], roster: Iterable[dict[str, Any]], busy: Optional[dict[str, int]] = None,
           *, exclude: Iterable[str] = (), suggested: str = "") -> tuple[str, str]:
    """返回 (bot id, 一句理由)。没人能做返回 ("", 原因)。

    打分：用户给的角色和卡片内容对得上 +3；拆解时建议的 +2；全局智能体 +1；正在忙一张 -2。
    同分按名册顺序（名册顺序 = 智能体注册顺序，稳定）。
    """
    busy = busy or {}
    excluded = set(exclude)
    words = _words(f"{card.get('title', '')} {card.get('goal', '')}")
    best: tuple[float, int, dict[str, Any], list[str]] | None = None
    reasons_no: list[str] = []
    for order, bot in enumerate(roster):
        if bot["id"] in excluded:
            continue
        ok, why = can_do(bot, card)
        if not ok:
            reasons_no.append(f"{bot.get('label', bot['id'])}：{why}")
            continue
        score = 0.0
        why_yes: list[str] = []
        role = (bot.get("role") or "").strip()
        if role and words & _words(role):
            score += 3
            why_yes.append(f"角色是「{role}」")
        if suggested and bot["id"] == suggested:
            score += 2
            why_yes.append("拆解时建议给它")
        if bot.get("primary"):
            score += 1
            why_yes.append("是全局智能体")
        n = busy.get(bot["id"], 0)
        if n:
            score -= 2 * n
            why_yes.append(f"手上还有 {n} 张")
        key = (score, -order)
        if best is None or key > (best[0], best[1]):
            best = (score, -order, bot, why_yes)
    if best is None:
        return "", "没有能接这张卡的：" + ("；".join(reasons_no) or "名册是空的")
    bot = best[2]
    if card.get("program"):
        return bot["id"], "ops 自己的功能，交给程序算"
    return bot["id"], "，".join(best[3]) or "能调工具、现在空闲"


def reviewer_for(executor: str, roster: Iterable[dict[str, Any]]) -> tuple[str, str]:
    """验收找**另一家**能写字的智能体；只有执行者自己能用时退回它自己（并说明）。"""
    agents = [b for b in roster if b.get("kind") == "agent" and b.get("ready") and b.get("enabled", True)
              and (b.get("caps") or {}).get("text")]
    others = [b for b in agents if b["id"] != executor]
    pick = next((b for b in others if b.get("primary")), None) or (others[0] if others else None)
    if pick:
        return pick["id"], ""
    if any(b["id"] == executor for b in agents):
        return executor, "只有它一家能用，由它自己复查"
    return "", "没有能验收的智能体"
