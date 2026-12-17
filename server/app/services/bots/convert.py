"""工作台和别处之间的互转（ADR-0084）：

* 工作单 / 卡片结果 → **存进知识库**（IvyeaAgent 的用户卡，下次智能体检索得到）；
* 任务台的一段对话 → **存成 Bot**：让智能体从对话里提炼名字 / 角色 / 工作要求 / 几条要记住的，给你看过、改过再建；
* （任务台的对话 → 工作单、卡片 → 任务台继续聊，是前端带着内容跳转，后端只认 ``requested_by`` 的 console 来源。）

拼文字、读回答都是纯函数。
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Optional

from app.services.bots import prompts
from app.services.bots.model import card_by_id

KNOWLEDGE_CATEGORY = "bot"
TRANSCRIPT_CHARS = 16000


class ConvertError(ValueError):
    """给人看的一句话。"""


# ── 存进知识库 ───────────────────────────────────────────────────────────────

def knowledge_doc(m: dict[str, Any], cid: str = "") -> tuple[str, str]:
    """(标题, markdown)。给卡片就存那张卡的结果，否则存整个工作单的汇报。纯函数。"""
    if cid:
        c = card_by_id(m, cid)
        if c is None:
            raise ConvertError("没有这张卡")
        if not (c.get("summary") or "").strip():
            raise ConvertError("这张卡还没有结果")
        title = f"{c['title']}（{m['title']}）"
        body = [f"# {c['title']}", "", f"> 来自 Bot 工作单「{m['title']}」（{m['id']}）", "",
                "## 要做什么", c.get("goal") or c["title"], "", "## 结果", c["summary"].strip()]
        if c.get("accept"):
            body += ["", "## 验收标准", *[f"- {a}" for a in c["accept"]]]
        return title[:120], "\n".join(body)
    rep = ((m.get("report") or {}).get("text") or "").strip()
    if not rep:
        raise ConvertError("这个工作单还没有汇报（做完了才有）")
    return m["title"][:120], f"# {m['title']}\n\n> Bot 工作单 {m['id']}\n\n## 目标\n{m['goal']}\n\n{rep}"


def _filename(title: str) -> str:
    safe = re.sub(r"[\\/:*?\"<>|\s]+", "-", title).strip("-")[:60] or "bot"
    return f"{safe}.md"


async def save_to_knowledge(m: dict[str, Any], cid: str = "") -> dict[str, Any]:
    from app.services import brain_front
    title, text = knowledge_doc(m, cid)
    try:
        r = await asyncio.to_thread(brain_front.upload_knowledge, _filename(title), text.encode("utf-8"),
                                    KNOWLEDGE_CATEGORY, title, True)
    except Exception as exc:  # noqa: BLE001 —— 知识库那边的原话给人看
        raise ConvertError(f"没存进去：{getattr(exc, 'detail', exc)}") from exc
    return {"ok": True, "title": title, "result": r if isinstance(r, dict) else {}}


# ── 对话存成 Bot ─────────────────────────────────────────────────────────────

def distill_prompt(transcript: str) -> tuple[str, str]:
    system = "你帮用户把一段和智能体的对话，提炼成一个以后能反复派活的 Bot（分身）。只输出 JSON。"
    text = transcript.strip()
    if len(text) > TRANSCRIPT_CHARS:
        text = "…（前面略）\n" + text[-TRANSCRIPT_CHARS:]
    prompt = f"""对话：
{text}

从这段对话里看出：这个人反复要它做的是什么活、对结果有什么要求（格式、口径、禁忌）、有哪些事实以后也用得上。

输出（只输出这个 JSON）：
{{"name": "6 字内的名字（比如 补货员 / 广告复盘）", "role": "一句话：负责什么", "brief": "给它的工作要求，三五句，写成「你负责…；先…再…；不要…」", "memory": ["以后也该记住的事实或偏好，每条一句，最多 5 条"]}}"""
    return system, prompt


def parse_distill(text: str) -> Optional[dict[str, Any]]:
    raw = prompts.loads(text)
    if not isinstance(raw, dict) or not str(raw.get("name") or "").strip():
        return None
    mem = [str(x).strip()[:300] for x in raw.get("memory") or [] if str(x).strip()][:5]
    return {"name": str(raw["name"]).strip()[:12], "role": str(raw.get("role") or "").strip()[:120],
            "brief": str(raw.get("brief") or "").strip()[:1200], "memory": mem}


async def distill(transcript: str, bot: str = "") -> dict[str, Any]:
    """对话 → Bot 草稿（不建，给人看）。``bot`` = 让谁来提炼（默认主智能体）。"""
    from app.services.bots import roster, runner, scheduler
    if len((transcript or "").strip()) < 40:
        raise ConvertError("对话太短，看不出要它做什么")
    rs = await asyncio.to_thread(roster.build)
    who = bot if any(b["id"] == bot and b.get("ready") for b in rs) else scheduler._primary_ready(rs)
    if not who:
        raise ConvertError("没有能用的智能体来提炼")
    system, prompt = distill_prompt(transcript)
    text = await runner.generate(who, system, prompt)
    got = parse_distill(text)
    if got is None:
        text = await runner.generate(who, system, prompt + "\n\n上一次的回答不是合法 JSON，请只输出 JSON。")
        got = parse_distill(text)
    if got is None:
        raise ConvertError("提炼的回答读不出来，再试一次或者自己填")
    return {"draft": got, "by": who}
