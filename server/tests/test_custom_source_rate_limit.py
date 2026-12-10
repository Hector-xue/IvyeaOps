"""自定义数据源撞限流：按对方说的等一会儿重试一次，并记住这个端点每分钟的上限，之后先排队不再撞。

Helium 10 官方 MCP 每分钟 60 次；自动配置一轮、看板一次刷新都可能超。以前撞上就是一条报错、那张卡片「—」。
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List

import pytest

from app.services import custom_source_mcp as mcp


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    mcp._recent.clear()
    mcp._learned_cap.clear()
    mcp._pace_locks.clear()
    slept: List[float] = []

    async def _sleep(s):
        slept.append(s)

    monkeypatch.setattr(mcp.asyncio, "sleep", _sleep)
    return slept


def _state() -> Dict[str, Any]:
    return {"cfg": {"url": "https://mcp.example.com/mcp"}, "seq": 0, "session_id": ""}


def test_rate_limited_call_waits_retries_and_learns_the_cap(monkeypatch, _clean):
    seen: List[str] = []

    async def _once(state, tool, args):
        seen.append(tool)
        if len(seen) == 1:
            raise mcp.RateLimited("HTTP 429", retry_after=7)
        return {"ok": True}

    monkeypatch.setattr(mcp, "_call_tool_once", _once)
    assert asyncio.run(mcp.call_tool(_state(), "t", {})) == {"ok": True}
    assert seen == ["t", "t"] and 7 in _clean
    assert mcp._learned_cap["mcp.example.com/mcp"] >= 5


def test_second_rate_limit_is_reported_in_plain_words(monkeypatch):
    async def _once(state, tool, args):
        raise mcp.RateLimited("HTTP 429")

    monkeypatch.setattr(mcp, "_call_tool_once", _once)
    with pytest.raises(mcp.CustomSourceError, match="限流"):
        asyncio.run(mcp.call_tool(_state(), "t", {}))


def test_rate_limit_text_inside_a_tool_error_is_recognised():
    with pytest.raises(mcp.RateLimited) as e:
        mcp._raise_if_rate_limited("t", "Rate limit exceeded, retry after 12s")
    assert e.value.retry_after == 12
    mcp._raise_if_rate_limited("t", "ASIN not found")        # 别的错误不算限流


def test_learned_cap_makes_later_calls_wait(monkeypatch, _clean):
    key = "mcp.example.com/mcp"
    mcp._learned_cap[key] = 2

    async def go():
        for _ in range(3):
            await mcp._pace(key)

    # 假 sleep 不推进时间：第三次排队时会一直等，所以让 sleep 把窗口清掉
    async def _sleep(s):
        _clean.append(s)
        mcp._recent[key].clear()

    monkeypatch.setattr(mcp.asyncio, "sleep", _sleep)
    asyncio.run(go())
    assert len(_clean) == 1 and _clean[0] > 0


def test_unlearned_endpoints_are_never_delayed(_clean):
    async def go():
        for _ in range(100):
            await mcp._pace("fresh.example.com/mcp")

    asyncio.run(go())
    assert _clean == []
