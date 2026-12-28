"""按已处理工单核对调整后的整天指标。缺报表、缺行和零值分开。"""

import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from app.services.bi import business_time
from app.services.warehouse import store
from . import shop_reports


def key(row):
    return tuple(row.get(k) for k in ("shop", "site", "profile_id", "campaign_id", "group_id", "id", "word", "currency"))


def series(rev, scope, since):
    start = max(1, (datetime.now(timezone.utc).date() - since).days + 2)
    daily = {}
    for payload, stamp in store.observations(shop_reports._key(rev, scope)[0], start):
        if payload.get("revision") != 2:
            continue
        data = payload["data"]
        dates = data.get("period")
        if not dates or len(dates) != 2 or dates[0] != dates[1]:
            continue
        day = date.fromisoformat(dates[0])
        rows = {}
        for r in data["rows"]:
            # 以业务站点日历核对完整自然日。观察时间不证明供应商已结清广告归因。
            if day >= datetime.fromtimestamp(stamp, business_time.zone(r)).date():
                continue
            k = key(r)
            rows[k] = None if k in rows else r
        daily[day] = rows
    return daily


def summarize(day, history, row):
    result = []
    for days in (3, 7, 14):
        dates = [day + timedelta(days=i) for i in range(1, days + 1)]
        seen = [history.get(d, {}).get(key(row)) for d in dates]
        n = sum(bool(x) for x in seen)
        metrics = {}
        if n == days and row.get("currency"):
            for field in ("clicks", "ads_cost", "ads_orders", "ads_sales", "impressions"):
                if all(x.get(field) is not None for x in seen):
                    metrics[field] = math.fsum(x[field] for x in seen)
            if metrics.get("ads_sales", 0) > 0 and "ads_cost" in metrics:
                metrics["acos"] = metrics["ads_cost"] / metrics["ads_sales"]
        result.append(
            {"days": days, "start": str(dates[0]), "end": str(dates[-1]), "coverage": n, "metrics": metrics}
        )
    return result


def attach(rev, tasks):
    pending = defaultdict(list)
    for task in tasks:
        if task["status"] != "done" or task["report"] == "settlement":
            continue
        scope = task["report"].split("_")[0] + "_1d"
        zone = business_time.zone(task["candidate"]["row"])
        day = datetime.fromtimestamp(task["updated"], zone).date()
        task["daily"] = scope
        pending[scope].append((day, task))
    for scope, items in pending.items():
        observed = series(rev, scope, min(day for day, _ in items))
        for day, task in items:
            task["follow"] = summarize(day, observed, task["candidate"]["row"])
    shop_reports.check_grant(rev)
    return tasks
