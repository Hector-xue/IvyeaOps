"""Synthetic browser grants only. No production data or external network."""
import asyncio
import json
import os
import time
from contextlib import nullcontext

import pytest

from app.core import secrets
from app.core.errors import ServiceError
from app.services.data_gateway import accounts, member, performance, routing, site_browser, state


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)


def grant(session="fixture", source=routing.LX, previous=""):
    member.connect_browser(source, session, actor="admin", cap=None, on_demand=False, previous=previous)
    return member.permission(source)


def current():
    with state.db() as c:
        return c.execute("SELECT session FROM browser_grants").fetchone()


def test_grant_state_is_local_only_and_bound_to_current_revision(monkeypatch):
    assert member.shop_status()["grant_state"] == "disabled"
    cfg = grant("synthetic-private-record")
    saved = current()[0]
    monkeypatch.setattr(member.desk, "nodes", lambda: [])
    monkeypatch.setattr(secrets, "decrypt", lambda *_: pytest.fail("status must not decrypt"))
    monkeypatch.setattr(site_browser, "window", lambda *_: pytest.fail("status must not open a browser"))
    with state.db(True) as db:
        db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,'done',?)",
                   ("stale", routing.LX, member.BUILTIN, time.time(), "", time.time()))
    row = next(r for r in member.overview()["channels"] if r["source"] == routing.LX)
    assert row["grant_state"] == "saved" and row["enabled"] and row["monthly"] == 1
    assert saved not in str(row) and "synthetic-private-record" not in str(row)
    for revision, value in (("different", saved), (cfg["rev"], ""), (cfg["rev"], "plaintext")):
        with state.db(True) as db:
            db.execute("UPDATE browser_grants SET rev=?,session=?", (revision, value))
        row = member.shop_status()
        assert row["grant_state"] == "missing" and row["enabled"]
        assert member.permission(routing.LX)["rev"] == cfg["rev"]
    with state.db(True) as db:
        db.execute("DELETE FROM browser_grants")
    assert member.shop_status()["grant_state"] == "missing"


def test_paired_grant_does_not_claim_browser_login(monkeypatch):
    node = {"id": "desk", "types": ["member.lingxing"], "member_scopes": ["lingxing:asin:US"],
            "online": False, "locked": True}
    monkeypatch.setattr(member.desk, "nodes", lambda: [node])
    member.configure(routing.LX, enabled=True, node="desk", approved=True, cap=None, actor="admin")
    assert member.shop_status()["grant_state"] == "paired"
    assert not current()


@pytest.mark.parametrize("failure", [OSError("private-detail"), asyncio.CancelledError(),
                                     ServiceError(503, "浏览器不可用"), ServiceError(422, "列不完整")])
def test_read_interruption_must_not_delete_encrypted_session(failure, caplog):
    cfg = grant()
    saved = current()[0]
    claim = member._reserve(routing.LX, cfg, time.time())

    def fail(*args):
        raise failure

    expected = asyncio.CancelledError if isinstance(failure, asyncio.CancelledError) else ServiceError
    with pytest.raises(expected) as exc:
        asyncio.run(member._browser(routing.LX, cfg, claim, fail))
    assert "private-detail" not in str(exc.value) + caplog.text
    assert current() and current()[0] == saved
    assert member.permission(routing.LX)["rev"] == cfg["rev"]
    with state.db() as c:
        assert c.execute("SELECT status FROM dispatch WHERE id=?", (claim,)).fetchone()[0] == "failed"


def test_machine_key_mismatch_is_recoverable_without_reauthorizing(tmp_path, monkeypatch):
    cfg = grant()
    saved = current()[0]
    claim = member._reserve(routing.LX, cfg, time.time())
    with monkeypatch.context() as patch:
        patch.setattr(secrets, "_key_path", lambda: tmp_path / "not_here")
        with pytest.raises(ServiceError, match="密钥"):
            asyncio.run(member._browser(routing.LX, cfg, claim, lambda *_: pytest.fail("no browser")))
        assert not (tmp_path / "not_here").exists()
        assert current() and current()[0] == saved
    with state.db(True) as c:
        c.execute("UPDATE permissions SET next=0")
    claim = member._reserve(routing.LX, cfg, time.time())
    result = asyncio.run(member._browser(routing.LX, cfg, claim, lambda s, _: (len(s), s)))
    assert result == len("fixture")
    assert secrets.decrypt(current()[0]) == "fixture"


def erp(domain, uid="1", expires=-1):
    return [{"domain": domain, "name": k, "value": v, "expires": expires}
            for k, v in (("uid", uid), ("company_id", "2"))]


def session(cookies):
    return json.dumps({"storage": {"cookies": cookies, "origins": []}})


def test_account_cookie_expiration_and_parent_conflict():
    host = "erp.lingxing.com"
    expected = accounts.identity(routing.LX, session(erp(host)))
    assert expected
    assert not accounts.identity(routing.LX, session(erp(host, expires=1)))
    assert not accounts.identity(routing.LX, session(erp(host) + erp(".lingxing.com", "3")))
    assert accounts.identity(routing.LX, session(erp(host) + erp(".lingxing.com", "3", expires=1))) == expected


def test_unverified_relogin_does_not_inherit_previous_cache():
    raw = session([])
    cfg = grant(raw, "web:helium10")
    assert grant(raw, "web:helium10", cfg["rev"])["rev"] != cfg["rev"]


def test_stale_request_after_same_identity_reauthorization(monkeypatch):
    raw = session(erp("erp.lingxing.com"))
    old = grant(raw)
    with monkeypatch.context() as frozen:
        frozen.setattr(member.time, "time", lambda: old["changed"])
        renewed = grant(raw, previous=old["rev"])
    assert old["rev"] == renewed["rev"]
    with pytest.raises(ServiceError, match="授权"):
        member._reserve(routing.LX, old, time.time())


def test_performance_does_not_swallow_explicit_login_failure(monkeypatch):
    cfg = grant(session(erp("erp.lingxing.com")))
    monkeypatch.setattr(performance.shop_reports, "check_grant", lambda rev: cfg)
    monkeypatch.setattr(site_browser, "window", lambda *a, **kw: nullcontext(None))

    def failed(*args):
        raise ServiceError(409, "领星要求登录或验证")

    monkeypatch.setattr(performance.performance_grid, "read_pages", failed)
    with pytest.raises(ServiceError, match="要求登录或验证"):
        asyncio.run(performance.sync(cfg["rev"], ["2026-01-03"] * 2, lambda *_: None))
    assert not current() and not member.shop_status()["enabled"]
    assert member.shop_status()["grant_state"] == "disabled"


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="local Chromium required")
def test_cookie_attributes_filtered_storage_new_context():
    origin = "https://erp.lingxing.com"
    with site_browser.window(routing.LX) as page:
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body>ok</body>"))
        page.goto(origin + "/erp/home")
        cookie = {"name": "sample", "value": "fixture", "path": "/erp", "domain": "erp.lingxing.com",
                  "httpOnly": True, "sameSite": "Strict", "secure": True, "expires": int(time.time()) + 600}
        page.context.add_cookies([cookie, dict(cookie, domain="foreign.invalid")])
        page.evaluate("""() => {
            localStorage.setItem("app", "sample")
            localStorage.setItem("loginform", "must-not-persist")
            sessionStorage.setItem("unrelated", "must-not-persist")
        }""")
        storage = site_browser.capture_session("lingxing", page)
    assert len(storage["cookies"]) == 1
    assert "must-not-persist" not in json.dumps(storage)
    with site_browser.window(routing.LX, storage=storage) as page:
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body>ok</body>"))
        page.goto(origin + "/erp/home")
        restored, = page.context.cookies(origin + "/erp/home")
        assert all(restored[k] == v for k, v in cookie.items())
        assert not page.context.cookies(origin + "/elsewhere")
        assert page.evaluate("localStorage.app") == "sample"
        assert not page.evaluate("document.cookie")


@pytest.mark.parametrize("storage", [
    {"origins": [{"origin": "https://www.sellersprite.com", "localStorage": []}]},
    {"cookies": [{"domain": "erp.lingxing.com.foreign.invalid"}]},
])
def test_mixed_source_storage_is_rejected_before_launch(monkeypatch, storage):
    import playwright.sync_api as api
    monkeypatch.setattr(api, "sync_playwright", lambda: pytest.fail("no browser for mixed state"))
    with pytest.raises(ServiceError, match="来源"):
        with site_browser.window(routing.LX, storage=storage):
            pytest.fail("unexpected browser")


def test_account_record_conflict_blocks_before_loading_page():
    cfg = grant(session(erp("erp.lingxing.com")))
    claim = member._reserve(routing.LX, cfg, time.time())
    with state.db(True) as db:
        db.execute("UPDATE browser_grants SET session=?",
                   (secrets.encrypt(session(erp("erp.lingxing.com", "7"))),))
    with pytest.raises(ServiceError, match="账号"):
        asyncio.run(member._browser(routing.LX, cfg, claim, lambda *_: pytest.fail("no browser")))
    assert not member.shop_status()["enabled"]


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="local Chromium required")
@pytest.mark.timeout(20)
def test_verification_before_performance_pager_stops_refresh():
    from app.services.data_gateway import performance_grid, web_query
    with site_browser.window(routing.LX) as page:
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body='<input type="password">'))
        with pytest.raises(ServiceError, match="登录或验证") as exc:
            performance_grid.filters(page, "2026-01-02", "2026-01-02", "USD", lambda: None)
        assert not isinstance(exc.value, web_query.ReadUnavailable)


@pytest.mark.parametrize("fault", ["http_rate", "body_rate", "empty", "expired"])
def test_uncertain_authorization_pauses_without_erasure_or_auto_retry(fault, monkeypatch):
    from types import SimpleNamespace
    from ivyea_agent.desk.member import browser
    from app.services.data_gateway import refresh
    from app.services import warehouse

    source = member.SPRITE if "rate" in fault else routing.LX
    scope, site = ("market", "US") if source == member.SPRITE else ("listing", "")
    cfg = grant(session([] if source == member.SPRITE else erp("erp.lingxing.com")), source)
    claim = member._reserve(source, cfg, time.time())
    with state.db(True) as db:
        if fault == "expired":
            db.execute("UPDATE browser_grants SET session=?",
                       (secrets.encrypt(session(erp("erp.lingxing.com", expires=1))),))
        db.execute("INSERT INTO web_refresh(scope,site,source,rev,status) VALUES(?,?,?,?,'queued')",
                   (scope, site, source, cfg["rev"]))
    original = current()[0]
    monkeypatch.setattr(warehouse, "enabled", lambda: True)

    def limited(*args):
        response = SimpleNamespace(request=SimpleNamespace(resource_type="xhr"),
                                   url="https://www.sellersprite.com/product",
                                   status=429 if fault == "http_rate" else 200,
                                   header_value=lambda k: "application/json" if k == "content-type" else None,
                                   json=lambda: {"code": 429})
        browser._result(response, "sellersprite", "www.sellersprite.com")
        pytest.fail("supplier limit ignored")

    monkeypatch.setattr(site_browser, "window", lambda *a, **kw: nullcontext(None))
    monkeypatch.setattr(site_browser.web_query, "sprite_lookup", limited)

    def read(data, check):
        if fault == "expired":
            pytest.fail("expired account cannot be used")
        if fault == "empty":
            raise site_browser.LoginPending("storage")
        return site_browser.lookup(source, json.dumps({"storage": {}, "tools": {"asin": "fixture"}}),
                                   "asin", "B0TEST0001", "US", "", check)

    with pytest.raises(ServiceError):
        asyncio.run(member._browser(source, cfg, claim, read))
    assert current() and current()[0] == original
    with state.db() as db:
        assert member._status(db, source)["grant_state"] == "paused"
    with pytest.raises(ServiceError):
        member.permission(source)
    assert refresh._claim(source, time.time() + 600) is None
    member.configure(source, enabled=False, node="", approved=False, cap=None, actor="admin")
    assert not current()
    with state.db() as db:
        assert member._status(db, source)["grant_state"] == "disabled"


@pytest.mark.skipif(os.getenv("IVYEA_TEST_BROWSER") != "1", reason="local Chromium required")
def test_visible_rate_limit_is_not_proof_of_logout(monkeypatch):
    from ivyea_agent.desk.member import browser
    from app.services.data_gateway import sprite_rank, store_grid

    with site_browser.window(member.SPRITE) as page:
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body="too many requests"))
        page.goto("https://www.sellersprite.com/product")
        with pytest.raises(site_browser.SessionReview):
            sprite_rank._guard(page, "US", lambda: None)
        page.set_content("<div role=alert>访问频繁</div>")
        with pytest.raises(site_browser.SessionReview):
            store_grid.check_notice(page)
        monkeypatch.setattr(site_browser, "window", lambda *a, **kw: nullcontext(page))

        def inspect(*args):
            browser.guard(page, "sellersprite", "US", verify_site=False)
            pytest.fail("warning ignored")

        monkeypatch.setattr(site_browser.web_query, "sprite_lookup", inspect)
        with pytest.raises(site_browser.SessionReview):
            site_browser.lookup(member.SPRITE, json.dumps({"storage": {}, "tools": {"asin": "fixture"}}),
                                "asin", "B0TEST0001", "US", "", lambda: None)
