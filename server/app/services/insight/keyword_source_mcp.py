"""关键词数据源的公共底座：用户在「数据源」里接好的 MCP 服务器（Helium 10、西柚这类）。

只管三件事，和哪家无关：
  · 找配置 —— 按端点域名在已接入的自定义数据源里找（用户起什么名字都认得出来，不按 id 分叉）；
  · 调工具 —— 并发上限、失败分类（连不上 / 对方报错 / 回的不是数据）、调用记录；
  · 记花费 —— 每家的扣费口径不同，由适配器给一个 ``cost(tool, payload)``。

工具名、参数名、字段名一个都不在这里：各家的适配器（keyword_source_helium10 / _xiyou）自己管。
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

_log = logging.getLogger(__name__)

PARALLEL = 4
TOOL_TIMEOUT_S = 90.0


def find_config(host: str) -> Optional[Dict[str, Any]]:
    """已接入、已启用、端点域名是 host（或其子域）的那个自定义数据源；没有返回 None。"""
    from app.services import custom_source_registry as reg
    for item in reg.list_all(redact=True):
        if not item.get("enabled", True):
            continue
        h = (urlparse(str(item.get("url") or "")).hostname or "").lower()
        if h == host or h.endswith("." + host):
            return reg.get(reg.full_id(str(item.get("id"))))
    return None


class McpSession:
    """``data, err = await s.call(tool, args)``：失败不抛，照原话记下来。"""

    def __init__(self, state: Dict[str, Any], label: str, cost: Callable[[str, Any], int],
                 unwrap: Callable[[Any], Tuple[Any, Optional[str]]], on_spent: Optional[Callable[[int], None]]) -> None:
        self._state, self._label, self._cost, self._unwrap, self._on_spent = state, label, cost, unwrap, on_spent
        self._gate: Optional[asyncio.Semaphore] = None
        self._transport: List[str] = []
        self.calls: List[Dict[str, Any]] = []

    async def call(self, tool: str, args: Dict[str, Any],
                   timeout: Optional[float] = None) -> Tuple[Any, Optional[str]]:
        """``timeout``：这一次单独放宽（秒），默认 :data:`TOOL_TIMEOUT_S`。"""
        from app.services import custom_source_mcp as mcp
        limit = timeout or TOOL_TIMEOUT_S
        if self._gate is None:
            self._gate = asyncio.Semaphore(PARALLEL)
        kind: Optional[str] = None
        payload: Any = None
        async with self._gate:
            try:
                payload = await asyncio.wait_for(mcp.call_tool(self._state, tool, args, **({"timeout": timeout} if timeout else {})), limit)
                err: Optional[str] = None
            except asyncio.TimeoutError:
                err, kind = f"{tool} 超时（{int(limit)} 秒）", "transport"
            except mcp.CustomSourceError as exc:
                msg = str(exc)
                err, kind = f"{tool}：{msg[:200]}", ("transport" if msg.startswith("连接失败") else "service")
        data = None
        if err is None:
            data, err = self._unwrap(payload)
            if err:
                kind = "service"
        if err:
            _log.warning("%s/%s failed (%s): %s", self._label, tool, kind, err[:200])
            if kind == "transport":
                self._transport.append(err)
        ok = err is None
        self.calls.append({"tool": tool, "ok": ok, "cost": self._cost(tool, payload) if ok else 0,
                           "error": None if ok else str(err)[:200], "kind": kind})
        if self._on_spent:
            self._on_spent(self.spent())
        return (data if ok else None), err

    async def many(self, jobs: Sequence[Tuple[str, Dict[str, Any]]]) -> List[Tuple[Any, Optional[str]]]:
        return list(await asyncio.gather(*(self.call(t, a) for t, a in jobs)))

    def spent(self) -> int:
        return sum(c["cost"] for c in self.calls)

    def unreachable(self, *errors: Optional[str]) -> Optional[str]:
        wanted = {e for e in errors if e}
        bad = [e for e in self._transport if not errors or e in wanted]
        if not bad:
            return None
        return f"连不上 {self._label}（{bad[0][:120]}）：是网络或对方服务的问题，不是这个词 / ASIN 没数据，稍后重试"


@asynccontextmanager
async def open_session(host: str, label: str, cost: Callable[[str, Any], int],
                       unwrap: Callable[[Any], Tuple[Any, Optional[str]]],
                       on_spent: Optional[Callable[[int], None]] = None) -> AsyncIterator[McpSession]:
    from app.services import custom_source_mcp as mcp
    cfg = find_config(host)
    if cfg is None:
        raise RuntimeError(f"没接入 {label}：到「系统配置 → 数据源」添加 {label}（端点 {host}）")
    try:
        async with mcp.session({**cfg, "timeout": max(float(cfg.get("timeout") or 0), TOOL_TIMEOUT_S)}) as state:
            yield McpSession(state, label, cost, unwrap, on_spent)
    except mcp.CustomSourceError as exc:      # 登录过期 / 令牌换不出来：照原话给出下一步
        raise RuntimeError(f"{label} 连不上：{exc}") from exc
