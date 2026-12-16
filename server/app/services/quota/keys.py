"""按量计费那几家的 API Key 从哪来：系统配置里各个模型槽（IvyeaAgent 主脑、助手、看图、Hermes…）
谁选了这家厂商、填了 Key，就用谁的。不认是哪个槽、哪个功能 —— 只看「厂商 = 这家」。

只用来读余额（厂商自己公开的余额接口），Key 不往别处带、不落盘、不进日志。
"""
from __future__ import annotations

from typing import List

#: 系统配置里成套的模型槽：<前缀>_provider / <前缀>_api_key
SLOTS = ("ivyea_agent", "assistant", "vision", "hermes", "hermes_fallback")
#: 老版本单独存的 Key（厂商 → 键名）
LEGACY = {"deepseek": "deepseek_api_key"}


def api_keys(vendor: str) -> List[str]:
    """选了这家厂商的各个槽里填的 Key（去重，按槽的顺序）。"""
    from app.core import hub_settings
    out: List[str] = []
    for slot in SLOTS:
        if str(hub_settings.get(f"{slot}_provider") or "").strip().lower() != vendor:
            continue
        key = str(hub_settings.get(f"{slot}_api_key") or "").strip()
        if key and key not in out:
            out.append(key)
    legacy = LEGACY.get(vendor)
    if legacy:
        key = str(hub_settings.get(legacy) or "").strip()
        if key and key not in out:
            out.append(key)
    return out
