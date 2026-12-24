"""数字员工日检。读取原来的监控、商品回查、规则日报和电脑心跳。绝不在这里派发写操作。"""

from __future__ import annotations

import json
import logging
import time
from contextlib import closing
from datetime import date, timedelta

from app.core.errors import ServiceError
from app.services import lingxing_service, source_health
from app.services.bots import employees, personas, roster
from app.services.commerce import ad_history, ledger
from app.services.data_gateway import member
from app.services.desk import service as desk
from app.services.warehouse import store as warehouse
from app.services.watchlist import asins, store as watch

logger = logging.getLogger(__name__)
_SCHEMA = """CREATE TABLE IF NOT EXISTS staff_checks(
    day TEXT, role TEXT, pid TEXT, checked REAL, summary TEXT, notes TEXT, PRIMARY KEY(day,role,pid))"""


def team():
    prefs = roster.prefs()
    people = {r["employee"]: r for r in personas.available() if r.get("employee")}
    data = []
    for key, desc in employees.STAFF.items():
        p = people.get(key, {})
        pid = p.get("id", "")
        pref = prefs.get(pid, {})
        data.append(
            {
                "key": key,
                **desc,
                "name": p.get("name") or desc["name"],
                "role": pref.get("role") or p.get("role") or desc["role"],
                "id": pid,
                "enabled": bool(pid and pref.get("enabled", True)),
            }
        )
    return data


def active():
    return {row["key"]: row["id"] for row in team() if row["enabled"]}


def install():
    try:
        personas.install_employees()
    except ValueError as e:
        raise ServiceError(409, str(e)) from e
    return schedule(True)


def scheduled():
    with ledger.db() as c:
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='staff_schedule'").fetchone():
            row = c.execute("SELECT enabled FROM staff_schedule WHERE id=1").fetchone()
            if row:
                return bool(row[0])
    # 升级前手动安装过的名册继续日检。仅编辑内置角色不改变开关。
    return any(p.get("employee") and p.get("created_by") != "builtin" for p in personas.all_personas())


def schedule(enabled):
    with ledger.db(True) as c:
        c.execute("CREATE TABLE IF NOT EXISTS staff_schedule(id INTEGER PRIMARY KEY, enabled INTEGER)")
        c.execute("INSERT OR REPLACE INTO staff_schedule VALUES(1,?)", (enabled,))
    return overview()


def market_notes():
    notes = []
    count = stale = 0
    day = date.fromisoformat(watch.today_key())
    with closing(watch.connect()) as c:
        rows = c.execute("SELECT DISTINCT query,marketplace,data_source FROM home_market_watch").fetchall()
        for row in rows:
            query, site, src = row
            m = c.execute(
                "SELECT day,search_volume,total_sales,avg_price FROM home_market_snapshot "
                "WHERE query_key=? AND marketplace=? AND data_source=? ORDER BY day DESC LIMIT 2",
                (watch.source_key(src, query.strip().lower()), site, src),
            ).fetchall()
            if len(m) < 2 or date.fromisoformat(m[0]["day"]) < day - timedelta(days=1):
                stale += 1
                continue
            count += 1
            for k, label in (("search_volume", "搜索量"), ("total_sales", "销量"), ("avg_price", "均价")):
                v, base = m[0][k], m[1][k]
                if v is not None and base and base > 0 and abs(v - base) / base >= 0.15:
                    notes.append(
                        f"{query} · {site} · {src} · {m[1]['day']} 至 {m[0]['day']} {label} {base:g} → {v:g}（{(v / base - 1):+.0%}）"
                    )
    market_count = len(notes)
    alerts = asins.recent_alert_items(86400)
    notes.extend(a["title"] + " " + a["body"] for a in alerts)
    # ASIN 异动已有单独的收件箱入口。
    signal = f"关注市场出现 {market_count} 条异动" if market_count else ""
    return f"对比 {count} 个市场，{stale} 个缺近期快照，合计 {len(notes)} 条异动", notes, signal


def listing_notes():
    with ledger.db() as c:
        rows = c.execute("""SELECT o.* FROM orders o WHERE kind='listing'
          AND status IN ('verified','issues','processing','accepted','uncertain','reconciled','queued','failed')
          AND NOT EXISTS (SELECT 1 FROM orders b WHERE b.kind=o.kind AND b.subject=o.subject
          AND b.created>o.created AND b.status IN ('verified','issues','accepted','processing','reconciled'))""").fetchall()
    notes = []
    for row in rows:
        order = ledger.unpack(row)
        p, r = order["payload"], order["receipt"]
        if order["status"] == "verified" and not r.get("error") and order["updated"] > time.time() - 90000:
            continue
        fields = r.get("unverified_fields") or []
        flags = r.get("live_issues") or []
        problem = "、".join(str(v.get("code") or "平台异常") for v in flags[:3])
        problem = problem or ("待核对字段 " + "、".join(fields[:5]) if fields else "请核对平台当前状态")
        notes.append(f"{p['title']} · {problem}")
    return f"跟踪 {len(rows)} 条刊登，{len(notes)} 条需要核对", notes, ""


def ad_notes():
    with ad_history.db() as c:
        shops = [r["sid"] for r in c.execute("SELECT sid FROM ad_watch WHERE active=1 ORDER BY sid")]
        executed = c.execute("SELECT COUNT(*) FROM ad_actions WHERE day=?", (ad_history._day(),)).fetchone()[0]
    notes = []
    for sid in shops:
        report = ad_history.overview(sid)
        n = sum(v["tier"] == "auto" for v in report["rules"])
        msg = f"有 {n} 条规则达自动档" if report["fresh"] else "日报不完整或过期"
        notes.append(f"SID {sid} · 已对账 {report['days']} 天 · {msg}")
    return f"{len(shops)} 家店已开启逐日对账，今日记录 {executed} 笔执行", notes, ""


def _connection_notes():
    # 只看原通道留下的检查结果。日检不换令牌，不发送探测，也不保存可能含账号的报错原文。
    st = source_health.status("sorftime")
    if not st["configured"]:
        yield "Sorftime · 未配置"
    elif st["problems"]:
        yield f"Sorftime · {len(st['problems'])} 项数据接口异常，见连接中心"
    elif st["contract"].get("error") or st["canary"].get("error"):
        yield "Sorftime · 最近一次检查未完成"
    elif not (st["contract"].get("checked_at") or st["canary"].get("checked_at")):
        yield "Sorftime · 尚无检查记录"
    else:
        yield "Sorftime · 最近检查未见异常"
    lx = lingxing_service.status()
    if not lx["master_enabled"]:
        yield "领星 · 数据总开关已关"
    elif not lx["openapi_configured"]:
        yield "领星 · 未配置开放接口"
    elif lx["connection"].get("ok") is None:
        yield "领星 · 本次启动后尚未验证连接"
    elif lx["connection"]["ok"]:
        yield "领星 · 上次连接成功"
    else:
        yield "领星 · 上次连接失败，请在连接中心核对"


def data_notes():
    notes = []
    nodes = desk.nodes()
    affected = 0
    for n in nodes:
        h = n.get("script_health")
        if not n["online"] or n["locked"]:
            notes.append(f"{n['name']} · " + ("离线" if not n["online"] else "已锁屏"))
        elif not h:
            notes.append(f"{n['name']} · 尚无剧本检查数据")
        else:
            if h.get("invalid") or h.get("failed"):
                affected += 1
            notes.append(
                f"{n['name']} · 启用 {h.get('active', 0)} · 另有版本 {h.get('pending', 0)} · "
                f"格式异常 {h.get('invalid', 0)} · 上次失败 {h.get('failed', 0)}"
            )
    notes.extend(_connection_notes())
    with ledger.db() as c:
        for r in c.execute("SELECT channel,sid FROM circuits WHERE blocked>?", (time.time(),)):
            notes.append(f"{r['channel']} · {r['sid']} 通道已暂停")
    notes.extend(row["title"] for row in member.inbox_items())
    pruned = warehouse.prune_expired()
    signal = f"{affected} 台电脑有格式异常或上次运行失败的剧本" if affected else ""
    return f"{len(nodes)} 台电脑，清理 {pruned} 条过期缓存与观测", notes, signal


CHECKS = {"scout": market_notes, "listing": listing_notes, "ads": ad_notes, "data": data_notes}


def _read():
    with ledger.db() as c:
        c.execute(_SCHEMA)
        out = {}
        for r in c.execute("SELECT * FROM staff_checks ORDER BY day DESC"):
            if r["pid"] in out:
                continue
            data = json.loads(r["notes"])
            if isinstance(data, list):
                data = {"notes": data, "signal": ""}
            out[r["pid"]] = {**dict(r), **data}
        return out


def run(*, force=False):
    if not force and not scheduled():
        return
    staff = active()
    if not staff:
        return
    day = str(ad_history.today())
    last = _read()
    for key, pid in staff.items():
        if not force and last.get(pid, {}).get("day") == day:
            continue
        try:
            summary, notes, signal = CHECKS[key]()
        except Exception:
            logger.warning("日检未完成 %s", key, exc_info=True)
            summary, notes, signal = "日检未完成，请检查本机数据连接", [], "日检未完成"
        data = {"notes": notes[:30], "signal": signal}
        with ledger.db(True) as c:
            c.execute(
                "INSERT OR REPLACE INTO staff_checks VALUES (?,?,?,?,?,?)",
                (day, key, pid, time.time(), summary, ledger.dump(data)),
            )
            c.execute("DELETE FROM staff_checks WHERE day<?", (ad_history._day(90),))


def overview():
    people = team()
    latest = _read() if any(r["id"] for r in people) else {}
    return {"scheduled": scheduled(), "employees": [{**p, "last": latest.get(p["id"])} for p in people]}


def inbox_items():
    items = []
    for p in overview()["employees"]:
        last = p["last"]
        if not p["enabled"] or not last or not last["signal"] or last["checked"] < time.time() - 86400:
            continue
        items.append({
            "id": f"employee:{p['id']}:{last['day']}:{ledger.digest(last['signal'])[:10]}",
            "kind": "bot",
            "level": "info" if p["key"] == "scout" and last["notes"] else "warn",
            "title": p["name"] + " · " + last["signal"],
            "body": last["summary"],
            "link": "/bots?tab=employees",
            "ts": int(last["checked"] * 1000),
        })
    return items
