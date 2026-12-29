"""网关、账号归属和发送前复核共享的领星开关。"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.core import hub_settings as _hs

logger = logging.getLogger(__name__)


def is_master_enabled() -> bool:
    return _hs.get("lingxing_enabled") is True


def is_operate_active() -> bool:
    """Read all switches from one snapshot. Only an explicit empty expiry is indefinite."""
    cfg = _hs.load()
    if cfg.get("lingxing_enabled") is not True or cfg.get("lingxing_operate_enabled") is not True:
        return False
    exp = cfg.get("lingxing_operate_expires_at")
    if exp == "":
        return True
    if not isinstance(exp, str):
        return False
    try:
        if datetime.now(timezone.utc) < datetime.fromisoformat(exp):
            return True
    except (ValueError, TypeError, OverflowError):
        return False
    # Recheck the observed deadline under the settings lock. A slow reader
    # must not turn off the new grant if an administrator has just renewed it.
    try:
        _hs.save({"lingxing_operate_enabled": False, "lingxing_operate_expires_at": ""},
                 expected_operate_expiry=exp)
    except Exception as exc:  # noqa: BLE001
        logger.warning("写开关到期回写未完成，本次仍拒绝操作 (%s)", type(exc).__name__)
    return False
