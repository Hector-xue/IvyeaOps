"""报告类板块（市场调研 / 打法推荐）共用的数据源选择与流式合成工具。

这几段原来在 routers/market.py 和 routers/playbook.py 里各抄一份，只差一个
``_SURFACE`` 字符串（2026-12-08 解耦整改，见 docs/decisions/0062）。
"""
from __future__ import annotations

import asyncio
import logging
from typing import AsyncGenerator, List

from app.services import sorftime_service
from app.services.data_gateway import member, views

logger = logging.getLogger("ivyea.services.report_sources")

#: 流式事件里「这会儿没有新事件，但连接还活着」的标记（定义在 core.streaming，各服务共用）。
HEARTBEAT_INTERVAL_S = 10.0


_DATA_SOURCES = {"sorftime", "sellersprite"}
def normalize_data_source(data_source: str) -> str:
    value = (data_source or "sorftime").strip().lower()
    if value not in _DATA_SOURCES and value not in member.LABELS:
        from app.services import custom_source_registry
        if not custom_source_registry.is_custom(value):
            raise ValueError(f"unsupported data source: {value}")
    return value


def pipeline_for(data_source: str):
    """Data-collection service for the selected source. All expose
    keyword_pipeline / asin_pipeline(query, marketplace, on_progress) -> (data, errors).

    自定义源返回的是 CustomProvider 实例而不是模块 —— 方法名一致，调用方无感。"""
    value = normalize_data_source(data_source)
    if value in member.LABELS:
        return views.Stored(value)
    from app.services import custom_source_provider
    custom = custom_source_provider.provider_for(value)
    if custom:
        return custom
    if value not in _DATA_SOURCES:
        raise ValueError("所选来源已停用，未改用其他接口")
    if value == "sellersprite":
        from app.services import sellersprite_service
        return sellersprite_service
    return sorftime_service


def source_label(data_source: str) -> str:
    """Human name of the data source for the report's 数据声明."""
    value = normalize_data_source(data_source)
    from app.services import custom_source_registry
    if value in member.LABELS:
        return member.LABELS[value]
    cfg = custom_source_registry.get(value)
    if cfg:
        # 报告的「数据声明」必须写真实来源名。挂个 "自定义" 等于把出处抹掉，
        # 事后没人能回答这份报告的数字是哪来的。
        return str(cfg.get("name") or value)
    return {"sellersprite": "卖家精灵", "sorftime": "Sorftime"}.get(value, value)


def cross_list(primary: str, extra: List[str], mode: str = "keyword", *, surface: str) -> List[str]:
    """主数据源排第一，其余去重、只留已配置好且这个模式下能出可比数的；凑不够两家返回空。"""
    if primary in member.LABELS:
        return []
    from app.services import cross_source
    ready = {s["id"] for s in cross_source.configured(surface) if mode in s.get("modes", ["keyword", "asin"])}
    out = [primary]
    for raw in extra or []:
        try:
            sid = normalize_data_source(raw)
        except ValueError:
            continue
        if sid not in out and sid in ready:
            out.append(sid)
    return out if len(out) >= 2 else []


def has_collected_data(data: object) -> bool:
    if isinstance(data, dict):
        return any(has_collected_data(value) for value in data.values())
    if isinstance(data, (list, tuple)):
        return any(has_collected_data(value) for value in data)
    return data not in (None, "")


async def stream_synthesis(
    gen_factory,
    heartbeat_interval: float = HEARTBEAT_INTERVAL_S,
) -> AsyncGenerator[tuple[str, str, str], None]:
    """Drive an async synthesis generator via a queue, interleaving SSE
    heartbeats.  Yields (kind, a, b) tuples where kind is 'chunk' or 'exc';
    the sentinel is signalled by StopAsyncIteration on the outer loop."""
    out_q: asyncio.Queue = asyncio.Queue()
    _SENTINEL = object()

    async def _producer() -> None:
        try:
            async for prov, chunk in gen_factory():
                await out_q.put(("chunk", prov, chunk))
        except Exception as exc:
            await out_q.put(("exc", exc, None))
        finally:
            await out_q.put((_SENTINEL, None, None))

    task = asyncio.create_task(_producer())
    try:
        while True:
            try:
                item = await asyncio.wait_for(out_q.get(), timeout=heartbeat_interval)
            except asyncio.TimeoutError:
                yield ("hb", None, None)
                continue
            kind, a, b = item
            if kind is _SENTINEL:
                return
            yield (kind, a, b)
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                logger.debug("task 失败（旁路，已忽略）", exc_info=True)
