"""同一店铺的金额证据和归因状态。只使用合成广告明细。"""

import asyncio
from unittest.mock import Mock

import pytest

from app.core.errors import ServiceError
from app.services.data_gateway import (
    ad_advice, ad_detail_grid, ad_report_facts, ad_tasks, operation_orders, shop_reports,
)
from test_ad_detail_integrity import PERIOD, PROFILE, RAW, grid, rev as rev


@pytest.mark.parametrize("mode", [False, "targets", "products", "queries", True])
@pytest.mark.parametrize("second", ["USD", None])
def test_page_currency_drift_with_identical_visible_summary(monkeypatch, mode, second):
    page = Mock()
    for name, result in (("guard", None), ("check_mode", None), ("wait_for_redraw", None),
                         ("period", PERIOD), ("selected", PROFILE[2])):
        monkeypatch.setattr(ad_detail_grid, name, Mock(return_value=result))
    pages = []
    for i, code in enumerate(("CAD", second), start=1):
        data = grid(count=2, currency=code, reply_codes=[code or "?"])
        data.update(total=2, size=1, number=i, summary={"点击": "40", "花费": "$14", "广告销售额": "$40"})
        data["rows"][0].update(id=str(i), source_key=str(i))
        pages.extend([data, data])
    page.evaluate.side_effect = pages
    with pytest.raises(ServiceError, match="币种"):
        ad_detail_grid.read_shop(page, mode, PROFILE, "", PERIOD, lambda: None)


@pytest.mark.parametrize("scope,mode", [
    ("keywords_7d", False), ("targets_7d", "targets"), ("queries_7d", "queries"), ("terms_7d", True),
])
def test_display_amounts_without_attribution_are_review_only(rev, monkeypatch, scope, mode):
    data = grid()
    data["rows"][0].update(word="table lamp", 广告订单="0", 广告销售额="$0")
    ad_report_facts.apply(data, PERIOD, profile="7")
    row = ad_detail_grid.normalize(data["rows"][0], PROFILE, mode)
    shop_reports.save(rev, scope, [row], period=PERIOD)
    advice = ad_advice.build(rev, scope, 30)
    assert not advice["items"] and "归因" in advice["note"]
    snap = shop_reports.snapshot(rev, scope)
    assert snap["attribution_window"] is None and "归因" in snap["note"]
    assert snap["rows"][0]["ads_cost"] == 7 and snap["rows"][0]["ads_orders"] == 0
    monkeypatch.setattr(ad_advice.lingxing_ai, "_review_generate", lambda *_: pytest.fail("AI called"))
    with pytest.raises(ServiceError):
        asyncio.run(ad_advice.analyze(rev, scope, 30, advice["fingerprint"]))
    with pytest.raises(ServiceError):
        ad_tasks.create(rev, scope, 30, advice["fingerprint"], ["old"], False, "admin")


def test_previously_created_task_must_match_profile_and_attribution(rev, monkeypatch):
    row = ad_detail_grid.normalize({**RAW, "币种": "CAD"}, PROFILE, False)
    scope = "keywords_7d"
    old = {"id": "old", "report": scope, "status": "pending",
           "candidate": {"row": row, "period": PERIOD, "action": "检查投放", "plan": {}}}
    monkeypatch.setattr(ad_tasks, "tasks", lambda _: {"items": [old]})
    shop_reports.save(rev, scope, [row], period=PERIOD)
    with pytest.raises(ServiceError, match="归因"):
        operation_orders.ticket(rev, "old")
    verified = ad_detail_grid.normalize({**RAW, "币种": "CAD", "归因窗口": "7天", "归因状态": "已结清"},
                                        PROFILE, False)
    old["candidate"]["row"] = verified
    shop_reports.save(rev, scope, [verified], period=PERIOD)
    assert operation_orders.ticket(rev, "old")["row"]["attribution_days"] == 7
    for changed in ({"profile_id": "8"}, {"attribution_days": 14}, {"attribution_settled": False}):
        shop_reports.save(rev, scope, [{**verified, **changed}], period=PERIOD)
        with pytest.raises(ServiceError):
            operation_orders.ticket(rev, "old")


@pytest.mark.parametrize("window,status", [
    ("7天", "归因中"), ("7", "已结清"), ("0天", "已结清"), ("", "已结清"), ("7天", ""), ("14天", "已结清"),
])
def test_mixed_or_missing_attribution_keeps_campaign_reports_read_only(rev, window, status):
    from test_store_amounts import AD
    first = {**AD, "归因窗口": "7天", "归因状态": "已结清"}
    other = {**AD, "活动编号": "222", "归因窗口": window, "归因状态": status}
    shop_reports.save(rev, "campaign_7d", [first, other], period=PERIOD)
    snap = shop_reports.snapshot(rev, "campaign_7d")
    assert snap["attribution_window"] is None
    assert snap["rows"][0]["attribution_days"] == 7
    advice = ad_advice.build(rev, "campaign_7d", 30)
    assert not advice["items"] and "归因" in advice["note"]


@pytest.mark.parametrize("scope", ["products_7d", "queries_7d"])
def test_keyword_plan_checks_attribution_before_requesting_other_sources(rev, monkeypatch, scope):
    from app.services.data_gateway import products
    from app.services.insight import keywords

    profile = {"shop": "样本", "site": "US", "asin": RAW["word"], "msku": RAW["msku"]}
    monkeypatch.setattr(products, "snapshot", lambda: {"rows": [profile]})
    for kind, mode in (("products_7d", "products"), ("queries_7d", "queries")):
        raw = {**RAW, "币种": "CAD", "归因窗口": "7天", "归因状态": "归因中" if kind == scope else "已结清"}
        shop_reports.save(rev, kind, [ad_detail_grid.normalize(raw, PROFILE, mode)], period=PERIOD)
    params = {"local_item": {"revision": rev, "shop": profile["shop"], "msku": profile["msku"]},
              "site": profile["site"], "query": profile["asin"]}
    monkeypatch.setattr(keywords, "_run", lambda *_: pytest.fail("unexpected source access"))
    with pytest.raises(ValueError, match="归因"):
        asyncio.run(keywords.run(Mock(), params))
