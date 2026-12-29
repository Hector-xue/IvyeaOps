"""报表管理只使用隔离临时库和模拟的下载中心，不发出网络请求。"""
import asyncio
from io import BytesIO
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import warehouse
from app.services.data_gateway import member, performance, performance_grid as grid, report_jobs as jobs, report_ledger

DAY = "2025-01-01"
ROW = {"日期": DAY, "店铺": "示例-US", "ASIN": "B0TEST0001", "销量": 2, "订单量": 1, "销售额": 19.75, "币种": "USD"}
CSV = (",".join(ROW) + "\n" + ",".join(map(str, ROW.values())) + "\n").encode()
ROOT = "/api/data-sources/reports"


def login(prev="", uid="1"):
    cookies = [{"domain": "erp.lingxing.com", "name": k, "value": v} for k, v in (("uid", uid), ("company_id", "2"))]
    return member.connect_browser(performance.LX, json.dumps({"storage": {"cookies": cookies}}),
                                  actor="admin", cap=None, on_demand=False, previous=prev)


@pytest.fixture
def rev(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(performance.bi_sync, "currency", lambda: "USD")
    return login()


@pytest.fixture
def http(monkeypatch):
    from app.main import app
    from app.core.security import require_admin, require_user, require_user_info
    monkeypatch.setitem(app.dependency_overrides, require_user_info, lambda: {"role": "admin", "email": "admin"})
    monkeypatch.setitem(app.dependency_overrides, require_admin, lambda: "admin")
    monkeypatch.setitem(app.dependency_overrides, require_user, lambda: "admin")
    return TestClient(app)


def test_upload_commit_dedupe_filter_and_revocation(rev, http):
    def upload():
        return http.post(ROOT + "/upload", data={"revision": rev}, files={"file": ("demo.csv", CSV)}).json()

    job = upload()
    assert job["status"] == "ready"
    assert upload()["id"] == job["id"]
    path = ROOT + "/" + job["id"]
    args = {"action": "commit", "revision": rev, "proof": job["preview"]["proof"]}
    assert http.post(path, json={**args, "proof": "fake"}).status_code == 409
    assert http.post(path, json=args).json()["imported"] == 1
    assert http.get(path + "/file").content == CSV
    assert http.get(ROOT, params={"q": "示例", "start": DAY, "end": DAY}).json()["total"] == 1
    assert http.get(ROOT, params={"q": "missing"}).json()["total"] == 0
    assert http.get(ROOT).json()["storage_bytes"] == len(CSV)
    assert len(performance.snapshot(rev, "USD")[DAY][0]) == 1
    other = login(rev, "3")
    assert http.get(path + "/file").status_code == 404
    assert http.get(ROOT).json()["total"] == 0
    assert http.post(path, json=args).status_code == 409
    assert login(other) == rev
    assert http.get(path + "/file").content == CSV


def test_invalid_file_retained_and_lease_exclusive(rev):
    job = jobs.upload("admin", rev, SimpleNamespace(filename="bad.xlsx", file=BytesIO(b"bad")))
    assert job["status"] == "failed" and job["detail"]
    assert jobs.original(job["id"])[0] == b"bad"
    with jobs.lease(rev), pytest.raises(ServiceError):
        with jobs.lease(rev):
            pytest.fail("lease collision")
    with jobs._db() as db:
        db.execute("UPDATE originals SET data=?", (b"changed",))
    with pytest.raises(ServiceError):
        jobs.original(job["id"])


def xlsx(declared=True):
    book = Workbook()
    fields = ["日期", *grid.FIELDS] + (["币种"] if declared else [])
    book.active.append(fields)
    book.active.append([ROW.get(k) for k in fields])
    data = BytesIO()
    book.save(data)
    book.close()
    return data.getvalue()


def prepare(t):
    t.save(_summary={"amount": 19.75, "volume": 2, "order_items": 1},
           _total=1, _sums={"销售额": "19.75", "销量": "2", "订单量": "1"},
           remote_id="12345678901", origin="center")


def test_failed_parse_then_local_resume_after_relogin(rev, monkeypatch):
    with jobs.lease(rev) as owner:
        t = report_ledger.Transfer(rev, owner, DAY, DAY, "USD")
        prepare(t)
        t.preserve(xlsx())
    monkeypatch.setattr(member, "listing_page", lambda *_a, **_kw: pytest.fail("unexpected browser"))
    with monkeypatch.context() as fail:
        fail.setattr(grid, "parse", lambda *a, **kw: 1/0)
        with pytest.raises(ServiceError):
            asyncio.run(performance.sync(rev, (DAY, DAY), lambda *_: None))
    failed, = jobs.listing()["items"]
    assert failed["status"] == "failed" and failed["remote_id"] == t.job["remote_id"]
    assert login(rev) == rev
    retried = asyncio.run(jobs.command(t.job["id"], "admin", rev, "retry"))
    assert retried["status"] == "imported" and retried["attempts"] == 3
    assert len(performance.snapshot(rev, "USD")[DAY][0]) == 1


def test_uncorroborated_center_currency_not_assumed(rev):
    with jobs.lease(rev) as owner:
        t = report_ledger.Transfer(rev, owner, DAY, DAY, "USD")
        prepare(t)
        t.preserve(xlsx(False))
        with pytest.raises(ServiceError, match="币种"):
            t.parse()


@pytest.mark.parametrize("known", [True, False])
def test_resume_does_not_resubmit_export(rev, monkeypatch, known):
    with jobs.lease(rev) as owner:
        transfer = report_ledger.Transfer(rev, owner, DAY, DAY, "USD")
        transfer.save(_submitted=True, _old=0, remote_id="12345678901" if known else "")
    monkeypatch.setattr(grid, "request_export", lambda *_: pytest.fail("export duplicated"))
    monkeypatch.setattr(grid, "center", lambda *_a, **_kw: None)
    monkeypatch.setattr(grid, "download", lambda page, t, *_: t.job["id"])
    with jobs.lease(rev) as owner:
        again = report_ledger.Transfer(rev, owner, DAY, DAY, "USD")
        assert grid.read_pages(None, DAY, DAY, "USD", lambda: None, lambda *_: None, again) == transfer.job["id"]


def test_register_archive_checks_digest_and_does_not_publish(rev):
    import hashlib
    data = xlsx()
    kwargs = {"start": DAY, "end": DAY, "currency": "USD", "sha256": hashlib.sha256(data).hexdigest(), "imported": 1}
    saved = jobs.register_archive(rev, data, "archive.xlsx", **kwargs)
    assert jobs.register_archive(rev, data, "archive.xlsx", **kwargs)["id"] == saved["id"]
    assert jobs.original(saved["id"])[0] == data
    assert not performance.snapshot(rev, "USD")
    with pytest.raises(ServiceError):
        jobs.register_archive(rev, data + b"x", "archive.xlsx", **kwargs)


def test_unchecked_center_file_not_served(rev):
    with report_ledger.lease(rev) as owner:
        transfer = report_ledger.Transfer(rev, owner, DAY, DAY, "USD")
        prepare(transfer)
        transfer.preserve(xlsx())
        assert not jobs.listing()["items"][0]["can_download"]
        with pytest.raises(ServiceError):
            jobs.original(transfer.job["id"])
        transfer.parse()
        assert jobs.original(transfer.job["id"])[0]


@pytest.mark.parametrize("expired", [True, False])
def test_only_daily_expiry_requeues(rev, expired):
    import time
    from app.services.data_gateway import refresh, state
    refresh.change("performance", "", rev, "run", query=f"{DAY}/{DAY}/0")
    job = refresh._claim(performance.LX, time.time())
    cfg = member.permission(performance.LX)
    claim = member._reserve(performance.LX, cfg, time.time())
    member._end(performance.LX, cfg, claim, "暂停", revoke=False, pause=True, expired=expired)
    refresh._record(job, "failed", 1, 0, 1, "暂停")
    assert refresh._claim(performance.LX, time.time()) is None
    with state.db() as db:
        status = db.execute("SELECT status FROM web_refresh WHERE scope='performance'").fetchone()[0]
        assert status == ("queued" if expired else "failed")
    if expired:
        assert jobs.listing()["grant_state"] == "expired"
    else:
        with pytest.raises(ServiceError):
            jobs.listing()


def test_preexisting_center_match_never_requests_export(rev, monkeypatch):
    from contextlib import nullcontext
    evidence = SimpleNamespace(verify_grid=lambda _: {"amount": 19.75, "volume": 2, "order_items": 1})
    monkeypatch.setattr(grid.web_evidence, "Performance", lambda *_: nullcontext(evidence))
    monkeypatch.setattr(grid, "center", lambda *a, **kw: None)
    monkeypatch.setattr(grid, "center_rows", lambda *a: [("12345678910", "已完成")])
    monkeypatch.setattr(grid, "last_id", lambda *_: 12345678910)
    monkeypatch.setattr(grid, "verify", lambda *_: None)
    monkeypatch.setattr(grid, "filters", lambda *_: (1, 1, 20))
    monkeypatch.setattr(grid, "footer", lambda *_: {"销售额": "19.75", "销量": "2", "订单量": "1"})
    monkeypatch.setattr(grid, "download", lambda page, t, *_: t.job["remote_id"])
    monkeypatch.setattr(grid, "request_export", lambda *_: pytest.fail("duplicate export"))
    with report_ledger.lease(rev) as owner:
        transfer = report_ledger.Transfer(rev, owner, DAY, DAY, "USD")
        page = SimpleNamespace(request_gc=lambda: None)
        assert grid.read_pages(page, DAY, DAY, "USD", lambda: None, lambda *_: None, transfer) == "12345678910"
        assert transfer.job["origin"] == "center"


def test_resume_must_preserve_newer_verified_empty_day(rev, monkeypatch):
    with jobs.lease(rev) as owner:
        transfer = report_ledger.Transfer(rev, owner, DAY, DAY, "USD")
        prepare(transfer)
        transfer.preserve(xlsx())
    next_day = "2025-01-02"
    row = grid.normalize({**ROW, "日期": next_day}, next_day, next_day, currency="USD")
    performance.save(rev, "USD", DAY, next_day, [row], verified_export=True)
    before = performance.snapshot(rev, "USD")
    assert before[DAY][0] == []
    monkeypatch.setattr(member, "listing_page", lambda *_a, **_kw: pytest.fail("unexpected browser"))
    with pytest.raises(ServiceError, match="更新"):
        asyncio.run(jobs.command(transfer.job["id"], "admin", rev, "retry"))
    assert performance.snapshot(rev, "USD") == before
    assert jobs.original(transfer.job["id"])[0] == report_ledger._read(rev, transfer.job)
