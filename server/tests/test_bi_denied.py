"""DAT-01. A rejected credential cannot reopen its old BI warehouse or store cache."""
import asyncio
from contextlib import closing
from functools import partial
import json
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient
import httpx
import pytest

from app.core import audit, hub_settings
from app.core.config import settings
from app.core.errors import ServiceError
from app.core.security import issue_session
from app.services import lingxing_data as data, lingxing_openapi as lo, lingxing_service as gateway
from app.services import store_accounts, store_insights_service as insights
from app.services.bi import query, source, sync, warehouse
from app.services.data_gateway import store_scope

ZERO_INBOUND = {"afn_inbound_shipped_quantity": 0, "afn_inbound_receiving_quantity": 0,
                "afn_inbound_working_quantity": 0}
DAY = "2025-01-12"
ASIN = "B0DEMO0018"
SELLERS = data.READ_DATASETS["sellers"]["route"]
STOCK = data.READ_DATASETS["fba_stock"]["route"]


def run(coro):
    with closing(asyncio.new_event_loop()) as loop:
        return loop.run_until_complete(coro)


def configure(letter):
    hub_settings.save({"lingxing_enabled": True, "lingxing_openapi_host": "https://erp.invalid",
                       "lingxing_openapi_appid": letter * 16, "lingxing_openapi_secret": "fixture-" + letter,
                       "lingxing_openapi_min_interval_ms": 50, "bi_currency": "CNY"})


class Provider:
    """Only the HTTP transport is synthetic. Token handling, routing and storage are real."""

    def __init__(self):
        self.failures = {}
        self.calls = []
        self.sids = [1]
        self.amount = 33
        self.hold = None

    async def send(self, request):
        assert request.url.host == "erp.invalid"
        path = request.url.path
        self.calls.append(path)
        if self.hold and path == lo._TOKEN_PATH_GET:
            entered, resume = self.hold
            entered.set()
            await resume.wait()
        fault = self.failures.get(path)
        if isinstance(fault, dict):
            return httpx.Response(200, json=fault)
        if fault == "timeout":
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        if fault == 2001013:
            return httpx.Response(200, json={"code": fault, "msg": "app authentication failed"})
        if fault:
            return httpx.Response(fault, json={"message": "access denied"})
        if path == lo._TOKEN_PATH_GET:
            result = {"access_token": "fixture", "expires_in": 3600}
        elif path == SELLERS:
            result = [{"sid": sid, "name": f"fixture-{sid}", "country": "US"} for sid in self.sids]
        elif path in (source.ROUTE, STOCK):
            sid = int(json.loads(request.content)["sid"])
            assert sid in self.sids
            row = {"sid": sid, "asin": ASIN}
            if path == STOCK:
                result = [{**row, "msku": "demo", "afn_fulfillable_quantity": 18, **ZERO_INBOUND, "historical_days_of_supply": 3}]
            else:
                result = {"list": [{**row, "amount": self.amount, "currency_code": "CNY"}], "total": 1}
        else:
            pytest.fail("Unexpected external call")
        return httpx.Response(200, json={"code": 200, "data": result})


@pytest.fixture
def erp(tmp_path, monkeypatch):
    from app.core import config
    for key in ("HOME", "IVYEA_HOME", "IVYEA_OPS_DATA_DIR", "HERMES_HOME"):
        monkeypatch.setenv(key, str(tmp_path))
    for current in (settings, config.settings, gateway.settings, warehouse.settings):
        monkeypatch.setattr(current, "data_dir", tmp_path)
    monkeypatch.setattr(audit, "_db_path", lambda: tmp_path / "audit.sqlite3")
    monkeypatch.setattr(lo, "_state_tags", {}, raising=False)
    monkeypatch.setattr(lo, "_conn_state", {"ok": None, "error": "", "checked_at": 0.0})
    monkeypatch.setattr(lo, "_conn_states", {store_accounts.PRIMARY_ID: lo._conn_state})
    monkeypatch.setattr(lo, "_notify_failure", lambda *args: None)
    monkeypatch.setattr(lo, "_token_locks", {})
    monkeypatch.setattr(sync, "_progress", dict(sync._progress))
    monkeypatch.setattr(sync, "_CALL_GAP_S", 0)
    monkeypatch.setattr(sync, "plan", lambda ids: [(sid, DAY) for sid in ids])
    monkeypatch.setattr(warehouse, "_inited", set())
    monkeypatch.setattr(gateway._openapi_limiter, "_last", 0.0)
    monkeypatch.setattr(gateway._openapi_limiter, "_min", 0.05)
    provider = Provider()
    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(provider.send)))
    audit.init_db()
    gateway.init_db()
    configure("a")
    run(sync.sync_once())
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 33
    stock = run(insights.inventory([1], force=True))
    assert [(r["fulfillable"], r["restock"]) for r in stock["rows"]] == [(18, 342)]
    assert insights.cached_for_asin(ASIN, "US")["inventory"][0]["fulfillable"] == 18
    provider.calls.clear()
    return provider


def assert_hidden():
    assert sync.status()["stores"] == []
    assert query.overview(DAY, DAY, None)["totals"]["amount"] is None
    with pytest.raises(ServiceError):
        query.export_csv("asin", DAY, DAY, [1])
    with pytest.raises(ServiceError):
        store_scope.bi({"source": "api", "sids": [1], "start": DAY, "end": DAY})
    assert data.latest_cached("sellers") is None
    assert data.latest_cached("fba_stock") is None
    assert not insights.cached_for_asin(ASIN, "US")["inventory"]
    with warehouse.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM bi_asin_daily WHERE amount=33").fetchone()[0] == 1


@pytest.mark.parametrize("route,fault", [(SELLERS, 401), (source.ROUTE, 403), (source.ROUTE, 2001013), (STOCK, 403)])
def test_business_response_denies_old_cache(erp, route, fault):
    erp.failures[route] = fault
    if route == STOCK:
        try:
            reply = run(insights.inventory([1], force=True))
        except (gateway.LingXingError, ServiceError, ValueError):
            pass
        else:
            assert reply["rows"] == [] and not reply["summary"]["restock_skus"]
    else:
        run(sync.sync_once())
    assert route in erp.calls
    assert_hidden()


def test_denied_snapshot_stays_hidden_across_clients_and_restart(erp):
    async def load_app():
        # Python 3.9 binds module-level locks to the current loop during import.
        from app.main import app
        return app

    app = run(load_app())

    def read():
        with closing(TestClient(app, cookies={settings.session_cookie_name: issue_session("admin", "admin")})) as client:
            result = client.get("/api/bi/table", params={"start": DAY, "end": DAY})
            assert result.status_code == 200
            return [r["amount"] for r in result.json()["rows"]]

    assert read() == [33]
    erp.failures[SELLERS] = 403
    run(sync.sync_once())
    assert read() == []
    # A separate interpreter has no access to this process's connection or sync globals.
    script = """
import asyncio, atexit, dotenv, sys
dotenv.load_dotenv = lambda *args, **kwargs: False
# Pre-create only the event loop. Keep every application import under the network prohibition.
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)
atexit.register(loop.close)
def local(event, args):
    if event == 'socket.connect':
        raise RuntimeError('external connection disabled')
sys.addaudithook(local)
from app.core.config import settings
from app.services import lingxing_data as data, store_accounts
from app.services.bi import warehouse
assert str(settings.data_dir) == sys.argv[1] and store_accounts.primary().configured
assert not warehouse.stores()
assert data.latest_cached('sellers') is None and data.latest_cached('fba_stock') is None
with warehouse.connect() as db:
    assert db.execute('SELECT amount FROM bi_asin_daily').fetchone()[0] == 33
"""
    subprocess.run([sys.executable, "-B", "-c", script, str(settings.data_dir)], check=True,
                   cwd=Path(__file__).resolve().parents[1], timeout=30)


def test_denial_persists_after_token_timeout_or_health_success(erp, monkeypatch):
    monkeypatch.setattr(lo, "_TOKEN_SKEW_S", 7200)
    erp.failures[lo._TOKEN_PATH_GET] = 2001013
    run(lo.check_connection())
    assert_hidden()
    erp.failures[lo._TOKEN_PATH_GET] = "timeout"
    run(lo.check_connection())
    assert erp.calls.count(lo._TOKEN_PATH_GET) == 2
    assert_hidden()
    lo._mark_connection(True)
    assert_hidden()


def test_same_account_id_uses_distinct_credentials_and_ignores_late_success(erp):
    first = store_accounts.primary()
    configure("b")
    erp.amount = 29
    run(sync.sync_once())
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 29
    erp.failures[source.ROUTE] = 401
    run(sync.sync_once())
    erp.failures.clear()
    # A different credential in the same slot succeeds after B's denial.
    assert first.id == store_accounts.primary().id
    erp.calls.clear()
    run(lo.check_connection(first))
    assert lo._TOKEN_PATH_GET in erp.calls
    assert_hidden()
    configure("a")
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 33
    configure("b")
    assert_hidden()


def test_token_request_started_before_denial_cannot_revalidate(erp, monkeypatch):
    async def race():
        started, resume = asyncio.Event(), asyncio.Event()
        erp.hold = (started, resume)
        monkeypatch.setattr(lo, "_TOKEN_SKEW_S", 7200)
        task = asyncio.create_task(lo.check_connection())
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            lo._mark_connection(False, "HTTP 403")
        finally:
            resume.set()
            await task

    run(race())
    assert lo._TOKEN_PATH_GET in erp.calls
    assert_hidden()


def test_revalidation_requires_new_roster_and_new_day(erp, monkeypatch):
    erp.failures[source.ROUTE] = 403
    run(sync.sync_once())
    assert_hidden()
    erp.failures.clear()
    erp.calls.clear()
    monkeypatch.setattr(lo, "_TOKEN_SKEW_S", 7200)
    run(lo.check_connection())
    assert lo._TOKEN_PATH_GET in erp.calls
    assert_hidden()
    monkeypatch.setattr(lo, "_TOKEN_SKEW_S", 120)
    erp.sids = [2]
    erp.amount = 47
    run(sync.sync_once())
    assert [s["sid"] for s in sync.status()["stores"]] == [2]
    assert query.overview(DAY, DAY, None)["totals"]["amount"] == 47
    with pytest.raises(ServiceError):
        query.table("asin", DAY, DAY, [1])
    assert not insights.cached_for_asin(ASIN)["inventory"]
    erp.sids = [1]
    erp.amount = 61
    run(sync._store_list())
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] is None
    run(sync.sync_once())
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 61
    with warehouse.connect() as db:
        assert sorted(r[0] for r in db.execute("SELECT amount FROM bi_asin_daily")) == [33, 47, 61]


def test_ordinary_timeout_preserves_verified_snapshot(erp):
    erp.failures[source.ROUTE] = "timeout"
    run(sync.sync_once())
    assert source.ROUTE in erp.calls
    result = query.overview(DAY, DAY, [1])
    assert result["quality"] == "stale" and result["totals"]["amount"] == 33
    erp.failures[STOCK] = "timeout"
    stock = run(insights.inventory([1], force=True))
    assert stock["stale"]
    assert [(r["fulfillable"], r["restock"]) for r in stock["rows"]] == [(18, None)]


@pytest.mark.parametrize("code", [401, "403"])
def test_token_business_denial_hides_old_warehouse(erp, monkeypatch, code):
    monkeypatch.setattr(lo, "_TOKEN_SKEW_S", 7200)
    erp.failures[lo._TOKEN_PATH_GET] = {"code": code, "msg": "access denied"}
    run(lo.check_connection())
    assert lo._TOKEN_PATH_GET in erp.calls
    assert_hidden()


@pytest.mark.parametrize("code", ["2001013", 403])
def test_explicit_denial_precedes_conflicting_success(erp, code):
    erp.failures[source.ROUTE] = {"code": code, "success": True,
                                  "data": {"list": [{"sid": 1, "asin": ASIN, "amount": 915}], "total": 1}}
    run(sync.sync_once())
    assert source.ROUTE in erp.calls
    assert_hidden()


def test_late_token_cannot_overwrite_revalidated_slot(erp):
    old = store_accounts.primary()
    configure("b")
    erp.amount = 29
    run(sync.sync_once())
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 29
    erp.failures[source.ROUTE] = 401
    run(sync.sync_once())
    erp.failures.clear()
    erp.calls.clear()
    run(lo.check_connection())
    assert lo._TOKEN_PATH_GET in erp.calls
    erp.amount = 64
    run(sync.sync_once())
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 64
    renewed = lo._token_path().read_bytes()
    erp.calls.clear()
    run(lo.check_connection(old))
    assert lo._TOKEN_PATH_GET in erp.calls
    assert lo._token_path().read_bytes() == renewed
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 64


def test_backup_restores_denial_alongside_old_rows(erp, tmp_path, monkeypatch, tmp_path_factory):
    from app.core import backup, config

    erp.failures[STOCK] = 403
    with pytest.raises(lo.LingXingOpenAPIError):
        run(lo.call(STOCK, {"sid": 1}))
    assert_hidden()
    marker = lo._access_path(store_accounts.primary())
    assert marker.is_file()
    archive = backup.create(data_dir=tmp_path, passphrase="temporary-device")
    restored = tmp_path_factory.mktemp("offline") / "restored"
    restored.mkdir()
    result = backup.restore(archive, passphrase="temporary-device", dry_run=False, data_dir=restored)
    assert result["ok"]
    for current in (settings, config.settings, gateway.settings, warehouse.settings):
        monkeypatch.setattr(current, "data_dir", restored)
    assert store_accounts.primary().configured
    assert lo._access_path(store_accounts.primary()).read_bytes() == marker.read_bytes()
    assert_hidden()


@pytest.mark.parametrize("fault", [401, {"code": "403", "success": True}])
def test_p4_all_routes_invalidate_credentials(erp, fault):
    route = "/other/report"
    erp.failures[route] = fault
    with pytest.raises(lo.LingXingOpenAPIError):
        run(lo.call(route))
    assert_hidden()


def test_p4_refresh_explicit_denial_cannot_fall_back_to_old_rows(erp, monkeypatch):
    lo._save_token({"refresh_token": "expired"})
    erp.failures[lo._TOKEN_PATH_REFRESH] = 403
    run(lo.check_connection())
    assert lo._TOKEN_PATH_REFRESH in erp.calls
    assert_hidden()


def test_p4_denied_write_requires_separate_revalidation(erp):
    erp.failures[STOCK] = 403
    with pytest.raises(lo.LingXingOpenAPIError):
        run(lo.call(STOCK, {"sid": 1}))
    route = sorted(lo.WRITE_ROUTES)[0]
    erp.failures[route] = {"code": "200"}
    erp.calls.clear()
    with pytest.raises(lo.LingXingOpenAPIError):
        run(lo.call(route))
    assert not erp.calls
    assert_hidden()


def test_p4_waiting_write_rechecks_operate(erp, monkeypatch):
    route = sorted(lo.WRITE_ROUTES)[0]
    erp.failures[route] = {"code": "200"}
    allowed = [True]

    async def close_gate():
        allowed.clear()

    monkeypatch.setattr(gateway, "is_operate_active", lambda: bool(allowed))
    monkeypatch.setattr(gateway._openapi_limiter, "acquire", close_gate)
    with pytest.raises(gateway.LingXingError):
        run(gateway.call_openapi(route, allow_write=True))
    assert route not in erp.calls


def test_p4_late_business_response_discarded(erp, monkeypatch):
    async def revoke_and_reply(request):
        response = await erp.send(request)
        lo._mark_connection(False, "HTTP 403")
        return response

    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient.func,
                                                    transport=httpx.MockTransport(revoke_and_reply)))
    with pytest.raises(lo.LingXingOpenAPIError):
        run(lo.call(STOCK, {"sid": 1}))
    assert_hidden()


@pytest.mark.parametrize("err", [13, 28])
def test_p4_denial_write_fails_peer_and_restart(erp, tmp_path, monkeypatch, err):
    """Fail only the denial replace after a real transport reply. A peer has already read 33."""
    script = """
import sys
from pathlib import Path
from app.services import lingxing_data, store_accounts
from app.services.bi import warehouse
from app.core.config import settings
assert settings.data_dir == Path(sys.argv[1]) and store_accounts.primary().configured
if sys.argv[2] == "live":
    assert warehouse.stores() and lingxing_data.latest_cached('sellers')
    print('ready', flush=True)
    input()
assert not warehouse.stores() and lingxing_data.latest_cached('sellers') is None
with warehouse.connect() as db:
    assert db.execute('SELECT amount FROM bi_asin_daily').fetchone()[0] == 33
"""
    args = [sys.executable, "-B", "-c", script, str(tmp_path)]
    cwd = Path(__file__).resolve().parents[1]
    erp.failures[STOCK] = 403
    dest = lo._access_path(store_accounts.primary())
    real_replace = Path.replace
    failed = []

    def fault(path, target, *args, **kw):
        if Path(target) == dest:
            failed.append(err)
            raise OSError(err, "synthetic")
        return real_replace(path, target, *args, **kw)

    with subprocess.Popen([*args, "live"], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as peer:
        try:
            assert peer.stdout.readline().strip() == "ready"
            with monkeypatch.context() as m:
                m.setattr(Path, "replace", fault)
                with pytest.raises((lo.LingXingOpenAPIError, OSError)):
                    run(lo.call(STOCK, {"sid": 1}))
            assert failed == [err]
            peer.communicate("\n", timeout=20)
            assert peer.returncode == 0
        finally:
            if peer.poll() is None:
                peer.kill()
    subprocess.run([*args, "cold"], cwd=cwd, check=True, timeout=30)
    assert_hidden()
    erp.failures.clear()
    erp.calls.clear()
    assert run(lo.check_connection())["ok"]
    assert erp.calls == [lo._TOKEN_PATH_GET]
    assert_hidden()
    erp.amount = 41
    run(sync.sync_once())
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 41


def test_p4_pre_denial_backup_cannot_send_requests(erp, tmp_path, monkeypatch, tmp_path_factory):
    from app.core import backup, config
    archive = backup.create(data_dir=tmp_path, passphrase="temporary-device")
    erp.failures[STOCK] = 403
    with pytest.raises(lo.LingXingOpenAPIError):
        run(lo.call(STOCK, {"sid": 1}))
    restored = tmp_path_factory.mktemp("offline") / "isolated"
    assert backup.restore(archive, passphrase="temporary-device", dry_run=False, data_dir=restored)["ok"]
    for current in (settings, config.settings, gateway.settings, warehouse.settings):
        monkeypatch.setattr(current, "data_dir", restored)
    erp.failures.clear()
    erp.calls.clear()
    with pytest.raises(lo.LingXingOpenAPIError):
        run(lo.call(STOCK, {"sid": 1}))
    assert erp.calls == []


def test_p4_crash_between_denial_and_durable_rotation(erp, tmp_path):
    """The child exits while handling a 403. Its already-running peer must not see 33."""
    script = """
import asyncio, httpx, os, sys
from functools import partial
from app.services import lingxing_openapi as lo
from app.core.config import settings
assert str(settings.data_dir) == sys.argv[1]
def crash(acct):
    os._exit(44)
lo._reject_access = crash
httpx.AsyncClient = partial(httpx.AsyncClient, transport=httpx.MockTransport(lambda req: httpx.Response(403)))
asyncio.run(lo.call(sys.argv[2], {'sid': 1}))
"""
    result = subprocess.run([sys.executable, "-B", "-c", script, str(tmp_path), STOCK], timeout=30,
                            cwd=Path(__file__).resolve().parents[1])
    assert result.returncode == 44
    assert_hidden()


def test_p4_revoked_store_tool_result_no_longer_readable(erp):
    from app.services import ivyea_ops_tools as ops
    from app.services.capabilities import results
    principal = {"role": "admin", "id": "admin"}
    owner = ops.result_owner(principal)
    rid = results.save(owner, [{"amount": 33}])
    assert results.load(owner, rid) == [{"amount": 33}]
    erp.failures[STOCK] = 403
    with pytest.raises(lo.LingXingOpenAPIError):
        run(lo.call(STOCK, {"sid": 1}))
    with pytest.raises(ValueError):
        results.load(ops.result_owner(principal), rid)
    assert results.load(owner, rid) == [{"amount": 33}]


@pytest.mark.parametrize("token", [True, False])
@pytest.mark.parametrize("flag", [True, False])
def test_authentication_failure_with_success_code(erp, monkeypatch, flag, token):
    response = {"code": 200, "success": flag, "message": "ok", "msg": "authentication failed",
                "data": {"access_token": "stale", "expires_in": 3600}}
    if token:
        monkeypatch.setattr(lo, "_TOKEN_SKEW_S", 7200)
        erp.failures[lo._TOKEN_PATH_GET] = response
        run(lo.check_connection())
    else:
        erp.failures[STOCK] = response
        with pytest.raises(lo.LingXingOpenAPIError):
            run(lo.call(STOCK, {"sid": 1}))
    assert_hidden()


@pytest.mark.parametrize("token", [True, False])
@pytest.mark.parametrize("flag", [False, 0, "false"])
def test_p4_ordinary_business_failure_cannot_publish_or_revoke(erp, token, flag):
    body = {"code": 200, "success": flag, "message": "temporarily busy", "msg": "ok",
            "data": {"access_token": "not-issued"}}
    acct = store_accounts.primary()
    before = lo._load_token(acct)
    with pytest.raises(lo.LingXingOpenAPIError), lo._attempt(acct):
        (lo._unwrap_token if token else lo._unwrap_result)(httpx.Response(200, json=body))
    assert lo.access_version(acct) is not None and lo._load_token(acct) == before
    assert query.overview(DAY, DAY, [1])["totals"]["amount"] == 33


@pytest.mark.parametrize("token", [True, False])
def test_p4_explicit_denial_in_first_message_field(erp, token):
    body = {"code": 0, "success": True, "message": "App authentication failed", "msg": "ok",
            "data": {"access_token": "not-issued"}}
    with pytest.raises(lo.LingXingOpenAPIError), lo._attempt(store_accounts.primary()):
        (lo._unwrap_token if token else lo._unwrap_result)(httpx.Response(200, json=body))
    assert_hidden()
