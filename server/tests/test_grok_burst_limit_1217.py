"""2026-12-17：Grok 免费档的短时限流。

「AI 额度」读到的是周额度（当时 3%），跑起来却说「You’ve reached your free Grok Build usage limit for now」：
免费档另有一个计费接口不给的短窗口（实测约 1.5–2 分钟放行）。这里锁住：
- 认出来是短时限流（不是周额度用完），报错去掉它自己钩子配置的噪音行，带上约 2 分钟后的重置时间；
- 还没干出东西就撞上的，等一会儿自动重跑；干到一半的不重跑（可能已经改了文件）；
- 撞过一次，额度面板照实标「刚撞过」，成功一次就清掉。
"""
from __future__ import annotations

import asyncio
import json
import time

import pytest

BURST = ("Hooks loaded with 2 errors. See /hooks or grok inspect.\n"
         "Error: You’ve reached your free Grok Build usage limit for now. Get SuperGrok for much higher limits, "
         "or try again later: https://grok.com/super")


class _Run:
    def __init__(self, stderr: str = "", returncode: int = 1) -> None:
        self.stderr, self.returncode = stderr, returncode


@pytest.fixture(autouse=True)
def _clean_hits():
    from app.services.agent_backends import limits
    limits._hits.clear()
    yield
    limits._hits.clear()


def test_burst_is_a_limit_with_reset_time_and_without_hook_noise():
    from app.services.agent_backends.grok import BURST_RESET_S, _Events
    from app.services.agent_backends.protocol import AgentError
    ev = _Events()
    assert ev.burst(_Run(BURST)) and ev.untouched()
    before = time.time()
    with pytest.raises(AgentError) as exc:
        ev.raise_if_failed(_Run(BURST))
    e = exc.value
    assert e.kind == "limit"
    assert e.resets_at and before + BURST_RESET_S - 5 <= e.resets_at <= time.time() + BURST_RESET_S + 5
    assert "免费档短时限流" in str(e) and "Hooks loaded" not in str(e)


def test_weekly_limit_is_not_mistaken_for_burst():
    from app.services.agent_backends.grok import _Events
    ev = _Events()
    ev.feed(json.dumps({"type": "result", "subtype": "error", "is_error": True, "result": "You've hit your usage limit"}))
    assert not ev.burst(_Run())


def test_untouched_only_before_any_output():
    from app.services.agent_backends.grok import _Events
    ev = _Events()
    ev.feed(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "我先看一下"}]}}))
    assert not ev.untouched()
    ev = _Events()
    ev.feed(json.dumps({"type": "tool_call", "subtype": "started", "tool_call": {"readToolCall": {"args": {}}}}))
    assert not ev.untouched()


def _fake_runs(monkeypatch, outcomes):
    """把 _run_once 换成按顺序吐结果的假货；outcomes 里 "burst" / "burst_after_text" / "ok"。"""
    from app.services.agent_backends import grok
    calls: list[float] = []
    sleeps: list[float] = []

    async def run_once(self, prompt, *, cwd, timeout, extra, rules, on_progress):
        calls.append(timeout)
        kind = outcomes[len(calls) - 1]
        ev = grok._Events()
        if kind == "ok":
            ev.feed(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "好了"}]}}))
            ev.feed(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "好了"}))
            return _Run("", 0), ev
        if kind == "burst_after_text":
            ev.feed(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "改了一半"}]}}))
        return _Run(BURST), ev

    async def fake_sleep(s):
        sleeps.append(s)

    monkeypatch.setattr(grok.GrokBackend, "_run_once", run_once)
    monkeypatch.setattr(grok.asyncio, "sleep", fake_sleep)
    return calls, sleeps


def test_burst_before_any_output_is_retried_then_succeeds(monkeypatch):
    from app.services.agent_backends import grok, limits
    limits._note_hit("grok", "免费档短时限流撞上了", time.time() + 100)
    calls, sleeps = _fake_runs(monkeypatch, ["burst", "ok"])
    progress: list[tuple[str, object]] = []
    ev = asyncio.run(grok.GrokBackend()._run("p", cwd="/x", timeout=600, extra=[],
                                             on_progress=lambda k, v: progress.append((k, v))))
    assert ev.ok and len(calls) == 2
    assert sleeps == list(grok.BURST_WAITS[:1])
    assert any(k == "step" and "自动再试" in str(v) for k, v in progress)
    assert limits.recent_hit("grok") is None, "成功一次就把「刚撞过」清掉"


def test_burst_after_output_is_not_rerun(monkeypatch):
    from app.services.agent_backends import grok
    from app.services.agent_backends.protocol import AgentError
    calls, sleeps = _fake_runs(monkeypatch, ["burst_after_text", "ok"])
    with pytest.raises(AgentError) as exc:
        asyncio.run(grok.GrokBackend()._run("p", cwd="/x", timeout=600, extra=[]))
    assert exc.value.kind == "limit" and exc.value.resets_at
    assert len(calls) == 1 and sleeps == [], "干到一半撞上的不整段重跑（可能已经改了文件）"


def test_text_generation_reruns_even_after_partial_output(monkeypatch):
    """写字没有副作用：长提示词答到一半被掐断（实测会这样）也整段重来。"""
    from app.services.agent_backends import grok
    calls, sleeps = _fake_runs(monkeypatch, ["burst_after_text", "ok"])
    ev = asyncio.run(grok.GrokBackend()._run("p", cwd="/x", timeout=600, extra=[], rerun_ok=True))
    assert ev.ok and len(calls) == 2 and ev.answer() == "好了"


def test_retries_stop_before_the_deadline(monkeypatch):
    from app.services.agent_backends import grok
    from app.services.agent_backends.protocol import AgentError
    calls, sleeps = _fake_runs(monkeypatch, ["burst", "burst", "burst", "burst"])
    with pytest.raises(AgentError):
        asyncio.run(grok.GrokBackend()._run("p", cwd="/x", timeout=60, extra=[]))
    assert len(calls) == 1 and sleeps == [], "剩下的时间不够等一轮就不等"


def test_quota_view_marks_recent_hit(monkeypatch, tmp_path):
    from app.services.agent_backends import limits
    from app.services.quota import service
    monkeypatch.setattr(service, "_path", lambda: tmp_path / "quota.json")
    monkeypatch.setitem(service._state, "loaded", False)
    limits.limit_error("grok", "Grok", "x", resets_at=time.time() + 120, what="免费档短时限流撞上了")
    row = next(p for p in service.view()["providers"] if p["id"] == "grok")
    assert row["hit"] and row["hit"]["what"] == "免费档短时限流撞上了" and row["hit"]["until"]
    assert service.reset_at_for_agent("grok") == pytest.approx(row["hit"]["until"])
    other = next(p for p in service.view()["providers"] if p["id"] == "claude")
    assert other["hit"] is None


def test_recent_hit_expires():
    from app.services.agent_backends import limits
    limits._note_hit("codex", "额度用完了", None)
    assert limits.recent_hit("codex")
    assert limits.recent_hit("codex", now=time.time() + limits.HIT_TTL + 1) is None
    limits._note_hit("codex", "额度用完了", time.time() + 10)
    assert limits.recent_hit("codex", now=time.time() + 11) is None


def test_free_grok_snapshot_carries_note(monkeypatch):
    from app.services.quota import proc
    from app.services.quota.providers import grok as qgrok

    async def rpc(*a, **k):
        return {2: {"result": {"_meta": {}}},
                3: {"result": {"subscription_tier": "Free", "config": {
                    "creditUsagePercent": 3.0,
                    "currentPeriod": {"type": "USAGE_PERIOD_TYPE_WEEKLY", "end": "2026-12-23T02:03:06+00:00"}}}}}
    monkeypatch.setattr(proc, "rpc", rpc)
    snap = asyncio.run(qgrok.Grok().fetch("/nonexistent/grok"))
    assert snap.windows and snap.windows[0].used_pct == 3.0
    assert "短时限流" in snap.note


def test_writers_put_primary_first_and_limited_last():
    from app.services.bots.scheduler import writers
    rs = [
        {"id": "ivyea", "kind": "agent", "ready": True, "caps": {"text": True}},
        {"id": "grok", "kind": "agent", "ready": True, "caps": {"text": True}, "primary": True},
        {"id": "claude", "kind": "agent", "ready": True, "caps": {"text": True}},
        {"id": "p-x", "kind": "agent", "ready": True, "caps": {"text": True}, "persona": {"engine": "claude"}},
        {"id": "ops", "kind": "program", "ready": True, "caps": {}},
        {"id": "hermes", "kind": "agent", "ready": False, "caps": {"text": True}},
    ]
    assert writers(rs) == ["grok", "ivyea", "claude"]
    assert writers(rs, lambda b: b == "grok") == ["ivyea", "claude", "grok"]

