"""市场看板后台每日记录的总开关（ASIN 监控 + 大盘基准）。

只管「后台循环要不要去拉数」：手动刷新、立即记录、加监控时拉的第一笔都不看它 ——
那些是人点的，人就在屏幕前。设置存在 hub_settings 的 ``watch_auto_record``，默认开。
"""
from __future__ import annotations

from app.core import hub_settings

KEY = "watch_auto_record"


def enabled() -> bool:
    return bool(hub_settings.get(KEY, True))


def set_enabled(value: bool) -> bool:
    hub_settings.save({KEY: bool(value)})
    return enabled()
