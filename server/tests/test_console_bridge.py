"""任务台接外部智能体：事件翻译、会话落盘格式、跑一轮（流式 / 停止 / 断开不打断 / 退回整段）。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.core.streaming import HEARTBEAT
from app.services.agent_backends.claude import chat_events
from app.services.agent_backends.protocol import AgentError, Capabilities, Detection, TaskResult
from app.services.console_bridge import frames as F
from app.services.console_bridge import store, turns


@pytest.fixture(autouse=True)
def _tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "_path", lambda: tmp_path / "ext.sqlite3")
    monkeypatch.setattr(turns, "_session_dir", lambda sid: str(tmp_path / sid))
    turns._LIVE.clear()


def _frames(chunks: list) -> list[tuple[str, dict]]:
    """去掉心跳，只留 (事件名, 数据)。"""
    return [c for c in chunks if c is not HEARTBEAT]


# ── 纯翻译 ────────────────────────────────────────────────────────────────

def test_claude_stream_json_maps_to_chat_events():
    assert chat_events({"type": "system", "subtype": "init", "session_id": "abc"}) == [{"kind": "session", "id": "abc"}]
    assert chat_events({"type": "stream_event", "event": {"type": "content_block_delta",
                                                          "delta": {"type": "text_delta", "text": "你好"}}}) \
        == [{"kind": "text", "text": "你好"}]
    start = chat_events({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "先查"}, {"type": "tool_use", "id": "t1", "name": "mcp__ivyea-ops__kb", "input": {"q": 1}}]}})
    assert start == [{"kind": "tool_start", "id": "t1", "name": "mcp__ivyea-ops__kb", "input": {"q": 1}}]
    end = chat_events({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": [{"type": "text", "text": "boom"}]}]}})
    assert end == [{"kind": "tool_end", "id": "t1", "ok": False, "content": "boom"}]


def test_frames_steps_text_and_final():
    tf = F.TurnFrames("ext-claude-1", "Claude Code")
    out = _frames([tf.start(read_only=True), tf.notice("只读跑"),
                   *tf.feed({"kind": "session", "id": "native-9"}),
                   *tf.feed({"kind": "tool_start", "id": "t1", "name": "mcp__ivyea-ops__ivyea_datasource_call", "input": {}}),
                   *tf.feed({"kind": "text", "text": "结论"}),
                   *tf.feed({"kind": "tool_end", "id": "t1", "ok": True}),
                   *tf.feed({"kind": "done", "text": "结论", "cost_usd": 0.01})])
    names = [n for n, _ in out]
    assert names == ["start", "token", "step", "token", "step", "final"]
    assert out[0][1] == {"session_id": "ext-claude-1", "model": "Claude Code", "read_only": True}
    step = out[2][1]
    assert (step["phase"], step["server"], step["tool"], step["status"]) == ("mcp", "ivyea-ops", "ivyea_datasource_call", "running")
    assert out[4][1]["status"] == "ok" and isinstance(out[4][1]["ms"], int)
    # 说明在终稿最前面，跟着回答一起落盘
    assert out[5][1]["text"] == "> 只读跑\n\n结论"
    assert tf.native_id == "native-9" and len(tf.recorded_steps()) == 1
    assert F.split_tool_name("Bash") == ("tool", "", "Bash")


def test_history_prompt_only_when_there_is_history():
    assert F.history_prompt([], "hi") == "hi"
    p = F.history_prompt([{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}], "c")
    assert "【用户】a" in p and "【你】b" in p and p.endswith("【用户现在说】c")


# ── 落盘格式：和 agent serve 的会话详情同形 ────────────────────────────────

def test_detail_pages_by_turn_and_anchors_steps():
    sid = "ext-claude-x"
    store.ensure_session(sid, "claude", "/tmp/x", "alice")
    for i in range(3):
        n = store.begin_turn(sid, f"q{i}")
        steps = [{"type": "step", "id": f"s{i}", "name": "kb", "status": "ok"}] if i == 2 else []
        store.finish_turn(sid, n, f"a{i}", steps, native_id="native-1")
    d = store.detail(sid, turns=2)
    assert d["turns"] == {"from": 1, "has_more": True, "total": 3}
    roles = [(m["role"], m["content"]) for m in d["messages"]]
    assert roles[0] == ("user", "q1") and roles[-1] == ("assistant", "a2")
    anchor = next(m for m in d["messages"] if m.get("tool_calls"))
    assert anchor["tool_calls"] == [{"id": "s2", "name": "kb"}] and d["steps"][0]["id"] == "s2"
    assert [t["turn"] for t in d["turn_times"]] == [1, 2]
    assert store.detail(sid, turns=2, before=1)["turns"]["from"] == 0
    assert store.session(sid)["native_id"] == "native-1"
    assert store.history(sid, 2) == [{"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"},
                                     {"role": "user", "content": "q2"}, {"role": "assistant", "content": "a2"}]
    assert [r["id"] for r in store.listing("bob", False)] == []
    assert store.listing("alice", False)[0]["preview"] == "q0"


# ── 跑一轮 ────────────────────────────────────────────────────────────────

class _StreamBackend:
    id = "claude"

    def __init__(self, events, *, gate: asyncio.Event | None = None, fail: Exception | None = None):
        self.events, self.gate, self.fail, self.reqs = events, gate, fail, []

    async def chat(self, req):
        self.reqs.append(req)
        for ev in self.events:
            if ev == "WAIT":
                await self.gate.wait()
                continue
            yield ev
        if self.fail:
            raise self.fail


def _install(monkeypatch, backend, *, ready=True, current="claude"):
    reg = turns.registry
    monkeypatch.setattr(reg, "current_id", lambda: current)
    monkeypatch.setattr(reg, "get", lambda agent_id: backend)
    monkeypatch.setattr(reg, "detect", lambda agent_id, **kw: Detection(
        id=agent_id, label="Claude Code", installed=True, ready=ready, model="claude-opus-4",
        problem="" if ready else "没登录", fix="claude /login"))


async def _collect(prep, stop_after: int | None = None) -> list[bytes]:
    out = []
    async for chunk in turns.stream(prep):
        out.append(chunk)
        if stop_after and len(out) >= stop_after:
            break
    return out


def test_stream_turn_then_resume_next_turn(monkeypatch):
    be = _StreamBackend([{"kind": "session", "id": "native-7"}, {"kind": "text", "text": "好"},
                         {"kind": "done", "text": "好", "cost_usd": None}])
    _install(monkeypatch, be)
    assert turns.handles("") and not turns.handles("abc") and turns.handles("ext-claude-1")

    async def run():
        prep = turns.prepare({"message": "查一下", "approval": "remote", "plan_mode": False}, "alice")
        chunks = await _collect(prep)
        prep2 = turns.prepare({"message": "接着", "session_id": prep.session_id}, "alice")
        await _collect(prep2)
        return prep, chunks
    prep, chunks = asyncio.run(run())
    names = [n for n, _ in _frames(chunks)]
    assert names == ["start", "token", "token", "final"]       # 第一个 token 是「审批档按只读跑」的说明
    assert "逐步审批" in _frames(chunks)[1][1]["text"]
    # 开跑事件里的模型和任务台模型位同源（global_agent.model_chip）：发消息前后显示一致
    assert _frames(chunks)[0][1]["model"] == "claude-opus-4"
    assert be.reqs[0].write is False and be.reqs[0].resume == ""
    assert be.reqs[1].resume == "native-7" and be.reqs[1].cwd == be.reqs[0].cwd   # 续聊：同一目录 + 那家的会话 id
    d = store.detail(prep.session_id)
    assert [m["content"] for m in d["messages"] if m["role"] == "assistant"][0].endswith("好")


def test_model_and_effort_reach_only_selected_turn(monkeypatch):
    from app.services.agent_backends.tuning import Options
    be = _StreamBackend([{"kind": "done", "text": "好"}])
    be.tuning = lambda selected='', **kw: Options(("low",), "small", {"main": ("high",)})
    _install(monkeypatch, be)
    with pytest.raises(AgentError):
        turns.prepare({"message":"查一下", "model":"main", "reasoning_effort":"low"}, "alice")

    async def run():
        prep = turns.prepare({"message":"查一下", "model":"main", "reasoning_effort":"high"}, "alice")
        chunks = await _collect(prep)
        await _collect(turns.prepare({"message":"继续", "session_id": prep.session_id}, "alice"))
        return _frames(chunks)[0][1]

    start = asyncio.run(run())
    assert (start["model"], start["reasoning_effort"]) == ("main", "high")
    assert [(r.model, r.reasoning_effort) for r in be.reqs] == [("main", "high"), ("", "")]


def test_full_access_mode_allows_writes(monkeypatch):
    be = _StreamBackend([{"kind": "done", "text": "ok"}])
    _install(monkeypatch, be)
    asyncio.run(_collect(turns.prepare({"message": "改", "approval": "auto", "plan_mode": False}, "a")))
    assert be.reqs[0].write is True


def test_cancel_kills_the_turn_and_keeps_partial_text(monkeypatch):
    be = _StreamBackend([{"kind": "text", "text": "半截"},
                         {"kind": "tool_start", "id": "t1", "name": "Bash", "input": {}}, "WAIT"])
    _install(monkeypatch, be)

    async def run():
        be.gate = asyncio.Event()      # 在跑起来的事件循环里建：3.9 的 Event 建的时候就绑定循环
        prep = turns.prepare({"message": "跑"}, "a")
        got = []

        async def reader():
            async for c in turns.stream(prep):
                got.append(c)
        task = asyncio.create_task(reader())
        while not any(c is not HEARTBEAT and c[1].get("status") == "running" for c in got):
            await asyncio.sleep(0.01)
        assert turns.running(prep.session_id)
        assert turns.cancel(prep.session_id) is True
        await asyncio.wait_for(task, 5)
        return prep, got
    prep, got = asyncio.run(run())
    fr = _frames(got)
    assert fr[-1][0] == "cancelled" and fr[-1][1]["text"] == "半截"
    assert fr[-2][0] == "step" and fr[-2][1]["status"] == "error"     # 转圈的那一步收掉
    assert fr[-2][1]["outcome"] == "cancelled"
    assert not turns.running(prep.session_id) and turns.cancel(prep.session_id) is False
    assert store.detail(prep.session_id)["messages"][-1]["content"] == "半截"


def test_browser_disconnect_does_not_stop_the_turn(monkeypatch):
    be = _StreamBackend([{"kind": "text", "text": "a"}, "WAIT", {"kind": "done", "text": "完整回答"}])
    _install(monkeypatch, be)

    async def run():
        gate = be.gate = asyncio.Event()
        prep = turns.prepare({"message": "跑"}, "a")
        gen = turns.stream(prep)
        await gen.__anext__()          # start
        await gen.aclose()             # 标签页关了
        assert turns.running(prep.session_id)
        gate.set()
        for _ in range(100):
            if not turns.running(prep.session_id):
                break
            await asyncio.sleep(0.01)
        return prep
    prep = asyncio.run(run())
    msgs = store.detail(prep.session_id)["messages"]
    assert msgs[-1] == {"role": "assistant", "content": "完整回答"}


def test_agent_error_becomes_a_readable_error_frame(monkeypatch):
    be = _StreamBackend([{"kind": "text", "text": "x"}], fail=AgentError("claude", "Claude Code 出错：额度用完"))
    _install(monkeypatch, be)
    fr = _frames(asyncio.run(_collect(turns.prepare({"message": "跑"}, "a"))))
    assert fr[-1][0] == "error" and "额度用完" in fr[-1][1]["detail"] and fr[-1][1]["error_label"]


def test_backend_without_chat_replays_history(monkeypatch):
    class _TaskOnly:
        id = "codex"
        prompts: list[str] = []

        async def run_task(self, req):
            self.prompts.append(req.prompt)
            return TaskResult(text=f"答{len(self.prompts)}", events=[{"type": "tool_use", "name": "kb", "input": {}}])
    be = _TaskOnly()
    _install(monkeypatch, be, current="codex")

    async def run():
        p1 = turns.prepare({"message": "第一句"}, "a")
        c1 = await _collect(p1)
        p2 = turns.prepare({"message": "第二句", "session_id": p1.session_id}, "a")
        await _collect(p2)
        return c1
    c1 = asyncio.run(run())
    assert [n for n, _ in _frames(c1)] == ["start", "step", "step", "token", "final"]
    assert be.prompts[0] == "第一句"
    assert "【用户】第一句" in be.prompts[1] and "【你】答1" in be.prompts[1]


def test_task_only_backend_streams_progress_as_it_runs(monkeypatch):
    """Codex / Grok / Antigravity 走 run_task：进度回调里的正文要当场变成 token（2026-12-15 首字慢根因），
    「调用了 X」变成 stage；收尾不再把整段正文重复推一遍，final 带规范终稿。"""
    seen_before_return: list[str] = []

    class _Progress:
        id = "grok"

        async def run_task(self, req):
            req.on_progress("text", "我先")
            req.on_progress("text", "看一下。")
            req.on_progress("step", "调用了 shell")
            req.on_progress("text", "\n\n只有一个文件。")
            seen_before_return.append("ran")
            return TaskResult(text="我先看一下。\n\n只有一个文件。")
    _install(monkeypatch, _Progress(), current="grok")
    fr = _frames(asyncio.run(_collect(turns.prepare({"message": "看看"}, "a"))))
    names = [n for n, _ in fr]
    assert names == ["start", "token", "token", "stage", "token", "final"], names
    assert fr[3][1]["label"] == "调用了 shell"
    streamed = "".join(d["text"] for n, d in fr if n == "token")
    assert streamed == "我先看一下。\n\n只有一个文件。"          # 没有重复整段
    assert fr[-1][1]["text"] == "我先看一下。\n\n只有一个文件。"


def test_progress_from_another_thread_is_marshalled_to_the_loop(monkeypatch):
    import threading

    class _Threaded:
        id = "hermes"

        async def run_task(self, req):
            t = threading.Thread(target=lambda: req.on_progress("text", "整段"))
            t.start(); t.join()
            await asyncio.sleep(0)                     # 让 call_soon_threadsafe 排进来的那一下跑掉
            return TaskResult(text="整段")
    _install(monkeypatch, _Threaded(), current="hermes")
    fr = _frames(asyncio.run(_collect(turns.prepare({"message": "x"}, "a"))))
    assert [n for n, _ in fr] == ["start", "token", "final"]


def test_unready_agent_is_refused_before_streaming(monkeypatch):
    _install(monkeypatch, _StreamBackend([]), ready=False)
    with pytest.raises(AgentError) as exc:
        turns.prepare({"message": "x"}, "a")
    assert "没登录" in str(exc.value) and exc.value.kind == "unavailable"


def test_router_encodes_named_frames_and_heartbeats():
    """帧编成 SSE 只在路由层做（ADR-0062）：带事件名，心跳是注释行。"""
    from app.routers import _sse

    async def events():
        yield ("start", {"session_id": "ext-1"})
        yield HEARTBEAT
        yield ("token", {"text": "好"})

    async def run():
        return [x async for x in _sse.encode_named(events())]
    out = asyncio.run(run())
    assert out == ['event: start\ndata: {"session_id": "ext-1"}\n\n', ":hb\n\n",
                   'event: token\ndata: {"text": "好"}\n\n']


# ── 路由 / 服务层：分流、归属、IvyeaAgent 独有能力的明确回绝 ─────────────────

def _route_env(monkeypatch, tmp_path, backend):
    from app.services import console_sessions as cs
    monkeypatch.setattr(cs, "_db_path", lambda: tmp_path / "cs.sqlite3")
    cs.init_db()
    _install(monkeypatch, backend)


ALICE = {"email": "alice@x.com", "role": "user", "id": 2}
BOB = {"email": "bob@x.com", "role": "user", "id": 3}


def test_route_stream_registers_owner_and_serves_detail(monkeypatch, tmp_path):
    from fastapi import HTTPException

    from app.core.errors import ServiceError
    from app.routers import ivyea_agent as mod
    from app.services import agent_console as ac
    _route_env(monkeypatch, tmp_path, _StreamBackend([{"kind": "text", "text": "答"}, {"kind": "done", "text": "答"}]))
    body = ac.ChatBody(message="你好")

    async def run():
        out = []
        async for c in ac.external_chat_stream(body, "alice@x.com"):
            out.append(c)
        return out
    fr = _frames(asyncio.run(run()))
    sid = fr[0][1]["session_id"]
    assert sid.startswith("ext-claude-") and fr[-1][0] == "final"

    d = mod.chat_session(sid, turns=8, before=None, info=ALICE)
    assert d["session"]["messages"][-1]["content"] == "答" and d["live"] == {"running": False}
    with pytest.raises((HTTPException, ServiceError)) as exc:
        mod.chat_session(sid, turns=8, before=None, info=BOB)
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        mod.chat_session_live(sid, from_seq=0, info=ALICE)
    assert exc.value.status_code == 404                         # 前端据此退回「等落盘」

    # IvyeaAgent 独有的：插话 → 排到下一轮；回退 / 选项卡 → 明确 409
    assert ac.chat_inject(ac.ChatInjectBody(session_id=sid, text="补一句"), ALICE)["accepted"] is False
    with pytest.raises(ServiceError) as exc:
        ac.chat_rewind(ac.ChatRewindBody(session_id=sid, turn=0), ALICE)
    assert exc.value.status_code == 409
    assert ac.chat_cancel(ac.ChatCancelBody(session_id=sid), ALICE) == {"ok": True, "cancelled": False}

    rows = ac._external_rows("alice@x.com", False, {sid: {"workspace": "", "principal": "alice@x.com"}}, "", "")
    assert rows[0]["id"] == sid and rows[0]["title"] == "你好" and rows[0]["agent"]
    assert ac._external_rows("bob@x.com", False, {}, "", "") == []

    assert ac.console_session_delete(sid, ALICE)["deleted"] == sid
    assert store.session(sid) is None


def test_route_refuses_unready_agent_before_streaming(monkeypatch, tmp_path):
    from app.core.errors import ServiceError
    from app.services import agent_console as ac
    _route_env(monkeypatch, tmp_path, _StreamBackend([]))
    monkeypatch.setattr(turns.registry, "detect", lambda agent_id, **kw: Detection(
        id=agent_id, label="Claude Code", installed=True, ready=False, problem="没登录", fix="claude /login"))
    with pytest.raises(ServiceError) as exc:
        ac.external_chat_stream(ac.ChatBody(message="x"), "alice@x.com")
    assert exc.value.status_code == 503 and "claude /login" in str(exc.value.detail)


def test_ivyea_sessions_stay_on_ivyea(monkeypatch):
    """全局切到 Claude 之后，续一条 IvyeaAgent 的老会话仍由 IvyeaAgent 接着聊。"""
    monkeypatch.setattr(turns.registry, "current_id", lambda: "claude")
    assert turns.handles("20261209-abc") is False
    monkeypatch.setattr(turns.registry, "current_id", lambda: "ivyea")
    assert turns.handles("") is False and turns.handles("ext-claude-1") is True


# ── Claude 控制协议（stdin）：纯函数 ─────────────────────────────────────────

def _json_line(b: bytes) -> dict:
    import json as _j
    assert b.endswith(b"\n")
    return _j.loads(b)


def test_claude_control_messages():
    from app.services.agent_backends import claude_control as cc
    assert _json_line(cc.initialize())["request"] == {"subtype": "initialize", "hooks": {}}
    assert _json_line(cc.user_message("hi"))["message"]["content"] == [{"type": "text", "text": "hi"}]
    ev = {"type": "control_request", "request_id": "r1",
          "request": {"subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": "ls"},
                      "tool_use_id": "tu1", "description": "列目录"}}
    ask = cc.parse_can_use_tool(ev)
    assert ask == {"id": "r1", "tool": "Bash", "input": {"command": "ls"}, "tool_use_id": "tu1",
                   "kind": "permission", "title": "列目录"}
    assert cc.parse_can_use_tool({"type": "control_request", "request": {"subtype": "interrupt"}}) is None
    ok = _json_line(cc.allow(ask))["response"]
    assert ok["request_id"] == "r1" and ok["response"]["behavior"] == "allow" and ok["response"]["updatedInput"] == {"command": "ls"}
    no = _json_line(cc.deny(ask, "不行"))["response"]["response"]
    assert no == {"behavior": "deny", "toolUseID": "tu1", "message": "不行"}
    q = cc.parse_can_use_tool({**ev, "request": {**ev["request"], "tool_name": "AskUserQuestion",
                                                 "input": {"questions": [{"question": "站点？"}]}}})
    assert q["kind"] == "question"
    assert _json_line(cc.answer(q, {"站点？": "美国站"}))["response"]["response"]["updatedInput"]["answers"] == {"站点？": "美国站"}
    assert _json_line(cc.answer(q, {}))["response"]["response"]["behavior"] == "deny"     # 没人选：让它自己判断
    assert _json_line(cc.unsupported({"request_id": "x"}))["response"]["subtype"] == "error"
    assert cc.preview("Bash", {"command": "rm -rf a"}) == "rm -rf a"
    assert cc.preview("Write", {"file_path": "/a.txt", "content": "x"}).startswith("/a.txt")


def _req(**kw):
    from app.services.agent_backends.protocol import ChatRequest

    async def ask(_):
        return {}
    if kw.pop("with_ask", False):
        kw["ask"] = ask
    return ChatRequest(message="m", **kw)


def test_claude_chat_mode_args_matrix():
    from app.services.agent_backends.claude import ClaudeBackend as CB
    args, ctl = CB.chat_mode_args(_req())
    assert ("--tools", "") == tuple(args[:2]) and "dontAsk" in args and not ctl            # 只读：只有共享层
    args, ctl = CB.chat_mode_args(_req(with_ask=True, questions=True))
    assert args[:2] == ["--tools", "AskUserQuestion"] and "stdio" in args and ctl           # 只读 + 提问卡
    args, ctl = CB.chat_mode_args(_req(write=True, with_ask=True, approve_writes=True))
    assert "default" in args and "stdio" in args and "--disallowedTools" in args and ctl    # 审批放行
    assert "bypassPermissions" not in args
    args, ctl = CB.chat_mode_args(_req(write=True))
    assert "bypassPermissions" in args and "stdio" not in args and not ctl                  # 完全放行
    args, ctl = CB.chat_mode_args(_req(write=True, with_ask=True, questions=True))
    assert "bypassPermissions" in args and "stdio" in args and "--disallowedTools" not in args and ctl


def test_claude_answer_control_by_mode():
    from app.services.agent_backends.claude import ClaudeBackend as CB
    seen = []

    async def ask(r):
        seen.append(r)
        return {"allow": True} if r["kind"] == "permission" else {"answers": {"Q": "A"}}
    ev = {"type": "control_request", "request_id": "r", "request": {
        "subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": "ls"}, "tool_use_id": "t"}}
    from app.services.agent_backends.protocol import ChatRequest

    def run(req, e=ev):
        return _json_line(asyncio.run(CB._answer_control(e, req)))["response"]["response"]
    assert run(ChatRequest(message="", write=True, ask=ask, approve_writes=True))["behavior"] == "allow"
    assert len(seen) == 1                                                       # 审批档：问了人
    assert run(ChatRequest(message="", write=True, ask=ask))["behavior"] == "allow"
    assert len(seen) == 1                                                       # 完全放行：不问
    assert run(ChatRequest(message="", ask=ask))["behavior"] == "deny"          # 只读：写操作一律拒
    qev = {**ev, "request": {**ev["request"], "tool_name": "AskUserQuestion", "input": {"questions": []}}}
    assert run(ChatRequest(message="", ask=ask, questions=True), qev)["updatedInput"]["answers"] == {"Q": "A"}


# ── 审批 / 提问卡：挂起、从别的线程送回决定 ─────────────────────────────────

def _asks_env(**kw):
    from app.services.console_bridge import asks as A
    frames_out, perms, decisions, aborted = [], [], [], []

    async def emit(f):
        frames_out.append(f)
    ta = A.TurnAsks("ext-claude-s", emit=emit, on_permission=lambda *a: perms.append(a),
                    on_decision=lambda *a: decisions.append(a), abort=lambda: aborted.append(1), **kw)
    return A, ta, frames_out, perms, decisions, aborted


async def _answer_when_card(frames_out, fn):
    while not frames_out:
        await asyncio.sleep(0.005)
    rid = frames_out[-1][1]["request_id"]
    import threading as _t
    t = _t.Thread(target=fn, args=(rid,))          # 路由在线程池里调，这里同样从别的线程送回
    t.start()
    while t.is_alive():
        await asyncio.sleep(0.005)
    return rid


@pytest.mark.parametrize("choice,allow,aborts", [("approve", True, False), ("deny", False, False),
                                                 ("abort", False, True)])
def test_permission_choices(choice, allow, aborts):
    A, ta, out, perms, _, aborted = _asks_env()

    async def run():
        task = asyncio.create_task(ta.ask({"kind": "permission", "tool": "Bash", "input": {"command": "ls"}}))
        rid = await _answer_when_card(out, lambda r: A.resolve_permission(r, "ext-claude-s", choice))
        return rid, await task
    rid, res = asyncio.run(run())
    assert res["allow"] is allow and bool(aborted) is aborts
    name, card = out[0]
    assert name == "permission_request" and card["op_type"] == "Bash" and card["preview"] == "ls"
    assert {o["key"] for o in card["options"]} == {"approve", "session", "deny", "abort"}
    assert perms == [(rid, "Bash", "Bash")]
    assert A.resolve_permission(rid, "", "approve") is False                  # 已处理过的卡：不再接


def test_permission_session_choice_skips_later_asks_for_same_tool():
    A, ta, out, *_ = _asks_env()

    async def run():
        t = asyncio.create_task(ta.ask({"kind": "permission", "tool": "Edit", "input": {}}))
        await _answer_when_card(out, lambda r: A.resolve_permission(r, "", "session"))
        await t
        return await ta.ask({"kind": "permission", "tool": "Edit", "input": {}})
    assert asyncio.run(run()) == {"allow": True} and len(out) == 1


def test_permission_wrong_session_and_timeout(monkeypatch):
    A, ta, out, _, decisions, _ = _asks_env()
    monkeypatch.setattr(A, "PERMISSION_TIMEOUT_S", 0.2)

    async def run():
        t = asyncio.create_task(ta.ask({"kind": "permission", "tool": "Bash", "input": {}}))
        while not out:
            await asyncio.sleep(0.005)
        assert A.resolve_permission(out[0][1]["request_id"], "ext-other", "approve") is False
        return await t
    res = asyncio.run(run())
    assert res["allow"] is False and out[-1][0] == "permission_timeout" and decisions[-1][1] == "timeout"


def test_question_card_roundtrip():
    A, ta, out, *_ = _asks_env()

    async def run():
        t = asyncio.create_task(ta.ask({"kind": "question", "tool": "AskUserQuestion", "input": {"questions": [
            {"question": "站点？", "header": "站点", "multiSelect": False,
             "options": [{"label": "美国站", "description": "US"}, {"label": "英国站"}]}]}}))
        await _answer_when_card(out, lambda r: A.resolve_question(r, "ext-claude-s", {"站点？": "美国站"}))
        return await t
    assert asyncio.run(run()) == {"answers": {"站点？": "美国站"}}
    name, card = out[0]
    assert name == "question_request"
    assert card["questions"][0] == {"question": "站点？", "header": "站点", "multi_select": False,
                                    "options": [{"label": "美国站", "description": "US"},
                                                {"label": "英国站", "description": ""}]}


# ── 跑一轮：审批档走真审批、插话进这一轮 ──────────────────────────────────

class _AskingBackend(_StreamBackend):
    """装成 Claude：能逐步审批、能插话。chat() 里先要一次审批，再等插话。"""

    def capabilities(self):
        from app.services.agent_backends.protocol import Capabilities
        return Capabilities(permissions=True, questions=True, inject=True)

    def __init__(self):
        super().__init__([])

    async def chat(self, req):
        self.reqs.append(req)
        d = await req.ask({"kind": "permission", "id": "x", "tool": "Bash", "input": {"command": "ls"}, "title": "Bash"})
        yield {"kind": "text", "text": "批了" if d.get("allow") else "没批"}
        text, ack = await req.inbox.get()
        ack(True)
        yield {"kind": "text", "text": f"+{text}"}
        yield {"kind": "done", "text": ""}


def test_turn_with_real_approval_and_inject(monkeypatch):
    from app.services.console_bridge import asks as A
    be = _AskingBackend()
    _install(monkeypatch, be)
    perms = []

    async def run():
        prep = turns.prepare({"message": "改", "approval": "remote", "plan_mode": False, "interactive": True}, "a",
                             turns.Hooks(on_permission=lambda *a: perms.append(a)))
        got = []

        async def reader():
            async for c in turns.stream(prep):
                got.append(c)
        task = asyncio.create_task(reader())
        while not any(c is not HEARTBEAT and c[0] == "permission_request" for c in got):
            await asyncio.sleep(0.01)
        rid = next(c[1]["request_id"] for c in got if c is not HEARTBEAT and c[0] == "permission_request")
        assert await asyncio.to_thread(A.resolve_permission, rid, prep.session_id, "approve")
        while not any(c is not HEARTBEAT and c[0] == "token" for c in got):
            await asyncio.sleep(0.01)
        res = await asyncio.to_thread(turns.inject, prep.session_id, "顺便看下库存")
        await asyncio.wait_for(task, 5)
        return prep, got, res
    prep, got, res = asyncio.run(run())
    req = be.reqs[0]
    assert req.write is True and req.approve_writes is True and req.questions is True   # 审批档：真审批，不退只读
    assert res["accepted"] is True and res["item"]["text"] == "顺便看下库存"
    names = [c[0] for c in _frames(got)]
    assert names == ["start", "permission_request", "token", "injected", "token", "final"]
    assert perms and perms[0][2] == "Bash"
    assert _frames(got)[-1][1]["text"] == "批了+顺便看下库存"
    assert turns.inject(prep.session_id, "晚了")["accepted"] is False                 # 轮次结束后：排到下一轮


def test_remote_mode_without_permission_support_falls_back_to_readonly(monkeypatch):
    be = _StreamBackend([{"kind": "done", "text": "ok"}])             # 没声明 permissions
    _install(monkeypatch, be)
    p = turns.prepare({"message": "改", "approval": "remote", "plan_mode": False}, "a")
    assert p.req.write is False and "不支持逐步审批" in p.notice and p.approvals is False


def test_route_permission_for_external_card_checks_owner(monkeypatch, tmp_path):
    from app.core.errors import ServiceError
    from app.services import agent_console as ac
    from app.services.console_bridge import asks as A
    _route_env(monkeypatch, tmp_path, _StreamBackend([]))
    seen = []
    monkeypatch.setattr(A, "resolve_permission", lambda rid, sid, choice: seen.append((rid, choice)) or True)
    ac._remember_approval_owner("ext-p-abc", "alice@x.com")
    with pytest.raises(ServiceError) as exc:
        ac.chat_permission(ac.ChatPermissionBody(request_id="ext-p-abc", choice="approve"), "bob@x.com")
    assert exc.value.status_code == 403 and seen == []
    assert ac.chat_permission(ac.ChatPermissionBody(request_id="ext-p-abc", choice="approve"), "alice@x.com") == {"ok": True}
    assert seen == [("ext-p-abc", "approve")]


def test_console_brief_follows_the_session_owner(monkeypatch):
    """任务台模型位：新开的看全局；外部会话看它记下的那家；原生会话看说原生协议的那家。
    只有说原生协议的那家才给逐轮选模型（外部会话桥不认逐轮的模型）。"""
    from app.services import global_agent
    from app.services.agent_backends import registry

    native = SimpleNamespace(capabilities=lambda: Capabilities(native_console=True))
    external = SimpleNamespace(capabilities=lambda: Capabilities(native_console=False))
    backends = {"home": native, "claude": external, "codex": external}
    labels = {"home": "Home", "claude": "Claude Code", "codex": "Codex"}
    monkeypatch.setattr(registry, "ids", lambda: list(backends))
    monkeypatch.setattr(registry, "get", lambda i: backends[registry.normalize(i)])
    monkeypatch.setattr(registry, "current_id", lambda: "claude")
    monkeypatch.setattr(registry, "detect", lambda i, **kw: Detection(id=i, label=labels[i], ready=True, model=f"{i}-m"))
    monkeypatch.setattr("app.services.agent_backends.settings.models", lambda: {"codex": "gpt-x"})
    sid = store.new_id("codex")
    store.ensure_session(sid, "codex", "/tmp", "alice")

    new = global_agent.console_brief("")
    assert (new["agent"], new["chip"], new["display"], new["per_turn_model"]) == (
        "claude", "claude-m", "Claude Code · claude-m", False)
    ext = global_agent.console_brief(sid)
    assert (ext["agent"], ext["chip"], ext["display"]) == ("codex", "gpt-x", "Codex · gpt-x")   # ops 里指定的模型优先
    old = global_agent.console_brief("20261201-abc")                              # 原生会话
    assert (old["agent"], old["per_turn_model"]) == ("home", True)
    monkeypatch.setattr(registry, "detect", lambda i, **kw: Detection(id=i, label=labels[i], ready=True))
    bare = global_agent.console_brief("")
    assert (bare["chip"], bare["display"]) == ("Claude Code", "Claude Code")   # 不知道模型就写名字


@pytest.mark.parametrize("result,expected", [
    ({"is_error": True, "content": "private"}, "error"),
    ({"is_error": False, "content": "[工具返回错误]\n{\"ok\":false}"}, "error"),
    ({"is_error": False, "content": '{"results":[]}'}, "ok"),
    (None, "unknown"),
])
def test_one_shot_tool_state_is_persisted(monkeypatch, result, expected):
    class Task:
        id = "codex"
        async def run_task(self, req):
            events = [{"type": "tool_use", "name": "mcp_call_tool", "id": "c1", "input": {}}]
            if result is not None:
                events.append({"type": "tool_result", "tool_use_id": "c1", **result})
            return TaskResult(text="回答", events=events)

    _install(monkeypatch, Task(), current="codex")
    prep = turns.prepare({"message": "核实"}, "owner")
    frames = _frames(asyncio.run(_collect(prep)))
    last = [d for n, d in frames if n == "step"][-1]
    assert last["status"] == expected and last["id"] == "c1"
    assert store.detail(prep.session_id)["steps"] == [last]
    with store._conn() as conn:
        row = conn.execute("SELECT failed, answer FROM ext_turns WHERE session_id=?", (prep.session_id,)).fetchone()
    assert bool(row["failed"]) == (expected != "ok")
    assert row["answer"] == "回答"


def test_stream_tool_failure_precedes_done(monkeypatch):
    be = _StreamBackend([{"kind": "tool_start", "name": "ivyea_ops_call_tool", "id": "x"},
                         {"kind": "tool_end", "id": "x", "ok": True, "content": '{"ok":false,"error":"partial"}'},
                         {"kind": "done", "text": "部分数据"}])
    _install(monkeypatch, be)
    prep = turns.prepare({"message": "查数据"}, "owner")
    frames = _frames(asyncio.run(_collect(prep)))
    assert frames[-1][1]["text"] == "部分数据"
    assert store.detail(prep.session_id)["steps"][0]["status"] == "partial"


def test_long_failed_answer_carries_warning_in_next_prompt(monkeypatch):
    be = _StreamBackend([{"kind": "tool_start", "name": "kb", "id": "x"},
                         {"kind": "done", "text": "原文" * 3000}])
    _install(monkeypatch, be)
    prep = turns.prepare({"message": "查数据"}, "owner")
    asyncio.run(_collect(prep))
    assert "核对回执" in F.history_prompt(store.history(prep.session_id), "继续")
    assert store.detail(prep.session_id)["messages"][-1]["content"] == "原文" * 3000


def test_non_streaming_external_turn_keeps_engine_and_rejects_other_owner(monkeypatch, tmp_path):
    from app.core.errors import ServiceError
    from app.routers import ivyea_agent as router
    from app.services import agent_console as ac
    from app.core import security

    backend = _StreamBackend([{"kind": "done", "text": "答复"}])
    _route_env(monkeypatch, tmp_path, backend)
    monkeypatch.setattr(security, "is_admin", lambda: False)
    monkeypatch.setattr(router.svc, "chat", lambda *a: pytest.fail("不应转给原生服务"))
    first = router.chat(ac.ChatBody(message="分析"), None, ALICE["email"])
    assert first["ok"] and first["text"] == "答复"
    sid = first["session_id"]
    assert sid.startswith("ext-") and len(backend.reqs) == 1
    monkeypatch.setattr(turns.registry, "current_id", lambda: "ivyea")
    second = ac.ChatBody(message="继续", session_id=sid)
    with pytest.raises(ServiceError) as exc:
        router.chat(second, None, BOB["email"])
    assert exc.value.status_code == 403
    assert router.chat(second, None, ALICE["email"])["ok"]
    assert len(backend.reqs) == 2 and store.detail(sid)["turns"]["total"] == 2


def test_external_nonpersistent_and_tool_free_turns(monkeypatch, tmp_path):
    from app.routers import ivyea_agent as router
    from app.services import agent_console as ac
    from app.services.agent_backends.tuning import Options

    class Backend:
        def tuning(self, *a, **kw):
            return Options(("low",), "test", {"test": ("low",)})

        async def run_task(self, req):
            assert req.model == "test" and not req.persist
            return TaskResult("工具轮")

        async def generate(self, req):
            assert not req.retrieval and not req.persist
            assert req.reasoning_effort == ("low" if req.model else "")
            yield "纯文本"

    _route_env(monkeypatch, tmp_path, Backend())
    monkeypatch.setattr(router.svc, "chat", lambda *a: pytest.fail("不应转给原生服务"))
    for use_tools in (True, False):
        body = ac.ChatBody(message="分析", model="test", reasoning_effort="low",
                           use_tools=use_tools, persist=False, inject_retrieval=False)
        reply = router.chat(body, None, ALICE["email"])
        assert reply["text"] == ("工具轮" if use_tools else "纯文本")
    body = ac.ChatBody(message="建议", use_tools=False, persist=False, inject_retrieval=False)
    assert router.chat(body, None, ALICE["email"]) == {"ok": True, "text": "纯文本"}
    assert not store.listing(ALICE["email"], False)


@pytest.mark.parametrize("server,tid,result,settled", [
    ("ivyea-ops", "a", {"ok": True, "result": "x" * 3000}, True),
    ("ivyea-ops", "other", {"ok": True}, False),
    ("unrelated", "a", {"ok": True}, False),
    ("ivyea-ops", "a", {"ok": False, "error": "task_not_found"}, False),
    ("ivyea-ops", "a", {"ok": True, "pending": True, "task_id": "a"}, False),
    ("ivyea-ops", "a", {"ok": True, "task_id": "other"}, False),
    ("ivyea-ops", "a", {"data": "malformed"}, False),
    ("ivyea-ops", "a", {"ok": True}, False),
    ("ivyea-ops", "a", {"ok": True, "state": "partial", "result": "x" * 3000}, False),
])
def test_pending_requires_matching_task_receipt(monkeypatch, tmp_path, server, tid, result, settled):
    import json
    from app.routers import ivyea_agent as router
    from app.services.agent_backends import codex

    class Backend:
        async def run_task(self, req):
            ev = codex._Events()
            for key, source, name, args, data in (
                ("q1", "ivyea-ops", "bi_query", {}, {"ok": True, "pending": True, "task_id": "a"}),
                ("q2", "ivyea-ops", "ivyea_ops_task", {"task_id": "a"},
                 {"ok": True, "pending": True, "task_id": "a"}),
                ("q3", server, "ivyea_ops_task", {"task_id": tid}, result),
            ):
                ev.feed(json.dumps({"type": "item.completed", "item": {
                    "id": key, "type": "mcp_tool_call", "server": source, "tool": name, "arguments": args,
                    "status": "completed", "result": {"content": [{"type": "text", "text": json.dumps(data)}]},
                }}))
            return TaskResult(text="巡检结束", events=ev.events)

    _route_env(monkeypatch, tmp_path, Backend())
    result_frame = router.chat(router.ChatBody(message="查数据"), None, ALICE["email"])
    assert result_frame["ok"] is settled
    sid = result_frame["session_id"]
    assert ("核对回执" in store.history(sid)[-1]["content"]) == (not settled)
    steps = store.detail(sid)["steps"]
    assert [s["status"] for s in steps[:2]] == (["ok", "ok"] if settled else ["pending", "pending"])


def test_large_poll_receipts_match_on_both_claude_paths():
    import json
    from app.services.agent_backends.claude import _StreamJson
    frames = F.TurnFrames("s", "Claude")
    frames.feed({"kind": "tool_start", "id": "a", "name": "mcp__ops__bi_query"})
    frames.feed({"kind": "tool_end", "id": "a", "ok": True, "content": {
        "ok": True, "pending": True, "task_id": "job"}})
    frames.feed({"kind": "tool_start", "id": "b", "name": "mcp__ops__ivyea_ops_task",
                 "input": {"task_id": "job"}})
    result = json.dumps({"result": "detail" * 500, "ok": True, "tool": {"name": "bi_query"}})
    event = {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "b", "content": [{"type": "text", "text": result}]}]}}
    stream = _StreamJson()
    stream.feed(json.dumps(event))
    [end] = chat_events(event)
    assert stream.events[0]["content"] == end["content"] and "detail" not in end["content"]
    assert [d["status"] for _, d in frames.feed(end)] == ["ok", "ok"]

def test_replay_marks_omissions_and_carries_limited_query_scope():
    sid = "ext-test-replay"
    store.ensure_session(sid, "test", ".", "alice")
    old = store.begin_turn(sid, "oldest")
    store.finish_turn(sid, old, "old", [])
    n = store.begin_turn(sid, "比较" + "甲" * 4200 + "仅美国站")
    query = {"id": "abc", "server": "ivyea-ops-task", "name": "bi_query", "status": "ok",
             "args": {"start": "2026-12-01", "source": "web", "sids": "1,2", "token": "private",
                      "report_currency": "USD", "q": "exclude"}}
    steps = [query, {**query, "server": "other", "args": {"source": "foreign"}},
             {**query, "status": "error", "args": {"source": "failed"}}]
    answer = "结论" + "乙" * 6000 + "缺少退款凭证"
    store.finish_turn(sid, n, answer, steps)
    replay = F.history_prompt(store.history(sid, 1, include_sources=True), "改为英国站")
    assert all(x in replay for x in ("较早轮次已省略", "比较", "仅美国站", "中间省略", "缺少退款凭证",
                                     "bi_query", "2026-12-01", "web", "1,2", "改为英国站"))
    assert '"report_currency":"USD"' in replay and "不得扩大范围" in replay
    assert all(x not in replay for x in ("oldest", "private", "exclude", "foreign", "failed", answer))
    assert store.detail(sid)["messages"][-1]["content"] == answer
