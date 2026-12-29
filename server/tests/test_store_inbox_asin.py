"""2026-11 整改新增的三块：我的店铺·利润/库存、收件箱、ASIN 详情。

钉住的是这些东西出错时用户看不出来的那几条：
  * 库存的补货建议和断货判定是按领星真实字段算的（字段名来自 2026-09 的真实缓存）；
  * 跨币种绝不求和；
  * 连不上领星时退回旧缓存，而且**必须**把失败原因带出去（旧数据不能冒充新数据）；
  * 收件箱一路坏了不拖垮整个收件箱；「必须处理」的条目不能靠已读消失；
  * 连接失败的通知只在状态翻转时推、同一个错误只推一次。
"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.core.config import settings
from app.services import inbox_service as inbox
from app.services import lingxing_data as lxd
from app.services import lingxing_openapi as lo
from app.services import lingxing_service as lx
from app.services import store_insights_service as store


# ── 库存行 ──────────────────────────────────────────────────────────────────

_STORE = {"sid": 1, "name": "欧洲-UK", "currency": "GBP"}


def _stock(**kw):
    base = {"msku": "SKU-1", "asin": "B0TEST0001", "product_name": "测试品",
            "afn_fulfillable_quantity": 0, "afn_inbound_shipped_quantity": 0,
            "afn_inbound_receiving_quantity": 0, "afn_inbound_working_quantity": 0,
            "afn_reserved_quantity": 0, "afn_unsellable_quantity": 0,
            "historical_days_of_supply": "0.00", "estimated_excess_quantity": "0.00",
            "inv_age_365_plus_days": 0}
    base.update(kw)
    return base


def test_restock_estimate_from_days_of_supply():
    # 可售 100、亚马逊给的可售天数 20 → 日均 5；目标 60 天 = 300，扣掉可售+在途 150 → 补 150
    row = store._inventory_row(_stock(afn_fulfillable_quantity=100, afn_inbound_shipped_quantity=50,
                                      historical_days_of_supply="20.00"),
                               _STORE, target_days=60, warn_days=21)
    assert row["daily_sales"] == 5
    assert row["cover_days"] == 30
    assert row["restock"] == 150
    assert row["status"] == "ok"


def test_low_stock_flag_and_out_of_stock():
    low = store._inventory_row(_stock(afn_fulfillable_quantity=30, historical_days_of_supply="10"),
                               _STORE, target_days=60, warn_days=21)
    assert low["status"] == "low" and low["cover_days"] == 10
    out = store._inventory_row(_stock(), _STORE, target_days=60, warn_days=21)
    assert out["status"] == "dormant"
    for key,status in (("pending_transfer","transfer"),("afn_inbound_shipped_quantity","inbound"),
                       ("afn_reserved_quantity","reserved"),("afn_unsellable_quantity","unsellable"),
                       ("historical_days_of_supply","out")):
        r = store._inventory_row(_stock(**{key:15}), _STORE, target_days=60, warn_days=21)
        assert r["status"] == status and not r["dormant"]
    # 全零行是早就下架的老 SKU：标 dormant，界面默认不显示，而不是一排「断货」吓人
    assert out["dormant"] is True


def test_no_restock_guess_without_days_of_supply():
    row = store._inventory_row(_stock(afn_fulfillable_quantity=40), _STORE, target_days=60, warn_days=21)
    assert row["daily_sales"] is None and row["restock"] is None


def test_excess_and_aged_inventory():
    row = store._inventory_row(_stock(afn_fulfillable_quantity=500, historical_days_of_supply="400",
                                      estimated_excess_quantity="120.00", inv_age_365_plus_days=30),
                               _STORE, target_days=60, warn_days=21)
    assert row["status"] == "excess" and row["excess"] == 120 and row["age_365_plus"] == 30


# ── 利润行 ──────────────────────────────────────────────────────────────────

def test_profit_row_margin_and_tacos():
    row = store._profit_row({"asin": "B0TEST0001", "totalSalesAmount": "1000", "totalAdsCost": "150",
                             "grossProfit": "200", "grossRate": "20"}, _STORE)
    assert row["margin"] == 0.2          # 百分数 20 → 0.2
    assert row["tacos"] == 0.15
    row2 = store._profit_row({"asin": "B0TEST0002", "totalSalesAmount": 400, "grossProfit": -40}, _STORE)
    assert row2["margin"] == -0.1        # 没给 grossRate 时按 毛利 ÷ 销售额 推
    assert row2["tacos"] is None


def test_profit_never_sums_across_currencies(monkeypatch):
    stores = {1: {"sid": 1, "name": "UK", "currency": "GBP", "code": "UK"},
              2: {"sid": 2, "name": "JP", "currency": "JPY", "code": "JP"}}

    async def fake_stores(sids, *, force, stale):
        return stores

    async def fake_pages(dataset, base, **kw):
        sid = base["sids"][0]
        amt = 100 if sid == 1 else 10000
        return [{"asin": f"B0SID{sid:05d}", "totalSalesAmount": amt, "grossProfit": amt / 10}], "2026-11-12"

    monkeypatch.setattr(store, "_stores", fake_stores)
    monkeypatch.setattr(store, "_pages", fake_pages)
    res = asyncio.run(store.profit())
    by = {s["store"]: s for s in res["stores"]}
    assert by["UK"]["sales"] == 100 and by["UK"]["currency"] == "GBP"
    assert by["JP"]["sales"] == 10000 and by["JP"]["currency"] == "JPY"
    # 顶层汇总里没有任何金额字段 —— 只有计数
    assert set(res["summary"]) == {"asins", "losing", "stores"}


def test_falls_back_to_cache_and_says_why(monkeypatch):
    async def boom(*_a, **_k):
        raise lx.LingXingError("令牌接口错误 2001013: app authentication failed")

    monkeypatch.setattr(lxd, "fetch_dataset", boom)
    monkeypatch.setattr(store, "_recently_failed", lambda *_a: False)
    monkeypatch.setattr(lxd, "latest_cached", lambda ds, match=None: {
        "rows": [_stock(afn_fulfillable_quantity=10, historical_days_of_supply="5")]
        if ds == "fba_stock" else [{"sid": 7, "name": "欧洲-UK", "marketplace_id": "A1F83G8C2ARO7P"}],
        "synced_at": "2026-09-04T07:03:53+00:00", "params": {}})
    res = asyncio.run(store.inventory())
    assert "2001013" in res["stale"]
    assert res["synced_at"].startswith("2026-09-04")
    assert res["rows"] and res["rows"][0]["status"] == "low"


def test_no_cache_means_real_error(monkeypatch):
    async def boom(*_a, **_k):
        raise lx.LingXingError("令牌接口错误")

    monkeypatch.setattr(lxd, "fetch_dataset", boom)
    monkeypatch.setattr(lxd, "latest_cached", lambda *a, **k: None)
    with pytest.raises(lx.LingXingError):
        asyncio.run(store.inventory())


# ── 收件箱 ──────────────────────────────────────────────────────────────────

@pytest.fixture
def inbox_dir(tmp_path, monkeypatch):
    # Isolate source databases as well as the per-user read markers.
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(inbox, "_state_path", lambda: tmp_path / "inbox_state.json")
    return tmp_path


def _item(i, **kw):
    d = {"id": f"x:{i}", "kind": "alert", "level": "info", "title": f"t{i}", "body": "", "ts": i, "link": "/"}
    d.update(kw)
    return d


def test_ticket_links_open_the_api_source(monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    from app.services import lingxing_operate

    monkeypatch.setattr(lingxing_operate, "list_tickets", lambda limit: [
        {"id": "first", "status": "awaiting_human"},
        {"id": "second", "status": "uncertain"},
    ])
    links = [urlsplit(item["link"]) for item in inbox._tickets()]
    assert [link.path for link in links] == ["/store", "/store"]
    assert [parse_qs(link.query) for link in links] == [
        {"tab": ["tickets"], "source": ["api"], "focus": [tid]} for tid in ["first", "second"]
    ]


def test_one_broken_source_does_not_break_inbox(inbox_dir, monkeypatch):
    monkeypatch.setattr(inbox, "_approvals", lambda p: [_item(1, kind="approval", level="warn", sticky=True)])
    monkeypatch.setattr(inbox, "_connections", lambda a: (_ for _ in ()).throw(RuntimeError("探测挂了")))
    monkeypatch.setattr(inbox, "_alerts", lambda: [_item(2)])
    monkeypatch.setattr(inbox, "_schedule_runs", lambda p, a: [])
    monkeypatch.setattr(inbox, "_tickets", lambda: [])
    res = inbox.collect("me", True)
    assert [x["id"] for x in res["items"]] == ["x:1", "x:2"]
    assert "connections" in res["errors"]


def test_sticky_items_cannot_be_read_away(inbox_dir, monkeypatch):
    monkeypatch.setattr(inbox, "_approvals", lambda p: [_item(1, level="warn", sticky=True)])
    monkeypatch.setattr(inbox, "_connections", lambda a: [_item(3, level="crit", sticky=True)])
    monkeypatch.setattr(inbox, "_alerts", lambda: [_item(2)])
    monkeypatch.setattr(inbox, "_schedule_runs", lambda p, a: [])
    monkeypatch.setattr(inbox, "_tickets", lambda: [])
    inbox.mark_read(["x:1", "x:2", "x:3"])
    res = inbox.collect("me", True)
    state = {x["id"]: x["read"] for x in res["items"]}
    assert state == {"x:1": False, "x:2": True, "x:3": False}
    assert res["unread"] == 2
    # 未读在前，同为未读时 crit 在 warn 前
    assert [x["id"] for x in res["items"]] == ["x:3", "x:1", "x:2"]


def test_paused_member_is_sticky_admin_only_and_scoped(inbox_dir, tmp_path, monkeypatch):
    import time

    from app.services.data_gateway import member, routing

    source = routing.LX
    member.connect_browser(source, "qa-fixture", actor="qa", cap=None, on_demand=False, previous="")
    grant = member.permission(source)
    claim = member._reserve(source, grant, time.time())
    assert member._end(source, grant, claim, "qa-pause", revoke=False, pause=True)
    (row,) = member.inbox_items()
    assert row["sticky"] and row["body"] == "qa-pause"
    inbox.mark_read([row["id"]])
    assert not any(r["id"] == row["id"] for r in inbox.collect("user", False)["items"])
    (notice,) = [r for r in inbox.collect("admin", True)["items"] if r["id"] == row["id"]]
    assert not notice["read"]
    with monkeypatch.context() as other:
        other.setattr(settings, "data_dir", tmp_path / "other")
        assert member.inbox_items() == []
    assert member.inbox_items() == [row]


def test_read_ids_are_capped(inbox_dir):
    inbox.mark_read([f"id{i}" for i in range(inbox._READ_CAP + 50)])
    data = json.loads((inbox_dir / "inbox_state.json").read_text("utf-8"))
    assert len(data["read"]) == inbox._READ_CAP


# ── 连接失败通知 ────────────────────────────────────────────────────────────

def test_connection_failure_notifies_once(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    sent = []
    monkeypatch.setattr(lo, "_notify_failure", lambda err, acct=None: sent.append(err))
    lo._conn_state.update(ok=None, error="", checked_at=0)
    lo._mark_connection(False, "e1")
    lo._mark_connection(False, "e1")    # 仍然失败：不是翻转，不推
    assert sent == ["e1"]
    lo._mark_connection(True)
    lo._mark_connection(False, "e2")    # 恢复后再坏：再推
    assert sent == ["e1", "e2"]
    assert lo.connection_state()["hint"]


def test_failure_dedup_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    pushed = []

    async def fake_send(event, title, body="", **kw):
        pushed.append(event)
        return True

    from app.services import notify
    monkeypatch.setattr(notify, "send", fake_send)

    async def go():
        lo._conn_state.update(ok=None)
        lo._mark_connection(False, "same error")
        await asyncio.sleep(0)
        lo._conn_state.update(ok=None)   # 模拟重启：状态回到未知
        lo._mark_connection(False, "same error")
        await asyncio.sleep(0)

    asyncio.run(go())
    assert pushed == ["connection.failed"]


def test_hint_translates_known_errors():
    assert "AppSecret" in lo.connection_hint("令牌接口错误 2001013: app authentication failed")
    assert lo.connection_hint("something odd")


# ── ASIN 详情 ───────────────────────────────────────────────────────────────

def test_asin_detail_rejects_bad_input():
    from fastapi import HTTPException

    from app.routers import asin
    with pytest.raises(HTTPException) as ei:
        asin.asin_detail("not-an-asin", "", "admin")
    assert ei.value.status_code == 400


def test_asin_detail_isolates_failing_sources(monkeypatch):
    from app.core.security import current_user
    from app.routers import asin
    monkeypatch.setattr(asin, "_monitor", lambda a, m: {"watch": [], "history": [], "latest": {}, "changes": []})
    monkeypatch.setattr(asin, "_listing", lambda a: (_ for _ in ()).throw(RuntimeError("库坏了")))
    monkeypatch.setattr(asin, "_analyses", lambda a: [])
    monkeypatch.setattr(asin, "_audits", lambda a: [])
    token = current_user.set({"id": "u1", "role": "user"})
    try:
        res = asin.asin_detail("b0test0001", "us", "u1")
    finally:
        current_user.reset(token)
    assert res["asin"] == "B0TEST0001" and res["marketplace"] == "US"
    assert res["listing"] == [] and "listing" in res["errors"]
    # 非管理员拿不到店铺经营数据
    assert "store" not in res
