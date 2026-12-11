"""全局 Agent 相关的配置读取。配置项本身登记在 core/hub_settings 的 _DEFAULTS 里。

- ``global_agent``      全局 Agent 的 id；不设置 = ivyea，行为与加这个功能之前完全一样。
- ``agent_models``      各家用哪个模型（JSON 对象 {"claude": "opus", ...}），空 = 用那家自己的默认。
- ``agent_cli_concurrency`` 每家同时最多几个子进程。
"""
from __future__ import annotations

import json
import logging

logger = logging.getLogger("ivyea.services.agent_backends.settings")

from .catalog import builtin_id

#: 没选过全局智能体 = 随 ops 打包的那一家（老用户升级后行为不变）
DEFAULT_AGENT = builtin_id()


def selected() -> str:
    try:
        from app.core import hub_settings
        value = str(hub_settings.get("global_agent") or "").strip().lower()
    except Exception:  # noqa: BLE001
        logger.debug("读 global_agent 失败（旁路）", exc_info=True)
        value = ""
    return value or DEFAULT_AGENT


def audit_default() -> str:
    """审计（ASIN / 广告）「自动」的首选 = 全局智能体。

    以前先看 ``audit_default_runner``（单独给审计指定），2026-12-10 起该键下线：界面上从没有过这一项，
    生产里的值是早年迁移写进去的 ``ivyea-agent``，结果换了全局智能体审计还跑在 IvyeaAgent 上
    （用户：「分析工具里的 agent 怎么还是显示 IvyeaAgent，没跟着全局走」）。没换过全局的老装机，
    全局默认就是随包那一家，行为和以前一样。
    """
    return selected()


def models() -> dict[str, str]:
    try:
        from app.core import hub_settings
        raw = hub_settings.get("agent_models") or ""
    except Exception:  # noqa: BLE001
        return {}
    if isinstance(raw, dict):
        data = raw
    else:
        try:
            data = json.loads(str(raw) or "{}")
        except ValueError:
            logger.warning("agent_models 不是合法 JSON，按空处理")
            return {}
    return {str(k): str(v).strip() for k, v in data.items() if isinstance(data, dict) and str(v).strip()}


def agent_model(agent_id: str) -> str:
    return models().get(agent_id, "")
