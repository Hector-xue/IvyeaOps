"""Synthetic member sessions only. No credentials, requests or third-party accounts."""
import asyncio
import base64
import json
import os
import time

import pytest

from app.core.errors import ServiceError
from app.services.data_gateway import member, site_browser, state


@pytest.mark.parametrize("source", ["web:lingxing", "web:sellersprite"])
def test_lost_account_proof_rejects_data_and_stops_grant(source):
    encoded = base64.urlsafe_b64encode(b'{"account":"fixture"}').decode()
    cookies = ([{"domain": "erp.lingxing.com", "name": k, "value": str(i)}
                for i, k in enumerate(["uid", "company_id"], 1)] if source == "web:lingxing" else
               [{"domain": "www.sellersprite.com", "name": "rank-login-user-info", "value": encoded}])
    session = json.dumps({"storage": {"cookies": cookies}})
    rev = member.connect_browser(source, session, actor="admin", cap=None, on_demand=False, previous="")
    with state.db() as c:
        cfg = member._get(c, source)
        assert cfg["rev"] == rev
        assert "cookies" not in c.execute("SELECT session FROM browser_grants").fetchone()[0]
    claim = member._reserve(source, cfg, time.time())
    with pytest.raises(ServiceError, match="账号"):
        asyncio.run(member._browser(source, cfg, claim, lambda *_: ({"amount": 88}, '{"storage":{"cookies":[]}}')))
    with state.db() as c:
        assert not member._get(c, source)["enabled"]
        assert not c.execute("SELECT 1 FROM browser_grants").fetchone()
        assert not c.execute("SELECT 1 FROM dispatch WHERE status='done'").fetchone()


@pytest.mark.skipif(os.environ.get("IVYEA_TEST_BROWSER") != "1", reason="requires local Chromium")
@pytest.mark.parametrize("site,host", [("helium10", "members.helium10.com"),
                                       ("sellersprite", "www.sellersprite.com"), ("lingxing", "erp.lingxing.com")])
def test_verification_page_overrides_logout_menu(site, host):
    with site_browser.window("web:" + site) as page:
        page.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8",
                                             body='<a href="/logout">Sign Out</a>'))
        page.goto("https://" + host + "/dashboard")
        page.evaluate("localStorage.setItem('app','synthetic')")
        assert site_browser.logged_in(page, site)
        for prompt in ('<input autocomplete="one-time-code">', "Enter verification code", "请输入验证码",
                       "Two-factor authentication", "Session expired", "请重新登录"):
            page.set_content('<a href="/logout">Sign Out</a><p>' + prompt + '</p>')
            assert not site_browser.logged_in(page, site), prompt


@pytest.mark.parametrize("enabled,status", [(1, "idle"), (0, "queued"), (0, "running")])
def test_staged_copy_refuses_enabled_refresh_in_inactive_account(tmp_path, monkeypatch, enabled, status):
    from app.core import writer
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    source = "web:lingxing"
    jar = [{"domain": "erp.lingxing.com", "name": name, "value": val}
           for name, val in (("uid", "1"), ("company_id", "2"))]
    rev = member.connect_browser(source, json.dumps({"storage": {"cookies": jar}}),
                                 actor="admin", cap=None, on_demand=False, previous="")
    with state.db(True) as c:
        c.execute("INSERT INTO web_refresh(scope,site,source,rev,enabled,status) VALUES('performance','',?,?,?,?)",
                  (source, rev, enabled, status))
    member.configure(source, enabled=False, node="", cap=None, approved=False, actor="admin")
    assert not member.shop_status()["enabled"]
    with pytest.raises(RuntimeError, match="自动刷新"):
        writer.check_cold_members(tmp_path)


def test_member_grant_survives_process_restart_then_disconnect_persists(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    program = """
import sys
from pathlib import Path
from app.core import writer, secrets
from app.core.config import settings
from app.core.errors import ServiceError
from app.services.data_gateway import member, state
assert settings.data_dir.resolve() == Path(sys.argv[2])
writer.reserve(settings.data_dir)
for source in ('web:lingxing','web:sellersprite','web:helium10'):
    if sys.argv[1] == 'start':
        member.connect_browser(source, source + '-private', actor='admin', cap=None, on_demand=False, previous='')
    elif sys.argv[1] == 'reopen':
        cfg = member.permission(source)
        with state.db() as c:
            saved = c.execute('SELECT session FROM browser_grants WHERE source=? AND rev=?',
                              (source, cfg['rev'])).fetchone()[0]
            assert '-private' not in saved and secrets.decrypt(saved) == source + '-private'
        member.configure(source, enabled=False, node='', cap=None, approved=False, actor='admin')
    else:
        with state.db() as c:
            assert not c.execute('SELECT 1 FROM browser_grants').fetchone()
        try:
            member.permission(source)
        except ServiceError as exc:
            assert exc.status_code == 403
        else:
            raise AssertionError('grant revived')
"""
    root = tmp_path / "test"
    for stage in ("start", "reopen", "revoked"):
        subprocess.run([sys.executable, "-B", "-c", program, stage, str(root)], check=True, timeout=25,
                       cwd=Path(__file__).resolve().parents[1],
                       env=dict(os.environ, IVYEA_OPS_DATA_DIR=str(root), IVYEA_OPS_ROOT=str(tmp_path)))


def test_cold_member_check_stops_on_unknown_saved_refresh_or_pending_work(tmp_path, monkeypatch):
    from app.core import writer
    from app.core.config import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with state.db(True) as c:
        c.execute("INSERT INTO web_accounts VALUES('web:lingxing','old','a','invalid')")
    with pytest.raises(RuntimeError, match="自动刷新"):
        writer.check_cold_members(tmp_path)
    with state.db(True) as c:
        c.execute("UPDATE web_accounts SET saved='{}'")
        c.execute("INSERT INTO web_refresh(scope,site,status) VALUES('performance','','queued')")
    with pytest.raises(RuntimeError, match="自动刷新"):
        writer.check_cold_members(tmp_path)
    with state.db(True) as c:
        c.execute("UPDATE web_refresh SET status='idle'")
    writer.check_cold_members(tmp_path)
