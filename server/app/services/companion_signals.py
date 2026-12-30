"""仅记录已登记任务台 SSE 的状态信号，不记录对话、标题、附件或调用内容。"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict

from app.core.config import settings

_LOCK = threading.Lock()
_LAST = OrderedDict()


def observe(sid: str, state: str, turn: str):
    with _LOCK:
        key = (settings.data_dir, sid)
        if state != "start" and _LAST.get(key, ())[:2] != (turn, "start"):
            return
        _LAST[key] = (turn, state, time.time())
        _LAST.move_to_end(key)
        while len(_LAST) > 128:
            _LAST.popitem(last=False)


def latest():
    with _LOCK:
        return {sid: signal for (directory, sid), signal in _LAST.items() if directory == settings.data_dir}
