"""用实际执行工单和完整日报复盘。外部请求无法填入天数、成败、花费或自动档。"""
from __future__ import annotations

import json
from decimal import Decimal
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

from app.core import hub_settings as hs
from app.core.errors import ServiceError
from app.services import lingxing_service as gw
from . import ad_rules as rules, ledger

SCHEMA = """
CREATE TABLE IF NOT EXISTS ad_watch(
 sid TEXT PRIMARY KEY, active INTEGER, permitted INTEGER, locks TEXT,
 since TEXT, error TEXT, synced REAL DEFAULT 0, promo INTEGER DEFAULT 1, last_try REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ad_observed(sid TEXT, day TEXT, run TEXT, PRIMARY KEY(sid,day));
CREATE TABLE IF NOT EXISTS ad_reports(sid TEXT, day TEXT, totals TEXT, stats TEXT, PRIMARY KEY(sid,day));
CREATE TABLE IF NOT EXISTS ad_actions(
 id TEXT PRIMARY KEY, sid TEXT, day TEXT, rule TEXT, entity TEXT, target REAL, actor TEXT, verified INTEGER DEFAULT 0, rolled INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS by_ad_day ON ad_actions(sid, day);
CREATE TABLE IF NOT EXISTS ad_reviews(id TEXT PRIMARY KEY, sid TEXT, rule TEXT, day TEXT, score TEXT);
CREATE TABLE IF NOT EXISTS ad_reserved(id TEXT PRIMARY KEY, sid TEXT, day TEXT, cents INTEGER, entity TEXT);
CREATE TABLE IF NOT EXISTS ad_state(sid TEXT, rule TEXT, tier TEXT, PRIMARY KEY(sid,rule));
CREATE TABLE IF NOT EXISTS ad_changes(sid TEXT, rule TEXT, tier TEXT, ts REAL, reason TEXT);
"""


def today():
    return datetime.now(timezone.utc).date()


def _day(n=0):
    return str(today() - timedelta(days=n))


@contextmanager
def db(write=False):
    with ledger.db() as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='ad_watch'").fetchone():
            c.executescript(SCHEMA)
        if write:
            c.execute("BEGIN IMMEDIATE")
        yield c


def _settings(c, sid):
    row = c.execute("SELECT * FROM ad_watch WHERE sid=?", (str(sid),)).fetchone()
    if not row:
        return {"sid": str(sid), "active": False, "permitted": False, "locks": [], "since": "",
                "error": "", "synced": 0, "promo": True, "last_try": 0}
    d = dict(row)
    d["locks"] = json.loads(d["locks"])
    for k in ("active", "permitted", "promo"):
        d[k] = bool(d[k])
    return d


def settings(sid):
    with db() as c:
        return _settings(c, sid)


def configure(sid, *, active, permitted, locks, confirmation=''):
    sid = str(sid)
    if set(locks) - rules.RULES.keys() or not sid.isdigit() or int(sid) <= 0:
        raise ServiceError(422, "请检查 SID 和规则")
    if permitted and confirmation != sid:
        raise ServiceError(409, "授权自动执行前请核对并输入本店 SID")
    if permitted and not active:
        raise ServiceError(422, "未启用只建议对账，不能授权")
    with db(True) as c:
        before = _settings(c, sid)
        since = before["since"] if before["active"] else _day()
        if not active or not before["active"]:
            c.execute("DELETE FROM ad_observed WHERE sid=?", (sid,))
            before.update(synced=0, promo=True, last_try=0)
        c.execute("INSERT OR REPLACE INTO ad_watch VALUES (?,?,?,?,?,?,?,?,?)",
                  (sid, active, permitted, ledger.dump(sorted(set(locks))), since, before["error"],
                   before["synced"], before["promo"], before["last_try"]))
    return overview(sid, track=True)


def _count_days(c, sid):
    rows = {r[0] for r in c.execute("SELECT day FROM ad_observed WHERE sid=? AND day>=?", (sid, _day(14)))}
    # 仅在完整的 14 个历史日都对过账之后允许升档，当天不提前计入。
    n = 0
    while n < 14 and _day(n+1) in rows:
        n += 1
    return n


def _sum_stats(rows):
    if not rows or any(not r for r in rows):
        return {}
    code = rows[0].get("currency")
    if not code or any(r.get("currency") != code for r in rows):
        return {}
    sums = {key: float(sum(Decimal(str(r[key])) for r in rows)) for key in ("cost", "sales")}
    sums.update({key: sum(r[key] for r in rows) for key in ("orders", "clicks")})
    return {**sums, "currency": code}


def _stats(c, sid, first, key, entity):
    dataset = rules.RULES[key][1]
    rows = c.execute("SELECT stats FROM ad_reports WHERE sid=? AND day BETWEEN ? AND ?",
                     (sid, str(first), str(first + timedelta(days=6)))).fetchall()
    if len(rows) != 7:
        return {}
    return _sum_stats([json.loads(r[0])[dataset].get(str(entity)) for r in rows])


def _review(c, sid):
    pending = c.execute("SELECT * FROM ad_actions WHERE sid=? AND verified=1 AND rolled=0 AND day<=? "
                        "AND id NOT IN (SELECT id FROM ad_reviews)", (sid, _day(8))).fetchall()
    for a in pending:
        day = date.fromisoformat(a["day"])
        begin, end = str(day-timedelta(days=7)), str(day+timedelta(days=7))
        if c.execute("SELECT 1 FROM ad_actions WHERE sid=? AND entity=? AND day BETWEEN ? AND ? AND id<>?",
                     (sid, a["entity"], begin, end, a["id"])).fetchone():
            continue
        before = _stats(c, sid, day-timedelta(days=7), a["rule"], a["entity"])
        after = _stats(c, sid, day+timedelta(days=1), a["rule"], a["entity"])
        if not before or not after or before["currency"] != after["currency"]:
            continue
        score = rules.evaluate(a["rule"], before, after, target=a["target"],
                               min_clicks=int(hs.get("lingxing_bid_min_clicks") or 15),
                               min_orders=int(hs.get("lingxing_scale_min_orders") or 3))
        if score is not None:
            score.update(before=before, after=after, currency=before["currency"])
            c.execute("INSERT OR IGNORE INTO ad_reviews VALUES(?,?,?,?,?)",
                      (a["id"], sid, a["rule"], _day(), ledger.dump(score)))


def record(ticket, *, rolled=False):
    """只由实际执行成功/回滚的工单路径调用。"""
    intent = ticket["intent"]
    key = rules.rule_of(intent)
    if not key:
        return
    sid = str(intent["sid"])
    with db(True) as c:
        if rolled:
            c.execute("UPDATE ad_actions SET rolled=1 WHERE id=?", (ticket["id"],))
            c.execute("DELETE FROM ad_reviews WHERE id=?", (ticket["id"],))
        else:
            verified = intent.get("verified_rule", {})
            target = verified.get("target_acos", 0)
            supported = verified.get("key") == key and 0 <= time.time() - verified.get("at", 0) <= 86400
            c.execute("INSERT OR IGNORE INTO ad_actions(id,sid,day,rule,entity,target,actor,verified) VALUES(?,?,?,?,?,?,?,?)",
                      (ticket["id"], sid, _day(), key, str(intent["target_id"]), target, ticket["decided_by"], supported))


def _current(c, sid, track):
    cfg = _settings(c, sid)
    days = _count_days(c, sid)
    reports = {r["day"]: json.loads(r["totals"]) for r in c.execute(
        "SELECT day,totals FROM ad_reports WHERE sid=? AND day BETWEEN ? AND ?", (sid, _day(14), _day(1)))}
    recent = _sum_stats([reports.get(_day(d)) for d in range(1, 8)])
    spend = [v["cost"] for v in reports.values()] if _sum_stats(list(reports.values())) else []
    reviews = [(r["rule"], json.loads(r["score"])) for r in c.execute(
        "SELECT rule,score FROM ad_reviews WHERE sid=? AND day>=?", (sid, _day(89)))]
    reviews = [(rule, v) for rule, v in reviews if v.get("currency") and v["currency"] == recent.get("currency")]
    quota = rules.allowance(spend, [v for _, v in reviews])
    quota["currency"] = recent.get("currency", "") if len(spend) == 14 else ""
    quota["used"] = c.execute("SELECT COALESCE(SUM(cents),0) FROM ad_reserved WHERE sid=? AND day=?",
                              (sid, _day())).fetchone()[0]
    current = len(spend) == 14 and cfg["active"] and not cfg["error"] and 0 <= time.time() - cfg["synced"] <= 86400
    clicks = max(15, int(hs.get("lingxing_bid_min_clicks") or 15))
    orders = max(3, int(hs.get("lingxing_scale_min_orders") or 3))
    floor = max(.01, float(hs.get("lingxing_bid_floor") or .02))
    substantial = bool(recent and recent["clicks"] >= clicks and recent["orders"] >= orders
                       and quota["daily_average"] is not None and quota["daily_average"] >= clicks * floor and quota["cap"] > 0)
    result = []
    for key in rules.RULES:
        grade = rules.grade(key, [v for k, v in reviews if k == key], days=days, locked=key in cfg["locks"],
                            promo=cfg["promo"], permitted=cfg["permitted"], significant=substantial, current=current)
        result.append(grade)
        if not track:
            continue
        old = c.execute("SELECT tier FROM ad_state WHERE sid=? AND rule=?", (sid, key)).fetchone()
        if old is None or old[0] != grade["tier"]:
            c.execute("INSERT OR REPLACE INTO ad_state VALUES(?,?,?)", (sid, key, grade["tier"]))
            if old or grade["tier"] == "auto":
                c.execute("INSERT INTO ad_changes VALUES(?,?,?,?,?)",
                          (sid, key, grade["tier"], time.time(), "、".join(grade["reasons"]) or "已达到样本与有效率门槛"))
    return {"settings": cfg, "days": days, "rules": result, "quota": quota,
            "global_auto": hs.get("lingxing_operate_require_human", True) is False,
            "recent": recent, "fresh": current}


def overview(sid, *, track=False):
    sid = str(sid)
    with db(track) as c:
        return _current(c, sid, track)


def weekly(sid, weeks_ago=0):
    sid = str(sid)
    first, last = _day(weeks_ago*7+6), _day(weeks_ago*7)
    with db() as c:
        rows = []
        for rule, spec in rules.RULES.items():
            values = [json.loads(r[0]) for r in c.execute(
                "SELECT score FROM ad_reviews WHERE sid=? AND rule=? AND day BETWEEN ? AND ?", (sid, rule, first, last))]
            counts = c.execute("SELECT count(*),sum(rolled) FROM ad_actions WHERE sid=? AND rule=? AND day BETWEEN ? AND ?",
                               (sid, rule, first, last)).fetchone()
            codes = {v.get("currency") for v in values}
            code = codes.pop() if len(codes) == 1 else None
            rows.append({"rule": rule, "label": spec[0], "executions": counts[0], "rolled_back": counts[1] or 0,
                         "mature": len(values), "rate": sum(v["won"] for v in values)/len(values) if values else None,
                         "currency": code, "saved": float(sum(Decimal(str(v["saved"])) for v in values)) if code else None,
                         "orders_delta": sum(v["orders_delta"] for v in values)})
        changes = [dict(r) for r in c.execute("SELECT * FROM ad_changes WHERE sid=? AND date(ts,'unixepoch') "
                                             "BETWEEN ? AND ? ORDER BY ts DESC", (sid, first, last))]
    return {"from": first, "to": last, "rules": rows, "changes": changes}


def reserve(ticket):
    """网络请求前原子占用今日额度。回执不明时也不释放，防止并发和重试超额。"""
    intent = ticket["intent"]
    key = rules.rule_of(intent)
    sid = str(intent["sid"])
    verified = intent.get("verified_rule", {})
    if not key or verified.get("key") != key or not 0 <= time.time() - verified.get("at", 0) <= 3600:
        raise gw.LingXingError("只能执行近期规则引擎生成、且方向一致的已复核数值工单")
    reviews = ticket.get("reviews") or {}
    votes = reviews.get("reviews") or []
    if (reviews.get("approved") is not True or len(votes) != 3
            or len({v.get("reviewer") for v in votes if v.get("reviewer")}) != 3
            or not all(v.get("approve") is True and 0 <= v.get("risk_score", 1) <= .5 for v in votes)
            or intent.get("delivery", {}).get("channel") not in {"erp", "ads"}):
        raise gw.LingXingError("自主执行必须通过完整复核并使用可回查的接口")
    with db(True) as c:
        observed = c.execute("SELECT run FROM ad_observed WHERE sid=? AND day=?", (sid, _day())).fetchone()
        if not observed or observed[0] != verified.get("run_id"):
            raise gw.LingXingError("不是本店今天最近一次对账工单")
        state = _current(c, sid, False)
        grade = next(r for r in state["rules"] if r["rule"] == key)
        if not state["global_auto"] or grade["tier"] != "auto":
            raise gw.LingXingError("此规则当前只建议。" + "、".join(grade["reasons"]))
        entity = str(intent["target_id"])
        recent = _stats(c, sid, today()-timedelta(days=7), key, entity)
        code = ((intent.get("opt") or {}).get("metrics") or {}).get("currency")
        if not code or not recent or recent["currency"] != code or code != state["quota"]["currency"]:
            raise gw.LingXingError("候选、报表与自动额度币种不一致或不可确认")
        if recent["clicks"] < max(15, int(hs.get("lingxing_bid_min_clicks") or 15)):
            raise gw.LingXingError("近 7 天点击量不够或报表不完整")
        if rules.RULES[key][3] and recent["orders"] < max(3, int(hs.get("lingxing_scale_min_orders") or 3)):
            raise gw.LingXingError("近 7 天订单不足，禁止自动放量")
        impact = rules.impact(intent, recent["clicks"])
        quota = state["quota"]
        if not impact or impact + quota["used"] > quota["cap"]:
            raise gw.LingXingError("自动额度不足或单次竞价超过 15%")
        touch = c.execute("SELECT 1 FROM ad_reserved WHERE sid=? AND entity=? AND day>=?",
                          (sid, entity, _day(6))).fetchone()
        if touch or c.execute("SELECT 1 FROM ad_reserved WHERE id=?", (ticket["id"],)).fetchone():
            raise gw.LingXingError("相同工单或对象在冷却期内")
        c.execute("INSERT INTO ad_reserved VALUES(?,?,?,?,?)", (ticket["id"], sid, _day(), impact, entity))
        return {"impact": impact, "rule": key, "quota_before": quota}


def inbox_items():
    if not ledger._path().exists():
        return []
    with db() as c:
        rows = c.execute("SELECT * FROM ad_changes WHERE ts>? ORDER BY ts DESC LIMIT 40", (time.time()-604800,)).fetchall()
        errors = c.execute("SELECT sid,error,last_try FROM ad_watch WHERE active=1 AND error<>''").fetchall()
    items = [{"id": f"ad-tier:{r['sid']}:{r['rule']}:{r['ts']}", "kind": "ticket", "level": "warn",
              "title": f"店铺 {r['sid']} · {rules.RULES[r['rule']][0]} · " + ("可自动执行" if r["tier"] == "auto" else "已降为只建议"),
              "body": r["reason"], "ts": int(r["ts"]*1000), "link": "/store?tab=ads&seg=launch", "sticky": False}
             for r in rows]
    return items + [{"id": f"ad-report:{r['sid']}", "kind": "ticket", "level": "warn",
                     "title": f"店铺 {r['sid']} 广告对账暂停", "body": r["error"], "ts": int(r["last_try"]*1000),
                     "link": "/store?tab=ads&seg=launch", "sticky": True} for r in errors]
