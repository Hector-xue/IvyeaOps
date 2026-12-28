"""合成授权和可见权限告警。不得使用线上浏览器或业务凭据。"""
import asyncio
import json
import os
import time
from unittest.mock import MagicMock

import pytest

from app.core.config import settings
from app.core.errors import ServiceError
from app.services.data_gateway import member, performance, routing, shop_reports, site_browser, store_grid
from app.services.data_gateway.web_query import ReadUnavailable


def alert_page(text, *, password=True):
    """模拟错误弹窗。匹配策略仍走生产过滤器。"""
    page = MagicMock()
    page.url = "https://erp.lingxing.com/#/login"

    def locate(selector):
        loc = MagicMock()
        loc.count.return_value = int(password and "type=password" in selector)
        loc.or_.side_effect = lambda other: loc if loc.count() else other

        def match(*, has_text):
            loc.count.return_value = int('role="alert"' in selector and bool(has_text.search(text)))
            return loc

        loc.filter.side_effect = match
        return loc

    page.locator.side_effect = locate
    page.get_by_text.return_value.filter.return_value.count.return_value = 0
    return page


@pytest.mark.parametrize("warning", [
    "店铺授权异常提醒", "您没有访问权限", "权限不足，请联系管理员", "该店铺授权已撤销",
    "账号权限已变更", "账号已被冻结", "密码已被修改，请重新登录", "Access denied",
])
def test_explicit_permission_denial_stops_web_history(tmp_path, monkeypatch, warning):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    jar = [{"name": k, "value": str(v), "domain": "erp.lingxing.com"}
           for k, v in (("uid", 10), ("company_id", 20))]
    rev = member.connect_browser(routing.LX, json.dumps({"storage": {"cookies": jar}}),
                                 actor="admin", cap=None, on_demand=False, previous="")
    cfg = member.permission(routing.LX)
    claim = member._reserve(routing.LX, cfg, time.time())
    page = alert_page(warning)

    def denied(*_):
        store_grid.check_notice(page)
        pytest.fail("unexpectedly accepted denied page")

    with pytest.raises(ServiceError, match="暂停读取"):
        asyncio.run(member._browser(routing.LX, cfg, claim, denied))
    status = member.shop_status()
    assert status["grant_state"] == "paused" and not status["history_only"]
    for read in (lambda: shop_reports.check_history(rev), lambda: performance.snapshot(rev, "USD")):
        with pytest.raises(ServiceError):
            read()
    with pytest.raises(site_browser.SessionReview):
        site_browser.capture_session("lingxing", page)
    page.context.storage_state.assert_not_called()


@pytest.mark.parametrize("route", ["/erp/productExpressionNew", "/#/verify", "/login/mfa", "/challenge"])
def test_a_password_prompt_does_not_prove_the_previous_session_expired(route):
    page = alert_page("")
    page.url = "https://erp.lingxing.com" + route
    with pytest.raises(site_browser.SessionReview, match="登录或验证") as exc:
        store_grid.check_login(page)
    assert not isinstance(exc.value, site_browser.LoginExpired)


def test_normal_expiry_and_transient_errors_remain_distinct():
    with pytest.raises(site_browser.LoginExpired):
        store_grid.check_notice(alert_page(""))
    with pytest.raises(ReadUnavailable):
        store_grid.check_notice(alert_page("网络错误", password=False))


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="local Chromium required")
def test_only_visible_authority_notices_block_discovery():
    with site_browser.window(routing.LX) as page:
        page.set_content('<div class="store-auth-alert-dialog" hidden>店铺授权异常提醒</div>'
                         '<div class="no-auth">没有权限</div><table><tr><td>Access denied</td></tr></table>')
        store_grid.check_notice(page)
        page.set_content('<div>登录已过期</div>')
        with pytest.raises(site_browser.LoginExpired):
            store_grid.check_notice(page)
        page.set_content('<input type=password><input autocomplete="one-time-code"><div>登录已过期</div>')
        with pytest.raises(site_browser.SessionReview, match="登录或验证") as exc:
            store_grid.check_notice(page)
        assert not isinstance(exc.value, site_browser.LoginExpired)
        for html in ('<div class="store-auth-alert-dialog">店铺授权异常提醒</div>',
                     '<input type=password><div role="alert">权限不足，登录已过期</div>',
                     '<h1>Access denied</h1>', '<div>403 Forbidden</div>'):
            page.set_content(html)
            with pytest.raises(site_browser.SessionReview, match="暂停读取"):
                store_grid.check_notice(page)
