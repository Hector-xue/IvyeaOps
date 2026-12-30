"""按来源在工作台串行派发，仅执行已登记的查询和报表读取，不接收地址、请求头、脚本或凭据。"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import re
import secrets
import threading
import time
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime, timezone

from app.core.errors import ServiceError
from app.core import secrets as credentials
from app.services.desk import service as desk
from . import accounts, local_history, routing, shop as store_item, site_browser, sprite_fields, sprite_wire, web_query
from .state import BUILTIN, SPRITE, permission_row as _get, db as _db, path as _path

logger = logging.getLogger(__name__)
LABELS = {"web:sellersprite": "卖家精灵网页", "web:helium10": "Helium 10 网页"}
SITES = {"US", "CA", "DE", "FR", "IT", "UK", "ES", "MX", "AU", "JP", "IN", "BR"}
TIMEOUT = 85
CLEANUP_TIMEOUT = 3
_draining = {}
_publication = threading.local()
REPORT_TIMEOUT = 420
TERMS_TIMEOUT = 1800
# 广告明细逐店逐页核对，耗时随店铺数与投放量增长。
AD_DETAIL_TIMEOUT = 900
PATH = "/warehouse?tab=connect"
ALL = {**LABELS, routing.LX: "领星网页"}


def registered(source):
    if source not in ALL:
        raise ServiceError(422, "未登记的会员来源")
    return "member." + source.split(":")[1]


def _grant_state(c, cfg):
    """仅报告当前授权的本地记录。历史任务和密文都不能证明网站仍允许取数。"""
    if cfg["node"] != BUILTIN:
        if not cfg["enabled"]:
            return "disabled"
        return "paired" if cfg["node"] and cfg["rev"] else "missing"
    # 限定来源、归属和授权变更时间。同一账号重新授权可能仍沿用原 rev。
    row = c.execute(
        """SELECT substr(g.session,1,32) FROM browser_grants g
           JOIN permissions p ON p.source=g.source AND p.rev=g.rev
           WHERE p.source=? AND p.rev=? AND p.changed=? AND p.node=? AND p.enabled=?""",
        (cfg["source"], cfg["rev"], cfg["changed"], BUILTIN, cfg["enabled"]),
    ).fetchone()
    if not cfg["enabled"]:
        return "paused" if row else "disabled"
    return "saved" if cfg["rev"] and row and credentials.is_encrypted(row[0]) else "missing"


def history_reason(cfg):
    return "" if cfg["enabled"] else cfg.get("history_reason", "expired")


def _history_mode(c, cfg):
    if cfg["source"] == SPRITE:
        if not local_history.sprite_available(c, cfg):
            return ""
        return "review" if _grant_state(c, cfg) == "disabled" else "expired"
    if local_history.retained(c, cfg):
        # 普通过期沿用原权限。仅通过额外归属校验的本人页面可查更早的存档。
        local_history.available(c, cfg, expired=True)
        return "expired"
    return "review" if local_history.available(c, cfg) else ""


def history_permission():
    """仅供管理员的本机店铺快照读取。授权核对独立于刷新、建议和工单。"""
    try:
        return permission(routing.LX)
    except ServiceError as exc:
        if exc.status_code != 403:
            raise
    with _db() as c:
        cfg = _get(c, routing.LX)
        mode = _history_mode(c, cfg)
        if mode:
            return {**cfg, "history_reason": mode}
    raise ServiceError(403, cfg["reason"] or "请先核实领星账号授权")


def _status(c, source):
    now = datetime.now(timezone.utc)
    month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    n, ok, today = c.execute(
        "SELECT count(*),sum(status='done'),sum(started>=?) FROM dispatch WHERE source=? AND started>=?",
        (day, source, month),
    ).fetchone()
    cfg = _get(c, source)
    last = c.execute(
        """SELECT max(ended) FROM dispatch WHERE source=? AND node=? AND started>=? AND status='done'""",
        (source, cfg["node"], cfg["changed"]),
    ).fetchone()[0] if cfg["enabled"] else None
    grant_state = _grant_state(c, cfg)
    mode = _history_mode(c, cfg)
    return {
        "last_read_at": (last or 0) if grant_state in ("saved", "paired") else 0,
        **cfg,
        "label": ALL[source],
        "grant_state": grant_state,
        "history_only": bool(mode),
        "history_reason": mode,
        "builtin": cfg["node"] == BUILTIN,
        "task_type": registered(source),
        "attempts": n,
        "monthly": ok or 0,
        "today": today or 0,
        "retry_in": max(0, math.ceil(cfg["next"] - time.time())),
    }


def shop_status():
    with _db() as c:
        item = _status(c, routing.LX)
    return {k: v for k, v in item.items() if k != "actor"}


def overview():
    with _db() as c:
        return {"channels": [_status(c, source) for source in ALL], "nodes": desk.nodes()}


def configured():
    if not _path().exists():
        return []
    with _db() as c:
        return [s for s in LABELS if _get(c, s)["enabled"]]


def direct(source, grant):
    return source == SPRITE and grant["node"] == BUILTIN


def views():
    if not _path().exists():
        return []
    with _db() as c:
        items = [_get(c, s) for s in LABELS]
        paused = next((row for row in items if local_history.sprite_owner(row)), None)
        mode = _history_mode(c, paused) if paused else ""
    result = [
        {"id": row["source"], "on_demand": row["on_demand"], "direct": direct(row["source"], row),
         "name": "本机数据仓 · 卖家精灵" if direct(row["source"], row) else
                 LABELS[row["source"]] + (" · 按需" if row["on_demand"] else " · 仅读库")}
        for row in items if row["enabled"]
    ]
    if paused:
        result.append({"id": SPRITE, "name": "本机数据仓 · 卖家精灵", "on_demand": False, "direct": False,
                       "history_only": bool(mode), "history_reason": mode, "requires_login": not mode})
    return result


def permission(source):
    registered(source)
    with _db() as c:
        item = _get(c, source)
    if not item["enabled"]:
        raise ServiceError(403, item["reason"] or "请在「我的账号」登录并授权这个网站")
    return item


def configure(source, *, enabled, node, cap, approved, actor, on_demand=False):
    registered(source)
    if enabled and node == BUILTIN:
        raise ServiceError(403, "请先在工作台登录网站并授权")
    _configure(source, enabled, node, cap, approved, actor, on_demand)
    return overview()


def connect_browser(source, session, *, actor, cap, on_demand, previous):
    registered(source)
    if not session:
        raise ServiceError(403, "没有可保存的登录状态")
    return _configure(source, True, BUILTIN, cap, True, actor, on_demand, credentials.encrypt(session), previous)


def _configure(source, enabled, node, cap, approved, actor, on_demand, encrypted="", previous=None):
    kind = registered(source)
    if enabled:
        if on_demand and source not in LABELS:
            raise ServiceError(422, "店铺数据只在我的店铺或本机数据仓中手动读取")
        if approved is not True or not actor:
            raise ServiceError(403, "请确认已有网站访问许可并了解账号风险")
        if not encrypted and not any(
            n["id"] == node
            and kind in n["types"]
            and any(k.startswith(source.split(":")[1] + ":") for k in n["member_scopes"])
            for n in desk.nodes()
        ):
            raise ServiceError(409, "尚未在这台电脑登记对应会员查询页")
    with _db(True) as c:
        prev = _get(c, source)
        if previous is not None and prev["rev"] != previous:
            raise ServiceError(409, "登录期间此账号授权已更改，请重新登录")
        if not enabled:
            node = prev["node"]
        ids = [
            r[0]
            for r in c.execute("SELECT task FROM dispatch WHERE source=? AND status='running'", (source,))
        ]
        c.execute(
            "UPDATE dispatch SET status='cancelled',ended=? WHERE source=? AND status='running'",
            (time.time(), source),
        )
        c.execute("DELETE FROM web_history_grant WHERE source=?", (source,))
        rev = accounts.switch(c, source, prev["rev"], encrypted)
        c.execute("DELETE FROM workbench WHERE source=?", (source,))
        c.execute("DELETE FROM browser_grants WHERE source=?", (source,))
        if encrypted:
            c.execute("INSERT INTO browser_grants VALUES(?,?,?)", (source, rev, encrypted))
        if enabled and on_demand:
            c.execute("INSERT INTO workbench VALUES(?,?)", (source, rev))
        # 同账号重新授权沿用缓存版本。即便系统时钟精度不足也要拒绝上次授权的请求。
        changed = max(time.time(), math.nextafter(prev["changed"] or 0, math.inf))
        c.execute(
            "INSERT OR REPLACE INTO permissions VALUES(?,?,?,?,?,?,?,?,?)",
            (source, enabled, node, None, "", changed, actor, rev, prev["next"]),
        )
    for tid in ids:
        if tid:
            try:
                desk.cancel(tid, actor)
            except desk.DeskError:
                pass
    return rev


def _start(source, cfg, kind, query, site, actor, shop="", *, paired_enqueue=None):
    task_type = registered(source)
    now = time.time()
    if cfg["node"] == BUILTIN:
        return _reserve(source, cfg, now), None
    node = next((r for r in desk.nodes() if r["id"] == cfg["node"]), None)
    if not node or not node["online"] or node["locked"] or task_type not in node["types"]:
        raise ServiceError(409, "配对电脑离线、已锁屏或本机会员开关关闭")
    if f"{source.split(':')[1]}:{kind}:{site}" not in node["member_scopes"]:
        raise ServiceError(409, "该电脑尚未登记此站点的这类查询，未派发任务")
    claim = _reserve(source, cfg, now)
    task = None
    try:
        budget = TERMS_TIMEOUT if paired_enqueue and kind in sprite_wire.TABLES else TIMEOUT
        params = {"query": query, "site": site, "kind": kind, "expires": int(now + budget)}
        if source == routing.LX:
            params["shop"] = store_item.validate(shop)
        title = f"{ALL[source]} · {site} · {query[:60]}"
        if paired_enqueue is not None:
            return claim, paired_enqueue(claim, params, title)
        task = desk.create(task_type, params, node_id=node["id"], by=actor, title=title)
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
        _end(source, cfg, claim, "派发失败，请核对节点", revoke=paired_enqueue is None)
        raise ServiceError(409, "会员任务未能派发") from None


def duration(source):
    return AD_DETAIL_TIMEOUT if source == routing.LX else TERMS_TIMEOUT if source == SPRITE else TIMEOUT


@contextmanager
def report_write(revision, grant):
    # 只在写仓时持有成员库写锁。嵌套同步写入复用同一线程的连接，避免二次 BEGIN IMMEDIATE。
    previous = getattr(_publication, "db", None)
    with (_db(True) if previous is None else nullcontext(previous)) as db:
        live = _get(db, routing.LX)
        if (not live["enabled"] or grant["source"] != routing.LX or live["rev"] != revision
                or any(live[k] != grant[k] for k in ("rev", "changed", "node"))):
            raise ServiceError(409, "领星网页授权已变化，已丢弃本次读取")
        _publication.db = db
        try:
            yield
        finally:
            _publication.db = previous


def _reserve(source, cfg, now):
    with _db(True) as c:
        live = _status(c, source)
        if (not live["enabled"] or cfg["rev"] != live["rev"]
                or cfg.get("changed") != live["changed"] or cfg["node"] != live["node"]):
            raise ServiceError(403, "会员授权已变更")
        if cfg["node"] == BUILTIN and source in _draining:
            raise web_query.ReadUnavailable(409, "上次网页查询仍在清理，请稍后再试", "cleanup")
        c.execute(
            "UPDATE dispatch SET status='expired',ended=? WHERE status='running' AND source=? AND started<?",
            (now, source, now - duration(source) - 20),
        )
        if c.execute("SELECT 1 FROM dispatch WHERE source=? AND status='running'", (source,)).fetchone():
            raise ServiceError(409, "该会员来源已有查询在执行，请等这次完成")
        if live["retry_in"]:
            raise ServiceError(429, f"请在 {live['retry_in']} 秒后查询")
        claim = secrets.token_hex(10)
        c.execute("UPDATE permissions SET next=? WHERE source=?", (now + random.randint(20, 40), source))
        c.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,'running',0)", (claim, source, cfg["node"], now, ""))
    return claim


def _end(source, cfg, claim, error, *, revoke=True, pause=False, expired=False):
    with _db(True) as c:
        if _get(c, source)["rev"] != cfg["rev"]:
            return False
        n = c.execute(
            "UPDATE dispatch SET status=?,ended=? WHERE id=? AND status='running'",
            ("failed" if error else "done", time.time(), claim),
        ).rowcount
        if error and n and (revoke or pause):
            changed = max(time.time(), math.nextafter(cfg["changed"], math.inf))
            c.execute("DELETE FROM web_history_grant WHERE source=?", (source,))
            if expired and not revoke and source in (routing.LX, SPRITE) and cfg["node"] == BUILTIN and cfg["actor"]:
                c.execute("INSERT INTO web_history_grant VALUES(?,?,?,?)",
                          (source, cfg["rev"], changed, cfg["actor"]))
            if revoke:
                accounts.remember(c, source, cfg["rev"])
                c.execute("DELETE FROM browser_grants WHERE source=? AND rev=?", (source, cfg["rev"]))
            c.execute(
                "UPDATE permissions SET enabled=0,reason=?,changed=? WHERE source=? AND rev=?",
                (error[:200], changed, source, cfg["rev"]),
            )
        return n == 1


def sanitize(source, kind, query, site, result, shop="", *, builtin=False):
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
    if source == routing.LX:
        if kind != "asin" or result.get("shop") != store_item.validate(shop) or result["channel"] != "visible-grid":
            raise ServiceError(422, "当前领星店铺或取数页面不匹配")
        return {"values": store_item.clean(values), "channel": "visible-grid", "revision": result["revision"]}
    allowed = (
        {"title", "brand", "price", "rating", "review_count", "bsr", "est_sales"}
        if kind == "asin"
        else {"monthly_search_volume"}
    )
    if builtin and source == "web:sellersprite" and result["channel"] == "visible-grid" and isinstance(values, dict):
        allowed.update(sprite_fields.EXTRA[kind])
        if kind == "asin" and "est_sales" not in values:
            allowed.add("est_sales_min")
    if not isinstance(values, dict) or not values or not set(values) <= allowed:
        raise ServiceError(422, "会员返回的字段不符合登记口径")
    for k, v in values.items():
        if k in sprite_fields.TEXT:
            ok = sprite_fields.valid_text(k, v)
        else:
            ok = (
                type(v) in (int, float)
                and (-10**12 if k in sprite_fields.PERCENT else 0) <= v < 10**12
                and (k != "est_sales_min" or v > 0)
                and math.isfinite(v)
                and (k in sprite_fields.DECIMAL or type(v) is int)
                and (k != "rating" or v <= 5)
            )
        if not ok:
            raise ServiceError(422, "无法确认会员指标，已停止")
    return {"values": values, "channel": result["channel"], "revision": result["revision"]}


_market_run = ContextVar("market_run", default=None)


@contextmanager
def market_read(run):
    # 只绑定本次榜单独占的读取，不中断其他调用方共享的单品查询。
    token = _market_run.set(run)
    try:
        yield
    finally:
        _market_run.reset(token)


def _local(source, cfg, claim, read, timeout=TIMEOUT):
    # asyncio.to_thread 复制了请求上下文，读取守护线程则需要捕获本次运行号。
    run = _market_run.get() if source == SPRITE else None

    def check():
        with _db() as c:
            if run is not None and not c.execute(
                "SELECT 1 FROM web_refresh WHERE run=? AND status='running' AND rev=? AND source=?",
                (run, cfg["rev"], source),
            ).fetchone():
                raise web_query.ReadUnavailable(409, "已停止榜单读取", "stopped")
            row = c.execute("SELECT started FROM dispatch WHERE id=? AND status='running'", (claim,)).fetchone()
        if not row:
            raise ServiceError(409, "查询已停止或授权已撤回")
        if time.time() > row["started"] + timeout:
            raise web_query.ReadUnavailable(409, "查询超时，已保留登录和上次结果", "timeout")

    with _db() as c:
        row = c.execute("SELECT session FROM browser_grants WHERE source=? AND rev=?", (source, cfg["rev"])).fetchone()
        account = c.execute("SELECT identity FROM web_accounts WHERE source=? AND rev=?",
                            (source, cfg["rev"])).fetchone()
    if not row:
        raise ServiceError(409, "当前授权缺少浏览器会话，请核对数据目录和授权记录")
    session = credentials.decrypt(row[0]) if credentials.is_encrypted(row[0]) else ""
    if not session:
        raise web_query.ReadUnavailable(
            503, "无法解密浏览器会话，原记录已保留。请核对数据目录和配套主密钥", "decryption")
    before = accounts.identity(source, session)
    if account and not before:
        # 过期标识仅用于辨别旧会话失效。不能用它重新授权或识别新登录。
        if source in (routing.LX, SPRITE) and accounts.identity(source, session, include_expired=True) == account[0]:
            label = "领星" if source == routing.LX else "卖家精灵"
            raise site_browser.LoginExpired(409, label + "会话已过期，请重新登录后继续采集")
        raise site_browser.SessionReview(409, "授权账号身份暂时无法核实，已暂停查询并保留会话，请本人核对")
    if account and account[0] != before:
        raise ServiceError(409, "当前会话与授权账号不符，请本人核对")
    check()
    with site_browser.read_guard(check):
        data, renewed = read(session, check)
    check()
    with _db(True) as c:
        if before != accounts.identity(source, renewed):
            raise ServiceError(409, "网站账号已变化或无法核实，请重新登录")
        if not c.execute("""UPDATE browser_grants SET session=? WHERE source=? AND rev=? AND session=?
                          AND EXISTS(SELECT 1 FROM dispatch WHERE id=? AND status='running')""",
                         (credentials.encrypt(renewed), source, cfg["rev"], row[0], claim)).rowcount:
            raise ServiceError(403, "会员授权已撤回，结果已丢弃")
    return data


class UnavailableGrid(web_query.ReadUnavailable):
    """已登录但表格缺字段，保留单品查询能力。"""


async def _browser(source, cfg, claim, read, timeout=TIMEOUT):
    # 服务关闭、任务取消、浏览器缺库或字段异常均不能证明供应商撤销了授权。
    error = "未能完成网页读取，已保留登录状态和上次结果"
    revoke = pause = expired = False
    started = time.monotonic()
    reason = "unexpected"
    worker = asyncio.create_task(asyncio.to_thread(_local, source, cfg, claim, read, timeout))
    try:
        data = await asyncio.wait_for(asyncio.shield(worker), timeout)
        error = ""
    except site_browser.SessionReview as exc:
        pause = True
        expired = isinstance(exc, site_browser.LoginExpired)
        reason = "expired" if expired else "review"
        error = ("未能确认续期，已暂停查询并保留会话，请本人核对"
                 if isinstance(exc, site_browser.LoginPending) else exc.detail)
        raise ServiceError(exc.status_code, error) from None
    except ServiceError as exc:
        error = exc.detail
        revoke = (exc.status_code in (401, 403, 409)
                  and not isinstance(exc, web_query.ReadUnavailable))
        reason = exc.stage if isinstance(exc, web_query.ReadUnavailable) else f"error_{exc.status_code}"
        raise
    except asyncio.CancelledError:
        reason = "cancelled"
        raise
    except asyncio.TimeoutError:
        reason = "timeout"
        error = "网站响应超时，已停止本次查询。请稍后再试"
        raise ServiceError(504, error) from None
    except Exception as exc:
        # Playwright 异常包含网址或页面内容，只记异常类别。
        reason = type(exc).__name__
        if site_browser.transient_error(exc):
            error = "网页加载中断，已停止本次查询。请稍后再试"
        raise ServiceError(409, error) from None
    finally:
        if not worker.done():
            # 不跨线程操作 Playwright。后台线程退出前仍持有浏览器槽，不允许同一来源重复派发。
            _draining[source] = worker

            def release(done):
                if _draining.get(source) is done:
                    del _draining[source]
                if not done.cancelled():
                    done.exception()  # 已超时或取消，接收迟到异常，不记录网页内容。

            worker.add_done_callback(release)
        elif not worker.cancelled():
            worker.exception()
        completed = _end(source, cfg, claim, error, revoke=revoke, pause=pause, expired=expired)
        if not worker.done():
            # 先使 check() 失效，再限时等待同步调用自行退出。取消 to_thread 不能终止线程。
            _, pending = await asyncio.wait({worker}, timeout=CLEANUP_TIMEOUT)
            if pending:
                logger.warning("web read source=%s cleanup still pending", source)
        if error:
            logger.info("web read source=%s reason=%s revoke=%s pause=%s duration=%.1fs",
                        source, reason, revoke, pause, time.monotonic() - started)
    if not completed:
        raise ServiceError(403, "会员授权已撤回，结果已丢弃")
    return data


async def listing_page(grant, read, *, timeout=TIMEOUT):
    if grant["node"] != BUILTIN:
        raise ServiceError(409, "读取领星报表需要在工作台直接登录，已配对电脑仍可查单品")
    claim = _reserve(routing.LX, grant, time.time())
    return await _browser(routing.LX, grant, claim, read, timeout)


async def fetch(source, cfg, kind, query, site, actor, shop="", *, lookup=None, paired_check=None, paired_enqueue=None):
    table = bool(source == SPRITE and paired_check and paired_enqueue and kind in sprite_wire.TABLES
                 and cfg["node"] != BUILTIN)
    if site not in SITES or (not table and kind not in {"asin", "keyword"}) or re.search(r"@|https?://|[,，;]", query, re.I):
        raise ServiceError(422, "网页一次只支持一个 ASIN 或关键词")
    if source == routing.LX:
        store_item.validate(shop)
    if paired_check:
        paired_check()
    claim, tid = _start(source, cfg, kind, query, site, actor, shop, paired_enqueue=paired_enqueue)
    if tid is None:
        def read(session, check):
            reader = lookup or site_browser.lookup
            result, renewed = reader(source, session, kind, query, site, shop, check)
            return sanitize(source, kind, query, site, result, shop, builtin=True), renewed

        return await _browser(source, cfg, claim, read)
    error = "会员查询中断，请核对电脑"
    revoke = not table
    end = time.monotonic() + (TERMS_TIMEOUT if table else TIMEOUT)
    try:
        while time.monotonic() < end:
            if paired_check:
                paired_check()
            task = desk.detail(tid)
            if task["status"] == "done":
                if table:
                    rows = sprite_wire.discard(tid)
                    if not rows or len(rows) != task["result"]["count"]:
                        raise ServiceError(409, "电脑回传分片已失效，请重新提交")
                    data = {**task["result"], "rows": rows}
                else:
                    data = sanitize(source, kind, query, site, task["result"], shop)
                error = ""
                break
            if paired_check and task["status"] in {"cancelled", "expired"}:
                raise web_query.ReadUnavailable(409, "配对任务已取消或到期，已停止批次", "batch")
            if task["status"] in {"failed", "expired", "cancelled", "suspended"}:
                raise ServiceError(409, task.get("error") or "电脑任务已停止")
            await asyncio.sleep(0.5)
        else:
            raise ServiceError(504, "会员查询超时，已停止")
    except ServiceError as exc:
        error = str(exc)[:200]
        if paired_check and isinstance(exc, web_query.ReadUnavailable):
            revoke = False  # 本批取消或过期不能说明会员会话失效。
        raise
    finally:
        if error:
            try:
                desk.cancel(tid, "system")
            except desk.DeskError:
                pass
        if table:
            sprite_wire.discard(tid)
        completed = _end(source, cfg, claim, error, revoke=revoke)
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
            "title": ALL[r["source"]] + "已暂停",
            "body": r["reason"],
            "link": PATH,
            "ts": int(r["changed"] * 1000),
            "sticky": True,
        }
        for r in rows
    ]
