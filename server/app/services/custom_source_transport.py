"""自定义数据源的传输层分派：MCP（http / sse）和 REST 是同一份协议 —— ``session(cfg)`` + ``call_tool(state, tool, args)``
（+ ``list_tools(state)`` / ``probe(cfg)``）。provider / 配置页只认这里，不认具体哪种；加一种传输 = 写一个同协议的模块、在 ``_MODULES`` 登记。
"""
from __future__ import annotations

from types import ModuleType
from typing import Any, Dict


def _modules() -> Dict[str, ModuleType]:
    from app.services import custom_source_mcp, custom_source_rest
    return {"http": custom_source_mcp, "sse": custom_source_mcp, "rest": custom_source_rest}


def module_for(cfg: Dict[str, Any]) -> ModuleType:
    transport = str(cfg.get("transport") or "http").strip().lower()
    return _modules().get(transport) or _modules()["http"]


def is_rest(cfg: Dict[str, Any]) -> bool:
    return str(cfg.get("transport") or "").strip().lower() == "rest"


def session(cfg: Dict[str, Any]):
    return module_for(cfg).session(cfg)


async def call_tool(state: Dict[str, Any], tool: str, arguments: Dict[str, Any], **kw: Any) -> Any:
    return await module_for(state.get("cfg") or {}).call_tool(state, tool, arguments, **kw)


async def list_tools(state: Dict[str, Any]) -> list:
    return await module_for(state.get("cfg") or {}).list_tools(state)


async def probe(cfg: Dict[str, Any]) -> Dict[str, Any]:
    return await module_for(cfg).probe(cfg)
