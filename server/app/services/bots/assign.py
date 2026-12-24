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
        n = busy.get(bot.get("engine") or bot["id"], 0)      # 占位按引擎算：分身和它的引擎共用一个登录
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


#: 验收找到的是同一个引擎上的另一个分身时，写进验收记录和动态的那句话（照实说，不说成独立验收）
SAME_ENGINE_NOTE = "同一个引擎换了角色复查（新开上下文），不是另一家独立验收"
#: reviewer_for 的特殊回答：该建一个「审查员」分身了（建分身有副作用，调用方去做，这里保持纯函数）
NEED_REVIEWER = "need_reviewer"
_REVIEWISH = ("审", "验", "查", "测", "review", "test", "qa")


def _engine(b: dict[str, Any]) -> str:
    return b.get("engine") or b["id"]


def reviewer_for(executor: str, roster: Iterable[dict[str, Any]]) -> tuple[str, str]:
    """挑验收的人。返回 (bot id, 说明)：

    1. **另一家引擎**能写字的（全局智能体优先，其次真智能体，再次别的引擎上的分身）—— 说明为空；
    2. 没有另一家 → 同一个引擎上的**另一个分身**（名字 / 角色像审查的优先）—— 说明 = :data:`SAME_ENGINE_NOTE`；
    3. 还没有、但执行者那家能用 → ``("", NEED_REVIEWER)``：调用方建一个「审查员」分身再来；
    4. 都没有 → ``("", 原因)``。

    ``executor`` 传空串 = 赛跑评选（调用方已把参赛的几家排除掉）。
    """
    rs = list(roster)
    agents = [b for b in rs if b.get("kind") == "agent" and b.get("ready") and b.get("enabled", True)
              and (b.get("caps") or {}).get("text")]
    me = next((b for b in rs if b["id"] == executor), None)
    my_engine = _engine(me) if me else executor
    others = [b for b in agents if b["id"] != executor and (not executor or _engine(b) != my_engine)]
    if others:
        pick = (next((b for b in others if b.get("primary")), None)
                or next((b for b in others if not b.get("persona")), None) or others[0])
        return pick["id"], ""
    if not executor:
        return "", "没有能评选的智能体"
    # 一台机器刚开箱时，不能把运营岗位当作任意任务的通用同引擎审查员。
    twins = [b for b in agents if b["id"] != executor and _engine(b) == my_engine
             and not (b.get("persona") or {}).get("employee")]
    if twins:
        def reviewish(b: dict[str, Any]) -> bool:
            text = f"{b.get('label', '')}{b.get('role', '')}".lower()
            return any(k in text for k in _REVIEWISH)
        pick = next((b for b in twins if reviewish(b)), None) or twins[0]
        return pick["id"], SAME_ENGINE_NOTE
    if any(_engine(b) == my_engine for b in agents) or (me and me.get("ready")):
        return "", NEED_REVIEWER
    return "", "没有能验收的智能体"
