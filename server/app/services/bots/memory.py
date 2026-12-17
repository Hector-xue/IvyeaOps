"""Bot 的长期记忆（学 Orca 的 Bot memory、Antumi 的「记忆」，ADR-0084）。

以前每张卡都是一次性的：同一个 Bot 第二天就不记得昨天学到的店铺规矩、你的偏好、踩过的坑。现在：

* 执行卡片 / 在「家」会话里聊天时，系统提示带上「你之前记下的」（最新的在前，限长）；
* 它学到下次也该记住的事，在回答末尾写 ``<<<MEMORY … >>>``（每次最多 :data:`PER_RUN` 条），这里解析、入库、
  从正文里剥掉；
* 用户在名册里能看、加、删、清空、整理（去重 + 留最新的 :data:`MAX_ITEMS` 条）。

**按人分**：名册是整机共用的，记忆里会有店铺和偏好 —— A 的工作单学到的不该带进 B 的工作单。
存 ``data_dir/bots/memory/<人的键>/<bot>.json``。解析、整理、拼提示词都是纯函数。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Iterable, Optional

from app.services.bots.model import now

MAX_ITEMS = 40
MAX_TEXT = 300
PER_RUN = 3
#: 拼进提示词最多多少字（新的在前，放不下的旧的不带）
PROMPT_CHARS = 2400

RULE = ("\n\n【记忆】如果这次学到了**下次做别的事也用得上**的东西（这个人的偏好、这家店的规矩、踩过的坑、"
        "哪个数据源靠谱），在回答的最后另起一段，照这个格式写，最多 3 条、一条一句：\n"
        "<<<MEMORY\n- ……\n>>>\n这次任务本身的结果不要记；没有值得记的就别写这一段。")

_BLOCK = re.compile(r"<<<MEMORY\s*\n?(.*?)\n?\s*>>>", re.S)
_lock = threading.Lock()


def _who(principal: dict[str, Any]) -> str:
    return str(principal.get("email") or principal.get("id") or "")


def owner_key(principal: dict[str, Any]) -> str:
    return hashlib.sha1(("bot-memory:" + _who(principal)).encode("utf-8")).hexdigest()[:12]


def safe_bot(bot: str) -> str:
    b = re.sub(r"[^A-Za-z0-9_.-]", "_", str(bot or ""))[:64]
    if not b or b in (".", ".."):
        raise ValueError("不认识的 Bot")
    return b


def _path(principal: dict[str, Any], bot: str) -> Path:
    from app.core.config import settings
    return Path(settings.data_dir) / "bots" / "memory" / owner_key(principal) / (safe_bot(bot) + ".json")


# ── 纯函数 ───────────────────────────────────────────────────────────────────

def _norm(text: str) -> str:
    return re.sub(r"[\s，。、,.;；:：!！?？\"'“”‘’（）()\-—·]+", "", str(text or "")).lower()


def clean(text: str) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip().lstrip("-*•·").strip()
    return t[:MAX_TEXT]


def parse(text: str) -> tuple[str, list[str]]:
    """回答 → (剥掉记忆段的正文, 要记的几条)。没有记忆段原样返回。"""
    found: list[str] = []
    for m in _BLOCK.finditer(text or ""):
        for line in m.group(1).splitlines():
            c = clean(line)
            if c and len(c) >= 4:
                found.append(c)
    body = _BLOCK.sub("", text or "").rstrip()
    return body, list(dict.fromkeys(found))[:PER_RUN]


def tidy_items(items: Iterable[dict[str, Any]], keep: int = MAX_ITEMS) -> list[dict[str, Any]]:
    """去重（忽略标点空白；一条被另一条完整包含的留长的那条）+ 只留最新的 ``keep`` 条。顺序：旧 → 新。"""
    rows = sorted((dict(x) for x in items if clean(x.get("text", ""))), key=lambda x: float(x.get("at") or 0))
    out: list[dict[str, Any]] = []
    for r in reversed(rows):                       # 从新到旧挑：同一件事留最新那次的说法
        n = _norm(r["text"])
        if not n:
            continue
        if any(n == _norm(o["text"]) or n in _norm(o["text"]) for o in out):
            continue
        out = [o for o in out if _norm(o["text"]) not in n]
        out.append(r)
    return list(reversed(out[:keep]))


def block(items: Iterable[dict[str, Any]], limit: int = PROMPT_CHARS) -> str:
    """拼进提示词的那一段。没有记忆返回空串。"""
    lines: list[str] = []
    used = 0
    for it in sorted(items, key=lambda x: float(x.get("at") or 0), reverse=True):
        line = "- " + clean(it.get("text", ""))
        if used + len(line) > limit:
            break
        lines.append(line)
        used += len(line) + 1
    if not lines:
        return ""
    return "\n\n【你之前记下的（关于这个人和他的店，新的在前；和眼前的要求冲突时以眼前的为准）】\n" + "\n".join(lines)


# ── 存取 ─────────────────────────────────────────────────────────────────────

def items(principal: dict[str, Any], bot: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(_path(principal, bot).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = data.get("items") if isinstance(data, dict) else None
    return [x for x in rows if isinstance(x, dict) and x.get("text")] if isinstance(rows, list) else []


def _save(principal: dict[str, Any], bot: str, rows: list[dict[str, Any]]) -> None:
    p = _path(principal, bot)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"items": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def add(principal: dict[str, Any], bot: str, texts: Iterable[str], source: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    """记下几条（重复的不记）。超过上限自动整理。返回真记下的那几条。"""
    new = [clean(t) for t in texts if clean(t)]
    if not new:
        return []
    with _lock:
        rows = items(principal, bot)
        have = {_norm(r["text"]) for r in rows}
        made = []
        for t in new:
            if _norm(t) in have:
                continue
            have.add(_norm(t))
            r = {"id": "k" + uuid.uuid4().hex[:8], "text": t, "at": now(), "source": dict(source or {"kind": "manual"})}
            rows.append(r)
            made.append(r)
        if len(rows) > MAX_ITEMS:
            rows = tidy_items(rows)
        _save(principal, bot, rows)
    return made


def remove(principal: dict[str, Any], bot: str, item_id: str) -> bool:
    with _lock:
        rows = items(principal, bot)
        left = [r for r in rows if r.get("id") != item_id]
        if len(left) == len(rows):
            return False
        _save(principal, bot, left)
        return True


def clear(principal: dict[str, Any], bot: str) -> int:
    with _lock:
        n = len(items(principal, bot))
        _path(principal, bot).unlink(missing_ok=True)
        return n


def tidy(principal: dict[str, Any], bot: str) -> tuple[int, int]:
    with _lock:
        rows = items(principal, bot)
        out = tidy_items(rows)
        _save(principal, bot, out)
        return len(rows), len(out)


def counts(principal: dict[str, Any], bots: Iterable[str]) -> dict[str, int]:
    return {b: len(items(principal, b)) for b in bots}


def for_prompt(principal: dict[str, Any], bot: str) -> str:
    """执行 / 家会话系统提示要补的两段：记下的 + 怎么记。"""
    return block(items(principal, bot)) + RULE


def absorb(principal: dict[str, Any], bot: str, text: str, source: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """回答里有记忆段：记下、剥掉。返回 (正文, 记下的)。"""
    body, found = parse(text)
    return body, (add(principal, bot, found, source) if found else [])
