"""首次运行向导（routers/setup → services/setup_service）冒烟测试。

2026-12-08 解耦整改：安装流改为服务层产出纯文本行、路由加 ``data:`` 帧。前端按
``data: <行>`` 逐行显示，并认 ``__DONE__`` / ``__ERROR__`` 两个哨兵 —— 帧格式必须和以前逐字一致。
"""
from __future__ import annotations

import asyncio

from app.routers import setup as R
from app.services import setup_service as S


def _body(resp) -> str:
    async def run() -> str:
        return "".join([c if isinstance(c, str) else c.decode() async for c in resp.body_iterator])
    return asyncio.run(run())


def test_install_stream_frames_unknown_agent():
    resp = asyncio.run(R.install_stream("nope", "u"))
    assert resp.media_type == "text/event-stream"
    assert resp.headers["x-accel-buffering"] == "no"
    body = _body(resp)
    assert body.startswith("data: ERROR: unknown agent/component 'nope'.")
    assert body.endswith("\n\n") and body.count("\n\n") == 1


def test_install_stream_keeps_sentinels_and_blank_line(monkeypatch):
    async def fake(agent):
        for line in ("> npm install -g x", "", "✓ x installed successfully.", "__DONE__"):
            yield line
    monkeypatch.setattr(R, "_install_stream", fake)
    body = _body(asyncio.run(R.install_stream("x", "u")))
    assert body == ("data: > npm install -g x\n\n" "data: \n\n"
                    "data: ✓ x installed successfully.\n\n" "data: __DONE__\n\n")


def test_unknown_component_yields_error_sentinel():
    async def run() -> list[str]:
        return [line async for line in S._component_install_stream("nope")]
    lines = asyncio.run(run())
    assert lines[0].startswith("ERROR: unknown component 'nope'") and lines[-1] == "__ERROR__"


def test_status_shape(monkeypatch):
    from app.services import runners
    monkeypatch.setattr(runners, "_find_bin", lambda name: None)
    monkeypatch.setattr(S, "_ivyea_bin", lambda root=None: "/usr/local/bin/ivyea")
    out = R.setup_status("u")
    assert set(out) == {"needs_setup", "setup_done", "checks"}
    assert out["checks"]["agents"]["ivyea-agent"] is True and out["checks"]["any_agent_found"] is True
    assert S.update_progress() == dict(S._UPDATE_STATE)
