"""以所选站点均已结束的最后一个自然日作为跨店铺可比截止日。"""
from datetime import datetime, timedelta
import time
from app.core import marketplaces


def zone(store):
    code = store.get("country") or store.get("code") or store.get("site") or ""
    return marketplaces.tzinfo(store.get("marketplace_id"), country=code, code=code)


def today(stores, stamp=None):
    now = time.time() if stamp is None else stamp
    return min((datetime.fromtimestamp(now, zone(s)).date() for s in stores),
               default=datetime.fromtimestamp(now).date())


def quality(day, stamp, stores, now=None):
    now = time.time() if now is None else now
    current = today(stores, now)
    if day >= current.isoformat():
        return "provisional"
    if today(stores, stamp).isoformat() <= day:
        return "unconfirmed"
    return "complete"


def needs_refresh(day, stamp, stores, now=None):
    now = time.time() if now is None else now
    state = quality(day, stamp, stores, now)
    if state == "unconfirmed":
        return True
    if state == "provisional":
        return now - stamp >= 3600
    return day >= (today(stores, now) - timedelta(days=3)).isoformat() and now - stamp >= 21600
