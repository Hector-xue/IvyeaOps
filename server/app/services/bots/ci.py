"""盯 PR 检查：Bot 开的 PR，CI 没过就把失败日志带回卡片，点「让它修」在同一个分支上改好再推（学 Orca 的 CI 回路，ADR-0084）。

* 开 PR 时卡片上记 ``git.ci = {state: pending, since}``；一个巡检（:func:`loop`，每 :data:`TICK_S` 秒）
  用 ``gh pr checks`` 看结果：
  - 全过 → ``passed``；有没过的 → ``failed``，``gh run view --log-failed`` 取失败日志（截断）存在卡片上，
    卡片进「需要你 · PR 检查没过」，发通知；一直没有检查 / 超过 :data:`GIVE_UP_S` → 不盯了；
* 「让它修」（:func:`fix`）：日志当补充说明交给它，卡片放回待执行（同一个 worktree、同一个分支），工作单重新打开；
  做完验收通过后巡检把新提交推上去（``fixing`` → ``pending``），接着盯；
* 只读 gh 命令 + 推自己开的那个分支；不合并、不改别的分支。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Optional

from app.services.bots import gitwork, state, store
from app.services.bots.model import card_by_id, now

logger = logging.getLogger("ivyea.services.bots.ci")

TICK_S = 120.0
GIVE_UP_S = 6 * 3600
NO_CHECKS_S = 30 * 60
LOG_CHARS = 6000
WATCHING = ("pending", "fixing")

_RUN = re.compile(r"/actions/runs/(\d+)")


class CiError(ValueError):
    """给人看的一句话。"""


def initial() -> dict[str, Any]:
    return {"state": "pending", "since": now(), "checked": None, "failed": [], "log": "", "pushed": ""}


def verdict(checks: list[dict[str, Any]]) -> str:
    """``gh pr checks --json name,bucket,link`` → pending / passed / failed / none。纯函数。"""
    if not checks:
        return "none"
    buckets = [str(c.get("bucket") or "").lower() for c in checks]
    if any(b in ("fail", "cancel") for b in buckets):
        return "failed"
    if any(b == "pending" for b in buckets):
        return "pending"
    return "passed"


def failed_runs(checks: list[dict[str, Any]]) -> list[str]:
    ids = []
    for c in checks:
        if str(c.get("bucket") or "").lower() in ("fail", "cancel"):
            m = _RUN.search(str(c.get("link") or ""))
            if m and m.group(1) not in ids:
                ids.append(m.group(1))
    return ids


def clip_log(text: str, n: int = LOG_CHARS) -> str:
    """失败日志只留最后 n 字（报错在末尾）。纯函数。"""
    text = (text or "").strip()
    return text if len(text) <= n else "…（前面略）\n" + text[-n:]


def _checks(workspace: str, pr: str) -> Optional[list[dict[str, Any]]]:
    code, out, err = gitwork.gh(workspace, "pr", "checks", pr, "--json", "name,bucket,link,workflow")
    try:
        rows = json.loads(out) if out.strip() else None
    except ValueError:
        rows = None
    if rows is None:
        if "no checks" in (err or "").lower():
            return []
        raise CiError(f"gh pr checks 失败：{(err or out).strip()[:200]}")
    return rows if isinstance(rows, list) else []


def _failed_log(workspace: str, run_ids: list[str]) -> str:
    parts = []
    for rid in run_ids[:2]:
        _, out, err = gitwork.gh(workspace, "run", "view", rid, "--log-failed", timeout=180)
        parts.append(f"## 运行 {rid}\n{(out or err).strip()}")
    return clip_log("\n\n".join(parts))


def _watched(m: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in m.get("cards") or [] if ((c.get("git") or {}).get("ci") or {}).get("state") in WATCHING
            and (c.get("git") or {}).get("pr")]


async def _check_card(mid: str, cid: str) -> None:
    m = store.load(mid)
    c = card_by_id(m, cid) if m else None
    if c is None:
        return
    g = c["git"]
    ci = g["ci"]
    ws = m.get("workspace") or ""
    if ci["state"] == "fixing":
        # 让它修的那一轮做完、验收过了：新提交推上去，接着盯
        if c["status"] == "done" and g.get("commit") and g["commit"] != ci.get("pushed"):
            await asyncio.to_thread(gitwork.push, ws, g["branch"])
            await _set(mid, cid, state="pending", since=now(), pushed=g["commit"], failed=[], log="")
            state.event(mid, "note", "改好了，推上去了，接着盯 PR 检查", card=cid)
        return
    checks = await asyncio.to_thread(_checks, ws, g["pr"])
    v = verdict(checks or [])
    age = time.time() - float(ci.get("since") or time.time())
    if v == "passed":
        await _set(mid, cid, state="passed", checked=now())
        state.event(mid, "note", "PR 检查全过了", card=cid)
    elif v == "failed":
        log = await asyncio.to_thread(_failed_log, ws, failed_runs(checks or []))
        names = [str(x.get("name") or "") for x in checks or [] if str(x.get("bucket") or "").lower() in ("fail", "cancel")]

        def park(x: dict[str, Any]) -> None:
            cc = card_by_id(x, cid)
            cc["git"]["ci"].update(state="failed", checked=now(), failed=names[:10], log=log)
            state.mark_needs(x, cc, "ci", f"PR 检查没过：{'、'.join(names[:5])}。可以让它照失败日志改好再推，或者自己去看。",
                             link=g["pr"])
            if x["status"] in ("done", "running"):
                x["status"] = "needs_you"
        await state.update(mid, park)
        state.event(mid, "needs", f"PR 检查没过：{'、'.join(names[:5])}", card=cid)
        await state.notify("bot.ci", f"Bot 开的 PR 检查没过（{m['title']}）", "、".join(names[:5]), "warn")
    elif v == "none" and age > NO_CHECKS_S:
        await _set(mid, cid, state="none", checked=now())
        state.event(mid, "note", "这个仓库的 PR 没有检查，不盯了", card=cid)
    elif age > GIVE_UP_S:
        await _set(mid, cid, state="timeout", checked=now())
        state.event(mid, "note", "PR 检查 6 小时还没跑完，不盯了", card=cid)
    else:
        await _set(mid, cid, checked=now())


async def _set(mid: str, cid: str, **kw: Any) -> None:
    def f(x: dict[str, Any]) -> None:
        cc = card_by_id(x, cid)
        if cc and (cc.get("git") or {}).get("ci") is not None:
            cc["git"]["ci"].update(kw)
    await state.update(mid, f)


async def sweep() -> int:
    """看一遍所有在盯的 PR。返回看了几张。"""
    n = 0
    for m in await asyncio.to_thread(store.all_missions):
        for c in _watched(m):
            n += 1
            try:
                await _check_card(m["id"], c["id"])
            except Exception as exc:  # noqa: BLE001 —— 一张出错记在卡片上，不影响别的
                logger.warning("盯 PR 检查出错 %s/%s：%s", m["id"], c["id"], exc)
                await _set(m["id"], c["id"], checked=now(), error=str(exc)[:300])
    return n


async def loop() -> None:
    while True:
        try:
            await sweep()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("盯 PR 检查的巡检出错")
        await asyncio.sleep(TICK_S)


def fix_note(ci: dict[str, Any]) -> str:
    """「让它修」时交给它的话。纯函数。"""
    return (f"这张卡开的 PR 检查没过（{'、'.join(ci.get('failed') or []) or '见日志'}）。"
            "照下面的失败日志在同一个分支上改好（只改让检查通过需要改的），结果里写清楚改了什么、怎么确认的：\n"
            + (ci.get("log") or "（没取到日志）"))


def apply_fix(m: dict[str, Any], cid: str) -> None:
    """在 state.update 里调：卡片带着日志放回待执行、工作单重新打开。"""
    c = card_by_id(m, cid)
    ci = ((c or {}).get("git") or {}).get("ci") or {}
    if c is None or ci.get("state") != "failed":
        raise CiError("这张卡的 PR 检查没在「没过」状态")
    c["notes"].append({"text": fix_note(ci), "at": now()})
    c["git"]["ci"].update(state="fixing", log="")
    c["needs"] = None
    c["status"] = "ready"
    if int(c.get("attempts") or 0) >= 3:
        c["attempts"] = 2
    c["updated_at"] = now()
    if m["status"] in ("done", "needs_you"):
        m["status"] = "running"
        m["finished_at"] = None


def stop(m: dict[str, Any], cid: str) -> None:
    c = card_by_id(m, cid)
    if c is None or not (c.get("git") or {}).get("ci"):
        raise CiError("这张卡没在盯 PR 检查")
    c["git"]["ci"]["state"] = "off"
    if (c.get("needs") or {}).get("kind") == "ci":
        c["needs"] = None
        c["status"] = "done"
