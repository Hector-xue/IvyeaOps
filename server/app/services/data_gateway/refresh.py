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
from . import (local_history, market_board, member, performance, products, routing, service,
               shop_reports, sprite_research, state, views)
from .web_query import ReadUnavailable
from . import sprite_batch, sprite_dispatch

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
    if scope in {"market", "competitor", "own", "keyword", *sprite_batch.METHODS} and site in member.SITES:
        return member.SPRITE
    raise ServiceError(422, "请核对刷新范围和站点")


def _grant(c, source):
    cfg = member._get(c, source)
    if not cfg["enabled"] or cfg["node"] != member.BUILTIN:
        raise ServiceError(409, "请先在本机数据仓登录对应网站")
    return cfg


def get(scope, site, query=""):
    source = _scope(scope, site)
    with state.db() as c:
        if source == member.SPRITE and scope not in sprite_batch.METHODS:
            cfg = member._get(c, source)
            if local_history.sprite_available(c, cfg):
                result = {"scope": scope, "site": site, "rev": cfg["rev"], "history_only": True,
                          "enabled": False, "clock": "", "zone": "", "status": "stopped", "due": 0}
                if scope == "market":
                    saved = c.execute("SELECT query FROM web_market WHERE site=? AND rev=?",
                                      (site, cfg["rev"])).fetchone()
                    market_board.snapshot(result, query, saved)
                return result
        cfg = sprite_batch.grant(c) if scope in sprite_batch.METHODS else _grant(c, source)
        row = c.execute("SELECT * FROM web_refresh WHERE scope=? AND site=? AND rev=?",
                        (scope, site, cfg["rev"])).fetchone()
        market = c.execute("SELECT * FROM web_market WHERE site=? AND rev=?",
                           (site, cfg["rev"])).fetchone() if scope == "market" else None
        request = c.execute("SELECT * FROM web_refresh_request WHERE scope=? AND site=? AND rev=?",
                            (scope, site, cfg["rev"])).fetchone() if source == member.SPRITE else None
    result = dict(row) if row else {"scope": scope, "site": site, "rev": cfg["rev"], "enabled": False,
                                    "clock": "08:00", "zone": "", "status": "idle", "due": 0}
    result.pop("run", None)
    result["enabled"] = bool(result["enabled"])
    if request:
        result["missing_only"] = bool(request["missing_only"])
        if scope in sprite_batch.METHODS:
            sprite_dispatch.snapshot(result, request, query)
        if scope == "market":
            result["job_query"] = request["query"]
    if scope == "market":
        market_board.snapshot(result, query, market)
        if query and result.get("job_query") not in (None, query) and result["status"] not in ("running", "queued"):
            result.update(status="idle", updated=0, detail="", done=0, total=0, failed=0)
    return result


def change(scope, site, revision, action, clock="08:00", zone="UTC", query="", category_path="", *, items=None, actor=""):
    source = _scope(scope, site)
    if scope in sprite_batch.METHODS:
        if query or category_path:
            raise ServiceError(422, "配对批次只接收所列单品或单词")
        sprite_dispatch.change(scope, site, revision, action, items, actor)
        return get(scope, site)
    if items is not None or action == "paired_batch":
        raise ServiceError(422, "请明确选择配对电脑批次")
    if category_path:
        if action != "ensure" or scope != "market":
            raise ServiceError(422, "请在大盘选择细类")
        sprite_research.validate(query)
        market_board.choose(revision, site, query, category_path)
    now = time.time()
    dates = []
    if scope == performance.SCOPE and action in ("run","ensure"):
        shop_reports.check_grant(revision)
        dates = performance.missing(revision,query,action=="run")
        if not dates:
            return get(scope,site)
    elif action == "ensure" and source == member.SPRITE:
        if not warehouse.enabled():
            raise ServiceError(409, "请先开启本机数据仓")
        query = query.strip() if scope == "market" else ""
        if scope == "market":
            sprite_research.validate(query)
        current = get(scope, site, query)
        if current["rev"] != revision:
            raise ServiceError(409, "账号已更换，请刷新页面")
        if current["status"] in ("queued", "running", "stopped"):
            return current
        pending = targets({"scope": scope, "site": site, "rev": revision, "source": source, "missing_only": True, "query": query})
        if not pending:
            return {**current, "complete": True}
    elif action == "ensure":
        # 仅限店铺页面明确选用的本机账号。只读本地快照，实际读取交给串行任务。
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
        if scope == "market" and action in ("run", "enable", "ensure"):
            query = query.strip()
            sprite_research.validate(query)
            prev = c.execute("SELECT query FROM web_market WHERE site=? AND rev=?", (site, revision)).fetchone()
            plan = c.execute("SELECT * FROM web_refresh WHERE scope=? AND site=?", key).fetchone()
            if plan and plan["status"] in ("queued", "running") and action == "ensure":
                return get(scope, site, query)
            if not prev or query != prev["query"]:
                if plan and plan["enabled"]:
                    if action != "ensure":
                        raise ServiceError(409, "更换品类词前，请先关闭该站点的每日刷新")
                else:
                    if action == "enable" and not market_board.has_sample(revision, query, site):
                        raise ServiceError(409, "请先获取当前品类词的样本")
                    c.execute("INSERT OR REPLACE INTO web_market(site,rev,query) VALUES(?,?,?)", (site, revision, query))
            if action == "ensure":
                # 当前词的停止、失败冷却不应误拦另一个品类词。
                c.execute("""UPDATE web_refresh SET status='idle' WHERE scope=? AND site=?
                             AND EXISTS(SELECT 1 FROM web_refresh_request WHERE scope=? AND site=? AND query<>?)""",
                          (*key, *key, query))
        c.execute("INSERT OR IGNORE INTO web_refresh(scope,site,source,rev,clock,zone) VALUES(?,?,?,?,?,?)",
                  (*key, source, revision, "08:00", ""))
        if scope == performance.SCOPE:
            if action in ("run", "stop"):
                c.execute("DELETE FROM web_retries WHERE rev=? AND scope=?", (revision, scope))
            if action=="stop":
                c.execute("DELETE FROM web_bi_days WHERE rev=?", (revision,))
            elif dates:
                prior = c.execute("SELECT status FROM web_refresh WHERE scope=? AND site=?",key).fetchone()[0]
                if prior!="stopped" or action=="run":
                    performance.queue(c,revision,dates)
        if action == "ensure":
            # 并发打开多个共用结算页只排一次。主动停止后需手动恢复。
            count = c.execute("""UPDATE web_refresh SET status='queued',updated=?,detail='',total=0,done=0,failed=0
                WHERE scope=? AND site=? AND rev=? AND status NOT IN ('running','queued','stopped')
                AND (status='idle' OR (status='done' AND updated<?)
                     OR (status IN ('failed','partial') AND updated<?))""",
                      (now, *key, revision, now, now - 300)).rowcount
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
        if source == member.SPRITE and action in ("ensure", "run") and count:
            c.execute("INSERT OR REPLACE INTO web_refresh_request VALUES(?,?,?,?,?)",
                      (*key, revision, query if scope == "market" else "", action == "ensure"))
    return get(*key, query=query if scope == "market" else "")


def _claim(source, now):
    with state.db(True) as c:
        c.execute("""UPDATE web_refresh SET status=CASE WHEN scope='performance' THEN 'queued' ELSE 'failed' END,
                     run='',detail='上次刷新中断，已保留进度' WHERE source=? AND status='running' AND updated<?""",
                  (source, now-member.duration(source)-75))
        if c.execute("SELECT 1 FROM web_refresh WHERE source=? AND status='running'", (source,)).fetchone():
            return
        row = c.execute("""SELECT * FROM web_refresh WHERE source=? AND
                 (status='queued' OR (enabled=1 AND due>0 AND due<=?))
                 AND NOT EXISTS (SELECT 1 FROM web_retries r WHERE r.rev=web_refresh.rev
                                 AND r.scope=web_refresh.scope AND retry_at>?)
                 ORDER BY status='queued' DESC, due LIMIT 1""", (source, now, now)).fetchone()
        if not row:
            return
        # 授权失效时保留排队日期和原计划，重新授权后再继续。勿反复尝试读取已锁定的日表。
        cfg = member._get(c, source)
        if not cfg["enabled"] or cfg["rev"] != row["rev"] or not warehouse.enabled():
            return
        job = dict(row)
        job["run"] = secrets.token_hex(10)
        defer_schedule = False
        if source == member.SPRITE:
            key = (job["scope"], job["site"], job["rev"])
            request = c.execute("SELECT * FROM web_refresh_request WHERE scope=? AND site=? AND rev=?", key).fetchone()
            if request and job["status"] == "queued":
                job.update(missing_only=bool(request["missing_only"]), query=request["query"])
                if job["enabled"] and job["due"] <= now and job["missing_only"]:
                    # 同时到期时，同词合并成定时全量读取。不同词保留到期时间，下一轮再执行原计划。
                    if job["scope"] == "market":
                        saved = c.execute("SELECT query FROM web_market WHERE site=? AND rev=?", key[1:]).fetchone()
                        defer_schedule = bool(saved and saved["query"] != job["query"])
                    if not defer_schedule:
                        job["missing_only"] = False
                        c.execute("UPDATE web_refresh_request SET missing_only=0 WHERE scope=? AND site=? AND rev=?", key)
            else:
                # 定时读取跟随原计划，和最近一次临时查看的词无关。
                saved = c.execute("SELECT query FROM web_market WHERE site=? AND rev=?", key[1:]).fetchone()
                job["query"] = saved["query"] if saved and job["scope"] == "market" else ""
                c.execute("INSERT OR REPLACE INTO web_refresh_request VALUES(?,?,?,?,0)", (*key, job["query"]))
        if job["scope"]==performance.SCOPE:
            if (c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lx_backfills'").fetchone()
                    and c.execute("""SELECT 1 FROM lx_backfills WHERE status='running'
                                   AND source='web' AND revision=? AND until_ts>?""", (job["rev"], now)).fetchone()):
                return
            performance.batch(c,job,now)
        due = job["due"]
        if job["enabled"] and due <= now and not defer_schedule:
            due = next_due(now, job["clock"], job["zone"])
        c.execute("""UPDATE web_refresh SET status='running',run=?,updated=?,due=?,done=0,failed=0,total=0,detail=''
                     WHERE scope=? AND site=?""", (job["run"], now, due, job["scope"], job["site"]))
        return job


def _record(job, status, total, done, failed, detail):
    with state.db(True) as c:
        if job["scope"]==performance.SCOPE and status=="done":
            if not c.execute("SELECT 1 FROM web_refresh WHERE run=? AND status='running'",(job["run"],)).fetchone():
                return 0
            c.execute("DELETE FROM web_retries WHERE rev=? AND scope=?", (job["rev"], job["scope"]))
            c.execute("DELETE FROM web_bi_days WHERE rev=? AND day BETWEEN ? AND ?", (job["rev"],*job["dates"]))
            if c.execute("SELECT 1 FROM web_bi_days WHERE rev=?", (job["rev"],)).fetchone():
                status="queued"
        if (status == "failed" and job["scope"] == performance.SCOPE
                and local_history.retained(c, state.permission_row(c, routing.LX))):
            # 只恢复本人明确过期的日常刷新；撤权、挑战、手动停止和历史任务保留各自状态。
            status, detail = "queued", "领星登录过期，同一账号重新登录后继续原报表"
        if (status == "failed" and job["scope"] == performance.SCOPE
                and any(hint in detail for hint in ("超时", "下载中心未找到", "导出仍未完成", "加载中断", "已保留原件", "同一账号正在处理报表"))
                and c.execute("SELECT 1 FROM web_refresh WHERE run=? AND status='running'", (job["run"],)).fetchone()):
            key = (job["rev"], job["scope"])
            retry = c.execute("SELECT attempt FROM web_retries WHERE rev=? AND scope=?", key).fetchone()
            attempt = (retry[0] if retry else 0) + 1
            if attempt <= 2:
                delay = 60 * attempt ** 2
                c.execute("INSERT OR REPLACE INTO web_retries VALUES(?,?,?,?)", (*key, attempt, time.time() + delay))
                detail = f"{detail}，{delay} 秒后重试（{attempt}/2）"
                status = "queued"
        return c.execute("""UPDATE web_refresh SET status=?,updated=?,total=?,done=?,failed=?,detail=?
            WHERE run=? AND status='running'""", (status, time.time(), total, done, failed, detail[:160], job["run"])).rowcount


def targets(job):
    from app.services.watchlist import asins, keywords

    if job["scope"] in sprite_batch.METHODS:
        return sprite_dispatch.targets(job)
    if job["scope"] in ("listing", performance.SCOPE, *shop_reports.SYNC_KINDS):
        return [None]
    if job["scope"] == "market":
        return market_board.targets(job)
    if job["scope"] == "keyword":
        return list(dict.fromkeys(r["keyword"] for r in keywords.list_keywords(job["source"])
                                  if r["marketplace"] == job["site"] and (not job.get("missing_only") or not r["data"])))
    asins_here = list(dict.fromkeys(r["asin"] for r in asins.list_watch(job["source"])
                                    if r["marketplace"] == job["site"] and r["kind"] == job["scope"]))
    if job.get("missing_only"):
        preview = views.Preview(job["source"], routing.ASIN)
        return [q for q in asins_here if not preview.read(q, job["site"])[0]]
    return asins_here


async def run(job):
    total = done = failed = 0
    detail = ""
    source = job["source"]
    phase = ""
    paired = job["scope"] in sprite_batch.METHODS
    try:
        queries = targets(job)
        total = len(queries)
        if not total:
            detail = "已从本机复用" if job.get("missing_only") else "当前站点没有监控项"
        for query in queries:
            while True:
                if not _record(job, "running", total, done, failed, detail):
                    return
                with state.db() as c:
                    cfg = member._status(c, source)
                    if paired:
                        sprite_batch.current(c, job, member.desk.nodes)
                    active = c.execute("""SELECT 1 FROM dispatch WHERE source=? AND status='running'
                                          AND started>=?""", (source, time.time()-member.duration(source)-20)).fetchone()
                if not warehouse.enabled() or not cfg["enabled"] or cfg["rev"] != job["rev"]:
                    raise ServiceError(409, "数据仓已关闭或账号已变更")
                if not active and not cfg["retry_in"]:
                    break
                detail = "正在等待同一账号的上一次查询结束" if active else f"将在 {cfg['retry_in']} 秒内继续读取"
                await asyncio.sleep(2 if active else min(cfg["retry_in"], 4))
            if not failed:
                detail = ""
            try:
                if job["scope"] in (performance.SCOPE, *shop_reports.SYNC_KINDS):
                    def progress(number, pages):
                        nonlocal phase
                        message = f"正在核对第 {number} / {pages} 页"
                        if job["scope"].startswith(("terms_", "keywords_", "products_", "queries_", "targets_")):
                            message = f"已核对 {number} / {pages} 家广告店铺"
                        if job["scope"]==performance.SCOPE:
                            message = ("准备导出日表","等待领星生成日表","正在下载日表","解析并核对日表","正在写入本机数据仓")[number-1]
                        phase = message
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
                elif paired:
                    detail = await sprite_dispatch.read(job, query)
                elif job["scope"] == "market":
                    message = await market_board.read(job, query)
                    if not failed:
                        detail = message
                else:
                    kw = job["scope"] == "keyword"
                    data = await service.lookup(routing.KEYWORD if kw else routing.ASIN, source=source, site=job["site"],
                                                **{"keyword" if kw else "asin": query}, actor="warehouse-refresh",
                                                revision=job["rev"], workbench=True, force=not job.get("missing_only"))
                    if not data["persisted"]:
                        raise ServiceError(503, "未能写入本机数据仓")
                done += 1
            except ServiceError as e:
                if paired or e.status_code not in (409, 422) or query is None:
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
    if failed and phase and job["scope"] == performance.SCOPE:
        detail = f"{phase}时中断，{detail}"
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
    from . import backfill
    await asyncio.gather(*(_worker(source) for source in SOURCES), backfill.loop())
