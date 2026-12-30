"""手机只读授权。与原网页会话同生效范围，不在登录库里签发另一份会话。"""
from __future__ import annotations

import hmac
import os
import re
import secrets
import sqlite3
import stat
import time
import unicodedata
from contextlib import closing, contextmanager

from app.core import companion_storage, security
from app.core.config import settings
from app.core.errors import ServiceError

_CODE = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_MAX_DEVICES = 12
_TOKEN = re.compile(r"ivphone_[a-zA-Z0-9_-]{43}")
_DAY = 86400
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS pairing (
        owner TEXT PRIMARY KEY, digest TEXT UNIQUE NOT NULL, session TEXT NOT NULL,
        expires INTEGER NOT NULL, until INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS devices (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, owner TEXT NOT NULL, digest TEXT UNIQUE NOT NULL,
        session TEXT NOT NULL, created INTEGER NOT NULL, seen INTEGER NOT NULL, expires INTEGER NOT NULL)""",
    "CREATE TABLE IF NOT EXISTS attempts (kind TEXT NOT NULL, at INTEGER NOT NULL)",
)


def _digest(kind, value):
    return hmac.digest(settings.secret_key.encode(), f"ivyea.phone.v1:{kind}:{value}".encode(), "sha256").hex()


def _path():
    # 与登录库一样，目录根部的隐藏文件不随数据导出。
    return settings.data_dir / companion_storage.NAME


@contextmanager
def _transaction():
    try:
        path = _path()
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            mode = path.lstat()
            if not stat.S_ISREG(mode.st_mode) or mode.st_nlink != 1:
                raise OSError("invalid storage")
            if os.name != "nt" and (mode.st_mode & 0o077 or mode.st_uid != os.geteuid()):
                raise OSError("insecure storage")
        else:
            os.close(fd)
        with closing(sqlite3.connect(path, timeout=2)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            for statement in _SCHEMA:
                db.execute(statement)
            yield db
    except (OSError, sqlite3.Error) as exc:
        raise ServiceError(503, "通知授权存储暂不可用") from exc


def _admin(session):
    actor = security.session_principal(session)
    return bool(actor and actor.get("role") == "admin" and actor.get("id") == security.ADMIN_ID)


def _owner():
    if not _admin(security.current_session.get()):
        raise ServiceError(401, "请重新登录管理员账号")
    return security.ADMIN_ID


def _limit(db, kind, now, max_count):
    db.execute("DELETE FROM attempts WHERE at<=?", (now - 60,))
    if db.execute("SELECT COUNT(*) FROM attempts WHERE kind=?", (kind,)).fetchone()[0] >= max_count:
        raise ServiceError(429, "申请过于频繁，请稍后重试")
    db.execute("INSERT INTO attempts VALUES (?, ?)", (kind, now))


def _prune(db, now):
    db.execute("DELETE FROM pairing WHERE expires<=?", (now,))
    db.execute("DELETE FROM devices WHERE expires<=?", (now,))


def devices():
    owner = _owner()
    with _transaction() as db:
        _prune(db, int(time.time()))
        rows = db.execute("SELECT * FROM devices WHERE owner=? ORDER BY created DESC", (owner,)).fetchall()
        pair = db.execute("SELECT * FROM pairing WHERE owner=?", (owner,)).fetchone()
    valid = {session: _admin(session) for session in {r["session"] for r in rows}}
    result = {"devices": [
        {"id": r["id"], "name": r["name"], "created_at": r["created"], "last_seen": r["seen"],
         "expires_at": r["expires"]} for r in rows if valid[r["session"]]
    ]}
    if pair and _admin(pair["session"]):
        result["pair_expires_at"] = pair["expires"]
    return result


def issue():
    owner = _owner()
    session = security.current_session.get()
    with _transaction() as db:
        now = int(time.time())
        _prune(db, now)
        _limit(db, "issue", now, 6)
        until = min(now + 7 * _DAY, security.session_expiry(session))
        if until <= now:
            raise ServiceError(401, "请重新登录后生成配对码")
        expires = min(now + 300, until)
        code = "".join(secrets.choice(_CODE) for _ in range(12))
        db.execute("INSERT OR REPLACE INTO pairing VALUES (?,?,?,?,?)",
                   (owner, _digest("pair", code), session, expires, until))
    return {"code": code, "expires_at": expires}


def cancel_pair():
    owner = _owner()
    with _transaction() as db:
        db.execute("DELETE FROM pairing WHERE owner=?", (owner,))
    return {"ok": True}


def remove(device_id):
    owner = _owner()
    with _transaction() as db:
        db.execute("DELETE FROM devices WHERE owner=? AND id=?", (owner, device_id))
    return {"ok": True}


def exchange(code, name):
    if (not isinstance(code, str) or not re.fullmatch(r"[A-Z0-9]{12}", code)
            or not isinstance(name, str) or not 1 <= len(name.strip()) <= 60
            or any(unicodedata.category(c)[0] == "C" for c in name)):
        raise ServiceError(422, "请检查设备名称和 12 位配对码")
    with _transaction() as db:
        now = int(time.time())
        _limit(db, "exchange", now, 15)
        _prune(db, now)
        pair = db.execute("SELECT * FROM pairing WHERE digest=?", (_digest("pair", code),)).fetchone()
        if pair and _admin(pair["session"]):
            owner = pair["owner"]
            current = db.execute("SELECT id,session FROM devices WHERE owner=?", (owner,)).fetchall()
            if len(current) >= _MAX_DEVICES:
                for row in current:
                    if not _admin(row["session"]):
                        db.execute("DELETE FROM devices WHERE id=?", (row["id"],))
                if db.execute("SELECT COUNT(*) FROM devices WHERE owner=?", (owner,)).fetchone()[0] >= _MAX_DEVICES:
                    raise ServiceError(409, "请先移除不再使用的通知设备")
            token = "ivphone_" + secrets.token_urlsafe(32)
            device_id = "ph_" + secrets.token_hex(12)
            db.execute("DELETE FROM pairing WHERE owner=?", (owner,))
            db.execute("INSERT INTO devices VALUES (?,?,?,?,?,?,?,?)",
                       (device_id, name.strip(), owner, _digest("token", token), pair["session"], now, now, pair["until"]))
            return {"device_id": device_id, "token": token, "expires_at": pair["until"]}
    # 在事务提交后报告匹配失败，错误尝试同样计入限速。
    raise ServiceError(401, "配对码无效、已过期或已使用")


def identify(token, *, disconnect=False, touch=False):
    if not _TOKEN.fullmatch(token):
        raise ServiceError(401, "通知凭据无效")
    with _transaction() as db:
        now = int(time.time())
        row = db.execute("SELECT * FROM devices WHERE digest=? AND expires>?",
                         (_digest("token", token), now)).fetchone()
        principal = security.session_principal(row["session"]) if row else None
        if not principal or principal.get("id") != security.ADMIN_ID or principal.get("role") != "admin":
            raise ServiceError(401, "通知设备已断开，请重新配对")
        if disconnect:
            db.execute("DELETE FROM devices WHERE id=?", (row["id"],))
        elif touch and row["seen"] < now:
            db.execute("UPDATE devices SET seen=? WHERE id=?", (now, row["id"]))
    return {"device_id": row["id"], "expires_at": row["expires"]}, principal
