"""群聊讨论：几个 Bot 就一个问题轮流发言几轮，主持人收束成结论 + 一个能直接开工的目标（学 Antumi 的群聊，ADR-0084）。

用来做「开工前先吵一架」：选品值不值得做、广告该砍还是该加、方案 A 还是 B。只写字、不调工具、不改东西；
结论可以一键变工作单（讨论纪要作为材料带进去）。

* 2–:data:`MAX_BOTS` 个 Bot，1–:data:`MAX_ROUNDS` 轮；每轮按顺序发言（后说的看得到前面说的）；
* 预算：发言次数 = 人数 × 轮数 + 1（主持人总结），开始前就告诉你；中途可以停；
* 每人带着自己的分身说明和记忆（:mod:`memory`）；
* 存 ``data_dir/bots/discuss/<人的键>/<id>.json``。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from pathlib import Path
from typing import Any, Optional

from app.services.bots import memory, prompts
from app.services.bots.model import now

logger = logging.getLogger("ivyea.services.bots.discuss")

MAX_BOTS = 5
MAX_ROUNDS = 3
TURN_CHARS = 1500
KEEP = 30
_REVIEW = ("逐项回应题目。引用原始来源和字段，前文意见不可当证据。重要数字须独立复算并列算式、单位和未计项。"
           "广告前贡献率按（售价−采购−头程−佣金−履约费）÷售价，已合并的费用不重复扣，不能改称毛利率。"
           "缺证据的卖点不得写成事实，未知项说清缺什么。")
_tasks: dict[str, asyncio.Task] = {}


class DiscussError(ValueError):
    """给人看的一句话。"""


def _dir(principal: dict[str, Any]) -> Path:
    from app.core.config import settings
    return Path(settings.data_dir) / "bots" / "discuss" / memory.owner_key(principal)


def _save(principal: dict[str, Any], d: dict[str, Any]) -> None:
    p = _dir(principal) / f"{d['id']}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def load(principal: dict[str, Any], did: str) -> Optional[dict[str, Any]]:
    if not did.isalnum():
        return None
    try:
        return json.loads((_dir(principal) / f"{did}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def list_for(principal: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for p in sorted(_dir(principal).glob("*.json"), key=lambda x: -x.stat().st_mtime)[:KEEP]:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows.append({k: d.get(k) for k in ("id", "topic", "status", "bots", "rounds", "created_at", "mission", "error")})
    return rows


# ── 纯函数 ───────────────────────────────────────────────────────────────────

def calls_needed(n_bots: int, rounds: int) -> int:
    return n_bots * rounds + 1


def transcript(entries: list[dict[str, Any]], label_of, limit: int = 9000) -> str:
    """前面的发言（新的优先保留）。"""
    lines: list[str] = []
    used = 0
    for e in reversed(entries):
        if e.get("error"):
            continue
        line = f"【第 {e['round']} 轮 · {label_of(e['bot'])}】\n{e['text']}"
        if used + len(line) > limit:
            break
        lines.append(line)
        used += len(line)
    return "\n\n".join(reversed(lines))


def turn_prompt(topic: str, me: str, others: list[str], rnd: int, rounds: int, before: str) -> tuple[str, str]:
    system = (f"你是「{me}」，在和 {'、'.join(others)} 一起讨论一个问题，最后会有主持人收束。"
              "说你自己的判断和依据，别客套、别复述别人；同意就说同意并补充，不同意就直说哪里不同意、为什么。"
              f"每次发言不超过 {TURN_CHARS // 3} 字左右，只写正文。")
    system += _REVIEW
    if rnd == rounds:
        system += "这是最后一轮：给出你的最终立场。"
    prompt = f"问题：\n{topic}\n\n"
    prompt += (f"前面的发言：\n{before}\n\n现在轮到你（第 {rnd} / {rounds} 轮）。" if before
               else f"你第一个发言（第 1 / {rounds} 轮）。")
    return system, prompt


def summary_prompt(topic: str, before: str) -> tuple[str, str]:
    system = ("你是这场讨论的主持人：收束大家的发言，不加自己的新观点。只输出 JSON。"
              + _REVIEW + "逐项核对原题，分歧中列明漏答和无法复算的项，关键事实未核清时目标只写核实任务。")
    prompt = f"""问题：
{topic}

讨论记录：
{before}

输出（只输出这个 JSON）：
{{"conclusion": "结论（大家基本同意的，三五句）", "disagreements": ["还有分歧的点，每条一句"], "goal": "如果要开工，交给 Bot 工作单的目标（一段话，写清交回什么）；不该开工就写空字符串"}}"""
    return system, prompt


def parse_summary(text: str) -> Optional[dict[str, Any]]:
    raw = prompts.loads(text)
    if not isinstance(raw, dict):
        return None
    conclusion, dis, goal = raw.get("conclusion"), raw.get("disagreements"), raw.get("goal")
    if not isinstance(conclusion, str) or not conclusion.strip() or not isinstance(goal, str):
        return None
    if not isinstance(dis, list) or not all(isinstance(item, str) for item in dis):
        return None
    return {"conclusion": conclusion.strip()[:2000], "disagreements": [x.strip()[:300] for x in dis if x.strip()][:8],
            "goal": goal.strip()[:3000]}


def minutes(d: dict[str, Any], label_of) -> str:
    """讨论纪要（变工作单时当材料带进去）。"""
    s = d.get("summary") or {}
    out = [f"# 讨论：{d['topic']}", "", "## 结论", s.get("conclusion") or "（没有收束）"]
    if s.get("disagreements"):
        out += ["", "## 还有分歧", *[f"- {x}" for x in s["disagreements"]]]
    out += ["", "## 发言记录"]
    for e in d.get("entries") or []:
        if not e.get("error"):
            out += [f"### 第 {e['round']} 轮 · {label_of(e['bot'])}", e["text"], ""]
    return "\n".join(out)


# ── 跑 ───────────────────────────────────────────────────────────────────────

def start(principal: dict[str, Any], topic: str, bots: list[str], rounds: int, host: str,
          roster: list[dict[str, Any]]) -> dict[str, Any]:
    from app.services.bots import state
    topic = (topic or "").strip()
    if len(topic) < 6:
        raise DiscussError("把要讨论的问题写具体一点")
    ready = {b["id"] for b in roster if b.get("kind") == "agent" and b.get("ready") and b.get("enabled", True)}
    bots = list(dict.fromkeys(b for b in bots if b))
    if not 2 <= len(bots) <= MAX_BOTS:
        raise DiscussError(f"选 2 到 {MAX_BOTS} 个 Bot")
    bad = [b for b in bots if b not in ready]
    if bad:
        raise DiscussError("这几个现在用不了：" + "、".join(bad))
    rounds = max(1, min(MAX_ROUNDS, int(rounds or 2)))
    host = host if host in ready else bots[0]
    d = {"id": "d" + uuid.uuid4().hex[:10], "topic": topic[:3000], "bots": bots, "rounds": rounds, "host": host,
         "status": "running", "entries": [], "summary": None, "error": "", "mission": "", "created_at": now(),
         "calls": calls_needed(len(bots), rounds), "done_calls": 0}
    _save(principal, d)
    _tasks[d["id"]] = state.spawn(_run(principal, d["id"]))
    return d


async def _run(principal: dict[str, Any], did: str) -> None:
    from app.services.bots import runner
    d = load(principal, did)
    if d is None:
        return
    label = runner.label
    names = {b: label(b) for b in d["bots"]}
    try:
        for rnd in range(1, d["rounds"] + 1):
            for b in d["bots"]:
                before = transcript(d["entries"], lambda x: names.get(x, x))
                system, prompt = turn_prompt(d["topic"], names[b], [names[o] for o in d["bots"] if o != b], rnd,
                                             d["rounds"], before)
                system += memory.block(memory.items(principal, b))
                entry = {"round": rnd, "bot": b, "text": "", "error": "", "at": now()}
                try:
                    entry["text"] = (await runner.generate(b, system, prompt)).strip()[:TURN_CHARS]
                    if not entry["text"]:
                        entry["error"] = "没有返回发言"
                except Exception as exc:  # noqa: BLE001 —— 一个人没答上：记下来，别人接着说
                    entry["error"] = str(exc)[:300]
                d["entries"].append(entry)
                d["done_calls"] += 1
                _save(principal, d)
        system, prompt = summary_prompt(d["topic"], transcript(d["entries"], lambda x: names.get(x, x), 14000))
        text = await runner.generate(d["host"], system, prompt)
        d["done_calls"] += 1
        summary = parse_summary(text)
        d["summary"] = summary or {"conclusion": text.strip()[:2000], "disagreements": [], "goal": ""}
        if all(e["error"] for e in d["entries"]):
            d["status"], d["error"] = "failed", "所有人都没答上来（看每条的原因）"
        elif summary is None:
            d["status"], d["error"] = "failed", "主持人的结论、分歧或目标格式不完整，暂不能转工作单"
        else:
            d["status"] = "done"
    except asyncio.CancelledError:
        d["status"] = "cancelled"
        _save(principal, d)
        raise
    except Exception as exc:  # noqa: BLE001
        d["status"] = "failed"
        d["error"] = f"主持人没收束成：{str(exc)[:300]}"
    finally:
        _tasks.pop(did, None)
    _save(principal, d)


def cancel(principal: dict[str, Any], did: str) -> dict[str, Any]:
    d = load(principal, did)
    if d is None:
        raise DiscussError("没有这场讨论")
    t = _tasks.get(did)
    if t is None or d["status"] != "running":
        raise DiscussError("它没在进行")
    t.cancel()
    d["status"] = "cancelled"
    _save(principal, d)
    return d


def delete(principal: dict[str, Any], did: str) -> None:
    d = load(principal, did)
    if d is None:
        raise DiscussError("没有这场讨论")
    if did in _tasks:
        _tasks[did].cancel()
    (_dir(principal) / f"{did}.json").unlink(missing_ok=True)


async def to_mission(principal: dict[str, Any], did: str, goal: str = "") -> dict[str, Any]:
    """结论 → 工作单。目标默认用主持人写的那段；讨论纪要作为材料带进去。"""
    from app.services.bots import runner, service
    d = load(principal, did)
    if d is None:
        raise DiscussError("没有这场讨论")
    if d["status"] != "done":
        raise DiscussError("讨论还没收束")
    if d.get("mission"):
        raise DiscussError("已经做成工作单了")
    goal = (goal or (d.get("summary") or {}).get("goal") or "").strip()
    if not goal:
        raise DiscussError("主持人觉得不用开工；要开工就自己写一句目标")
    m = await service.create(goal, principal, attachments=[{"kind": "doc", "name": "讨论纪要.md",
                                                            "text": minutes(d, runner.label)}])
    d["mission"] = m["id"]
    _save(principal, d)
    return m
