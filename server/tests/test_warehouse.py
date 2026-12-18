"""数据仓（services/warehouse）：有效期规则、同一次查询的认法、读写、过期、开关、通道隔离、接进报告取数层后的扣点与声明。

存储在 conftest 隔离的沙箱 data_dir 里；每个测试先清空。
"""
from __future__ import annotations

import asyncio
import time

import pytest

from app.services import warehouse
from app.services.insight import common as C, fetch
from app.services.warehouse import policy, store


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    store.clear()
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    yield
    store.clear()


# ── 规则 ────────────────────────────────────────────────────────────────────

def test_ttl_only_for_registered_read_tools():
    assert policy.ttl_for("sorftime", "product_content") == 3 * policy.DAY
    assert policy.ttl_for("sorftime", "product_trend") == policy.DAY        # 走势要新
    assert policy.ttl_for("sorftime", "common_usage_query") == 0           # 余额：永远现查
    assert policy.ttl_for("sellersprite", "anything") == 0                 # 没登记的源不缓存
    assert policy.ttl_for("custom:h10", "x") == 0


def test_every_cached_tool_has_a_readable_label():
    """设置页按 LABELS 显示：登记了有效期却没起名字，页面上就会冒出 product_xxx。"""
    missing = [t for tools in policy.TTL.values() for t in tools if t not in policy.LABELS]
    assert not missing, missing


def test_same_query_is_recognised_regardless_of_order_and_blanks():
    a = policy.key("sorftime", "product_reviews", {"asin": "B0X ", "page": 1, "review_type": "Negative", "x": ""})
    b = policy.key("sorftime", "product_reviews", {"review_type": "Negative", "page": 1, "asin": "B0X"})
    assert a == b
    assert a != policy.key("sorftime", "product_reviews", {"asin": "B0X", "page": 2, "review_type": "Negative"})
    assert a != policy.key("sorftime#relay", "product_reviews", {"asin": "B0X", "page": 1, "review_type": "Negative"})


def test_fresh_and_age_text():
    assert policy.fresh(1000, 3600, 1000 + 3599) and not policy.fresh(1000, 3600, 1000 + 3600)
    assert not policy.fresh(1000, 0, 1000)
    assert policy.age_text(30) == "1 分钟前" and policy.age_text(7200) == "2 小时前" and policy.age_text(3 * policy.DAY) == "3 天前"


# ── 读写 ────────────────────────────────────────────────────────────────────

def test_remember_then_lookup_until_expired(monkeypatch):
    wh = warehouse.Warehouse("sorftime")
    data = {"asin": "B0C5Z8VCHX", "property": '["Capacity","1.8 liters"]'}
    wh.remember("product_content", {"asin": "B0C5Z8VCHX", "amz_site": "US"}, data, cost=1)
    hit = wh.lookup("product_content", {"amz_site": "US", "asin": "B0C5Z8VCHX"}, cost=1)
    assert hit is not None and hit.data == data and hit.age_s < 5
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 3 * policy.DAY + 1)
    assert wh.lookup("product_content", {"amz_site": "US", "asin": "B0C5Z8VCHX"}) is None


def test_errors_and_unregistered_tools_are_never_stored():
    wh = warehouse.Warehouse("sorftime")
    wh.remember("product_content", {"asin": "A"}, "未查询到相关数据")          # 说明文字不是数据
    wh.remember("common_usage_query", {}, {"credit_left": 100})                # 没登记
    wh.remember("product_content", {"asin": "B"}, None)
    assert wh.lookup("product_content", {"asin": "A"}) is None
    assert wh.lookup("common_usage_query", {}) is None
    assert wh.lookup("product_content", {"asin": "B"}) is None


def test_channels_do_not_share_entries():
    warehouse.Warehouse("sorftime").remember("product_detail", {"asin": "A"}, {"from": "report"})
    assert warehouse.Warehouse("sorftime", "relay").lookup("product_detail", {"asin": "A"}) is None
    assert warehouse.Warehouse("sorftime").lookup("product_detail", {"asin": "A"}).data == {"from": "report"}


def test_switch_off_means_direct(monkeypatch):
    monkeypatch.setattr(warehouse, "enabled", lambda: False)
    assert warehouse.for_source("sorftime") is None
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    assert warehouse.for_source("sorftime") is not None and warehouse.for_source("sellersprite") is None


def test_default_is_on(monkeypatch):
    from app.core import hub_settings
    monkeypatch.undo()
    monkeypatch.setattr(hub_settings, "get", lambda key, *a, **k: None)
    assert warehouse.enabled() is True
    monkeypatch.setattr(hub_settings, "get", lambda key, *a, **k: "0")
    assert warehouse.enabled() is False


def test_stats_count_hits_and_saved_points():
    wh = warehouse.Warehouse("sorftime")
    wh.remember("product_reviews", {"asin": "A"}, [{"x": 1}], cost=5)
    wh.lookup("product_reviews", {"asin": "A"}, cost=5)
    wh.lookup("product_reviews", {"asin": "A"}, cost=5)
    row = next(r for r in store.stats() if r["source"] == "sorftime")
    assert row["hits"] >= 2 and row["saved"] >= 10 and row["entries"] >= 1


# ── 接进报告取数层 ──────────────────────────────────────────────────────────

def test_report_session_reuses_and_does_not_charge(monkeypatch):
    from app.services import sorftime_service as st
    sent = []

    async def fake_call_tool(client, tool, args, call_id=1):
        sent.append(tool)
        return {"doc": "", "data": {"asin": args["asin"], "title": "Kettle"}}
    monkeypatch.setattr(st, "_call_tool", fake_call_tool)

    async def run():
        s1 = fetch.Session(None, warehouse=warehouse.Warehouse("sorftime"))
        d1, e1 = await s1.call("product_detail", {"asin": "B0X", "amz_site": "US"})
        s2 = fetch.Session(None, warehouse=warehouse.Warehouse("sorftime"))
        d2, e2 = await s2.call("product_detail", {"amz_site": "US", "asin": "B0X"})
        return s1, s2, d1, d2
    s1, s2, d1, d2 = asyncio.run(run())
    assert sent == ["product_detail"]                    # 第二次没出网
    assert d1 == d2 and s1.spent() == 1 and s2.spent() == 0
    assert s2.calls[0]["cached"] and s2.calls[0]["saved"] == 1
    decl = C.declaration("Sorftime", s2.spent(), s2.calls)
    assert "复用了数据仓" in str(decl) and "省了约 1 点" in str(decl)


def test_session_without_warehouse_behaves_as_before(monkeypatch):
    from app.services import sorftime_service as st
    sent = []

    async def fake_call_tool(client, tool, args, call_id=1):
        sent.append(tool)
        return {"ok": 1}
    monkeypatch.setattr(st, "_call_tool", fake_call_tool)

    async def run():
        s = fetch.Session(None)
        await s.call("product_detail", {"asin": "B0X"})
        await s.call("product_detail", {"asin": "B0X"})
        return s
    s = asyncio.run(run())
    assert sent == ["product_detail", "product_detail"] and s.spent() == 2
