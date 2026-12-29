"""多个领星账号（services/store_accounts + 网关分发，ADR-0057）。

守的几件事：
* 只有主账号时，网关、缓存键、连接状态和以前一字不差（老装机升级零感知）；
* 额外账号的 sid 落在自己的号段，出站还原、回包改写，往返无损；
* 带 sid 的调用只发给店铺所属的账号，不带 sid 的发给所有账号再合并；
* 删掉的账号号段不复用（否则旧数据会串到新账号的店上）；
* AppSecret 在盘上是密文，界面拿到的那份不含密钥。
"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.core import hub_settings
from app.services import lingxing_data as lxd
from app.services import lingxing_openapi as lo
from app.services import lingxing_service as lx
from app.services import store_accounts as sa


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    hub_settings.save({"lingxing_openapi_appid": "main-app", "lingxing_openapi_secret": "main-sec",
                       "lingxing_enabled": True})
    lo._conn_states.clear()
    lo._conn_states[sa.PRIMARY_ID] = lo._conn_state
    lo._conn_state.update(ok=None, error="", checked_at=0.0)
    yield tmp_path


def _add(name="二号公司", appid="app-2", secret="sec-2"):
    return sa.upsert({"name": name, "appid": appid, "secret": secret})


# ── 号段换算 ────────────────────────────────────────────────────────────────

def test_primary_sid_is_untouched():
    p = sa.primary()
    assert sa.to_global(p, 1863) == 1863 and sa.split_sid(1863) == (0, 1863)


def test_extra_sid_roundtrip_keeps_type():
    a = _add()
    assert a.index == 1
    g = sa.to_global(a, 1863)
    assert g == 100_001_863 and sa.split_sid(g) == (1, 1863)
    assert sa.to_global(a, "1863") == "100001863" and sa.split_sid("100001863") == (1, "1863")


def test_plan_routes_each_sid_to_its_account():
    a = _add()
    accs = sa.active()
    out = sa.plan({"sids": [1863, 100_001_900, 1864], "start_date": "x"}, accs)
    assert [(x.id, p["sids"]) for x, p in out] == [("main", [1863, 1864]), (a.id, [1900])]
    assert all(p["start_date"] == "x" for _, p in out)
    csv = sa.plan({"sid": "1863,100001900"}, accs)
    assert [(x.id, p["sid"]) for x, p in csv] == [("main", "1863"), (a.id, "1900")]


def test_plan_without_sid_fans_out_and_drops_unknown_ranges():
    _add()
    accs = sa.active()
    assert [x.index for x, _ in sa.plan({}, accs)] == [0, 1]
    # 号段 7 没有对应账号：不许落回主账号
    assert sa.plan({"sid": 700_001_863}, accs) == []


def test_merge_lists_and_totals():
    a, b = sa.primary(), _add()
    m = sa.merge([(a, {"code": 0, "data": [1, 2], "total": 2}), (b, {"code": 0, "data": [3], "total": 1})])
    assert m["data"] == [1, 2, 3] and m["total"] == 3
    m2 = sa.merge([(a, {"data": {"list": [1], "total": 1}}), (b, {"data": {"list": [2, 3], "total": 2}})])
    assert m2["data"] == {"list": [1, 2, 3], "total": 3}


def test_rewrite_sids_only_for_extra_accounts():
    b = _add()
    payload = {"data": [{"sid": 5, "x": {"sid": "6"}}, {"rows": [{"sid": 7}]}]}
    sa.rewrite_sids(payload, b)
    assert payload["data"][0]["sid"] == 100_000_005
    assert payload["data"][0]["x"]["sid"] == "100000006"
    assert payload["data"][1]["rows"][0]["sid"] == 100_000_007
    same = {"data": [{"sid": 5}]}
    assert sa.rewrite_sids(same, sa.primary()) == {"data": [{"sid": 5}]}


# ── 登记表 ──────────────────────────────────────────────────────────────────

def test_secret_is_encrypted_on_disk_and_hidden_from_ui(_isolated):
    _add(secret="very-secret-value-123")
    disk = (_isolated / "hub_settings.json").read_text("utf-8")
    assert "very-secret-value-123" not in disk
    assert "lingxing_accounts" not in hub_settings.visible()
    pub = sa.extras()[0].public()
    assert "secret" not in pub and pub["has_secret"] is True
    assert sa.extras()[0].secret == "very-secret-value-123"


def test_validation_messages():
    with pytest.raises(sa.AccountError, match="主账号"):
        sa.upsert({"name": "x", "appid": "main-app", "secret": "s"})
    _add()
    with pytest.raises(sa.AccountError, match="已经添加过"):
        sa.upsert({"name": "y", "appid": "app-2", "secret": "s"})
    with pytest.raises(sa.AccountError, match="https"):
        sa.upsert({"name": "y", "appid": "a3", "secret": "s", "host": "http://x"})
    with pytest.raises(sa.AccountError, match="AppSecret"):
        sa.upsert({"name": "y", "appid": "a3"})


def test_edit_keeps_secret_when_left_blank():
    a = _add(secret="keep-me")
    sa.upsert({"id": a.id, "name": "改名", "appid": "app-2", "secret": ""})
    got = sa.by_id(a.id)
    assert got.name == "改名" and got.secret == "keep-me" and got.index == a.index


def test_deleted_index_is_never_reused():
    a = _add()
    assert sa.remove(a.id)
    b = _add(name="三号", appid="app-3")
    assert b.index == 2


def test_disabled_account_is_not_active():
    a = _add()
    assert sa.is_multi()
    sa.upsert({"id": a.id, "name": a.name, "appid": a.appid, "enabled": False})
    assert not sa.is_multi() and [x.id for x in sa.active()] == ["main"]


# ── 网关 ────────────────────────────────────────────────────────────────────

@pytest.fixture
def fake_call(monkeypatch):
    calls = []

    async def call(route, params=None, *, method="POST", acct=None):
        calls.append((acct.id if acct else "main", route, dict(params or {})))
        if route.endswith("seller/lists"):
            return {"code": 0, "data": [{"sid": 10 + (acct.index if acct else 0), "name": "欧洲-UK"}]}
        return {"code": 0, "data": {"list": [{"sid": p} for p in (params or {}).get("sids", [])], "total": 1}}

    monkeypatch.setattr(lo, "call", call)
    monkeypatch.setattr(lx, "_audit", lambda *a, **k: None)
    lx._openapi_limiter._min = 0.0
    return calls


def test_single_account_gateway_is_unchanged(fake_call):
    res = asyncio.run(lx.call_openapi("/erp/sc/data/seller/lists", {}, method="GET"))
    assert res == {"code": 0, "data": [{"sid": 10, "name": "欧洲-UK"}]}
    assert [c[0] for c in fake_call] == ["main"]


def test_sellers_fan_out_merged_and_tagged(fake_call):
    b = _add()
    res = asyncio.run(lx.call_openapi("/erp/sc/data/seller/lists", {}, method="GET"))
    sids = [r["sid"] for r in res["data"]]
    assert sids == [10, 100_000_011]
    assert [r["erp_account"] for r in res["data"]] == ["main", b.id]


def test_sid_call_only_hits_owning_account(fake_call):
    b = _add()
    res = asyncio.run(lx.call_openapi("/erp/sc/x", {"sids": [100_000_011]}))
    assert fake_call == [(b.id, "/erp/sc/x", {"sids": [11]})]
    assert res["data"]["list"] == [{"sid": 100_000_011}]


def test_one_failing_account_does_not_blank_the_others(fake_call, monkeypatch):
    b = _add()
    real = lo.call

    async def flaky(route, params=None, *, method="POST", acct=None):
        if acct and acct.id == b.id:
            raise lo.LingXingOpenAPIError("2001013 app authentication failed")
        return await real(route, params, method=method, acct=acct)

    monkeypatch.setattr(lo, "call", flaky)
    res = asyncio.run(lx.call_openapi("/erp/sc/data/seller/lists", {}, method="GET"))
    assert [r["sid"] for r in res["data"]] == [10]
    assert "二号公司" in res["_account_errors"][0]


def test_cross_account_write_is_refused(fake_call, monkeypatch):
    _add()
    monkeypatch.setattr(lx, "is_operate_active", lambda: True)
    monkeypatch.setattr(lo, "classify_route", lambda r: "write")
    with pytest.raises(lx.LingXingError, match="两个领星账号"):
        asyncio.run(lx.call_openapi("/erp/sc/w", {"sids": [1, 100_000_002]}, allow_write=True))


# ── 缓存键 / 连接状态 ───────────────────────────────────────────────────────

def test_cache_key_unchanged_for_single_account_and_changes_with_accounts():
    import hashlib
    raw = "sellers|" + json.dumps({}, sort_keys=True, ensure_ascii=False, default=str)
    assert lxd._params_hash("sellers", {}) == hashlib.sha1(raw.encode("utf-8")).hexdigest()
    _add()
    assert lxd._params_hash("sellers", {}) != hashlib.sha1(raw.encode("utf-8")).hexdigest()


def test_connection_state_aggregates_with_account_name():
    b = _add()
    lo._mark_connection(True)
    st_b = lo._state_of(b)
    st_b.update(ok=False, error="2001013 bad", checked_at=1.0)
    st = lo.connection_state()
    assert st["ok"] is False and "二号公司" in st["error"] and "AppSecret" in st["hint"]
    assert {x["id"] for x in st["accounts"]} == {"main", b.id}


def test_token_files_are_per_account(_isolated):
    b = _add()
    lo._save_token({"access_token": "A"})
    lo._save_token({"access_token": "B"}, b)
    assert lo._load_token()["access_token"] == "A"
    assert lo._load_token(b)["access_token"] == "B"
    assert (_isolated / "lingxing_token.json").exists()
    assert (_isolated / f"lingxing_token.{b.id}.json").exists()


def test_multi_account_promotion_null_cannot_disappear_during_merge(monkeypatch):
    _add()

    async def call(route, params=None, *, method="POST", acct=None):
        if acct.primary:
            return {"code": 0, "data": [{"sid": 41, "promotion_id": "example"}], "total": 1}
        return {"code": 0, "data": None, "total": 0}

    monkeypatch.setattr(lo, "call", call)
    monkeypatch.setattr(lx, "_audit", lambda *a, **k: None)
    with pytest.raises(lx.LingXingError):
        asyncio.run(lx.call_openapi_read(lxd.READ_DATASETS["promo_coupon"]["route"], {}))
