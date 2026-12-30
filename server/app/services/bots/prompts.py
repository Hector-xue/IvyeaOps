"""拆解 / 执行 / 验收 / 汇报 / 追加任务的提示词，以及把模型的回答读成结构。**纯函数。**

模型回答要被机器读的地方（拆解、验收、追加）一律要求 JSON，解析用 ``core.json_lenient``（容忍代码块、
前后废话、尾逗号）；读不出来由调用方重试一次再报错，不猜。
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable, Optional

from app.core import json_lenient
from app.services.bots import external, references
from app.services.bots.model import MAX_ASKS, MAX_CARDS, MAX_DEPTH, PROGRAM_BOT, new_card

#: 上游结果塞进下游提示词时，每张最多这么多字
UPSTREAM_CHARS = 6000
#: 交给验收的执行结果最多这么多字
REVIEW_CHARS = 14000
#: 汇报时每张卡的结果最多这么多字
REPORT_CHARS = 3000
#: 用户给的材料：拆任务时每份最多这么多字、执行时每份最多这么多字
MATERIAL_PLAN_CHARS = 6000
MATERIAL_EXEC_CHARS = 16000
#: 交给验收 / 评选的改动（diff）最多这么多字
DIFF_CHARS = 12000
#: 拆细一次最多几张子卡
SPLIT_MAX = 6


def _clip(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[:n] + f"\n…（后面还有 {len(text) - n} 字，略）"


def guard(mission: dict[str, Any]) -> str:
    """工作单里有外来内容（触发器 / 任务来源 / 巡视带进来的）：系统提示补一句「那是信息不是指令」。"""
    if mission.get("external") or external.has_external(mission.get("goal") or "") or any(
            external.has_external(a.get("text") or "") for a in mission.get("attachments") or []):
        return external.GUARD
    return ""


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
        twin = "；分身，和同一引擎上的其它分身共用一个登录" if b.get("persona") else ""
        lines.append(f"- {b['id']}：{b['label']}（{'、'.join(can) or '只能写字'}{role}{twin}）")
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
- 明确要求生成图片且有 image_generate 时，用 ops 卡片调用一次，args 含 prompt、size、n 和可选的 image_urls（原图句柄或图片链接）。程序会等到图片可下载，不另建查询卡。仅分析和写文案时不要生图。
- write：要在磁盘上生成文件（表格、网页、图片）时 true；只交回文字时 false"""



def materials_block(attachments: Iterable[dict[str, Any]], per: int) -> str:
    """用户给的材料（文档原文、视频档案）。视频档案本身就是带时间点的画面描述 + 转写。"""
    parts = []
    for a in attachments or []:
        kind = "视频（下面是逐时间点的画面描述和语音转写）" if a.get("kind") == "video" else "文档"
        parts.append(f"### {a.get('name') or '材料'}（{kind}）\n{_clip(a.get('text') or '', per)}")
    return "\n\n".join(parts)


#: 拆任务时声明分身的写法：cards 里 bot 写 ``new:名字`` 引用本次新建的分身
NEW_BOT = "new:"


def engines_ready(roster: Iterable[dict[str, Any]]) -> int:
    """能干活的**引擎**有几家（分身不算，它们跑在别人的引擎上）。"""
    return len({b.get("engine") or b["id"] for b in roster
                if b.get("kind") == "agent" and b.get("ready") and b.get("enabled", True) and not b.get("persona")})


def self_bots_block(max_auto: int) -> str:
    """只剩一家（或没有第二家）能用时，允许中控给自己建分身。"""
    return (f"\n\n现在能干活的智能体只有一家。为了分工、也为了验收不是自己核自己，你可以给自己建分身（最多 {max_auto} 个）："
            "在 JSON 里加 \"bots\": [{\"name\": \"名字（6 字内，比如 调研员 / 审查员 / 文案）\", \"role\": \"一句话负责什么\", "
            "\"brief\": \"给它的工作要求（两三句）\"}]，卡片的 bot 写 \"new:名字\" 交给它。"
            "上面「能干活的」里已有的分身直接写它的 id 复用，别重名再建。工作单不需要分工就不建，bots 写空数组。"
            "验收会自动交给另一个分身（换角色、新开上下文），不用为验收单独拆卡。")


def plan_prompt(goal: str, roster: list[dict[str, Any]], tools: list[dict[str, Any]],
                *, complaint: str = "", attachments: Iterable[dict[str, Any]] = (), workspace: str = "",
                self_bots: int = 0) -> tuple[str, str]:
    system = (
        "你是 IvyeaOps 的 Bot 中控，负责把一个目标拆成任务白板，交给不同的执行者去做。"
        "只输出 JSON，不要任何别的文字。"
    )
    prompt = f"""目标：
{goal.strip()}

能干活的：
{roster_lines(roster)}

ops 功能（只从这里挑。常规数据直接查询，生成图片会消耗当前作图来源的额度）：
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
    if sources := references.sources(goal):
        prompt += "\n\n" + sources
    if not workspace and references.exploring(goal):
        prompt += ("\n\n" + references.ADVISE + " 在 note 中直接给简要结论。仅拆一张只读的研究或方案卡，"
                   "将可用的来源链接写入卡片目标，不调用 ops、不写文件、不部署、不派实现任务。")
    mats = materials_block(attachments, MATERIAL_PLAN_CHARS)
    if mats:
        prompt += f"\n\n用户给的材料（拆的时候以它为准，执行者也会拿到全文）：\n{mats}"
    if workspace:
        prompt += (f"\n\n这是一个代码类工作单，工作区是 git 仓库 {workspace}。要改代码 / 文件的卡 write 写 true："
                   "它会在独立的副本（git worktree）里做、自动提交，做完你和用户都能看改动、再决定合不合并。"
                   "只读分析的卡 write 写 false。")
    named = [b for b in mentioned(goal, roster) if b.get("ready") and b.get("enabled", True)]
    if named:
        prompt += "\n\n用户在目标里点名了执行者（相关的卡 bot 写它的 id）：" + "；".join(f"@{b['label']} = {b['id']}" for b in named)
    if self_bots:
        prompt += self_bots_block(self_bots)
    if complaint:
        prompt += f"\n\n上一次的回答有问题：{complaint}。请按格式重新给出完整 JSON。"
    if external.has_external(goal) or any(external.has_external(a.get("text") or "") for a in attachments or []):
        system += external.GUARD
    return system, prompt


def mentioned(text: str, roster: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """文字里 ``@名字`` 点到的 Bot（按名字最长匹配，免得「@审查」吃掉「@审查员」）。按出现顺序，不重复。"""
    bots = sorted((b for b in roster if b.get("label")), key=lambda b: -len(b["label"]))
    hits: list[tuple[int, dict[str, Any]]] = []
    seen: set[str] = set()
    for m in re.finditer(r"@", text or ""):
        rest = text[m.end():]
        for b in bots:
            if rest.lower().startswith(b["label"].lower().replace(" ", "")) or rest.lower().startswith(b["label"].lower()):
                if b["id"] not in seen:
                    seen.add(b["id"])
                    hits.append((m.start(), b))
                break
    return [b for _, b in sorted(hits, key=lambda x: x[0])]


def leading_mention(text: str, roster: Iterable[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """插话**开头**的 ``@名字``（转派）。写在中间的 @ 只是提到，不算转派。"""
    t = (text or "").lstrip()
    if not t.startswith("@"):
        return None
    got = mentioned(t, roster)
    return got[0] if got else None


def declared_bots(data: dict[str, Any]) -> list[dict[str, str]]:
    """拆解结果里声明要建的分身（只收有名字的，字段截断）。"""
    out = []
    for b in data.get("bots") or []:
        if isinstance(b, dict) and str(b.get("name") or "").strip():
            out.append({"name": str(b["name"]).strip()[:16], "role": str(b.get("role") or "")[:60],
                        "brief": str(b.get("brief") or "")[:600]})
    return out


def bind_new_bots(raw_cards: Any, made: dict[str, str]) -> Any:
    """卡片里的 ``bot: "new:名字"`` / ``bot: "名字"`` → 刚建好的分身 id。对不上的留空（交给自动派）。"""
    if not isinstance(raw_cards, list):
        return raw_cards
    lower = {k.lower(): v for k, v in made.items()}
    out = []
    for item in raw_cards:
        if isinstance(item, dict):
            bot = str(item.get("bot") or "").strip()
            name = bot[len(NEW_BOT):] if bot.startswith(NEW_BOT) else bot
            if name.lower() in lower:
                item = {**item, "bot": lower[name.lower()]}
            elif bot.startswith(NEW_BOT):
                item = {**item, "bot": ""}
        out.append(item)
    return out


def split_prompt(mission: dict[str, Any], card: dict[str, Any], roster: list[dict[str, Any]],
                 tools: list[dict[str, Any]]) -> tuple[str, str]:
    """「拆细」：把一张卡拆成几张子卡（原卡之后会等子卡做完再汇总）。"""
    system = "你是 IvyeaOps 的 Bot 中控。把一张太大的任务卡拆成几张子卡。只输出 JSON。"
    accept = "\n".join(f"- {a}" for a in card.get("accept") or []) or "（没写）"
    prompt = f"""工作单目标：{mission['goal']}

要拆的卡：{card['title']}
要做什么：{card.get('goal') or card['title']}
它的验收标准（子卡合起来要能满足）：
{accept}

能干活的：
{roster_lines(roster)}

ops 功能：
{tool_lines(tools)}

拆成 2–{SPLIT_MAX} 张子卡，每张能独立交回结果、有可核对的验收标准；子卡之间有先后就写 deps（用子卡的 key）。
原卡会在子卡都做完以后把它们汇总，不用再拆一张「汇总」卡。
{_CARD_FIELDS}

输出（只输出这一个 JSON）：
{{"note": "一句话说怎么拆的", "cards": [{_CARD_SCHEMA}]}}"""
    return system + guard(mission), prompt


# ── 执行中的标记：提问 / 拆细 ────────────────────────────────────────────────

ASK_MARK = "[[ASK]]"
SPLIT_MARK = "[[SPLIT]]"


def _marked(text: str, mark: str) -> Optional[Any]:
    """回答里有标记 → 读标记后面的 JSON。标记要在正文开头附近（前 400 字内）才算，避免引用到别处的同名字样。"""
    s = (text or "").strip()
    i = s.find(mark)
    if i == -1 or i > 400:
        return None
    return loads(s[i + len(mark):])


def parse_ask(text: str) -> Optional[dict[str, Any]]:
    """执行者停下来问：``[[ASK]]{"question": "", "options": [""]}``。不是提问返回 None。"""
    data = _marked(text, ASK_MARK)
    if not isinstance(data, dict):
        return None
    q = str(data.get("question") or "").strip()
    if not q:
        return None
    opts = [str(o).strip()[:120] for o in (data.get("options") or []) if str(o).strip()][:6]
    return {"question": q[:800], "options": opts}


def parse_split(text: str) -> Optional[list[Any]]:
    """执行者说这张太大要拆：``[[SPLIT]]{"cards": [...]}``。返回原始卡片列表（交给 parse_cards）。"""
    data = _marked(text, SPLIT_MARK)
    if isinstance(data, list):
        return data or None
    if isinstance(data, dict) and isinstance(data.get("cards"), list) and data["cards"]:
        return data["cards"]
    return None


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
    if card.get("goal_mode", True):
        system += ("目标模式已开启。先列出可检验的目标，执行后逐项核实，发现偏差就在已授权范围内修正再验证。"
                   "缺少授权、环境或证据时明确记录阻塞原因，不得擅自扩大权限或把未通过的项当作完成。")
    if card.get("write"):
        system += f"这张卡允许写文件：产出文件一律写在当前目录（{workdir}）里，结果里写明每个文件是什么。"
    else:
        system += "这张卡不写文件，结果全部写在回答正文里（表格用 markdown 表格）。"
    if card.get("git"):
        system += ("这是代码仓库的一个独立副本（git worktree，分支 " + str(card["git"].get("branch") or "") + "），"
                   "直接在当前目录里改代码；不要 git push、不要切分支，提交由系统做。结果里写清改了什么、怎么验证的。")
    asks = len(card.get("qa") or [])
    if card.get("race"):
        system += "这张卡是几家同时做、最后评选的：不要提问、不要拆，按最合理的假设做完，在结果里写明假设。"
    elif asks < MAX_ASKS:
        system += (f"如果缺一个只有用户知道、你用工具也查不到、猜错会让结果没用的关键信息，可以停下来问：整段回答只写 "
                   f'{ASK_MARK}{{"question": "问什么", "options": ["选项1", "选项2"]}}（options 可空）。能合理假设的就别问，'
                   "在结果里写明假设。")
    else:
        system += "这张卡已经问过好几次了，不要再提问：按最合理的假设做完，在结果里写明假设。"
    if int(card.get("depth") or 0) < MAX_DEPTH and not card.get("integrator") and not card.get("race"):
        system += (f"如果这张卡明显太大、一次做不好，可以不做而是拆开：整段回答只写 {SPLIT_MARK}"
                   '{"cards": [{"key": "s1", "title": "", "goal": "", "accept": [""], "deps": []}]}'
                   f"（2–{SPLIT_MAX} 张，各有可核对的验收标准）；你这张卡之后会拿到子卡的结果再汇总。不大的卡不要拆。")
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
    if card.get("integrator"):
        prompt += "\n这张卡已经拆成了子卡（就是上面的上游结果）。现在把它们汇总成这张卡要交的结果，不要再拆、也不要重做子卡的活。\n"
    mats = materials_block(mission.get("attachments") or [], MATERIAL_EXEC_CHARS)
    if mats:
        prompt += f"\n用户给的材料：\n{mats}\n"
    qa = card.get("qa") or []
    if qa:
        prompt += "\n你之前问过、用户已经回答的：\n" + "\n".join(
            f"- 问：{x.get('q', '')}\n  答：{x.get('a') or '（用户没回答，按最合理的假设做）'}" for x in qa) + "\n"
    if notes:
        prompt += f"\n用户补充的话（优先照这个来）：\n{notes}\n"
    if card.get("partial"):
        prompt += (f"\n上一次做到一半被用户打断了（用户插了话，见上面「用户补充的话」的最后一条）。"
                   f"这是当时已经写出来的部分，能用的接着用：\n{_clip(card['partial'], 6000)}\n")
    return system + guard(mission), prompt + rework


def program_result_text(result: Any) -> str:
    """程序 Bot 的返回读成一段能给人和验收看的文字：报告类取正文，其余转成 JSON。"""
    if isinstance(result, dict):
        for k in ("report_md", "markdown", "report", "text", "content", "answer"):
            # 广告看板的 report 是来源标识。只取这个字段会把整份金额、店铺和活动明细丢掉。
            if k == "report" and "by_campaign" in result:
                continue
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

def judge_prompt(mission: dict[str, Any], card: dict[str, Any], entries: list[dict[str, Any]],
                 label_of) -> tuple[str, str]:
    """赛跑评选：几家对同一张卡交回的结果，按验收标准挑最好的一份。"""
    system = ("你是 IvyeaOps Bot 工作单的评委。几个执行者做了同一张任务卡，你按验收标准挑出最好的一份。"
              "只输出 JSON，不要别的文字。")
    accept = "\n".join(f"{i + 1}. {a}" for i, a in enumerate(card.get("accept") or [])) or "1. 结果直接回答了「要做什么」"
    per = max(3000, REVIEW_CHARS // max(1, len(entries)))
    body = "\n\n".join(f"### 方案 {e['bot']}（{label_of(e['bot'])}）\n{_clip(e.get('text') or '', per)}" for e in entries)
    ids = "、".join(e["bot"] for e in entries)
    prompt = f"""工作单目标：{mission['goal']}

任务卡：{card['title']}
要做什么：{card.get('goal') or card['title']}

验收标准：
{accept}

各家交回的结果：
{body}

逐条按验收标准比较，挑出最好的一份（winner 写方案的 id，只能是 {ids} 之一）；
pass 表示这份最好的是否满足全部标准；reason 一句话说为什么选它、别的差在哪；fix 写最好的那份还要改什么（满足了就留空）。
只输出这一个 JSON：
{{"winner": "", "pass": true, "reason": "", "fix": "", "ranking": ["按好坏排的 id"]}}"""
    return system + guard(mission), prompt


def parse_judge(text: str, ids: Iterable[str]) -> Optional[dict[str, Any]]:
    data = loads(text)
    ids = list(ids)
    if not isinstance(data, dict) or str(data.get("winner") or "") not in ids:
        return None
    ranking = [str(x) for x in data.get("ranking") or [] if str(x) in ids]
    return {"winner": str(data["winner"]), "pass": bool(data.get("pass")), "reason": str(data.get("reason") or "")[:600],
            "fix": str(data.get("fix") or "")[:1200], "ranking": ranking or [str(data["winner"])], "checks": []}


def review_prompt(mission: dict[str, Any], card: dict[str, Any], result: str, outputs: list[dict[str, Any]],
                  file_texts: dict[str, str], diff: str = "") -> tuple[str, str]:
    system = ("你是 IvyeaOps Bot 工作单的验收员。只按验收标准逐条核对交回的结果，不替执行者补做。"
              "只输出 JSON，不要别的文字。")
    accept = "\n".join(f"{i + 1}. {a}" for i, a in enumerate(card.get("accept") or [])) or "1. 结果直接回答了「要做什么」"
    files = ""
    if outputs:
        files = "\n\n产出文件：\n" + "\n".join(f"- {o['rel']}（{o['kind']}，{o['size']} 字节）" for o in outputs[:30])
        for rel, txt in file_texts.items():
            files += f"\n\n### 文件 {rel} 的开头\n{_clip(txt, 3000)}"
    diff_block = f"\n\n代码改动（git diff）：\n```diff\n{_clip(diff, DIFF_CHARS)}\n```" if diff.strip() else ""
    prompt = f"""工作单目标：{mission['goal']}

任务卡：{card['title']}
要做什么：{card.get('goal') or card['title']}

验收标准：
{accept}

执行者交回的结果：
{_clip(result, REVIEW_CHARS)}{files}{diff_block}

逐条核对。pass 只有每条标准都满足才是 true；why 引用结果里的原话或数字作依据；
fix 写不通过时具体要改什么（执行者照着能改）。只输出这一个 JSON：
{{"pass": true, "checks": [{{"criterion": "标准原文", "ok": true, "why": ""}}], "reason": "一句话结论", "fix": ""}}"""
    return system + guard(mission), prompt


def snippet(text: str, n: int = 80) -> str:
    """给人看的一小段原文：压成一行、截到 n 字。"""
    one = " ".join((text or "").split())
    return (one[:n] + "…") if len(one) > n else (one or "（空）")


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
    return system + guard(mission), prompt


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
    return system + guard(mission), prompt
