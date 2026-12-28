"""管理员显式发起的领星只读回补。账本在成员库，数据沿用授权仓，重启后按完整批次继续。"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import date, timedelta
import json
import logging
import secrets
import time

from app.core.errors import ServiceError
from app.services import lingxing_openapi, lingxing_service, warehouse
from app.services.bi import business_time, ownership, source as daily, sync, warehouse as bi
from . import backfill_reports, member, performance, products, shop_reports, state
from .web_query import ReadUnavailable

_LOG = logging.getLogger(__name__)
_BOOT = time.time()
# 不给网页快照编造历史日期。网页产品表现导出覆盖全部可访问店铺。
WEB = ("performance", "listing", *shop_reports.SYNC_KINDS)
API = ("performance", *backfill_reports.KEYS)
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS lx_backfills (
        id TEXT PRIMARY KEY, owner TEXT, source TEXT, revision TEXT, currency TEXT, grant_time REAL,
        start TEXT, end TEXT, kinds TEXT, sids TEXT, overlap INTEGER, created REAL, updated REAL,
        status TEXT, lease TEXT DEFAULT '', until_ts REAL DEFAULT 0, verified_at REAL DEFAULT 0,
        note TEXT DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS lx_intervals (
        job TEXT, kind TEXT, sid INTEGER, start TEXT, end TEXT, units INTEGER,
        status TEXT, attempts INTEGER DEFAULT 0, due REAL DEFAULT 0,
        rows INTEGER DEFAULT 0, evidence TEXT DEFAULT '', note TEXT DEFAULT '',
        PRIMARY KEY(job,kind,sid,start))""",
    "CREATE INDEX IF NOT EXISTS lx_next ON lx_intervals(job,status,due,start DESC)",
)


@contextmanager
def _db():
    with state.db(True) as c:
        for ddl in _SCHEMA:
            c.execute(ddl)
        yield c


def _scope(source):
    if not warehouse.enabled():
        raise ServiceError(409, "本机数据仓已关闭")
    if source == "web":
        cfg = member.shop_status()
        if cfg["node"] != member.BUILTIN or not cfg["rev"]:
            raise ServiceError(409, "请在本机数据仓连接领星网页")
        if not cfg["enabled"]:
            shop_reports.check_history(cfg["rev"])
        return cfg["rev"], cfg["changed"], cfg["enabled"] and cfg["grant_state"] == "saved"
    if source != "api":
        raise ServiceError(422, "请先选择领星数据源")
    active = lingxing_openapi.is_configured() and lingxing_service.is_master_enabled()
    return bi.scope_id(), 0, bool(active and bi.stores() and "offline" not in ownership.identities().values())


def _assert_live(source, revision, currency, changed):
    if (state.path().parent / ".restore-quarantine").exists():
        raise ServiceError(409, "恢复副本尚未解除隔离，禁止回补")
    if _scope(source) != (revision, changed, True) or sync.currency() != currency:
        raise ServiceError(409, "领星登录、授权范围或采集币种已改变，暂停回补")


def _summary(c, row):
    counts = c.execute("""SELECT sum(units) total, sum((status='done')*units) done,
        sum((status='failed')*units) failed, sum((status='skipped')*units) skipped,
        sum(rows) rows, min(CASE WHEN status='pending' THEN due END) retry_at
        FROM lx_intervals WHERE job=?""", (row["id"],)).fetchone()
    return {**{k: row[k] for k in ("id", "status", "start", "end", "currency", "overlap", "created",
                                   "updated", "note")}, **dict(counts),
            "kinds": json.loads(row["kinds"]), "sids": json.loads(row["sids"])}


def status(actor, source, id="", offset=0):
    revision, changed, ready = _scope(source)
    owner = ownership.digest(actor)
    result = {"source": source, "revision": revision, "ready": ready, "currency": sync.currency(),
              "kinds": WEB if source == "web" else API, "jobs": [],
              "stores": [{"sid": s["sid"], "name": s["name"], "country": s["country"]}
                         for s in bi.stores().values()] if source == "api" else []}
    with _db() as c:
        stmt = "SELECT * FROM lx_backfills WHERE owner=? AND source=? AND revision=?"
        args = (owner, source, revision)
        if id:
            row = c.execute(stmt + " AND id=?", (*args, id)).fetchone()
            if not row:
                raise ServiceError(404, "未找到当前账号的回补任务")
            result["jobs"].append(_summary(c, row))
            # 快照可能只有当前一页，不能连同日表一起计算历史日覆盖率。
            result["coverage"] = [dict(item) for item in c.execute("""
                SELECT kind, sum(units) AS requested, sum((status IN ('done','skipped'))*units) AS verified,
                       sum((status='failed')*units) AS failed
                FROM lx_intervals WHERE job=? AND start<>'' GROUP BY kind ORDER BY kind""", (id,))]
            results = c.execute("""SELECT * FROM lx_intervals WHERE job=?
                ORDER BY status='failed' DESC, start DESC, kind, sid LIMIT 51 OFFSET ?""", (id, offset)).fetchall()
            result["intervals"] = [dict(r) for r in results[:50]]
            result["more"] = len(results) > 50
        else:
            result["jobs"] = [_summary(c, r) for r in c.execute(
                stmt + " ORDER BY created DESC LIMIT 10 OFFSET ?", (*args, offset)).fetchall()]
    if _scope(source) != (revision, changed, ready):
        raise ServiceError(409, "授权已变化，请重新读取进度")
    return result


def _dates(start, end):
    try:
        lo, hi = date.fromisoformat(start), date.fromisoformat(end)
        if not (lo.isoformat() == start and hi.isoformat() == end and 0 <= (hi-lo).days <= 365):
            raise ValueError
    except ValueError:
        raise ServiceError(422, "请按顺序选择至多 366 个自然日") from None
    return list(performance.days(start, end))


def _intervals(source, revision, currency, kinds, sids, dates, overlap):
    saved = performance.snapshot(revision, currency) if source == "web" and "performance" in kinds else {}
    if source == "web":
        if sids:
            raise ServiceError(422, "领星网页只能整账号导出，不支持按店分拆")
        stores = list(performance.stores_for(saved, currency).values())
        pending = performance._pending(revision)
        sids = [0]
        states = {}
    else:
        roster = bi.stores()
        if not sids or not set(sids) <= roster.keys():
            raise ServiceError(422, "请明确选择已授权的 API 店铺")
        stores = [roster[s] for s in sids]
        states = bi.sync_states(sids, dates)
        stamps = backfill_reports.stamps(revision, kinds, sids, dates)
    today = business_time.today(stores)
    if dates[-1] >= today.isoformat():
        raise ServiceError(422, "回补仅支持已结束的业务日，请将结束日期设为昨天或更早")
    recent = (today - timedelta(days=overlap)).isoformat()
    for kind in kinds:
        if source == "web" and kind != "performance":
            yield kind, 0, "", "", 1, "pending"
            continue
        for sid in sids:
            for day in reversed(dates):
                if source == "web":
                    stamp = saved[day][1] if day in saved and day not in pending else 0
                elif kind == "performance":
                    st = states.get((sid, day), {})
                    stamp = (st["synced_at"] if st.get("status") == "ok" and not st.get("error")
                             and st.get("verified") and st.get("currency") == currency else 0)
                else:
                    stamp = stamps.get((kind, sid, day))
                skip = stamp and day < recent and business_time.quality(day, stamp, stores) == "complete"
                yield kind, sid, day, day, 1, "skipped" if skip else "pending"


def change(actor, *, source, revision, action, id="", start="", end="", kinds=(), sids=(), overlap=14):
    actual, changed, ready = _scope(source)
    if actual != revision or (action in ("start", "resume") and not ready):
        raise ServiceError(409, "请核对账号，重新登录或先同步店铺")
    owner, currency = ownership.digest(actor), sync.currency()
    if action in ("start", "resume"):
        _assert_live(source, revision, currency, changed)
    if action == "start":
        if (id or not kinds or not set(kinds) <= set(WEB if source == "web" else API)
                or len(set(kinds)) != len(kinds) or len(set(sids)) != len(sids)):
            raise ServiceError(422, "请核对报表类型、店铺或重复选项")
        dates = _dates(start, end)
        if len(sids) * len(dates) * len(kinds) > 50000:
            raise ServiceError(422, "本次批次过多，请按报表或店铺分开创建")
        entries = list(_intervals(source, revision, currency, kinds, sids, dates, overlap))
        _assert_live(source, revision, currency, changed)
        id = secrets.token_hex(12)
    now = time.time()
    with _db() as c:
        if action in ("start", "resume") and c.execute("""SELECT 1 FROM lx_backfills
                WHERE source=? AND revision=? AND status IN ('running','queued') AND id!=?""",
                (source, revision, id)).fetchone():
            raise ServiceError(409, "该领星来源已有回补任务，请先暂停或等待完成")
        if action == "start":
            phase = "queued" if any(e[-1] == "pending" for e in entries) else "done"
            c.execute("""INSERT INTO lx_backfills(id,owner,source,revision,currency,grant_time,start,end,
                         kinds,sids,overlap,created,updated,status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (id, owner, source, revision, currency, changed, start, end, json.dumps(kinds),
                       json.dumps(sids), overlap, now, now, phase))
            c.executemany("""INSERT INTO lx_intervals(job,kind,sid,start,end,units,status)
                VALUES(?,?,?,?,?,?,?)""", ((id, *entry) for entry in entries))
        else:
            row = c.execute("""SELECT * FROM lx_backfills WHERE owner=? AND source=? AND revision=? AND id=?""",
                            (owner, source, revision, id)).fetchone()
            if not row:
                raise ServiceError(404, "未找到当前账号的回补任务")
            if row["status"] in ("done", "cancelled"):
                raise ServiceError(409, "该任务已经结束")
            if action == "resume":
                if row["status"] not in ("paused", "login", "partial") or row["currency"] != currency:
                    raise ServiceError(409, "任务不在暂停状态或原报表币种已变化")
                c.execute("""UPDATE lx_intervals SET status='pending',due=0,attempts=0
                             WHERE job=? AND status IN ('failed','pending')""", (id,))
                phase = "queued"
            elif action in ("pause", "cancel"):
                phase = "paused" if action == "pause" else "cancelled"
            else:
                raise ServiceError(422, "不支持的操作")
            c.execute("""UPDATE lx_backfills SET status=?,lease='',until_ts=0,updated=?,grant_time=?,
                         verified_at=0,note='' WHERE id=?""", (phase, now, changed, id))
    return status(actor, source, id)


def _claim(now):
    with state.db(True) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='lx_backfills'").fetchone():
            return
        # 重启或恢复旧副本后，不自动接管长期外部读取。保留每个已完成批次，等待本人确认。
        c.execute("""UPDATE lx_backfills SET status='paused',lease='',until_ts=0,verified_at=0,
                   note='服务重启，请核对范围后继续' WHERE status IN ('queued','running')
                   AND updated<? AND until_ts<=?""", (_BOOT, now))
        if c.execute("SELECT 1 FROM lx_backfills WHERE status='running' AND until_ts>?", (now,)).fetchone():
            return
        c.execute("""UPDATE lx_backfills SET status='queued',lease='',note='上次读取中断，继续未核实批次'
                   WHERE status='running' AND until_ts<=?""", (now,))
        job = c.execute("""SELECT * FROM lx_backfills j WHERE status='queued' AND EXISTS(
            SELECT 1 FROM lx_intervals i WHERE i.job=j.id AND i.status='pending' AND due<=?)
            ORDER BY updated LIMIT 1""", (now,)).fetchone()
        if not job:
            return
        job = dict(job)
        one = c.execute("""SELECT * FROM lx_intervals WHERE job=? AND status='pending' AND due<=?
                       ORDER BY start DESC,kind,sid LIMIT 1""", (job["id"], now)).fetchone()
        # 网页在同一导出窗口按连续日批读。遇到窗口过大或校验失败，重试时缩小为单日。
        start = one["start"]
        if job["source"] == "web" and one["kind"] == "performance" and not one["attempts"]:
            for d in c.execute("""SELECT start FROM lx_intervals WHERE job=? AND kind='performance'
                    AND status='pending' AND attempts=0 AND due<=? AND start<? ORDER BY start DESC LIMIT 6""",
                               (job["id"], now, start)):
                if date.fromisoformat(start) - date.fromisoformat(d[0]) != timedelta(days=1):
                    break
                start = d[0]
        job.update(lease=secrets.token_hex(12), kind=one["kind"], sid=one["sid"], first=start,
                   last=one["end"], attempts=one["attempts"])
        c.execute("""UPDATE lx_backfills SET status='running',lease=?,until_ts=?,updated=?,note='' WHERE id=?""",
                  (job["lease"], now+1800, now, job["id"]))
        return job


def _check(job):
    with state.db() as c:
        if not c.execute("SELECT 1 FROM lx_backfills WHERE id=? AND status='running' AND lease=?",
                         (job["id"], job["lease"])).fetchone():
            raise ReadUnavailable(409, "回补已停止", "stopped")
    _assert_live(job["source"], job["revision"], job["currency"], job["grant_time"])


def _finish(job, result, *, reason="", wait=0, login=False):
    now = time.time()
    with state.db(True) as c:
        if not c.execute("SELECT 1 FROM lx_backfills WHERE id=? AND lease=?",
                         (job["id"], job["lease"])).fetchone():
            return
        phase = "queued"
        if login:
            phase = "login"
        elif wait:
            c.execute("UPDATE lx_intervals SET due=? WHERE job=? AND status='pending' AND due<?",
                      (now + wait, job["id"], now + wait))
        else:
            attempts = job["attempts"] + 1
            state_name = "done" if result else ("pending" if attempts < 3 else "failed")
            due = now + 60 * 2 ** (attempts-1) if state_name == "pending" else 0
            for day in performance.days(job["first"], job["last"]) if job["first"] else [""]:
                record = result or {}
                rows = record.get("day_counts", {}).get(day, record.get("imported", 0))
                evidence = json.dumps({k: record[k] for k in ("period", "pages", "origin", "sha256", "quality",
                                      "fetched", "export_period", "export_sha256", "skipped") if k in record})
                c.execute("""UPDATE lx_intervals SET status=?,attempts=?,due=?,rows=?,evidence=?,note=?
                            WHERE job=? AND kind=? AND sid=? AND start=?""",
                          (state_name, attempts, due, rows, evidence, reason, job["id"], job["kind"], job["sid"], day))
            remaining = c.execute("SELECT DISTINCT status FROM lx_intervals WHERE job=?", (job["id"],))
            statuses = {r[0] for r in remaining}
            if "pending" not in statuses:
                phase = "partial" if "failed" in statuses else "done"
        c.execute("""UPDATE lx_backfills SET status=?,lease='',until_ts=0,verified_at=?,updated=?,note=?
                   WHERE id=?""", (phase, job["verified_at"], now, reason, job["id"]))


async def _read(job):
    rev, kind = job["revision"], job["kind"]

    def progress(*_):
        _check(job)

    if job["source"] == "web":
        if kind == "performance":
            return await performance.sync(rev, (job["first"], job["last"]), progress)
        if kind == "listing":
            listing = await products.sync(rev, "warehouse-backfill")
            return {"imported": listing["imported"], "skipped": listing["skipped"],
                    "origin": "listing-current-page", "quality": "partial"}
        observed = await shop_reports.sync(rev, kind, progress)
        if observed.get("skipped"):
            observed["quality"] = "partial"
        return observed
    async with sync._lock:
        _check(job)
        if time.time() - job["verified_at"] > 300:
            # 只用核实过的新清单启动读取。清单变化会令 scope_id 失效。
            roster = await sync.verified_store_list(ownership.identities())
            if not roster:
                raise ValueError("授权清单不可用")
            _check(job)
            job["verified_at"] = time.time()
            await asyncio.sleep(sync._CALL_GAP_S)
        _check(job)
        if kind != "performance":
            return await backfill_reports.collect(job, progress)
        scopes = ownership.identities()
        sid, day, currency = job["sid"], job["first"], job["currency"]
        evidence = []
        rows = await daily.fetch_store_day(sid, day, currency, check=progress, evidence=evidence)
        _check(job)
        bi.replace_day(sid, day, currency, rows, scopes=scopes)
        return {"imported": len(rows), "sha256": ownership.digest(evidence), "pages": len(evidence),
                "origin": "product_performance"}


async def tick():
    if not state.path().exists():
        return
    job = _claim(time.time())
    if not job:
        return
    try:
        _check(job)
        if job["source"] == "web":
            cfg = member.shop_status()
            with state.db() as c:
                busy = c.execute("""SELECT 1 FROM dispatch WHERE source=? AND status='running' AND started>=?""",
                                 (performance.LX, time.time()-member.duration(performance.LX)-20)).fetchone()
            if cfg["retry_in"] or busy:
                _finish(job, None, wait=max(5, cfg["retry_in"]), reason="等待同一账号的冷却或读取完成")
                return
        elif sync._lock.locked():
            _finish(job, None, wait=15, reason="等待日常同步完成")
            return
        result = await _read(job)
        _check(job)
        result["fetched"] = time.time()
        _finish(job, result)
    except Exception as exc:
        try:
            _check(job)
        except (ServiceError, ValueError):
            _finish(job, None, login=True, reason="授权、登录或采集币种变化，核对后继续")
            return
        if isinstance(exc, ServiceError) and exc.status_code == 429:
            _finish(job, None, wait=60, reason="来源限流，稍后继续")
        elif isinstance(exc, lingxing_service.LingXingError) and lingxing_openapi.denied(str(exc)):
            _finish(job, None, login=True, reason="接口拒绝访问，请核对授权")
        else:
            # 不能持久化带有供应商正文、网页地址等信息的异常。
            _LOG.warning("lingxing backfill %s %s", job["kind"], type(exc).__name__)
            _finish(job, None, reason="读取或校验失败，请核对来源、日期与报表限额")


async def loop():
    while True:
        await asyncio.sleep(5)
        try:
            await tick()
        except Exception as exc:
            _LOG.warning("backfill worker %s", type(exc).__name__)
