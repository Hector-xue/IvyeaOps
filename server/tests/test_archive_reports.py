"""只用虚构会员、活动和原件。验证暂停后展示权限、分区与只读约束。"""
import asyncio
import hashlib
from io import BytesIO
import sqlite3
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core import security
from app.core.config import settings
from app.services import warehouse
from app.services.data_gateway import (
    accounts, ad_detail_grid, cache, local_history, member, performance, products, report_jobs,
    routing, shop_reports, site_browser,
)
from app.services.warehouse import store
from test_ad_detail_integrity import PERIOD, PROFILE, RAW
from test_archive_view import BASE, LX, OWNER, session
from test_report_jobs import CSV

SCOPE = "keywords_7d"


def _upload(rev, name, content):
    return report_jobs.upload(OWNER, rev, SimpleNamespace(filename=name, file=BytesIO(content)))


@pytest.fixture
def catalog(tmp_path, monkeypatch, request):
    from app.main import app
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "admin_user", OWNER)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(performance.bi_sync, "currency", lambda: "USD")

    def connect(raw, previous):
        return member.connect_browser(LX, raw, actor=OWNER, cap=None, on_demand=False, previous=previous)

    old = connect(session("101"), "")
    ad = ad_detail_grid.normalize({**RAW, "币种": "USD"}, PROFILE, False)
    shop_reports.save(old, SCOPE, [{**ad, "word": "private-old"}], period=PERIOD)
    rev = connect(session(), old)
    assert old != rev
    shop_reports.save(rev, SCOPE, [ad], period=PERIOD)
    key = cache.address(LX, rev, routing.SHOP, "B0DEMO0001", "US", "Demo")
    item = {"asin": "B0DEMO0001", "site": "US", "shop": "Demo", "msku": "S1", "fba_available": 3}
    assert cache.remember(key, {"channel": "visible-grid", "revision": 1, "data": item},
                          time.time() - 10 * 86400)
    job = _upload(rev, "demo.csv", CSV)
    saved = asyncio.run(report_jobs.command(job["id"], OWNER, rev, "commit", proof=job["preview"]["proof"]))
    assert saved["status"] == "imported"
    bad = _upload(rev, "unassigned.xlsx", b"invalid")
    assert bad["status"] == "failed"
    cfg = member.permission(LX)
    claim = member._reserve(LX, cfg, time.time())
    expired = getattr(request, "param", None) == "expired"
    error = "登录过期" if expired else site_browser.LX_PERMISSION_REVIEW
    assert member._end(LX, cfg, claim, error, revoke=False, pause=True, expired=expired)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    (tmp_path / "lx-local-history").write_text(local_history.binding(OWNER, rev, accounts.identity(LX, session())))
    token = security.issue_session(security.ADMIN_ID, "admin")
    try:
        with_session = {settings.session_cookie_name: token}
        client = TestClient(app, cookies=with_session)
        client.headers["X-Ops-Context"] = client.get("/api/auth/me").headers["X-Ops-Context"]
        try:
            yield client, rev, old, saved["id"], bad["id"]
        finally:
            client.close()
    finally:
        security.revoke_session(token)


def _fingerprints():
    return [hashlib.sha256((settings.data_dir / name).read_bytes()).hexdigest()
            for name in ("warehouse.db", "lingxing_reports.sqlite3")]


@pytest.mark.parametrize("pruned", [False, True])
def test_saved_ad_detail_and_product_never_refresh(catalog, monkeypatch, pruned):
    client, rev, old, _, _ = catalog
    if pruned:
        # 模拟短期 entries 已按保留期清理，日观测仍在同一分区。
        db = sqlite3.connect(store.db_path())
        try:
            with db:
                for key in (shop_reports._key(rev, SCOPE)[0],
                            cache.address(LX, rev, routing.SHOP, "B0DEMO0001", "US", "Demo")[0]):
                    assert db.execute("DELETE FROM entries WHERE k=?", (key,)).rowcount == 1
        finally:
            db.close()
    before = _fingerprints()

    def blocked(*a, **kw):
        pytest.fail("historical read attempted refresh or warehouse write")

    monkeypatch.setattr(member, "listing_page", blocked)
    monkeypatch.setattr(store, "put_many", blocked)
    monkeypatch.setattr(store, "count", blocked)
    path = BASE + "lingxing-reports/" + SCOPE
    result = client.get(path, params={"revision": rev})
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    report = result.json()
    assert report["period"] == PERIOD and report["attribution_window"] is None
    row, = report["rows"]
    assert row["word"] == RAW["word"] and row["ads_cost"] == 7 and row["profile_id"] == PROFILE[0]
    product, = client.get(BASE + "lingxing-products").json()["rows"]
    assert product["fba_available"] == 3
    assert client.get(path, params={"revision": old}).status_code in (403, 409)
    assert client.get(BASE + "ad-advice", params={"revision": rev, "scope": SCOPE, "goal": 30}).status_code == 403
    assert client.get(BASE + "ad-tasks", params={"revision": rev}).status_code == 403
    assert _fingerprints() == before


def test_only_confirmed_metadata_no_original_or_retry(catalog):
    client, rev, _, good, bad = catalog
    before = _fingerprints()
    path = BASE + "reports"
    response = client.get(path)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    data = response.json()
    assert data["grant_state"] == "review" and not data["enabled"] and data["revision"] == rev
    assert data["storage_bytes"] == len(CSV) and data["total"] == 1
    report, = data["items"]
    assert report["id"] == good and report["imported"] == 1 and not report["can_download"]
    assert "preview" not in report and "result" not in report and bad not in response.text
    for query in ({"status": "failed"}, {"q": "unassigned"}, {"q": bad}):
        filtered = client.get(path, params=query).json()
        assert filtered["total"] == 0 and filtered["items"] == [] and filtered["storage_bytes"] == len(CSV)
    for ident in (bad, good):
        assert client.get(f"{path}/{ident}/file").status_code == 403
        assert client.post(f"{path}/{ident}", json={"revision": rev, "action": "retry"}).status_code == 403
    assert client.post(path + "/upload", data={"revision": rev}, files={"file": ("demo.csv", CSV)}).status_code == 403
    assert _fingerprints() == before


def test_foreign_archive_mismatched_key_cannot_replace_current(catalog):
    client, rev, old, _, _ = catalog
    k, prior = (shop_reports._key(r, SCOPE)[0] for r in (rev, old))
    db = sqlite3.connect(store.db_path())
    try:
        with db:
            db.execute("UPDATE entries SET (args,body)=(SELECT args,body FROM entries WHERE k=?) WHERE k=?", (prior, k))
    finally:
        db.close()
    result = client.get(BASE + "lingxing-reports/" + SCOPE, params={"revision": rev})
    assert result.status_code == 200 and result.json()["rows"] == [] and "private-old" not in result.text


@pytest.mark.parametrize("catalog", ["expired"], indirect=True)
def test_normal_expiry_preserves_tool_limits_and_originals(catalog):
    client, rev, _, good, _ = catalog
    db = sqlite3.connect(store.db_path())
    try:
        with db:
            assert db.execute("DELETE FROM entries WHERE k=?", (shop_reports._key(rev, SCOPE)[0],)).rowcount == 1
    finally:
        db.close()
    assert not local_history.bound_view()
    assert not products.snapshot()["rows"] and not shop_reports.snapshot(rev, SCOPE)["rows"]
    assert client.get(BASE + "lingxing-products").json()["rows"][0]["msku"] == "S1"
    path = BASE + "lingxing-reports/" + SCOPE
    assert client.get(path, params={"revision": rev}).json()["rows"][0]["ads_cost"] == 7
    assert not client.get(path, params={"revision": rev}, headers={"x-ivyea-caller": "console"}).json()["rows"]
    assert client.get(BASE + "reports").json()["grant_state"] == "expired"
    assert client.get(BASE + f"reports/{good}/file").content == CSV
    # 普通掉线的有效缓存仍受原授权保护，额外的过期快照不能借用其他绑定。
    (settings.data_dir / "lx-local-history").write_text("1"*64)
    assert not client.get(path, params={"revision": rev}).json()["rows"]
    assert not client.get(BASE + "lingxing-products").json()["rows"]
