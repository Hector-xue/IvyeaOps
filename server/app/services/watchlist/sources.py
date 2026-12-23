"""数据源选择：校验 data_source、取自定义 MCP 数据源的 provider。"""
from __future__ import annotations

from app.core.errors import ServiceError
from app.services.data_gateway import member, views
from app.services import custom_source_provider, custom_source_registry

BUILTIN = {"sorftime", "sellersprite"}


def data_source(value: str | None) -> str:
    source = (value or "sorftime").strip().lower()
    if source not in BUILTIN and source not in member.LABELS and not custom_source_registry.is_custom(source):
        raise ServiceError(400, f"unsupported data_source: {source}")
    return source


def custom(source: str):
    """已注册的自定义 MCP 数据源 → provider；内置三家一律返回 None。

    内置分支一行没动：自定义源只在它们**前面**短路。这样换源出问题时，
    排查范围永远只在新加的那一条路上。
    """
    if source in member.LABELS:
        return views.Stored(source)
    provider = custom_source_provider.provider_for(source)
    if not provider and source not in BUILTIN:
        raise ServiceError(409, "所选来源已停用，未改用其他接口")
    return provider
