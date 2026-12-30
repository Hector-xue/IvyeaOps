"""原管理员的本机历史浏览权限。与在线查询、后台作业和智能体严格分开。"""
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
    sprite: bool = False
    lx_version: tuple | None = None
    sprite_version: tuple | None = None

    @property
    def version(self):
        # 同一个账号管理页可同时展示领星和卖家精灵，两个归属都须在响应前重验。
        return self.lx_version or self.sprite_version


_view: ContextVar[_View | None] = ContextVar("lx_local_view", default=None)
_SPRITE_PAGES = {"/api/data-sources", "/api/data-sources/refresh", "/api/home/keywords",
                 "/api/home/watch-snapshots"}
# 旧版遇到这些固定登录提示会清除 browser_grants，保留原管理员和已核验的账号分区。
# 不接受模糊匹配。手动断开、限流、账号更换和不明错误不应借此获得历史权限。
_SPRITE_LOGIN_FAILURES = {
    "卖家精灵要求登录或验证，请本人确认",
    "卖家精灵要求登录或验证，请在我的账号重新授权",
    "卖家精灵要求登录，请重新授权",
    "卖家精灵要求登录，请在「我的账号」重新授权",
    "卖家精灵未能恢复登录，请在「我的账号」重新登录并授权",
    "网站要求登录或验证，请在「我的账号」重新登录后再查",
    "网站要求重新登录，请在我的账号重新授权",
}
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
    if (bound and current_session.get() and request.method == "GET"
            and not request.headers.get("x-ivyea-caller") and principal.get("role") == "admin"
            and principal.get("id") == "admin" and principal.get("email")):
        if request.url.path in _SPRITE_PAGES:
            scope = _View(principal["email"], "", sprite=True)
        elif _PAGES.fullmatch(request.url.path):
            value = _policy()
            members = request.url.path == "/api/data-sources/members"
            if value or members:
                scope = _View(principal["email"], value, sprite=members)
    token = _view.set(scope)
    try:
        yield scope
    finally:
        _view.reset(token)


def bound_view():
    view = _view.get()
    return bool(view and view.lx_version)


def sprite_owner(cfg):
    view = _view.get()
    return bool(view and view.sprite and cfg["source"] == state.SPRITE and cfg["actor"] == view.actor
                and cfg["node"] == state.BUILTIN and cfg["rev"] and not cfg["enabled"] and cfg["reason"])


def sprite_available(c, cfg):
    """仅本人工作台查看同一账号的快照。登录过期不授权接口、智能体或新抓取。"""
    from app.services import warehouse

    view = _view.get()
    if not sprite_owner(cfg) or not warehouse.enabled():
        return False
    row = c.execute(
        """SELECT a.identity,g.session,h.actor IS NOT NULL AS expired
           FROM permissions p JOIN web_accounts a USING(source,rev)
           LEFT JOIN browser_grants g USING(source)
           LEFT JOIN web_history_grant h USING(source)
           WHERE p.source=? AND p.rev=? AND p.actor=? AND p.changed=? AND p.node=?
             AND (g.source IS NULL OR g.rev=p.rev)
             AND (h.source IS NULL OR (h.rev=p.rev AND h.actor=p.actor AND h.changed=p.changed))
             AND p.enabled=0 AND p.reason=?""",
        (state.SPRITE, cfg["rev"], view.actor, cfg["changed"], state.BUILTIN, cfg["reason"]),
    ).fetchone()
    if not row or not re.fullmatch("[0-9a-f]{64}", row[0] or ""):
        return False
    version = (cfg["rev"], cfg["changed"], row[0], cfg["reason"], row[1] is None)
    if view.sprite_version is not None and view.sprite_version != version:
        return False
    if row[1] is None:
        if row[2] or cfg["reason"] not in _SPRITE_LOGIN_FAILURES:
            return False
        view.sprite_version = version
        return True
    if not secrets.is_encrypted(row[1]):
        return False
    session = secrets.decrypt(row[1])
    identity = accounts.identity(state.SPRITE, session, include_expired=True)
    if not identity or not hmac.compare_digest(identity, row[0]):
        return False
    # 旧版把身份 Cookie 自然过期归为暂停。必须用原加密记录证明只有过期才导致无法识别。
    if not row[2] and (cfg["reason"] != "授权账号身份暂时无法核实，已暂停查询并保留会话，请本人核对"
                       or accounts.identity(state.SPRITE, session)):
        return False
    view.sprite_version = version
    return True


def sprite_bound(revision):
    view = _view.get()
    return bool(view and view.sprite_version and view.sprite_version[0] == revision)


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
    if (not view or not view.binding or cfg["source"] != routing.LX or cfg["node"] != state.BUILTIN
            or cfg["enabled"] or not cfg["rev"] or cfg["actor"] != view.actor
            or (not expired and cfg["reason"] != site_browser.LX_PERMISSION_REVIEW)):
        return False
    version = (cfg["rev"], cfg["changed"])
    if view.lx_version is not None and view.lx_version != version:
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
    view.lx_version = version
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
        if view.sprite_version and not sprite_available(c, state.permission_row(c, state.SPRITE)):
            return False
        if not view.lx_version:
            return True
        cfg = state.permission_row(c, routing.LX)
        return warehouse.enabled() and available(c, cfg, expired=retained(c, cfg))
