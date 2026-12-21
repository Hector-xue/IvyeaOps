"""按来源在工作台串行派发，只发单条查询，不接收地址、请求头、脚本或凭据。"""

from __future__ import annotations

import asyncio
import math
import random
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone

from app.core.config import settings
from app.core.errors import ServiceError
from app.services.desk import service as desk

LABELS = {"web:sellersprite": "卖家精灵网页", "web:helium10": "Helium 10 网页"}
SITES = {"US", "CA", "DE", "FR", "IT", "UK", "ES", "MX", "AU", "JP", "IN", "BR"}
TIMEOUT = 85
PATH = "/hub-settings#conn:market"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS permissions(
 source TEXT PRIMARY KEY, enabled INTEGER, node TEXT, cap INTEGER, reason TEXT, changed REAL, actor TEXT,
 rev TEXT, next REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS dispatch(
 id TEXT PRIMARY KEY, source TEXT, node TEXT, started REAL, task TEXT, status TEXT, ended REAL DEFAULT 0);
CREATE INDEX IF NOT EXISTS monthly ON dispatch(source,started);
"""


def _path():
    return settings.data_dir / "members.sqlite3"


@contextmanager
def _db(write=False):
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(path), timeout=10)) as c, c:
        c.row_factory = sqlite3.Row
        if not c.execute("PRAGMA user_version").fetchone()[0]:
            c.executescript(_SCHEMA + "PRAGMA user_version=1;")
        if write:
            c.execute("BEGIN IMMEDIATE")
        yield c


def registered(source):
    if source not in LABELS:
        raise ServiceError(422, "未登记的会员来源")
    return "member." + source.split(":")[1]


def _get(c, source):
    row = c.execute("SELECT * FROM permissions WHERE source=?", (source,)).fetchone()
    if not row:
        return {
            "source": source,
            "enabled": False,
            "node": "",
            "cap": 10,
            "reason": "",
            "changed": 0,
            "next": 0,
            "rev": "",
            "actor": "",
        }
    return {**dict(row), "enabled": bool(row["enabled"])}


def _status(c, source):
    now = datetime.now(timezone.utc)
    month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    n, ok, today = c.execute(
        "SELECT count(*),sum(status='done'),sum(started>=?) FROM dispatch WHERE source=? AND started>=?",
        (day, source, month),
    ).fetchone()
    cfg = _get(c, source)
    return {
        **cfg,
        "label": LABELS[source],
        "task_type": registered(source),
        "attempts": n,
        "monthly": ok or 0,
        "today": today or 0,
        "retry_in": max(0, math.ceil(cfg["next"] - time.time())),
    }


def overview():
    with _db() as c:
        return {"channels": [_status(c, source) for source in LABELS], "nodes": desk.nodes()}


def configured():
    if not _path().exists():
        return []
    with _db() as c:
        return [s for s in LABELS if _get(c, s)["enabled"]]


def permission(source):
    registered(source)
    with _db() as c:
        item = _get(c, source)
    if not item["enabled"]:
        raise ServiceError(403, item["reason"] or "会员网页通道默认关闭，请先确认访问许可、风险和本机开关")
    return item


def configure(source, *, enabled, node, cap, approved, actor):
    kind = registered(source)
    nodes = desk.nodes()
    if enabled:
        if approved is not True or not actor:
            raise ServiceError(403, "请确认已有网站访问许可并了解账号风险")
        if not any(
            n["id"] == node
            and kind in n["types"]
            and any(k.startswith(source.split(":")[1] + ":") for k in n["member_scopes"])
            for n in nodes
        ):
            raise ServiceError(409, "尚未在这台电脑登记对应会员查询页")
        if not 1 <= cap <= 40:
            raise ServiceError(422, "每日查询上限应为 1 至 40")
    with _db(True) as c:
        prev = _get(c, source)
        if not enabled:
            node, cap = prev["node"], prev["cap"]
        ids = [
            r[0]
            for r in c.execute("SELECT task FROM dispatch WHERE source=? AND status='running'", (source,))
        ]
        c.execute(
            "UPDATE dispatch SET status='cancelled',ended=? WHERE source=? AND status='running'",
            (time.time(), source),
        )
        c.execute(
            "INSERT OR REPLACE INTO permissions VALUES(?,?,?,?,?,?,?,?,?)",
            (source, enabled, node, cap, "", time.time(), actor, secrets.token_hex(8), prev["next"]),
        )
    for tid in ids:
        if tid:
            try:
                desk.cancel(tid, actor)
            except desk.DeskError:
                pass
    return overview()


def _start(source, cfg, kind, query, site, actor):
    task_type = registered(source)
    now = time.time()
    node = next((r for r in desk.nodes() if r["id"] == cfg["node"]), None)
    if not node or not node["online"] or node["locked"] or task_type not in node["types"]:
        raise ServiceError(409, "配对电脑离线、已锁屏或本机会员开关关闭")
    if f"{source.split(':')[1]}:{kind}:{site}" not in node["member_scopes"]:
        raise ServiceError(409, "该电脑尚未登记此站点的这类查询，未派发任务")
    with _db(True) as c:
        live = _status(c, source)
        if not live["enabled"] or cfg["rev"] != live["rev"]:
            raise ServiceError(403, "会员授权已变更")
        if live["today"] >= cfg["cap"]:
            raise ServiceError(429, "本日会员查询达到上限")
        c.execute(
            "UPDATE dispatch SET status='expired',ended=? WHERE status='running' AND started<?",
            (now, now - TIMEOUT - 20),
        )
        if c.execute("SELECT 1 FROM dispatch WHERE source=? AND status='running'", (source,)).fetchone():
            raise ServiceError(409, "该会员来源已有查询在执行，请等这次完成")
        if live["retry_in"]:
            raise ServiceError(429, f"请在 {live['retry_in']} 秒后查询")
        claim = secrets.token_hex(10)
        c.execute("UPDATE permissions SET next=? WHERE source=?", (now + random.randint(20, 40), source))
        c.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,'running',0)", (claim, source, node["id"], now, ""))
    task = None
    try:
        params = {"query": query, "site": site, "kind": kind, "expires": int(now + TIMEOUT)}
        task = desk.create(
            task_type, params, node_id=node["id"], by=actor, title=f"{LABELS[source]} · {site} · {query[:60]}"
        )
        with _db(True) as c:
            n = c.execute(
                "UPDATE dispatch SET task=? WHERE id=? AND status='running'", (task["id"], claim)
            ).rowcount
            if n != 1:
                raise ServiceError(409, "会员授权已撤回")
        return claim, task["id"]
    except Exception:
        if task:
            desk.cancel(task["id"], "system")
        _end(source, cfg, claim, "派发失败，请核对节点")
        raise ServiceError(409, "会员任务未能派发") from None


def _end(source, cfg, claim, error):
    with _db(True) as c:
        if _get(c, source)["rev"] != cfg["rev"]:
            return False
        n = c.execute(
            "UPDATE dispatch SET status=?,ended=? WHERE id=? AND status='running'",
            ("failed" if error else "done", time.time(), claim),
        ).rowcount
        if error and n:
            c.execute(
                "UPDATE permissions SET enabled=0,reason=?,changed=? WHERE source=? AND rev=?",
                (error[:200], time.time(), source, cfg["rev"]),
            )
        return n == 1


def sanitize(source, kind, query, site, result):
    if (
        not isinstance(result, dict)
        or result.get("provider") != source.split(":")[1]
        or (result.get("site"), result.get("kind"), result.get("query")) != (site, kind, query)
        or result.get("channel") not in ("page-json", "visible-grid")
        or type(result.get("revision")) is not int
        or result["revision"] < 1
    ):
        raise ServiceError(422, "电脑返回的来源、对象或页面版本与请求不符")
    values = result.get("values")
    allowed = (
        {"title", "brand", "price", "rating", "review_count", "bsr", "est_sales"}
        if kind == "asin"
        else {"monthly_search_volume"}
    )
    if not isinstance(values, dict) or not values or not set(values) <= allowed:
        raise ServiceError(422, "会员返回的字段不符合登记口径")
    for k, v in values.items():
        if k in {"title", "brand"}:
            ok = (
                isinstance(v, str)
                and 0 < len(v) <= 500
                and v.isprintable()
                and not re.search(r"@|https?://|bearer\s", v, re.I)
            )
        else:
            ok = (
                type(v) in (int, float)
                and 0 <= v < 10**12
                and math.isfinite(v)
                and (k in {"price", "rating"} or type(v) is int)
                and (k != "rating" or v <= 5)
            )
        if not ok:
            raise ServiceError(422, "无法确认会员指标，已停止")
    return {"values": values, "channel": result["channel"], "revision": result["revision"]}


async def fetch(source, cfg, kind, query, site, actor):
    if site not in SITES or kind not in {"asin", "keyword"} or re.search(r"@|https?://|[,，;]", query, re.I):
        raise ServiceError(422, "网页一次只支持一个 ASIN 或关键词")
    claim, tid = _start(source, cfg, kind, query, site, actor)
    error = "会员查询中断，请核对电脑"
    end = time.monotonic() + TIMEOUT
    try:
        while time.monotonic() < end:
            task = desk.detail(tid)
            if task["status"] == "done":
                data = sanitize(source, kind, query, site, task["result"])
                error = ""
                break
            if task["status"] in {"failed", "expired", "cancelled", "suspended"}:
                raise ServiceError(409, task.get("error") or "电脑任务已停止")
            await asyncio.sleep(0.5)
        else:
            raise ServiceError(504, "会员查询超时，已停止")
    except ServiceError as exc:
        error = str(exc)[:200]
        raise
    finally:
        if error:
            try:
                desk.cancel(tid, "system")
            except desk.DeskError:
                pass
        completed = _end(source, cfg, claim, error)
    if not completed:
        raise ServiceError(403, "会员授权已撤回，结果已丢弃")
    return data


def inbox_items():
    if not _path().exists():
        return []
    with _db() as c:
        rows = c.execute("SELECT * FROM permissions WHERE reason<>''").fetchall()
    return [
        {
            "id": f"member:{r['source']}:{r['changed']}",
            "kind": "connection",
            "level": "warn",
            "title": LABELS[r["source"]] + "已暂停",
            "body": r["reason"],
            "link": PATH,
            "ts": int(r["changed"] * 1000),
            "sticky": True,
        }
        for r in rows
    ]
