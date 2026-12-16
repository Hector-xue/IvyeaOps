"""填了 Key 就把市场数据 MCP 自动接成数据源（目前：SIF）。

SIF 以前只把 Key 同步给 IvyeaAgent，IvyeaOps 自己的看板 / 调研 / 打法用不了它 —— 下拉里
永远灰着。它本身就是一台 MCP 服务器，和用户自己添加的自定义源没有区别：这里用同一套
自动配置（tools/list → 挑工具 → 真调一次 → 按真实返回生成映射）把它注册成数据源，
能接的板块自动接上，接不上的在报告里写明。

在后台跑：自动配置要真调几十次工具，不能卡住「保存」这个请求。结果写进注册表的 note，
系统配置里看得到。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

# 自动接成的 id 只在总清单登记一处
from app.services.source_builtins import BY_ID as _CATALOG

logger = logging.getLogger("ivyea.services.auto_wire_sources")

SIF = {"id": _CATALOG["sif"].custom_id, "name": "SIF", "url": "https://mcp.sif.com/mcp", "transport": "http"}
_SAMPLE = {"sample_keyword": "yoga mat", "sample_asin": "B0BDHWDR12", "marketplace": "US"}
_running: Dict[str, "asyncio.Task"] = {}


def _sync_relay() -> None:
    try:
        from app.services.hermes_config_sync import sync_agent_relay
        sync_agent_relay()
    except Exception:  # noqa: BLE001 —— 旁路
        logger.warning("IvyeaAgent 数据源中转同步失败", exc_info=True)


def _summary(report: Dict[str, Any]) -> str:
    ok = [c["label"] for c in report.get("capabilities") or [] if c.get("ok")]
    bad = [c["label"] for c in report.get("capabilities") or [] if not c.get("ok")]
    if not ok:
        return "自动接入没成功：" + (str(report.get("error") or "") or "没有能用的工具")
    return f"已自动接入 {len(ok)} 项（{'、'.join(ok[:6])}）" + (f"；接不上 {len(bad)} 项" if bad else "")


async def wire_sif(key: str) -> Optional[Dict[str, Any]]:
    """有 Key：自动配置并保存成自定义源；Key 清空：删掉这一条。返回报告（测试和日志用）。"""
    from app.services import custom_source_autoconfig as auto
    from app.services import custom_source_mcp as mcp
    from app.services import custom_source_registry as registry

    key = (key or "").strip()
    if not key:
        if registry.delete(registry.full_id(SIF["id"])):
            _sync_relay()
        return None
    cfg = registry.hydrate({**SIF, "enabled": True, "auth": {"mode": "auto", "value": key}})
    try:
        out = await auto.autoconfigure(cfg, _SAMPLE["sample_keyword"], _SAMPLE["sample_asin"], _SAMPLE["marketplace"])
    except mcp.CustomSourceError as exc:
        report = {"ok": False, "error": str(exc), "capabilities": []}
        logger.info("SIF 自动接入失败：%s", exc)
        return report
    except Exception as exc:  # noqa: BLE001 — 网络 / 对方故障，不影响保存 Key 本身
        logger.warning("SIF 自动接入出错：%s", exc)
        return {"ok": False, "error": str(exc), "capabilities": []}
    report = out["report"]
    source = {**out["source"], "note": _summary(report)}
    if source.get("capabilities"):
        registry.save(source)
        _sync_relay()
    logger.info("SIF 自动接入：%s", source["note"])
    return report


def schedule_sif(key: str) -> None:
    """保存设置后调用：在后台跑，同一时间只跑一个（连点两次保存不重复扣点）。"""
    old = _running.get("sif")
    if old and not old.done():
        old.cancel()
    try:
        _running["sif"] = asyncio.get_running_loop().create_task(wire_sif(key))
    except RuntimeError:
        logger.debug("没有运行中的事件循环，SIF 自动接入跳过")
