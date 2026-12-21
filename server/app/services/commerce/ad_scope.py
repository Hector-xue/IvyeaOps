"""广告工单和桌面节点共享的授权范围。"""
from __future__ import annotations

import json
import time

from app.core import hub_settings
from app.services import lingxing_service as gw


def _scope():
    raw = str(hub_settings.get("lingxing_scope_stores") or "")
    return sorted({s.strip() for s in raw.replace("，", ",").split(",") if s.strip()})


def _guard(sid, bid):
    problems = []
    if sid not in _scope():
        problems.append("请先把店铺 SID 加入写入白名单")
    if not gw.is_operate_active():
        problems.append("写入开关关闭或已过期，请在工单页确认后开启")
    lo = float(hub_settings.get("lingxing_bid_floor") or .02)
    hi = float(hub_settings.get("lingxing_bid_ceiling") or 0)
    if bid < lo or hi > 0 and bid > hi:
        problems.append("测算出价超出竞价上下限，不能执行")
    return problems


def _approval_allowed(t):
    if t["type"] != "desk.form" or t["params"].get("app") != "ads_console":
        return True
    try:
        packet = json.loads(t["params"]["packet"])
        if time.time() >= packet["expires"] or not gw.is_operate_active() or packet["sid"] not in _scope():
            return False
        fields = packet["fields"]
        if packet["template"] == "ads.create":
            return not _guard(packet["sid"], float(fields["bid"]))
        if packet["template"] != "ads.change":
            return False
        if "bid" in fields and _guard(packet["sid"], float(fields["bid"])):
            return False
        cap = float(hub_settings.get("lingxing_max_change_pct") or 20)
        return all(0 < float(v) and abs(float(v) / float(packet["before"][k]) - 1) * 100 <=
                   (min(15, cap) if k == "bid" else cap) + 1e-9 for k, v in fields.items())
    except (KeyError, ValueError, TypeError, ZeroDivisionError):
        return False
