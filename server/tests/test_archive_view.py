"""只使用合成的会员会话及广告数据，校验本人 GET 存档可见范围。"""
import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core import security, secrets
from app.core.errors import ServiceError
from app.services import warehouse
from app.services.data_gateway import accounts, local_history, member, performance, routing, shop_reports, site_browser
from test_ad_detail_integrity import PERIOD
from test_store_amounts import AD

LX = routing.LX
BASE = "/api/data-sources/"
OWNER = "test-owner"


def session(uid="51", expires=-1):
    return json.dumps({"storage": {"cookies": [
        {"domain": "erp.lingxing.com", "name": k, "value": v, "expires": expires}
        for k, v in (("company_id", "12"), ("uid", uid))
    ]}})


@pytest.fixture
def paused(tmp_path, monkeypatch):
    from app.main import app
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "admin_user", OWNER)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(performance.bi_sync, "currency", lambda: "USD")
    rev = member.connect_browser(LX, session(), actor=OWNER, cap=None, on_demand=False, previous="")
    shop_reports.save(rev, "campaign_7d", [AD], period=PERIOD)
    data = {"day": "2024-03-01", "shop": "fixture-US", "country": "US", "asin": "B000000001", "amount": 14.0, "volume": 2}
    performance.save(rev, "USD", data["day"], data["day"], [data])
    cfg = member.permission(LX)
    claim = member._reserve(LX, cfg, time.time())
    assert member._end(LX, cfg, claim, site_browser.LX_PERMISSION_REVIEW, revoke=False, pause=True)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    (tmp_path / "lx-local-history").write_text(local_history.binding(OWNER, rev, accounts.identity(LX, session())))
    token = security.issue_session(security.ADMIN_ID, "admin")
    client = TestClient(app, cookies={settings.session_cookie_name: token})
    ctx = client.get("/api/auth/me").headers["X-Ops-Context"]
    client.headers.update({"X-Ops-Context": ctx})
    try:
        yield client, rev
    finally:
        security.revoke_session(token)
        client.close()


def test_only_protected_history_read_endpoints(paused):
    c, rev = paused
    r = c.get(BASE + "lingxing-products")
    assert r.status_code == 200
    cfg = r.json()["account"]
    assert cfg["history_only"] and cfg["history_reason"] == "review" and not cfg["enabled"]
    r = c.get(BASE + "lingxing-boards/ads", params={"revision": rev, "days": 7})
    assert r.status_code == 200 and r.json()["campaign_count"] == 1
    assert "no-store" in r.headers["cache-control"]
    r = c.get("/api/bi/status", params={"revision": rev, "source": "web"})
    assert r.status_code == 200 and r.json()["coverage"]["rows"] == 1
    args = {"revision": rev, "source": "web", "start": "2024-03-01", "end": "2024-03-01"}
    assert c.get("/api/bi/overview", params=args).json()["totals"]["volume"] == 2
    assert c.get(BASE + "reports").json()["grant_state"] == "review"
    assert c.get(BASE + "reports/demo/file").status_code == 403
    assert c.get(BASE + "backfill?source=web").status_code == 403
    assert c.post(BASE + "refresh", json={"revision": rev, "scope": "campaign_7d", "action": "run"}).status_code == 409
    assert not member.shop_status()["history_only"]
    for check in (member.history_permission, lambda: shop_reports.check_grant(rev), lambda: member.permission(LX)):
        with pytest.raises(ServiceError):
            check()
    with member._db() as db:
        assert not db.execute("SELECT 1 FROM web_history_grant").fetchone()
        assert not db.execute("SELECT 1 FROM web_refresh WHERE status='queued'").fetchone()


def test_owner_page_history_does_not_delegate_access_to_business_tools(paused):
    from app.services import ivyea_ops_tools as ops

    c, rev = paused
    assert c.get("/api/bi/status", params={"revision": rev, "source": "web"}).json()["coverage"]["rows"] == 1
    for name, extra in (("bi.status", {}), ("bi.status", {"revision": rev}),
                        ("bi_query", {"start": "2024-03-01", "end": "2024-03-01"})):
        reply = asyncio.run(ops.call_tool(name, {"source": "web", **extra},
                                         principal={"role": "admin", "id": "admin", "email": OWNER}))
        assert not reply["ok"] and reply["status_code"] == 403 and "result" not in reply
    assert c.get("/api/bi/status", params={"revision": rev, "source": "web"}).json()["coverage"]["rows"] == 1


@pytest.mark.parametrize("case", ["unbound", "agent", "absent", "bad_file", "account", "actor", "session",
                                  "disconnect", "revoked", "unknown", "invalid_revision", "disabled"])
def test_no_implicit_access(paused, tmp_path, case, monkeypatch):
    c, rev = paused
    file = tmp_path / "lx-local-history"
    if case == "unbound":
        del c.headers["X-Ops-Context"]
    elif case == "agent":
        c.headers["x-ivyea-caller"] = "console"
    elif case == "absent":
        monkeypatch.delenv("CREDENTIALS_DIRECTORY")
    elif case == "bad_file":
        file.write_text("0" * 64)
    elif case == "account":
        with member._db(True) as db:
            db.execute("UPDATE browser_grants SET session=?", (secrets.encrypt(session("99")),))
    elif case == "actor":
        with member._db(True) as db:
            db.execute("UPDATE permissions SET actor='someone-else'")
    elif case == "session":
        c.cookies.clear()
    elif case == "disconnect":
        member.configure(LX, enabled=False, node="", cap=None, approved=False, actor=OWNER)
    elif case == "revoked":
        with member._db(True) as db:
            db.execute("DELETE FROM browser_grants")
    elif case == "unknown":
        with member._db(True) as db:
            db.execute("UPDATE permissions SET reason='身份异常'")
    elif case == "invalid_revision":
        rev = "b" * 16
    elif case == "disabled":
        monkeypatch.setattr(warehouse, "enabled", lambda: False)
    response = c.get(BASE + "lingxing-reports/campaign_7d", params={"revision": rev})
    assert response.status_code in (401, 403, 409)


def test_recheck_after_read(paused, monkeypatch):
    c, rev = paused
    original = shop_reports.snapshot

    def disconnect(*args):
        data = original(*args)
        member.configure(LX, enabled=False, node="", cap=None, approved=False, actor=OWNER)
        return data

    monkeypatch.setattr(shop_reports, "snapshot", disconnect)
    r = c.get(BASE + "lingxing-reports/campaign_7d", params={"revision": rev})
    assert r.status_code == 409 and "rows" not in r.json()
