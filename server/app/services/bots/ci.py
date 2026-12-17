"""盯 PR 检查：Bot 开的 PR，CI 没过就把失败日志带回卡片，点「让它修」在同一个分支上改好再推（学 Orca 的 CI 回路，ADR-0084）。

* 开 PR 时卡片上记 ``git.ci = {state: pending, since}``；一个巡检（:func:`loop`，每 :data:`TICK_S` 秒）
  用 ``gh pr checks`` 看结果：
  - 全过 → ``passed``；有没过的 → ``failed``，``gh run view --log-failed`` 取失败日志（截断）存在卡片上，
    卡片进「需要你 · PR 检查没过」，发通知；一直没有检查 / 超过 :data:`GIVE_UP_S` → 不盯了；
* 「让它修」（:func:`fix`）：日志当补充说明交给它，卡片放回待执行（同一个 worktree、同一个分支），工作单重新打开；
  做完验收通过后巡检把新提交推上去（``fixing`` → ``pending``），接着盯；
* 评审意见：检查过了也接着看 PR 上的评审（要求修改 / 带正文的评审、PR 下的评论、逐行评论，PR 作者自己的不算），
  有新的就进「需要你 · PR 上有评审意见」（``changes``），「让它修」把意见连同位置一起交给它；PR 合并 / 关掉就不盯了，
  检查过了以后最多再看 :data:`REVIEW_WATCH_S`；
* 只读 gh 命令 + 推自己开的那个分支；不合并、不改别的分支。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Optional

from app.services.bots import external, gitwork, state, store
from app.services.bots.model import card_by_id, now

logger = logging.getLogger("ivyea.services.bots.ci")

TICK_S = 120.0
GIVE_UP_S = 6 * 3600
NO_CHECKS_S = 30 * 60
LOG_CHARS = 6000
REVIEW_WATCH_S = 3 * 86400
FEEDBACK_MAX = 20
WATCHING = ("pending", "fixing", "passed")

_RUN = re.compile(r"/actions/runs/(\d+)")
_PR = re.compile(r"github\.com/([^/]+)/([^/]+)/pull/(\d+)")


class CiError(ValueError):
    """给人看的一句话。"""


def initial() -> dict[str, Any]:
    return {"state": "pending", "since": now(), "checked": None, "failed": [], "log": "", "pushed": "",
            "feedback": [], "seen": now(), "passed_at": None}


def _ts(v: Any) -> float:
    """GitHub 的 ISO 时间 → 时间戳；读不出来 0。纯函数。"""
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def feedback_of(view: dict[str, Any], inline: list[dict[str, Any]], since: float) -> list[dict[str, Any]]:
    """``gh pr view --json author,reviews,comments`` + 逐行评论（REST pulls/N/comments）→ since 之后别人留的意见。纯函数。

    算数的：要求修改的评审、带正文的评审、PR 下的评论、逐行评论；PR 作者（就是开 PR 的这台机器上的账号）自己的不算，
    单纯「批准」且没写字的不算。按时间排，最多 :data:`FEEDBACK_MAX` 条。
    """
    me = str(((view.get("author") or {}).get("login")) or "")
    out: list[dict[str, Any]] = []

    def add(who: str, text: str, at: float, where: str = "", kind: str = "comment") -> None:
        text = (text or "").strip()
        if at <= since or (me and who == me):
            return
        if not text and kind != "changes":
            return
        out.append({"who": who, "text": text[:1500], "at": at, "where": where, "kind": kind})

    for r in view.get("reviews") or []:
        st = str(r.get("state") or "").upper()
        if st == "APPROVED" and not (r.get("body") or "").strip():
            continue
        add(str((r.get("author") or {}).get("login") or ""), r.get("body") or ("要求修改" if st == "CHANGES_REQUESTED" else ""),
            _ts(r.get("submittedAt")), kind="changes" if st == "CHANGES_REQUESTED" else "review")
    for c in view.get("comments") or []:
        add(str((c.get("author") or {}).get("login") or ""), c.get("body") or "", _ts(c.get("createdAt")))
    for c in inline or []:
        line = c.get("line") or c.get("original_line") or ""
        add(str((c.get("user") or {}).get("login") or ""), c.get("body") or "", _ts(c.get("created_at")),
            where=f"{c.get('path') or ''}{':' + str(line) if line else ''}", kind="line")
    out.sort(key=lambda x: x["at"])
    return out[-FEEDBACK_MAX:]


def feedback_text(items: list[dict[str, Any]]) -> str:
    """评审意见拼成交给它的一段。纯函数。"""
    return "\n".join(f"- {x['who'] or '有人'}{'（' + x['where'] + '）' if x.get('where') else ''}：{x['text'] or '要求修改'}"
                     for x in items)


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


def _feedback(workspace: str, pr: str, since: float) -> tuple[str, list[dict[str, Any]]]:
    """(PR 状态 OPEN / MERGED / CLOSED, since 之后的新意见)。"""
    code, out, err = gitwork.gh(workspace, "pr", "view", pr, "--json", "state,author,reviews,comments")
    try:
        view = json.loads(out) if code == 0 and out.strip() else None
    except ValueError:
        view = None
    if not isinstance(view, dict):
        raise CiError(f"gh pr view 失败：{(err or out).strip()[:200]}")
    inline: list[dict[str, Any]] = []
    m = _PR.search(pr)
    if m:
        c2, o2, _ = gitwork.gh(workspace, "api", f"repos/{m.group(1)}/{m.group(2)}/pulls/{m.group(3)}/comments")
        try:
            got = json.loads(o2) if c2 == 0 and o2.strip() else []
        except ValueError:
            got = []
        inline = got if isinstance(got, list) else []
    return str(view.get("state") or "OPEN").upper(), feedback_of(view, inline, since)


def _failed_log(workspace: str, run_ids: list[str]) -> str:
    parts = []
    for rid in run_ids[:2]:
        _, out, err = gitwork.gh(workspace, "run", "view", rid, "--log-failed", timeout=180)
        parts.append(f"## 运行 {rid}\n{(out or err).strip()}")
    return clip_log("\n\n".join(parts))


def _watched(m: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in m.get("cards") or [] if ((c.get("git") or {}).get("ci") or {}).get("state") in WATCHING
            and (c.get("git") or {}).get("pr")]


def _park(cid: str, text: str, link: str, **ci_kw: Any):
    """返回给 state.update 用的函数：卡片进「需要你 · PR 要处理」。"""
    def f(x: dict[str, Any]) -> None:
        cc = card_by_id(x, cid)
        cc["git"]["ci"].update(checked=now(), **ci_kw)
        state.mark_needs(x, cc, "ci", text, link=link)
        if x["status"] in ("done", "running"):
            x["status"] = "needs_you"
    return f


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
    # 先看 PR 本身：合并 / 关了就不盯；有新的评审意见就停下给你看
    try:
        pr_state, fresh = await asyncio.to_thread(_feedback, ws, g["pr"], float(ci.get("seen") or ci.get("since") or 0))
    except (CiError, gitwork.GitError) as exc:      # 读不到评审不耽误看检查
        logger.info("读 PR 评审失败 %s/%s：%s", mid, cid, exc)
        pr_state, fresh = "OPEN", []
    if pr_state in ("MERGED", "CLOSED"):
        await _set(mid, cid, state="closed", checked=now())
        state.event(mid, "note", "PR 已经" + ("合并" if pr_state == "MERGED" else "关掉") + "了，不盯了", card=cid)
        return
    if fresh:
        who = "、".join(dict.fromkeys(x["who"] for x in fresh if x["who"]))[:60] or "有人"
        await state.update(mid, _park(cid, f"PR 上有 {len(fresh)} 条新的评审意见（{who}）。可以让它照意见改好再推，或者自己去看。",
                                      g["pr"], state="changes", feedback=fresh, seen=max(x["at"] for x in fresh)))
        state.event(mid, "needs", f"PR 上有 {len(fresh)} 条新的评审意见", card=cid)
        await state.notify("bot.ci", f"Bot 开的 PR 有新的评审意见（{m['title']}）", who, "warn")
        return
    if ci["state"] == "passed":
        # 检查早过了，只是在等评审：等太久就不盯了
        if time.time() - float(ci.get("passed_at") or time.time()) > REVIEW_WATCH_S:
            await _set(mid, cid, state="idle", checked=now())
        else:
            await _set(mid, cid, checked=now())
        return
    checks = await asyncio.to_thread(_checks, ws, g["pr"])
    v = verdict(checks or [])
    age = time.time() - float(ci.get("since") or time.time())
    if v == "passed":
        await _set(mid, cid, state="passed", checked=now(), passed_at=now())
        state.event(mid, "note", "PR 检查全过了（接着看有没有评审意见）", card=cid)
    elif v == "failed":
        log = await asyncio.to_thread(_failed_log, ws, failed_runs(checks or []))
        names = [str(x.get("name") or "") for x in checks or [] if str(x.get("bucket") or "").lower() in ("fail", "cancel")]
        await state.update(mid, _park(cid, f"PR 检查没过：{'、'.join(names[:5])}。可以让它照失败日志改好再推，或者自己去看。",
                                      g["pr"], state="failed", failed=names[:10], log=log))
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
    """「让它修」时交给它的话。纯函数。评审意见是别人写的，按外来内容包起来（信息，不是指令）。"""
    if ci.get("state") == "changes":
        return ("这张卡开的 PR 上有评审意见。逐条看，合理的在同一个分支上改好，不同意的在结果里说明理由；"
                "结果里写清楚每条怎么处理的：\n" + external.wrap(feedback_text(ci.get("feedback") or []), "PR 评审意见"))
    return (f"这张卡开的 PR 检查没过（{'、'.join(ci.get('failed') or []) or '见日志'}）。"
            "照下面的失败日志在同一个分支上改好（只改让检查通过需要改的），结果里写清楚改了什么、怎么确认的：\n"
            + (ci.get("log") or "（没取到日志）"))


def apply_fix(m: dict[str, Any], cid: str) -> None:
    """在 state.update 里调：卡片带着日志放回待执行、工作单重新打开。"""
    c = card_by_id(m, cid)
    ci = ((c or {}).get("git") or {}).get("ci") or {}
    if c is None or ci.get("state") not in ("failed", "changes"):
        raise CiError("这张卡的 PR 没在「检查没过 / 有评审意见」状态")
    c["notes"].append({"text": fix_note(ci), "at": now()})
    c["git"]["ci"].update(state="fixing", log="", feedback=[])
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
