"""服务层流式事件的公共约定（与传输无关）。

服务层的流产出事件字典；等得久、暂时没新事件时产出 ``HEARTBEAT``。路由负责把它们编码成
SSE（事件 → ``data: {...}``，HEARTBEAT → ``:hb`` 注释行），见 routers/_sse.py。
"""
from __future__ import annotations

#: 「这会儿没有新事件，但连接还活着」的标记。用 ``is`` 比较。
HEARTBEAT = object()
