"""拆解 / 执行 / 验收 / 汇报 / 追加任务的提示词，以及把模型的回答读成结构。**纯函数。**

模型回答要被机器读的地方（拆解、验收、追加）一律要求 JSON，解析用 ``core.json_lenient``（容忍代码块、
前后废话、尾逗号）；读不出来由调用方重试一次再报错，不猜。
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable, Optional

from app.core import json_lenient
from app.services.bots.model import MAX_CARDS, PROGRAM_BOT, new_card

#: 上游结果塞进下游提示词时，每张最多这么多字
UPSTREAM_CHARS = 6000
#: 交给验收的执行结果最多这么多字
REVIEW_CHARS = 14000
#: 汇报时每张卡的结果最多这么多字
REPORT_CHARS = 3000


def _clip(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[:n] + f"\n…（后面还有 {len(text) - n} 字，略）"


def roster_lines(roster: Iterable[dict[str, Any]]) -> str:
    lines = []
    for b in roster:
        if not b.get("enabled", True) or not b.get("ready"):
            continue
        if b["kind"] == "program":
            lines.append(f"- {b['id']}：{b['label']}（不是智能体：只能调用下面「ops 功能」里的一项，参数要给全）")
            continue
        caps = b.get("caps") or {}
        can = [n for k, n in (("tools", "调工具"), ("vision", "看图"), ("sessions", "续聊")) if caps.get(k)]
        role = f"；角色：{b['role']}" if b.get("role") else ""
        lines.append(f"- {b['id']}：{b['label']}（{'、'.join(can) or '只能写字'}{role}）")
    return "\n".join(lines) or "（没有可用的）"


def tool_lines(tools: Iterable[dict[str, Any]]) -> str:
    return "\n".join(f"- {t['name']}：{t['title']}" for t in tools) or "（没有）"


_CARD_SCHEMA = """{"key": "c1", "title": "", "goal": "", "accept": [""], "deps": [], "bot": "", "tool": "", "args": {}, "write": false}"""

_CARD_FIELDS = """每张卡的字段：
- key：这张卡在本次回答里的代号（c1、c2…），deps 里用它引用
- title：一句话标题（20 字内）
- goal：要做什么，写清楚输入是什么、交回什么
- accept：验收标准数组，每条是拿到结果就能核对的事实
- deps：要等哪几张做完（写 key；没有就空数组）
- bot：执行者 id，从「能干活的」里挑；交给 ops 程序时写 ops
- tool / args：交给 ops 时填「ops 功能」里的名字和参数；否则 tool 留空、args 为 {}
- write：要在磁盘上生成文件（表格、网页、图片）时 true；只交回文字时 false"""



def plan_prompt(goal: str, roster: list[dict[str, Any]], tools: list[dict[str, Any]],
                *, complaint: str = "") -> tuple[str, str]:
    system = (
        "你是 IvyeaOps 的 Bot 中控，负责把一个目标拆成任务白板，交给不同的执行者去做。"
        "只输出 JSON，不要任何别的文字。"
    )
    prompt = f"""目标：
{goal.strip()}

能干活的：
{roster_lines(roster)}

ops 功能（交给 ops 程序的活只能从这里挑，结果由程序算，比让智能体自己取数可靠、也不花智能体额度）：
{tool_lines(tools)}

拆法要求：
1. 最多 {MAX_CARDS} 张卡；能一张做完的别拆两张。拆得太碎只会把额度烧在来回传话上。
2. 每张卡必须有验收标准：写成别人拿到结果能逐条核对的事实（「给出 3 个以上竞品 ASIN 并附月销」，不是「分析全面」）。
3. ops 功能能做的（市场数据、报告、选品、关键词、店铺数据）优先交给 ops，参数写全；其余交给智能体。
4. 下游要用上游的结果就写 deps；没有依赖的卡会并行跑。
5. 只有真要在磁盘上生成文件时 write 才写 true（要人批准才会开始）。
6. 改店铺、改广告、发邮件这类对外动作**不要**拆成卡，在 note 里写明「这一步要你自己去 X 页面做」。

{_CARD_FIELDS}

输出格式（只输出这一个 JSON）：
{{"title": "工作单标题（20 字内）", "note": "一两句话说你怎么拆的、有什么没拆进来", "cards": [{_CARD_SCHEMA}]}}"""
    if complaint:
        prompt += f"\n\n上一次的回答有问题：{complaint}。请按格式重新给出完整 JSON。"
    return system, prompt


def parse_cards(raw: Any, roster_ids: set[str], tool_names: set[str], existing: Iterable[str] = ()) -> tuple[list[dict[str, Any]], str]:
    """把模型给的卡片列表读成任务卡。返回 (卡片, 问题)。问题非空 = 该重拆。

    ``existing``：已有卡片 id（追加任务时下游可以依赖原来的卡）。
    """
    if not isinstance(raw, list) or not raw:
        return [], "cards 不是非空数组"
    keys: dict[str, str] = {}
    cards: list[dict[str, Any]] = []
    problems: list[str] = []
    for i, item in enumerate(raw[:MAX_CARDS]):
        if not isinstance(item, dict):
            continue
        c = new_card(item.get("title") or "", item.get("goal") or "", item.get("accept") or [])
        key = str(item.get("key") or f"#{i}")
        keys[key] = c["id"]
        c["_deps_raw"] = [str(d) for d in (item.get("deps") or []) if d]
        bot = str(item.get("bot") or "").strip()
        tool = str(item.get("tool") or "").strip()
        if bot == PROGRAM_BOT or tool:
            if tool in tool_names:
                c["program"] = {"tool": tool, "args": item.get("args") if isinstance(item.get("args"), dict) else {}}
                bot = PROGRAM_BOT
            else:
                # 程序做不了（功能名不对 / 是改动类）：退回给智能体，不硬跑
                c["goal"] += f"\n（拆解时想交给 ops 的「{tool or '?'}」不在可用功能里，改由智能体完成）"
                bot = ""
        c["suggested"] = bot if bot in roster_ids else ""
        c["write"] = bool(item.get("write")) and not c["program"]
        if not c["accept"]:
            problems.append(f"「{c['title']}」没有验收标准")
        cards.append(c)
    existing = set(existing)
    for c in cards:
        c["deps"] = [keys.get(d) or d for d in c.pop("_deps_raw") if (keys.get(d) or d) in set(keys.values()) | existing]
    if not cards:
        return [], "一张能用的卡都没有"
    return cards, "；".join(problems)


def loads(text: str) -> Optional[Any]:
    """模型回答里的 JSON：容忍 ```json 代码块、前后多余的字（取最外层的 {} 或 []）。读不出来返回 None。"""
    s = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.+?)```", s, re.S)
    if m:
        s = m.group(1).strip()
    for opener, closer in (("{", "}"), ("[", "]")):
        a, b = s.find(opener), s.rfind(closer)
        if a != -1 and b > a:
            got = json_lenient.loads(s[a:b + 1])
            if got is not None:
                return got
    return None


def parse_plan(text: str) -> Optional[dict[str, Any]]:
    data = loads(text)
    if isinstance(data, list):
        data = {"cards": data}
    return data if isinstance(data, dict) else None


# ── 执行 ─────────────────────────────────────────────────────────────────────

def upstream_block(upstream: list[dict[str, Any]]) -> str:
    if not upstream:
        return ""
    parts = []
    for u in upstream:
        files = "、".join(o["rel"] for o in (u.get("outputs") or [])[:20])
        head = f"### 上游：{u['title']}（{'已跳过，没有结果' if u['status'] == 'skipped' else '已完成'}）"
        parts.append(head + (f"\n产出文件：{files}" if files else "") + "\n" + _clip(u.get("summary") or "", UPSTREAM_CHARS))
    return "\n\n".join(parts)


def exec_prompt(mission: dict[str, Any], card: dict[str, Any], upstream: list[dict[str, Any]], *,
                workdir: str) -> tuple[str, str]:
    system = (
        "你是 IvyeaOps Bot 工作单里的一名执行者，只负责下面这一张任务卡，不要去做别的卡的事。"
        "需要数据时用 ops 共享层的工具（数据源、知识库、技能）去取，不要编数字；取不到就直说缺什么。"
        "最后交回一段中文结果：先写结论，再写依据和数据（标明来源），最后一行写「自查：」逐条对照验收标准说明是否满足。"
    )
    if card.get("write"):
        system += f"这张卡允许写文件：产出文件一律写在当前目录（{workdir}）里，结果里写明每个文件是什么。"
    else:
        system += "这张卡不写文件，结果全部写在回答正文里（表格用 markdown 表格）。"
    notes = "\n".join(f"- {n['text']}" for n in card.get("notes") or [])
    last_review = (card.get("reviews") or [None])[-1]
    rework = ""
    if last_review and not last_review.get("pass"):
        rework = (f"\n\n上一次交回的结果没通过验收（第 {card.get('attempts', 0)} 次）：{last_review.get('reason', '')}"
                  f"\n要改的：{last_review.get('fix', '') or '见上'}\n这次请针对这些问题重做，别重复上次的错。")
    accept = "\n".join(f"{i + 1}. {a}" for i, a in enumerate(card.get("accept") or [])) or "（没写，交回能直接用的结果）"
    prompt = f"""整个工作单的目标：
{mission['goal']}

你这张卡：{card['title']}
要做什么：
{card.get('goal') or card['title']}

验收标准（做完会由另一个智能体逐条核对）：
{accept}
"""
    up = upstream_block(upstream)
    if up:
        prompt += f"\n可以直接用的上游结果：\n{up}\n"
    if notes:
        prompt += f"\n用户补充的话（优先照这个来）：\n{notes}\n"
    return system, prompt + rework


def program_result_text(result: Any) -> str:
    """程序 Bot 的返回读成一段能给人和验收看的文字：报告类取正文，其余转成 JSON。"""
    if isinstance(result, dict):
        for k in ("report_md", "markdown", "report", "text", "content", "answer"):
            v = result.get(k)
            if isinstance(v, str) and v.strip():
                return v
        inner = result.get("result")
        if isinstance(inner, (dict, list)):
            return program_result_text(inner)
    try:
        return "```json\n" + json.dumps(result, ensure_ascii=False, indent=1)[:60000] + "\n```"
    except (TypeError, ValueError):
        return str(result)[:60000]


# ── 验收 ─────────────────────────────────────────────────────────────────────

def review_prompt(mission: dict[str, Any], card: dict[str, Any], result: str, outputs: list[dict[str, Any]],
                  file_texts: dict[str, str]) -> tuple[str, str]:
    system = ("你是 IvyeaOps Bot 工作单的验收员。只按验收标准逐条核对交回的结果，不替执行者补做。"
              "只输出 JSON，不要别的文字。")
    accept = "\n".join(f"{i + 1}. {a}" for i, a in enumerate(card.get("accept") or [])) or "1. 结果直接回答了「要做什么」"
    files = ""
    if outputs:
        files = "\n\n产出文件：\n" + "\n".join(f"- {o['rel']}（{o['kind']}，{o['size']} 字节）" for o in outputs[:30])
        for rel, txt in file_texts.items():
            files += f"\n\n### 文件 {rel} 的开头\n{_clip(txt, 3000)}"
    prompt = f"""工作单目标：{mission['goal']}

任务卡：{card['title']}
要做什么：{card.get('goal') or card['title']}

验收标准：
{accept}

执行者交回的结果：
{_clip(result, REVIEW_CHARS)}{files}

逐条核对。pass 只有每条标准都满足才是 true；why 引用结果里的原话或数字作依据；
fix 写不通过时具体要改什么（执行者照着能改）。只输出这一个 JSON：
{{"pass": true, "checks": [{{"criterion": "标准原文", "ok": true, "why": ""}}], "reason": "一句话结论", "fix": ""}}"""
    return system, prompt


def parse_review(text: str) -> Optional[dict[str, Any]]:
    data = loads(text)
    if not isinstance(data, dict) or "pass" not in data:
        return None
    checks = [c for c in data.get("checks") or [] if isinstance(c, dict)]
    passed = bool(data.get("pass")) and all(c.get("ok", True) for c in checks)
    return {"pass": passed, "reason": str(data.get("reason") or "")[:600], "fix": str(data.get("fix") or "")[:1200],
            "checks": [{"criterion": str(c.get("criterion") or "")[:300], "ok": bool(c.get("ok")),
                        "why": str(c.get("why") or "")[:400]} for c in checks[:10]]}


# ── 汇报 ─────────────────────────────────────────────────────────────────────

STATUS_LABEL = {"ready": "待执行", "running": "执行中", "review": "待验收", "needs_you": "需要你",
                "done": "完成", "failed": "失败", "skipped": "跳过"}


def facts_table(mission: dict[str, Any], label_of) -> str:
    """汇报开头的那张表**由程序生成**：状态、执行者、次数、花费都是记录里的数，不让模型数。"""
    rows = ["| 任务 | 状态 | 执行者 | 执行次数 | 产出文件 |", "|---|---|---|---|---|"]
    for c in mission["cards"]:
        rows.append(f"| {c['title'].replace('|', '/')} | {STATUS_LABEL.get(c['status'], c['status'])} | "
                    f"{label_of(c.get('assignee') or '')} | {c.get('runs', 0)} | {len(c.get('outputs') or [])} |")
    usd = sum(float(c.get("cost_usd") or 0) for c in mission["cards"])
    cny = sum(float(c.get("cost_cny") or 0) for c in mission["cards"])
    cost = "、".join(x for x in (f"${usd:.2f}" if usd else "", f"¥{cny:.2f}" if cny else "") if x) or "各家没报花费"
    runs = mission.get("budget", {}).get("runs", 0)
    return "\n".join(rows) + f"\n\n写这份汇报之前共调用智能体 {runs} 次（拆任务、执行、验收、追加都算；程序卡不算）；花费：{cost}（各家自己报的数，订阅制的不计）。"


def report_prompt(mission: dict[str, Any]) -> tuple[str, str]:
    system = ("你是 IvyeaOps 的 Bot 中控，现在给用户写这个工作单的汇报。用中文 markdown，短句，不写客套话。"
              "只依据下面的记录写，不编造没做过的事；没做成的照实写原因。")
    parts = []
    for c in mission["cards"]:
        rv = (c.get("reviews") or [None])[-1]
        review = f"验收：{'通过' if rv and rv.get('pass') else '未通过'}——{rv.get('reason', '')}" if rv else "验收：没有"
        need = f"\n卡住的原因：{c['needs'].get('text')}" if c.get("needs") else ""
        files = "、".join(o["rel"] for o in (c.get("outputs") or [])[:10])
        parts.append(f"## {c['title']}（{STATUS_LABEL.get(c['status'], c['status'])}）\n{review}{need}"
                     + (f"\n产出文件：{files}" if files else "") + "\n" + _clip(c.get("summary") or "", REPORT_CHARS))
    prompt = f"""工作单目标：{mission['goal']}

各任务的记录：
{chr(10).join(parts)}

写一份汇报，分这几段：
## 结论（三五句，直接回答目标）
## 做了什么（按任务，每条一两句，引用关键数字）
## 没做成 / 要你处理的（没有就写「无」）
## 建议下一步（最多 3 条，具体到动作）"""
    return system, prompt


def followup_prompt(mission: dict[str, Any], text: str, roster: list[dict[str, Any]],
                    tools: list[dict[str, Any]]) -> tuple[str, str]:
    system = "你是 IvyeaOps 的 Bot 中控。用户看了汇报后提了意见，你把意见变成追加的任务卡。只输出 JSON。"
    existing = "\n".join(f"- {c['id']}：{c['title']}（{STATUS_LABEL.get(c['status'], c['status'])}）" for c in mission["cards"])
    report = _clip((mission.get("report") or {}).get("text") or "", 6000)
    prompt = f"""工作单目标：{mission['goal']}

已有任务（新卡可以在 deps 里写这些 id，表示要用它们的结果）：
{existing}

上一份汇报：
{report or '（还没有汇报）'}

用户的意见：
{text.strip()}

能干活的：
{roster_lines(roster)}

ops 功能：
{tool_lines(tools)}

只拆用户意见要求的新活（最多 6 张），每张要有可核对的验收标准。
{_CARD_FIELDS}

输出（只输出这一个 JSON）：
{{"note": "一句话说怎么处理这条意见", "cards": [{_CARD_SCHEMA}]}}"""
    return system, prompt
