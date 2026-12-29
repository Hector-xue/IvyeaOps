"""领星报表任务。保存经筛选的核对项和原件，不保存请求正文、浏览器凭据或下载链接。"""
from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import json
import secrets
import sqlite3
import time

from app.core import risk_audit, secrets as credentials
from app.core.config import settings
from app.core.db_migrations import checked_connect
from app.core.errors import ServiceError
from . import accounts, member, routing, state
from .web_query import ReadUnavailable


@contextmanager
def _db():
    path = settings.data_dir / "lingxing_reports.sqlite3"
    with closing(checked_connect(path, risk_audit.RECEIPT_VERSIONS[path.name], timeout=10)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("""CREATE TABLE IF NOT EXISTS originals(
                   rev TEXT, sha TEXT, data BLOB NOT NULL, PRIMARY KEY(rev,sha))""")
        db.execute("""CREATE TABLE IF NOT EXISTS reports(
                   id TEXT PRIMARY KEY, rev TEXT NOT NULL, updated REAL, body TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS report_index ON reports(rev,updated DESC)")
        db.execute("""CREATE TABLE IF NOT EXISTS leases(
                   rev TEXT PRIMARY KEY, owner TEXT NOT NULL, until_ts REAL NOT NULL)""")
        yield db


@contextmanager
def _listing_db():
    """查看目录不初始化空账本，不获取任务租约。"""
    path = settings.data_dir / "lingxing_reports.sqlite3"
    if not path.is_file():
        yield None
        return
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db


@contextmanager
def lease(rev):
    """同一账号的日常刷新、历史补采、重新解析和导入不能并发覆盖。"""
    import os
    import psutil
    owner = str(os.getpid()) + "/" + secrets.token_hex(16)
    now = time.time()
    with _db() as db:
        db.execute("DELETE FROM leases WHERE rev=? AND until_ts<?", (rev, now))
        row = db.execute("SELECT owner FROM leases WHERE rev=?", (rev,)).fetchone()
        if row and not psutil.pid_exists(int(row[0].split("/")[0])):
            db.execute("DELETE FROM leases WHERE rev=? AND owner=?", (rev, row[0]))
        if not db.execute("INSERT OR IGNORE INTO leases VALUES(?,?,?)",
                          (rev, owner, now + member.REPORT_TIMEOUT + 90)).rowcount:
            raise ReadUnavailable(409, "同一账号正在处理报表，请稍后重试", "busy")
    try:
        yield owner
    finally:
        with _db() as db:
            db.execute("DELETE FROM leases WHERE rev=? AND owner=?", (rev, owner))


def _check(db, rev, owner):
    if not db.execute("SELECT 1 FROM leases WHERE rev=? AND owner=? AND until_ts>?",
                      (rev, owner, time.time())).fetchone():
        raise ReadUnavailable(409, "报表处理已中断，请核对原件再继续", "stopped")


def _records(db, rev):
    for row in db.execute("SELECT body FROM reports WHERE rev=? ORDER BY updated DESC", (rev,)):
        yield json.loads(row[0])


def _get(rev, ident):
    with _db() as db:
        row = db.execute("SELECT body FROM reports WHERE rev=? AND id=?", (rev, ident)).fetchone()
    if not row:
        raise ServiceError(404, "当前领星账号下未找到报表")
    return json.loads(row[0])


def _new(kind, start, end, currency, origin):
    return {"id": secrets.token_hex(12), "kind": kind, "start": start, "end": end, "currency": currency,
                "origin": origin, "status": "pending", "detail": "", "filename": "", "remote_id": "", "attempts": 0,
                "sha256": "", "bytes": 0, "shops": [], "imported": 0, "created": time.time()}


def _save(rev, owner, job, data=None, *, receipt="progress", **changes):
    body = dict(job, **changes, updated=time.time())
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        _check(db, rev, owner)
        if data is not None:
            digest = hashlib.sha256(data).hexdigest()
            if job["sha256"] and job["sha256"] != digest:
                raise ServiceError(409, "原件已存档，禁止替换")
            db.execute("INSERT OR IGNORE INTO originals VALUES(?,?,?)", (rev, digest, data))
            if not db.execute("SELECT 1 FROM originals WHERE rev=? AND sha=? AND data=?",
                              (rev, digest, data)).fetchone():
                raise sqlite3.IntegrityError("报表原件未完整保存")
            body.update(sha256=digest, bytes=len(data))
        encoded = json.dumps(body, ensure_ascii=False, allow_nan=False)
        before = db.total_changes
        saved = db.execute("""INSERT INTO reports(id,rev,updated,body) VALUES(?,?,?,?)
                             ON CONFLICT(id) DO UPDATE SET updated=excluded.updated,body=excluded.body
                             WHERE rev=excluded.rev""", (job["id"], rev, body["updated"], encoded))
        if saved.rowcount != 1 or db.total_changes != before + 1:
            raise sqlite3.IntegrityError("报表任务归属冲突或状态未保存")
        # 回执和原件目录同库提交。经营日表独立入库，不能靠重投回执重做入库或申请导出。
        # 不记录文件名、店铺、授权版本、报表内容、下载地址或失败原文。
        risk_audit.stage(db, "warehouse", "report." + receipt, body["id"], body["status"],
                         detail={k: body[k] for k in ("origin", "attempts", "sha256", "bytes", "imported")})
        db.commit()
        risk_audit.flush(db)
    job.update(body)


def _read(rev, job):
    with _db() as db:
        row = db.execute("SELECT data FROM originals WHERE rev=? AND sha=?", (rev, job["sha256"])).fetchone()
    if not row or hashlib.sha256(row[0]).hexdigest() != job["sha256"]:
        raise ServiceError(409, "未找到完整原件，已暂停处理")
    return row[0]


def verify_identity(revision, *, allow_expired=False):
    with state.db() as conn:
        row = conn.execute("""SELECT session,identity FROM browser_grants JOIN web_accounts USING(source,rev)
                           WHERE source=? AND rev=? AND identity<>'' AND identity NOT LIKE 'archive-%'""",
                           (routing.LX, revision)).fetchone()
    session = credentials.decrypt(row[0]) if row and credentials.is_encrypted(row[0]) else ""
    if not session or accounts.identity(routing.LX, session, include_expired=allow_expired) != row[1]:
        raise ServiceError(403, "请重新登录领星，核实账号归属")


class Transfer:
    """每次导出先持久化提交意图。结果未知时只查原任务，绝不再点一次导出。"""

    def __init__(self, revision, owner, start, end, currency, resume=""):
        self.rev, self.owner = revision, owner
        self.exclude = set()
        self.job = None
        with _db() as db:
            for record in _records(db, revision):
                if (record["origin"] == "upload" or (record.get("_archived") and not resume) or (record["start"], record["end"]) != (start, end)):
                    continue
                if record["remote_id"]:
                    self.exclude.add(record["remote_id"])
                if (record["currency"] == currency and record["status"] != "imported"
                        and not record.get("_remote_failed") and (not resume or resume == record["id"])):
                    self.job = record
                    break
        if resume and not self.job:
            raise ServiceError(409, "未找到可恢复的同币种原任务，请核对报表状态和采集币种")
        self.job = self.job or _new("performance", start, end, currency, "export")
        self.resume = bool(resume)
        self.save(attempts=self.job["attempts"] + 1, detail="")

    def save(self, data=None, **changes):
        _save(self.rev, self.owner, self.job, data, **changes)

    def preserve(self, data):
        j = self.job
        self.save(data, filename=f"产品表现ASIN_{j['start']}_{j['end']}.xlsx", status="downloaded")

    def parse(self):
        from . import performance_grid
        j = self.job
        verify_identity(self.rev)
        if not j.get("_summary"):
            raise ReadUnavailable(409, "缺少日表核对依据，保留原件待核对")
        try:
            rows = performance_grid.parse(_read(self.rev, j), j["start"], j["end"], j["_total"], j["_sums"],
                                          currency=j["currency"], evidence=self)
            self.save(_checked=True, shops=sorted({row["shop"] for row in rows}))
        except ServiceError:
            raise
        except Exception:
            raise ReadUnavailable(409, "文件解析失败，原件已保留，请核对报表格式") from None
        return rows

    @property
    def start(self):
        return self.job["start"]

    @property
    def end(self):
        return self.job["end"]

    @property
    def code(self):
        return self.job["currency"]

    def verify(self, total):
        if total != self.job["_total"] or not (self.job["remote_id"] or self.job.get("_archived")):
            raise ReadUnavailable(409, "日表任务或行数不符")
        return self.job["_summary"]

    @property
    def require_file_currency(self):
        return not self.job.get("_export_verified")
