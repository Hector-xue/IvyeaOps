"""外部智能体任务台会话的落盘（sqlite）。

agent serve 只存 IvyeaAgent 自己的会话；外部智能体的对话由 ops 记：每轮的用户话、回答、
用了哪些工具、起止时刻，以及那一家自己的会话 id（下一轮 --resume 用）。
详情按 agent serve 的同一个格式吐出去，前端的 restoreSession 不用分两套。
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from app.core.config import settings

PREFIX = "ext-"


def is_external(session_id: str) -> bool:
    return str(session_id or "").startswith(PREFIX)


def new_id(agent: str) -> str:
    return f"{PREFIX}{agent}-{uuid.uuid4().hex[:16]}"


def _path():
    return settings.data_dir / "console_external.sqlite3"


@contextmanager
def _conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(_path()), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS ext_sessions (
            id TEXT PRIMARY KEY, agent TEXT NOT NULL, native_id TEXT DEFAULT '', cwd TEXT DEFAULT '',
            principal TEXT DEFAULT '', created REAL, updated REAL, running INTEGER DEFAULT 0)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS ext_turns (
            session_id TEXT NOT NULL, turn INTEGER NOT NULL, user_text TEXT NOT NULL,
            answer TEXT DEFAULT '', steps TEXT DEFAULT '[]', started_at REAL, ended_at REAL,
            failed INTEGER DEFAULT 0, PRIMARY KEY (session_id, turn))""")
        yield conn
        conn.commit()
    finally:
        conn.close()


def session(session_id: str) -> Optional[dict[str, Any]]:
    with _conn() as c:
        row = c.execute("SELECT * FROM ext_sessions WHERE id=?", (session_id,)).fetchone()
    return dict(row) if row else None


def ensure_session(session_id: str, agent: str, cwd: str, principal: str) -> dict[str, Any]:
    now = time.time()
    with _conn() as c:
        c.execute("INSERT OR IGNORE INTO ext_sessions (id, agent, cwd, principal, created, updated) "
                  "VALUES (?,?,?,?,?,?)", (session_id, agent, cwd, principal, now, now))
        row = c.execute("SELECT * FROM ext_sessions WHERE id=?", (session_id,)).fetchone()
    return dict(row)


def begin_turn(session_id: str, user_text: str) -> int:
    now = time.time()
    with _conn() as c:
        n = c.execute("SELECT COALESCE(MAX(turn)+1, 0) FROM ext_turns WHERE session_id=?",
                      (session_id,)).fetchone()[0]
        c.execute("INSERT INTO ext_turns (session_id, turn, user_text, started_at) VALUES (?,?,?,?)",
                  (session_id, n, user_text, now))
        c.execute("UPDATE ext_sessions SET updated=?, running=1 WHERE id=?", (now, session_id))
    return int(n)


def finish_turn(session_id: str, turn: int, answer: str, steps: list[dict], *, failed: bool = False,
                native_id: str = "") -> None:
    now = time.time()
    with _conn() as c:
        c.execute("UPDATE ext_turns SET answer=?, steps=?, ended_at=?, failed=? WHERE session_id=? AND turn=?",
                  (answer, json.dumps(steps, ensure_ascii=False), now, int(failed), session_id, turn))
        c.execute("UPDATE ext_sessions SET updated=?, running=0"
                  + (", native_id=?" if native_id else "") + " WHERE id=?",
                  (now, native_id, session_id) if native_id else (now, session_id))


def _sources(raw: str) -> str:
    """只带上成功查询的来源和筛选条件。避免把工具原文、敏感参数或过期的任务号回放。"""
    try:
        steps = json.loads(raw or "[]")
    except ValueError:
        return ""
    scopes = []
    for step in steps if isinstance(steps, list) else []:
        if not isinstance(step, dict) or step.get("status") != "ok":
            continue
        if not re.fullmatch(r"ivyea-ops(?:-task[0-9]*)?", str(step.get("server") or "")):
            continue
        args = step.get("args")
        name = str(step.get("name") or "")
        if not isinstance(args, dict) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", name):
            continue
        keys = ("source", "view", "start", "end", "sids", "currency", "report_currency", "marketplace")
        filters = {k: str(args[k]) for k in keys
                   if k in args and re.fullmatch(r"[a-zA-Z0-9,_.-]{1,80}", str(args[k]))}
        if name == "bi_query" and (args.get("q") or any(args.get(k) and k not in filters for k in keys)):
            # 不回放搜索原文或过长的编号清单，也不能让继续提问把有筛选的历史误当作全部。
            filters["范围"] = "部分筛选条件已省略，不得扩大范围"
        if filters:
            scope = {"tool": name, **filters}
            if scope not in scopes:
                scopes.append(scope)
    if not scopes:
        return ""
    rows = [json.dumps(x, ensure_ascii=False, separators=(",", ":")) for x in scopes[-3:]]
    return ("仅末三组。" if len(scopes) > 3 else "") + " ".join(rows)


def history(session_id: str, limit_turns: int = 12, *, include_sources: bool = False) -> list[dict[str, str]]:
    """不能原生续聊的后端要回放的历史（最近几轮，按时间正序）。"""
    with _conn() as c:
        rows = c.execute("SELECT user_text, answer, failed, steps, turn FROM ext_turns "
                         "WHERE session_id=? AND ended_at IS NOT NULL ORDER BY turn DESC LIMIT ?",
                         (session_id, limit_turns)).fetchall()
    out: list[dict[str, str]] = []
    for r in reversed(rows):
        note = "[本轮未成功，请先核对回执，禁止据此自动重发或继续操作] " if r["failed"] else ""
        reply = {"role": "assistant", "content": (r["answer"] or "") + note}
        if include_sources and not note:
            sources = _sources(r["steps"])
            if sources:
                reply["sources"] = sources
        out += [{"role": "user", "content": r["user_text"]}, reply]
    if include_sources and rows and rows[-1]["turn"] > 0:
        out[0]["omitted"] = "yes"
    return out


def detail(session_id: str, turns: int = 8, before: Optional[int] = None) -> Optional[dict[str, Any]]:
    """和 agent serve 的 /chat/sessions/{id} 同一个格式（按轮分页，``turns.from`` 是本页第一轮）。

    工具步骤按 agent 的锚点约定挂回去：assistant 行带 ``tool_calls``，步骤在 ``steps`` 里，
    前端 restoreSession 靠 call_id 把它们缝回对应的那一轮。
    """
    s = session(session_id)
    if not s:
        return None
    with _conn() as c:
        total = c.execute("SELECT COUNT(*) FROM ext_turns WHERE session_id=?", (session_id,)).fetchone()[0]
        end = total if before is None else max(0, min(int(before), total))
        start = max(0, end - max(1, turns))
        rows = c.execute("SELECT * FROM ext_turns WHERE session_id=? AND turn>=? AND turn<? ORDER BY turn",
                         (session_id, start, end)).fetchall()
    messages: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    turn_times: list[dict[str, Any]] = []
    for r in rows:
        messages.append({"role": "user", "content": r["user_text"]})
        st = json.loads(r["steps"] or "[]")
        if st:
            messages.append({"role": "assistant", "content": "",
                             "tool_calls": [{"id": x["id"], "name": x.get("name", "")} for x in st]})
            for x in st:
                messages.append({"role": "tool", "content": "", "tool_call_id": x["id"]})
            steps += st
        if r["answer"] or r["ended_at"]:
            messages.append({"role": "assistant", "content": r["answer"] or ""})
        if r["ended_at"]:
            turn_times.append({"turn": r["turn"], "started_at": r["started_at"], "ended_at": r["ended_at"],
                               "ms": int((r["ended_at"] - r["started_at"]) * 1000)})
    return {"id": session_id, "created": s["created"], "updated": s["updated"], "model": s["agent"],
            "messages": messages, "steps": steps, "turn_times": turn_times,
            "turns": {"from": start, "has_more": start > 0, "total": total}}


def listing(principal: str, is_admin: bool, limit: int = 500) -> list[dict[str, Any]]:
    """左栏要的那几项：首句摘要、轮数、更新时间、在不在跑。"""
    with _conn() as c:
        sql = ("SELECT s.id, s.agent, s.updated, s.running, s.principal, "
               "(SELECT user_text FROM ext_turns t WHERE t.session_id=s.id ORDER BY turn LIMIT 1) AS preview, "
               "(SELECT COUNT(*) FROM ext_turns t WHERE t.session_id=s.id) AS turns FROM ext_sessions s")
        args: tuple = ()
        if not is_admin:
            sql += " WHERE s.principal=?"
            args = (principal,)
        rows = c.execute(sql + " ORDER BY s.updated DESC LIMIT ?", (*args, limit)).fetchall()
    return [dict(r) for r in rows]


def delete(session_id: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM ext_turns WHERE session_id=?", (session_id,))
        c.execute("DELETE FROM ext_sessions WHERE id=?", (session_id,))
