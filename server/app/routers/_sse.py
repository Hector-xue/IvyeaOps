"""把服务层产出的事件流编码成 SSE —— 只有路由知道 SSE 这回事。

服务层（market_research / playbook_report / brain_front）产出事件字典，等得久时产出
``core.streaming.HEARTBEAT``；这里负责变成 ``data: {...}`` 和 ``:hb`` 注释行。
"""
from __future__ import annotations

import json
from typing import Any, AsyncGenerator

from fastapi.responses import StreamingResponse

from app.core.streaming import HEARTBEAT

# SSE comment line; clients ignore it but it keeps proxy/browser idle
# timers from killing the connection while we wait on slow CLI runners.
SSE_HEARTBEAT = ":hb\n\n"


def sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


async def encode(events: AsyncGenerator[Any, None]) -> AsyncGenerator[str, None]:
    """事件 → SSE 文本。

    **finally 里必须显式关掉内层**：外层生成器被关闭（用户点了停止 / 关了页面）时，
    Python 不会替你关它正在迭代的内层异步生成器 —— 内层要等垃圾回收才收尾，
    还在跑的采集和交叉验证就会继续烧接口额度。
    """
    try:
        async for ev in events:
            yield SSE_HEARTBEAT if ev is HEARTBEAT else sse(ev)
    finally:
        await events.aclose()


def named(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def encode_named(events: AsyncGenerator[Any, None]) -> AsyncGenerator[str, None]:
    """``(事件名, 数据)`` → 带 ``event:`` 行的 SSE（任务台那套流按事件名分派）。

    同 encode：外层被关时显式关掉内层。内层自己决定关掉意味着什么 —— 任务台外部智能体那一轮
    关掉的只是「有人在看」，干活的 task 照跑（见 services/console_bridge/turns）。
    """
    try:
        async for ev in events:
            yield SSE_HEARTBEAT if ev is HEARTBEAT else named(ev[0], ev[1])
    finally:
        await events.aclose()


def streaming_response(body: AsyncGenerator[str, None]) -> StreamingResponse:
    return StreamingResponse(
        body,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
