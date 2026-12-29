"""网页日表站点必须在解析、写入、历史回读三处一致。"""
import pytest

from app.core.errors import ServiceError
from app.services.data_gateway import performance, performance_grid

DAY = "2025-01-12"
BASE = {"ASIN": "B0DEMO0001", "日期": DAY, "店铺": "甲-US", "销售额": 83, "销量": 3, "订单量": 2}


@pytest.mark.parametrize("country", ["美国", "US", "", None])
def test_web_valid_site(country):
    row = performance_grid.normalize({**BASE, "国家": country}, DAY, DAY)
    assert (row["country"], row["shop"], row["amount"]) == ("US", "甲-US", 83)


@pytest.mark.parametrize("country", ["加拿大", "DE", "未知"])
def test_web_conflicting_site(country):
    with pytest.raises(ServiceError):
        performance_grid.normalize({**BASE, "国家": country}, DAY, DAY)


@pytest.mark.parametrize("conflict", [{"country": "DE"}, {"shop": " "}, {"asin": " "}])
def test_web_corrupt_snapshot_is_not_a_verified_day(monkeypatch, conflict):
    row = performance_grid.normalize(BASE, DAY, DAY)
    key = performance.cache.address(performance.LX, "test", performance.METHOD, DAY, "USD")[0]
    args = {"query": DAY, "site": "USD", "revision": "test"}
    payload = {"channel": "daily-xlsx", "rows": [{**row, **conflict}]}
    monkeypatch.setattr(performance.shop_reports, "check_grant", lambda _: {})
    monkeypatch.setattr(performance.store, "gateway_rows", lambda *_: [(key, args, payload, 1)])
    with pytest.raises(ServiceError, match="归属"):
        performance.snapshot("test", "USD")
