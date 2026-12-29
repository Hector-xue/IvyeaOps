"""当前部署的管理员可单独获准查看本机存档，不授予任何领星在线能力。"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re

from app.core import secrets
from app.core.identity_context import current_session, current_user
from . import accounts, routing, site_browser, state


@dataclass
class _View:
    actor: str
    binding: str
    version: tuple | None = None


_view: ContextVar[_View | None] = ContextVar("lx_local_view", default=None)
_PAGES = re.compile(
    r"/api/(?:bi/(?:status|overview|table|export)|data-sources/(?:lingxing-products|reports|members"
    r"|lingxing-boards/(?:ads|profit|inventory|promo)|lingxing-reports/[a-z0-9_]+))"
)


def binding(actor, revision, identity):
    """绑定原操作人和已校验的企业、账号分区。指纹不是登录凭据。"""
    return hashlib.sha256(json.dumps(["lx-local-v1", actor, revision, identity]).encode()).hexdigest()


def _policy():
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if not directory or not os.path.isabs(directory):
        return ""
    try:
        value = (Path(directory) / "lx-local-history").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return ""
    return value if re.fullmatch("[a-f0-9]{64}", value) else ""


@contextmanager
def page_scope(request, bound):
    """只在已验证会话的页面 GET 内有效。拒绝无用户的后台和工具内部请求。"""
    principal = current_user.get() or {}
    scope = None
    if (bound and current_session.get() and request.method == "GET" and _PAGES.fullmatch(request.url.path)
            and not request.headers.get("x-ivyea-caller") and principal.get("role") == "admin"
            and principal.get("id") == "admin" and principal.get("email")):
        value = _policy()
        if value:
            scope = _View(principal["email"], value)
    token = _view.set(scope)
    try:
        yield scope
    finally:
        _view.reset(token)


def bound_view():
    view = _view.get()
    return bool(view and view.version)


def retained(c, cfg):
    """普通过期后，仅沿用同一操作人、同一授权代次的历史查看权限。"""
    if cfg["source"] != routing.LX or cfg["node"] != state.BUILTIN or cfg["enabled"]:
        return False
    return bool(c.execute(
        """SELECT 1 FROM web_history_grant h
           JOIN browser_grants g USING(source,rev) JOIN web_accounts a USING(source,rev)
           WHERE h.source=? AND h.rev=? AND h.changed=? AND h.actor=? AND h.actor<>''
             AND a.identity NOT LIKE 'archive-%'""",
        (routing.LX, cfg["rev"], cfg["changed"], cfg["actor"])).fetchone())


def available(conn, cfg, *, expired=False):
    view = _view.get()
    if (not view or cfg["source"] != routing.LX or cfg["node"] != state.BUILTIN
            or cfg["enabled"] or not cfg["rev"] or cfg["actor"] != view.actor
            or (not expired and cfg["reason"] != site_browser.LX_PERMISSION_REVIEW)):
        return False
    version = (cfg["rev"], cfg["changed"])
    if view.version is not None and view.version != version:
        return False
    row = conn.execute(
        """SELECT a.identity, g.session FROM permissions p
           JOIN web_accounts a USING(source,rev) JOIN browser_grants g USING(source,rev)
           WHERE p.source=? AND p.rev=? AND p.actor=? AND p.changed=? AND p.node=?
             AND p.enabled=0 AND p.reason=?""",
        (routing.LX, cfg["rev"], view.actor, cfg["changed"], state.BUILTIN, cfg["reason"]),
    ).fetchone()
    if not row or not re.fullmatch("[0-9a-f]{64}", row[0] or "") or not secrets.is_encrypted(row[1]):
        return False
    if not hmac.compare_digest(view.binding, binding(view.actor, cfg["rev"], row[0])):
        return False
    # 过期的身份标识只供存档归属核对。绝不调用网站、续期或写回会话。
    identity = accounts.identity(routing.LX, secrets.decrypt(row[1]), include_expired=True)
    if not identity or not hmac.compare_digest(row[0], identity):
        return False
    view.version = version
    return True


def still_current():
    """请求期间发生断开、换号或授权变更时，禁止把先前查到的数据返回给浏览器。"""
    from app.core.security import session_principal
    from app.services import warehouse

    view = _view.get()
    if not view or not view.version:
        return True
    user = session_principal(current_session.get()) or {}
    if user.get("role") != "admin" or user.get("id") != "admin" or user.get("email") != view.actor:
        return False
    with state.db() as c:
        cfg = state.permission_row(c, routing.LX)
        return warehouse.enabled() and available(c, cfg, expired=retained(c, cfg))
