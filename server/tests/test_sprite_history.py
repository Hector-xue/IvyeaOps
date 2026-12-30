"""卖家精灵登录自然过期后，只有原本人可浏览已保存的市场看板。"""
import asyncio
import base64
import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app.core import secrets, security
from app.core.config import settings
from app.core.errors import ServiceError
from app.services import warehouse
from app.services.data_gateway import accounts, cache, local_history, market_board, member, refresh, routing, site_browser
from app.services.warehouse import store as archive
from app.services.watchlist import asins, keywords, store

SOURCE = member.SPRITE
OWNER = "test-owner"
ITEM = "B000000123"
TERM = "desk lamp"
BASE = "/api/data-sources"
BOARD = BASE + "/refresh"
PARAMS = {"scope": "market", "site": "US", "query": TERM}
LEGACY_LOGIN = "卖家精灵要求登录或验证，请本人确认"


def session(name="demo", expires=-1):
    raw = base64.urlsafe_b64encode(json.dumps({"account": name}).encode()).decode()
    cookie = {"domain": "www.sellersprite.com", "name": "rank-login-user-info", "value": raw, "expires": expires}
    return json.dumps({"storage": {"cookies": [cookie]}})


@pytest.fixture
def paused(tmp_path, monkeypatch):
    from app.main import app
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "admin_user", OWNER)
    monkeypatch.setattr(store, "db_path", lambda: str(tmp_path / "watch.sqlite3"))
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(site_browser, "window", lambda *a, **k: pytest.fail("不可访问网站"))
    rev = member.connect_browser(SOURCE, session(), actor=OWNER, cap=None, on_demand=True, previous="")
    keywords.add_keyword(TERM, "US", SOURCE)
    asins.add_watch(ITEM, "US", SOURCE)
    stamp = time.time() - 120 * 86400
    for source, revision, qty in [(SOURCE, rev, 321), (SOURCE, "other", 45), ("web:helium10", rev, 67)]:
        assert cache.remember(cache.address(source, revision, routing.KEYWORD, TERM, "US"),
                              {"data": {"keyword": TERM, "detail": {"search_volume": qty}}}, stamp)
        assert cache.remember(cache.address(source, revision, routing.ASIN, ITEM, "US"),
                              {"data": {"asin": ITEM, "price": qty}}, stamp)
    sample = {"rows": [{"asin": ITEM, "parent_asin": ITEM, "rank": 1, "units": 12, "path": "10:20"}],
              "path": "10:20", "choices": [{"name": "Lamp", "path": "10:20", "count": 1}]}
    assert cache.remember(market_board.address(rev, "US", TERM), sample, stamp)
    assert cache.remember(market_board.address(rev, "US", "10:20", True), sample, stamp)
    with sqlite3.connect(archive.db_path()) as db:
        db.execute("DELETE FROM entries")
    cfg = member.permission(SOURCE)
    claim = member._reserve(SOURCE, cfg, time.time())
    with member._db(True) as db:
        db.execute("UPDATE browser_grants SET session=?", (secrets.encrypt(session(expires=stamp)),))
    with pytest.raises(ServiceError, match="已过期"):
        asyncio.run(member._browser(SOURCE, cfg, claim, lambda *_: pytest.fail("不应读网页")))
    token = security.issue_session(security.ADMIN_ID, "admin")
    client = TestClient(app, cookies={settings.session_cookie_name: token})
    client.headers.update({"X-Ops-Context": client.get("/api/auth/me").headers["X-Ops-Context"]})
    try:
        yield client, rev
    finally:
        security.revoke_session(token)
        client.close()


def _assert_dashboard_only(paused):
    client, rev = paused
    row = client.get(BASE).json()["member_views"][0]
    assert row["id"] == SOURCE and row["history_only"] and not row["direct"] and not row["on_demand"]
    response = client.get(BOARD, params=PARAMS)
    assert "no-store" in response.headers["cache-control"]
    result = response.json()
    assert result["history_only"] and not result["enabled"] and result["rev"] == rev
    assert result["points"][0]["search_volume"] == 321 and result["points"][0]["total_sales"] == 12
    assert result["exact"]["points"] == result["points"]
    assert client.get(BOARD, params={**PARAMS, "site": "CA"}).json()["points"] == []
    args = {"data_source": SOURCE}
    assert client.get("/api/home/keywords", params=args).json()[0]["data"]["detail"]["search_volume"] == 321
    assert client.get("/api/home/watch-snapshots", params=args).json()[0]["metrics"]["price"] == 321
    for action in ("run", "ensure", "enable"):
        assert client.post(BOARD, json={**PARAMS, "revision": rev, "action": action}).status_code == 409
    assert not member.configured() and not member.views()
    with pytest.raises(ServiceError):
        member.permission(SOURCE)
    assert not refresh._claim(SOURCE, time.time())
    with member._db() as db:
        assert not db.execute("SELECT 1 FROM web_refresh").fetchone()


def test_saved_dashboard_only(paused):
    _assert_dashboard_only(paused)


@pytest.mark.parametrize("mode", ["unbound", "agent", "different", "lost", "risk", "generation",
                                  "actor", "disconnect", "off"])
def test_refuse_unverified_access(paused, mode, monkeypatch):
    client, rev = paused
    if mode == "unbound":
        del client.headers["X-Ops-Context"]
    elif mode == "agent":
        client.headers["x-ivyea-caller"] = "console"
    elif mode == "disconnect":
        member.configure(SOURCE, enabled=False, node="", approved=False, actor=OWNER, cap=None)
    elif mode == "off":
        monkeypatch.setattr(warehouse, "enabled", lambda: False)
    else:
        with member._db(True) as db:
            if mode == "different":
                db.execute("UPDATE browser_grants SET session=?", (secrets.encrypt(session("other")),))
            if mode == "lost":
                db.execute("DELETE FROM browser_grants")
            if mode == "risk":
                db.execute("DELETE FROM web_history_grant")
                db.execute("UPDATE permissions SET reason='账号异常'")
            if mode == "generation":
                db.execute("UPDATE permissions SET changed=changed+1")
            if mode == "actor":
                db.execute("UPDATE permissions SET actor='other'")
    rows = client.get(BASE).json()["member_views"]
    if mode in {"different", "lost", "risk", "generation", "off"}:
        assert rows and rows[0]["requires_login"] and not rows[0]["history_only"]
    else:
        assert not rows
    assert client.get(BOARD, params=PARAMS).status_code == 409
    assert client.get("/api/home/keywords", params={"data_source": SOURCE}).json()[0]["data"] is None


def test_old_expired_identity_requires_original_encrypted_record(paused):
    client, rev = paused
    with member._db(True) as db:
        db.execute("DELETE FROM web_history_grant")
        db.execute("UPDATE permissions SET reason='授权账号身份暂时无法核实，已暂停查询并保留会话，请本人核对'")
    assert client.get(BOARD, params=PARAMS).json()["points"][0]["search_volume"] == 321
    with member._db(True) as db:
        db.execute("UPDATE browser_grants SET session=?", (secrets.encrypt(session()),))
    assert client.get(BOARD, params=PARAMS).status_code == 409


@pytest.mark.parametrize("state", ["paused", "legacy"])
def test_disconnect_before_response_discards_results(state, request, monkeypatch):
    client, _ = request.getfixturevalue(state)
    read = market_board.snapshot

    def interrupted(*args):
        read(*args)
        member.configure(SOURCE, enabled=False, node="", approved=False, actor=OWNER, cap=None)

    monkeypatch.setattr(market_board, "snapshot", interrupted)
    r = client.get(BOARD, params=PARAMS)
    assert r.status_code == 409 and "points" not in r.text


@pytest.fixture
def legacy(paused):
    """旧授权在网页拦截时被清掉凭据，没有工作台按需开关，原账号分区仍在。"""
    client, rev = paused
    with member._db(True) as db:
        for table in ("workbench", "web_history_grant", "browser_grants"):
            db.execute(f"DELETE FROM {table} WHERE source=?", (SOURCE,))
        db.execute("UPDATE permissions SET reason=? WHERE source=?", (LEGACY_LOGIN, SOURCE))
        db.execute("INSERT INTO web_market(site,rev,query) VALUES(?,?,?)", ("US", rev, TERM))
    return client, rev


def test_legacy_removed_login_reads_original_history_only(legacy):
    client, rev = legacy
    _assert_dashboard_only(legacy)
    source = client.get(BASE).json()["member_views"][0]
    assert source["history_reason"] == "review" and not source["requires_login"]
    status = client.get(BASE + "/members")
    row = next(r for r in status.json()["channels"] if r["source"] == SOURCE)
    assert row["history_only"] and not row["enabled"] and row["history_reason"] == "review"
    data = client.get(BOARD, params={"site": "US", "scope": "market"}).json()
    assert data["query"] == TERM and data["points"][0]["total_sales"] == 12
    with member._db() as db:
        for table in ("workbench", "web_history_grant", "browser_grants"):
            assert not db.execute(f"SELECT 1 FROM {table} WHERE source=?", (SOURCE,)).fetchone()
        assert db.execute("SELECT rev FROM permissions WHERE source=?", (SOURCE,)).fetchone()[0] == rev


@pytest.mark.parametrize("mode", ["actor", "unbound", "caller", "disconnect", "review", "node",
                                  "stale", "label", "switched", "lost", "archived", "off"])
def test_legacy_login_cannot_override_account_boundaries(legacy, mode, monkeypatch):
    client, _ = legacy
    if mode == "disconnect":
        member.configure(SOURCE, enabled=False, node="", approved=False, actor=OWNER, cap=None)
    elif mode == "unbound":
        del client.headers["X-Ops-Context"]
    elif mode == "caller":
        client.headers["x-ivyea-caller"] = "console"
    elif mode == "off":
        monkeypatch.setattr(warehouse, "enabled", lambda: False)
    else:
        with member._db(True) as db:
            if mode == "actor":
                db.execute("UPDATE permissions SET actor='other'")
            elif mode == "review":
                db.execute("UPDATE permissions SET reason='网站限制访问或需要验证，已暂停查询并保留会话，请本人核对'")
            elif mode == "label":
                db.execute("UPDATE permissions SET reason=reason||'，账号异常'")
            elif mode == "node":
                db.execute("UPDATE permissions SET node='paired'")
            elif mode == "stale":
                db.execute("INSERT INTO browser_grants VALUES(?, 'other', ?)", (SOURCE, secrets.encrypt(session())))
            elif mode == "switched":
                db.execute("UPDATE permissions SET rev='other'")
            elif mode == "lost":
                db.execute("DELETE FROM web_accounts")
            elif mode == "archived":
                db.execute("UPDATE web_accounts SET identity='archive-'||rev")
    assert not any(x.get("history_only") for x in client.get(BASE).json()["member_views"])
    assert client.get(BOARD, params=PARAMS).status_code == 409
    assert client.get("/api/home/keywords", params={"data_source": SOURCE}).json()[0]["data"] is None


@pytest.mark.parametrize("disconnected", [SOURCE, routing.LX])
def test_combined_account_status_rechecks_both_owners(legacy, tmp_path, monkeypatch, disconnected):
    client, _ = legacy
    storage = json.dumps({"storage": {"cookies": [
        {"domain": "erp.lingxing.com", "name": k, "value": v} for k, v in (("company_id", "5"), ("uid", "2"))
    ]}})
    rev = member.connect_browser(routing.LX, storage, actor=OWNER, cap=None, on_demand=False, previous="")
    grant = member.permission(routing.LX)
    claim = member._reserve(routing.LX, grant, time.time())
    assert member._end(routing.LX, grant, claim, site_browser.LX_PERMISSION_REVIEW, revoke=False, pause=True)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    key = local_history.binding(OWNER, rev, accounts.identity(routing.LX, storage))
    (tmp_path / "lx-local-history").write_text(key)
    result = client.get(BASE + "/members")
    assert "no-store" in result.headers["cache-control"]
    assert {r["source"] for r in result.json()["channels"] if r["history_only"]} == {SOURCE, routing.LX}
    snapshot = member.overview

    def interrupt():
        rows = snapshot()
        monkeypatch.setattr(member, "overview", snapshot)
        member.configure(disconnected, enabled=False, node="", approved=False, actor=OWNER, cap=None)
        return rows

    monkeypatch.setattr(member, "overview", interrupt)
    assert client.get(BASE + "/members").status_code == 409
