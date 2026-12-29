"""接口预热和交互读取共用的店铺退避状态。"""
import json
import logging
import time
from typing import Any, Dict

from app.core.config import settings

logger = logging.getLogger(__name__)
_STATE_NAME = "cockpit_sync.json"


def paused(sid):
    return _read_state().get("shops", {}).get(str(sid), {}).get("until", 0) > time.time()


def observe(sid, active, failed, caller):
    state = _read_state()
    item = state.setdefault("shops", {}).setdefault(str(sid), {})
    now = time.time()
    if caller != "scheduled":
        item["used"] = now
    item["failures"] = item.get("failures", 0) + 1 if failed else 0
    item["empty"] = 0 if active or failed else item.get("empty", 0) + 1
    delay = 0
    if failed:
        delay = min(86400, 1800 * 2 ** min(6, item["failures"]))
    elif item["empty"] >= 2:
        delay = 21600 if now - item.get("used", 0) < 86400 else 86400
    elif caller == "scheduled" and now - item.get("used", 0) > 86400:
        delay = 10800
    item["until"] = now + delay
    _write_state(state)


def _state_path():
    return settings.data_dir / _STATE_NAME


def _read_state() -> Dict[str, Any]:
    try:
        return json.loads(_state_path().read_text("utf-8"))
    except Exception:  # noqa: BLE001 — 状态文件坏了不该让预热停摆
        return {}


def _write_state(state: Dict[str, Any]) -> None:
    try:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        path = _state_path()
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(path)
    except Exception:  # noqa: BLE001
        logger.debug("写 cockpit_sync 状态失败（旁路，已忽略）", exc_info=True)
