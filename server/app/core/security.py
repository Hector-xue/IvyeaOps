"""Session token and authentication dependencies.

Multi-user scheme:
- Admin: a single special account (env / hub_settings password). role='admin'.
- Registered users: rows in core.users, role='user', must be status='active'.
- On login we issue a signed cookie carrying {id, role}. ``require_user``
  decodes it, re-validates registered users against the DB (so suspend takes
  effect immediately), stashes the resolved user in a contextvar, and returns
  the identity string (email) for backward compatibility with existing routers.
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
import sqlite3
import time
from contextlib import closing
from typing import Any, Dict, Optional

import bcrypt
from fastapi import Cookie, Depends, HTTPException, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.core.config import settings
from app.core.identity_context import current_session as current_session, current_user

_serializer = URLSafeTimedSerializer(settings.secret_key, salt="ivyea-ops.session")

ADMIN_ID = "admin"


def _resolve_session_principal(session: str) -> Dict[str, Any]:
    """Decode one session cookie into a normalized principal dict.

    Returns ``{"id", "role", "email"}`` or raises the same HTTP errors used by
    the public auth dependencies. This avoids relying on ContextVar propagation
    across FastAPI's sync dependency / endpoint thread hops.
    """
    if not session:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="not authenticated")

    data = _decode(session)
    if not data or "id" not in data:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid session")

    u = data["principal"]
    if u["id"] == ADMIN_ID:
        return u
    return {
        "id": u["id"],
        "role": u.get("role", "user"),
        "email": u["email"],
        "permissions": u.get("permissions", []) or [],
        "position": u.get("position", ""),
    }


def verify_password(plain: str, hashed: str) -> bool:
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except ValueError:
        return False


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def session_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _grant_store():
    # 隐藏库不进入数据备份。恢复旧数据或丢失会话库必须重新登录。
    return settings.data_dir / ".login-grants.sqlite3"


# 仅用于主会话库写失败。这里不记录 Cookie、账户信息或业务数据。
_denied = set()


def _denial_path(digest: str):
    return settings.data_dir / (".login-denied-" + digest)


def _deny_after_error(digest: str):
    _denied.add(digest)
    marker = _denial_path(digest)
    try:
        with marker.open("xb") as stream:
            os.fsync(stream.fileno())
        if os.name != "nt":
            fd = os.open(marker.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    except FileExistsError:
        return
    except OSError as exc:
        logging.getLogger(__name__).critical(
            "会话注销及拒绝标记均无法确认，须隔离其他进程并在重启前检查会话库（%s）", type(exc).__name__)


def admin_credential_version(password_hash: str, epoch: str) -> str:
    version = settings.admin_version_input(password_hash)
    return session_digest(settings.admin_user + "\0" + epoch + "\0" + version)


def _principal_and_version(owner: str):
    from app.core import hub_settings, users
    if owner == ADMIN_ID:
        effective, epoch = hub_settings.admin_credentials()
        return ({"id": ADMIN_ID, "role": "admin", "email": settings.admin_user},
                admin_credential_version(effective, epoch))
    if owner.isdecimal():
        user = users.get_by_id(int(owner))
        if user and user.get("status") == "active":
            # 非 SQLite 身份适配器至少绑定用户 ID 和邮箱；内置用户带密码和状态世代。
            version = getattr(user, "credential_version", None)
            return user, version or session_digest(owner + "\0" + user["email"])
    return None, None


def session_principal(digest: str) -> Optional[Dict[str, Any]]:
    """重查会话、当前身份和权限。内部桥接回执不产生可用于浏览器的用户身份。"""
    if (not isinstance(digest, str) or len(digest) != 64 or digest in _denied
            or any(c not in "0123456789abcdef" for c in digest)):
        return None
    for marker in (_denial_path(digest), settings.data_dir / ".restore-quarantine"):
        try:
            marker.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return None
        return None
    try:
        path = _grant_store()
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            row = db.execute("SELECT owner,version FROM web_sessions WHERE digest=? AND expires>?",
                             (digest, int(time.time()))).fetchone()
        if not row:
            return None
        owner, version = row
        if owner == "ops-bridge" and version == "":
            return {}
        user, current = _principal_and_version(owner)
        if current and secrets.compare_digest(version, current):
            return user
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        return None
    return None


def session_expiry(digest: str) -> int:
    """返回当前授权的绝对截止时间；身份和权限仍须单独使用 session_principal 核验。"""
    try:
        with closing(sqlite3.connect(_grant_store().resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            row = db.execute("SELECT expires FROM web_sessions WHERE digest=?", (digest,)).fetchone()
            return int(row[0]) if row else 0
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return 0


def session_active(digest: str) -> bool:
    return session_principal(digest) is not None


def _drop(db, digest):
    db.execute("DELETE FROM web_sessions WHERE digest=?", (digest,))
    if db.execute("SELECT 1 FROM web_sessions WHERE digest=?", (digest,)).fetchone():
        raise sqlite3.IntegrityError("session removal not confirmed")


def signed_browser_session(token: str) -> str:
    """由客户端传入的值必须先验签。禁止 Cookie 撤销内部的授权或伪造失败标志。"""
    if token:
        try:
            data = _serializer.loads(token, max_age=settings.session_max_age_seconds)
        except (SignatureExpired, BadSignature):
            return ""
        if isinstance(data, dict) and data.get("nonce"):
            return token
    return ""


def revoke_session(token: str) -> None:
    if not token:
        return
    digest = session_digest(token)
    try:
        with closing(sqlite3.connect(_grant_store(), timeout=2)) as db, db:
            _drop(db, digest)
    except (OSError, sqlite3.Error) as exc:
        _deny_after_error(digest)
        raise HTTPException(503, "退出未确认，请检查会话存储后重试") from exc


def issue_session(user_id: Any, role: str, *, previous: str = "",
                  verified_version: Optional[str] = None) -> str:
    # 登录时绑定真正通过密码检查的那份凭据。长时间 bcrypt 校验不能让旧密码
    # 换取密码重置后的会话。内部签发接口则使用即时读取的账号状态。
    try:
        _, version = _principal_and_version(str(user_id))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(503, "暂时无法核验账号状态") from exc
    if not version or (verified_version is not None and version != verified_version):
        raise HTTPException(401, "账号状态已更改，请重新登录")
    now = int(time.time())
    token = _serializer.dumps({"id": user_id, "r": role, "t": now, "nonce": secrets.token_urlsafe(16)})
    register_session(token, settings.session_max_age_seconds, previous=previous, owner=str(user_id), version=version)
    return token


def register_session(token: str, ttl: int, *, previous: str = "",
                     owner: str = "ops-bridge", version: str = "") -> None:
    now = int(time.time())
    path = _grant_store()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=2)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS web_sessions(digest TEXT PRIMARY KEY, expires INTEGER NOT NULL)")
            columns = {r[1] for r in db.execute("PRAGMA table_info(web_sessions)")}
            for column in ("owner", "version"):
                if column not in columns:
                    # 旧记录没有凭据绑定，无法再作为登录或桥接授权。
                    db.execute(f"ALTER TABLE web_sessions ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            db.execute("CREATE INDEX IF NOT EXISTS web_sessions_expiry ON web_sessions(expires)")
            db.execute("DELETE FROM web_sessions WHERE expires<=?", (now,))
            if previous:
                _drop(db, session_digest(previous))
            added = db.execute("INSERT INTO web_sessions(digest,expires,owner,version) VALUES (?,?,?,?)",
                               (session_digest(token), now + ttl, owner, version))
            if added.rowcount != 1:
                raise sqlite3.IntegrityError("session creation not confirmed")
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "登录未确认，请检查会话存储后重试") from exc


def _decode(token: str) -> Optional[Dict[str, Any]]:
    try:
        data = _serializer.loads(token, max_age=settings.session_max_age_seconds)
    except (SignatureExpired, BadSignature):
        return None
    if not isinstance(data, dict) or not data.get("nonce"):
        return None
    principal = session_principal(session_digest(token))
    if not principal or str(data.get("id")) != str(principal.get("id")):
        return None
    return {**data, "principal": principal}


def verify_session(token: str, *, module: str = "") -> Optional[str]:
    """Backward-compatible identity check for WebSocket auth."""
    data = _decode(token) if token else None
    if not data:
        return None
    principal = data["principal"]
    if module and not _module_allowed(principal, module):
        return None
    return principal["email"]


def _module_allowed(principal, module):
    return principal.get("role") == "admin" or module in (principal.get("permissions") or [])


def is_admin() -> bool:
    cu = current_user.get()
    return bool(cu and cu.get("role") == "admin")


def user_data_dir():
    """Per-user data directory for isolating user-facing storage.

    - admin / no request context (background tasks) → the shared data_dir
      (admin keeps the existing global DBs unchanged).
    - registered user → data_dir/users/{id}/ (created on demand).
    """
    cu = current_user.get()
    if cu and cu.get("role") != "admin" and cu.get("id") not in (None, ADMIN_ID):
        d = settings.data_dir / "users" / str(cu["id"])
        d.mkdir(parents=True, exist_ok=True)
        return d
    return settings.data_dir


def require_user(
    session: Optional[str] = Cookie(default=None, alias=settings.session_cookie_name),
) -> str:
    """FastAPI dependency: validate session, set current_user contextvar, return
    the identity string (email/admin user). 401 if unauthenticated/invalid,
    403 if the registered user is no longer active."""
    cu = _resolve_session_principal(session or "")
    current_user.set(cu)
    return cu["email"]


def require_user_info(
    session: Optional[str] = Cookie(default=None, alias=settings.session_cookie_name),
) -> Dict[str, Any]:
    """Like require_user, but returns the normalized principal dict directly."""
    cu = _resolve_session_principal(session or "")
    current_user.set(cu)
    return cu


def require_admin(
    _user: str = Depends(require_user),
    session: Optional[str] = Cookie(default=None, alias=settings.session_cookie_name),
) -> str:
    """Dependency for admin-only routes/routers.

    In production we resolve the principal from the session directly so sync
    dependency/thread hops cannot drop the admin role. In tests, many fixtures
    override ``require_user`` without issuing a cookie; when no session cookie is
    present we trust that upstream override and keep the legacy behavior.
    """
    if not session:
        return _user

    cu = _resolve_session_principal(session)
    current_user.set(cu)
    if cu.get("role") != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要管理员权限")
    return cu["email"]


def require_module(module_key: str):
    """Dependency factory gating a router/route behind a grantable module.

    Admin passes unconditionally; a registered user passes only if the module
    key is in their granted permissions. Used at the router level in main.py so
    granted users reach the module's API while others get 403."""

    def _dep(
        _user: str = Depends(require_user),
        session: Optional[str] = Cookie(default=None, alias=settings.session_cookie_name),
    ) -> str:
        # No cookie → trust an upstream require_user override (test fixtures),
        # matching require_admin's behavior.
        #
        # 这里必须走 Depends(require_user) 而不是直接 `return require_user(session)`：
        # 直接调用是普通的 Python 函数调用，**绕过 FastAPI 的 dependency_overrides**，
        # 于是上面这句注释描述的行为从来没有真的发生过 —— 测试里 override 了
        # require_user 也没用，请求照样 401。app/tests 里 61 项常年红着就是这个原因
        # （而它们不在 CI 里，所以没人知道）。
        # 生产行为不变：没有 cookie 时 require_user 自己就会抛 401。
        if not session:
            return _user
        cu = _resolve_session_principal(session)
        current_user.set(cu)
        if _module_allowed(cu, module_key):
            return cu["email"]
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无该板块访问权限")

    return _dep
