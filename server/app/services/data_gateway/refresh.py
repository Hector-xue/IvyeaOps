"""工作台管理员主动开启的网页刷新。只执行预设读取，不经过智能体、提示词或任务台。"""
from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.errors import ServiceError
from app.services import warehouse
from . import member, performance, products, routing, service, shop_reports, sprite_research, state
from .web_query import ReadUnavailable

logger = logging.getLogger(__name__)
SOURCES = (member.SPRITE, routing.LX)


def next_due(now, clock, zone):
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", clock):
        raise ServiceError(422, "请设置每日刷新时间")
    try:
        tz = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        raise ServiceError(422, "无法识别时区，请检查系统时区") from None
    local = datetime.fromtimestamp(now, tz)
    hour, minute = map(int, clock.split(":"))
    when = local.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0)
    if when.timestamp() <= now:
        when += timedelta(days=1)
    return when.timestamp()


def _scope(scope, site):
    if (scope in ("listing", performance.SCOPE, *shop_reports.SYNC_KINDS)) and not site:
        return routing.LX
    if scope in {"market", "competitor", "own", "keyword"} and site in member.SITES:
        return member.SPRITE
    raise ServiceError(422, "请核对刷新范围和站点")


def _grant(c, source):
    cfg = member._get(c, source)
    if not cfg["enabled"] or cfg["node"] != member.BUILTIN:
        raise ServiceError(409, "请先在本机数据仓登录对应网站")
    return cfg


def get(scope, site):
    source = _scope(scope, site)
    with state.db() as c:
        cfg = _grant(c, source)
        row = c.execute("SELECT * FROM web_refresh WHERE scope=? AND site=? AND rev=?",
                        (scope, site, cfg["rev"])).fetchone()
        market = c.execute("SELECT * FROM web_market WHERE site=? AND rev=?",
                           (site, cfg["rev"])).fetchone() if scope == "market" else None
    result = dict(row) if row else {"scope": scope, "site": site, "rev": cfg["rev"], "enabled": False,
                                    "clock": "08:00", "zone": "", "status": "idle", "due": 0}
    result.pop("run", None)
    result["enabled"] = bool(result["enabled"])
    if market:
        result.update(query=market["query"], fetched=market["fetched"])
        if market["node"] and warehouse.enabled():
            from app.services.selection.source_warehouse import WarehouseSelection
            try:
                result["sample"] = WarehouseSelection()._read(market["node"], site)
            except ServiceError:
                result["expired"] = True
    return result


def change(scope, site, revision, action, clock="08:00", zone="UTC", query=""):
    source = _scope(scope, site)
    now = time.time()
    dates = []
    if scope == performance.SCOPE and action in ("run","ensure"):
        shop_reports.check_grant(revision)
        dates = performance.missing(revision,query,action=="run")
        if not dates:
            return get(scope,site)
    elif action == "ensure":
        # 仅限店铺页面明确选用的本机账号。只读本地快照，实际读取交给串行任务。
        if source != routing.LX:
            raise ServiceError(422, "只支持按需补齐领星店铺数据")
        shop_reports.check_grant(revision)
        if scope == "listing":
            stamps = [datetime.fromisoformat(r["fetched_at"]).timestamp() for r in products.snapshot()["rows"]]
            fresh = bool(stamps and max(stamps) + 86400 > now)
        else:
            snap = shop_reports.snapshot(revision, scope)
            fresh = bool(snap["fetched"] and not snap.get("stale"))
        if fresh:
            return get(scope, site)
    if action in ("enable", "run", "ensure") and not warehouse.enabled():
        raise ServiceError(409, "请先开启本机数据仓")
    with state.db(True) as c:
        cfg = _grant(c, source)
        if revision != cfg["rev"]:
            raise ServiceError(409, "账号已更换，请刷新页面")
        key = (scope, site)
        if scope == "market" and action in ("run", "enable"):
            query = query.strip()
            sprite_research.validate(query)
            prev = c.execute("SELECT query FROM web_market WHERE site=? AND rev=?", (site, revision)).fetchone()
            if not prev or query != prev["query"]:
                if action == "enable":
                    raise ServiceError(409, "请先手动刷新当前品类词")
                if c.execute("SELECT 1 FROM web_refresh WHERE scope=? AND site=? AND enabled=1", key).fetchone():
                    raise ServiceError(409, "更换品类词前，请先关闭该站点的每日刷新")
                c.execute("INSERT OR REPLACE INTO web_market(site,rev,query) VALUES(?,?,?)", (site, revision, query))
        c.execute("INSERT OR IGNORE INTO web_refresh(scope,site,source,rev,clock,zone) VALUES(?,?,?,?,?,?)",
                  (*key, source, revision, "08:00", ""))
        if scope == performance.SCOPE:
            if action=="stop":
                c.execute("DELETE FROM web_bi_days WHERE rev=?", (revision,))
            elif dates:
                prior = c.execute("SELECT status FROM web_refresh WHERE scope=? AND site=?",key).fetchone()[0]
                if prior in ("partial","failed"):
                    c.execute("DELETE FROM web_bi_days WHERE rev=?", (revision,))
                if prior!="stopped" or action=="run":
                    performance.queue(c,revision,dates)
        if action == "ensure":
            # 并发打开多个共用结算页只排一次。主动停止后需手动恢复。
            c.execute("""UPDATE web_refresh SET status='queued',updated=?,detail='',total=0,done=0,failed=0
                WHERE scope=? AND site=? AND rev=? AND status NOT IN ('running','queued','stopped')
                AND (status='idle' OR (status='done' AND updated<?)
                     OR (status IN ('failed','partial') AND updated<?))""",
                      (now, *key, revision, now, now - 300))
        elif action == "run":
            count = c.execute("""UPDATE web_refresh SET status='queued',updated=?,detail='',total=0,done=0,failed=0
                WHERE scope=? AND site=? AND status NOT IN ('running','queued')""", (now, *key)).rowcount
            if not count:
                raise ServiceError(409, "该范围正在刷新")
        elif action == "stop":
            c.execute("""UPDATE web_refresh SET status='stopped',run='',updated=?,detail='已停止后续读取'
                         WHERE scope=? AND site=? AND status IN ('running','queued')""", (now, *key))
        elif action == "enable":
            due = next_due(now, clock, zone)
            c.execute("UPDATE web_refresh SET enabled=1, clock=?,zone=?,due=? WHERE scope=? AND site=?",
                      (clock, zone, due, *key))
        elif action == "disable":
            c.execute("UPDATE web_refresh SET enabled=0,due=0 WHERE scope=? AND site=?", key)
        else:
            raise ServiceError(422, "无效的刷新操作")
    return get(*key)


def _claim(source, now):
    with state.db(True) as c:
        c.execute("""UPDATE web_refresh SET status='failed',run='',detail='上次刷新中断，请手动刷新'
                     WHERE source=? AND status='running' AND updated<?""", (source, now-member.duration(source)-75))
        if c.execute("SELECT 1 FROM web_refresh WHERE source=? AND status='running'", (source,)).fetchone():
            return
        row = c.execute("""SELECT * FROM web_refresh WHERE source=? AND
                 (status='queued' OR (enabled=1 AND due>0 AND due<=?)) ORDER BY status='queued' DESC, due LIMIT 1""",
                        (source, now)).fetchone()
        if not row:
            return
        job = dict(row)
        job["run"] = secrets.token_hex(10)
        if job["scope"]==performance.SCOPE:
            if job["status"] in ("partial", "failed"):
                c.execute("DELETE FROM web_bi_days WHERE rev=?", (job["rev"],))
            performance.batch(c,job,now)
        due = job["due"]
        if job["enabled"] and due <= now:
            due = next_due(now, job["clock"], job["zone"])
        c.execute("""UPDATE web_refresh SET status='running',run=?,updated=?,due=?,done=0,failed=0,total=0,detail=''
                     WHERE scope=? AND site=?""", (job["run"], now, due, job["scope"], job["site"]))
        return job


def _record(job, status, total, done, failed, detail):
    with state.db(True) as c:
        if job["scope"]==performance.SCOPE and status=="done":
            if not c.execute("SELECT 1 FROM web_refresh WHERE run=? AND status='running'",(job["run"],)).fetchone():
                return 0
            c.execute("DELETE FROM web_bi_days WHERE rev=? AND day BETWEEN ? AND ?", (job["rev"],*job["dates"]))
            if c.execute("SELECT 1 FROM web_bi_days WHERE rev=?", (job["rev"],)).fetchone():
                status="queued"
        return c.execute("""UPDATE web_refresh SET status=?,updated=?,total=?,done=?,failed=?,detail=?
            WHERE run=? AND status='running'""", (status, time.time(), total, done, failed, detail[:160], job["run"])).rowcount


def targets(job):
    from app.services.watchlist import asins, keywords

    if job["scope"] in ("listing", performance.SCOPE, *shop_reports.SYNC_KINDS):
        return [None]
    if job["scope"] == "market":
        with state.db() as c:
            row = c.execute("SELECT query FROM web_market WHERE site=? AND rev=?", (job["site"], job["rev"])).fetchone()
        if not row:
            raise ServiceError(409, "请重新选择品类词")
        return [row["query"]]
    if job["scope"] == "keyword":
        rows = keywords.list_keywords(job["source"])
        return list(dict.fromkeys(r["keyword"] for r in rows if r["marketplace"] == job["site"]))
    return list(dict.fromkeys(r["asin"] for r in asins.list_watch(job["source"])
                              if r["marketplace"] == job["site"] and r["kind"] == job["scope"]))


async def run(job):
    total = done = failed = 0
    detail = ""
    source = job["source"]
    try:
        queries = targets(job)
        total = len(queries)
        if not total:
            detail = "当前站点没有监控项"
        for query in queries:
            while True:
                if not _record(job, "running", total, done, failed, detail):
                    return
                with state.db() as c:
                    cfg = member._status(c, source)
                    active = c.execute("""SELECT 1 FROM dispatch WHERE source=? AND status='running'
                                          AND started>=?""", (source, time.time()-member.duration(source)-20)).fetchone()
                if not warehouse.enabled() or not cfg["enabled"] or cfg["rev"] != job["rev"]:
                    raise ServiceError(409, "数据仓已关闭或账号已变更")
                if not active and not cfg["retry_in"]:
                    break
                detail = "正在等待同一账号的上一次查询结束" if active else f"将在 {cfg['retry_in']} 秒内继续读取"
                await asyncio.sleep(2 if active else min(cfg["retry_in"], 4))
            try:
                if job["scope"] in (performance.SCOPE, *shop_reports.SYNC_KINDS):
                    def progress(number, pages):
                        message = f"正在核对第 {number} / {pages} 页"
                        if job["scope"].startswith(("terms_", "keywords_", "products_", "queries_", "targets_")):
                            message = f"已核对 {number} / {pages} 家广告店铺"
                        if job["scope"]==performance.SCOPE:
                            message = ("准备导出日表","正在下载日表","正在核对日表")[number-1]
                        if not _record(job, "running", total, done, failed, message):
                            raise ReadUnavailable(409, "已停止刷新", "stopped")

                    if job["scope"]==performance.SCOPE:
                        if not job.get("dates"):
                            raise ServiceError(409,"请重新选择经营分析日期")
                        data = await performance.sync(job["rev"], job["dates"], progress)
                        detail = f"已同步 {job['dates'][0]} 至 {job['dates'][1]}，共 {data['imported']} 行"
                    else:
                        data = await shop_reports.sync(job["rev"], job["scope"], progress)
                        detail = f"已核对 {data['pages']} 页，更新 {data['imported']} 行，跳过 {data['skipped']} 行"
                elif query is None:
                    data = await products.sync(job["rev"], "warehouse-refresh")
                    detail = f"已更新 {data['imported']} 条商品，跳过 {data['skipped']} 条"
                elif job["scope"] == "market":
                    from app.services.selection.source_warehouse import WarehouseSelection
                    reader = WarehouseSelection()
                    if reader.grant["rev"] != job["rev"]:
                        raise ServiceError(409, "请核对卖家精灵账号")
                    node, sample, count = await reader.sample(query, job["site"])
                    with state.db(True) as c:
                        c.execute("""UPDATE web_market SET node=?, fetched=? WHERE site=? AND rev=? AND query=?
                                     AND EXISTS(SELECT 1 FROM web_refresh WHERE run=? AND status='running')""",
                                  (node, time.time(), job["site"], job["rev"], query, job["run"]))
                    detail = f"当前页读取 {count} 条，合并为 {len(sample)} 个父体"
                else:
                    kw = job["scope"] == "keyword"
                    data = await service.lookup(routing.KEYWORD if kw else routing.ASIN, source=source, site=job["site"],
                                                **{"keyword" if kw else "asin": query}, actor="warehouse-refresh",
                                                revision=job["rev"], workbench=True, force=True)
                    if not data["persisted"]:
                        raise ServiceError(503, "未能写入本机数据仓")
                done += 1
            except ServiceError as e:
                if e.status_code not in (409, 422) or query is None:
                    raise
                failed += 1
                detail = e.detail
    except ServiceError as e:
        failed = max(total - done, 1)
        detail = e.detail
    except Exception as e:
        logger.warning("warehouse refresh %s %s", source, type(e).__name__)
        failed = max(total - done, 1)
        detail = "刷新中断，已保留此前成功读取的数据"
    _record(job, ("partial" if done else "failed") if failed else "done", total, done, failed, detail)


async def _worker(source):
    while True:
        try:
            if state.path().exists() and (job := _claim(source, time.time())):
                await run(job)
        except Exception as exc:
            logger.warning("warehouse refresh %s %s", source, type(exc).__name__)
        await asyncio.sleep(4)


async def loop():
    await asyncio.gather(*(_worker(source) for source in SOURCES))
