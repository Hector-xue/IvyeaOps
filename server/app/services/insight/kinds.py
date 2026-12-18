"""把所有报告类型注册进 jobs.KINDS（各模块 import 时自注册）。路由和智能体桥接都先调 load()。"""
from __future__ import annotations


def load() -> None:
    from app.services.insight import deep, keywords, market, playbook  # noqa: F401
    from app.services.insight.spec import report  # noqa: F401  —— 产品定义（规格级选品）
