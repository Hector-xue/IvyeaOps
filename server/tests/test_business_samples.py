"""合成网页仓经 HTTP MCP 的金额、库存、授权和四类广告明细回归。无模型或供应商访问。"""
import asyncio

from test_ad_detail_integrity import PERIOD, PROFILE, grid
from test_business_mcp import call, client, ledger as ledger, rpc
from test_store_amounts import AD, ASIN, SETTLED

from app.core.config import settings
from app.services import warehouse
from app.services.data_gateway import ad_detail_grid, ad_report_facts, member, shop_reports
from app.services.shared_layer import business


def authorize(monkeypatch):
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    return member.connect_browser(shop_reports.LX, "fixture", actor="admin", cap=None, on_demand=False, previous="")


def test_web_boards_over_http_mcp(ledger, monkeypatch):
    rev = authorize(monkeypatch)
    stock = {"仓库": "测试仓", "ASIN": ASIN, "MSKU": "Z", "FBA可售": 100, "在途": 20,
             "可售天数": 20, "271-330天库龄": 2, "331-365天库龄": 4}
    shop_reports.save(rev, "fba", [stock])
    settlement = {**SETTLED, "退款量": 2, "退货量": 1, "收入退款额": -15}
    shop_reports.save(rev, "settlement", [settlement], period=PERIOD)
    shop_reports.save(rev, "campaign_7d", [AD], period=PERIOD)

    async def run():
        async with client() as c:
            with business.console_access(False):
                key = business.handle()
                names = {t["name"] for t in (await rpc(c, key, "tools/list"))["tools"]}
                assert {"store_inventory", "store_profit", "lingxing_dashboard"} <= names
                args = {"source": "web", "target_days": 60, "warn_days": 25}
                inventory = (await call(c, key, "store_inventory", args))["result"]
                assert inventory["source"] == "web" and inventory["basis"] == "fba"
                item, = inventory["rows"]
                assert item["daily_sales_basis"] == "inventory_estimate"
                assert (item["daily_sales"], item["cover_days"], item["restock"]) == (100 / 20, 120 / 5, 60 * 5 - 120)
                assert item["status"] == "low" and item["age_181_365"] == 6 and item["reserved"] is None
                changed = (await call(c, key, "store_inventory", {**args, "target_days": 24}))["result"]
                assert changed["rows"][0]["restock"] == 0
                await call(c, key, "store_inventory", {**args, "sids": "41"}, error=True)

                query = {"source": "web", "days": 7}
                profit = (await call(c, key, "store_profit", query))["result"]
                assert (profit["source"], profit["basis"], profit["window"]) == ("web", "settlement", " 至 ".join(PERIOD))
                row, = profit["rows"]
                assert (row["asin"], row["currency"], row["sales"], row["profit"]) == (ASIN, "USD", 200, 20)
                assert (row["ads_cost"], row["margin"], row["tacos"]) == (20, 20 / 200, 20 / 200)
                assert (row["refunds"], row["returns"], row["refund"]) == (2, 1, -15)
                short = (await call(c, key, "store_profit", {"source": "web", "days": 1}))["result"]
                assert short["window"] == profit["window"] and short["quality"] == "partial"

                ads = (await call(c, key, "lingxing_dashboard", query))["result"]
                assert ads["source"] == "web" and ads["basis"] == "campaign_7d" and ads["attribution_window"] is None
                assert ads["metric_quality"] == "unverified_attribution" and "归因" in ads["note"]
                total = ads["totals"]
                assert (total["spend"], total["sales"], total["acos"], total["roas"]) == (20, 80, 20 / 80, 80 / 20)
                assert (total["cpc"], total["ctr"], total["cvr"]) == (20 / 25, 25 / 1000, 5 / 25)
            await rpc(c, key, "tools/list", status=401)

    asyncio.run(run())


def test_web_ad_details_match_api_over_http_mcp(ledger, monkeypatch):
    rev = authorize(monkeypatch)
    modes = {"keywords_7d": False, "targets_7d": "targets", "products_7d": "products",
             "queries_7d": "queries", "terms_7d": True}
    for kind, mode in modes.items():
        # 四个明细保留同次响应的 CAD。另用搜索词汇总验证请求缺证时不猜币种。
        data = grid(same_draw=kind != "terms_7d")
        ad_report_facts.apply(data, PERIOD, profile="7")
        row = ad_detail_grid.normalize(data["rows"][0], PROFILE, mode)
        shop_reports.save(rev, kind, [row], period=PERIOD)

    async def run():
        async with client() as c:
            with business.console_access(False):
                key = business.handle()
                names = {t["name"] for t in (await rpc(c, key, "tools/list"))["tools"]}
                assert {"data_sources_local_products", "data_sources_local_report"} <= names
                products = (await call(c, key, "data_sources_local_products", {}))["result"]
                discovered = products["account"]["rev"]
                assert discovered == rev
                reports = {}
                for kind in modes:
                    args = {"kind": kind, "revision": discovered}
                    report = (await call(c, key, "data_sources_local_report", args))["result"]
                    reports[kind] = report
                    assert report["period"] == PERIOD and report["total"] == 1 and report["skipped"] == 0
                    assert report["attribution_window"] is None and "归因" in report["note"]
                    row, = report["rows"]
                    assert (row["ads_cost"], row["ads_sales"], row["conversion"]) == (7, 20, 1 / 20)
                    if kind == "terms_7d":
                        assert not {"currency", "acos", "cpc", "roas"} & row.keys()
                    else:
                        assert row["currency"] == "CAD" and row["currency_source"] == "ad_detail_display"
                        assert (row["acos"], row["cpc"], row["roas"]) == (7 / 20, 7 / 20, round(20 / 7, 6))
                        assert not {"bid", "suggested"} & row.keys()
            c.cookies.set(settings.session_cookie_name, ledger[0])
            for kind, report in reports.items():
                api = await c.get(f"/api/data-sources/lingxing-reports/{kind}", params={"revision": rev})
                assert api.status_code == 200 and api.json() == report
            # 在同一登录用户下切换网页账号，旧版本凭据不能读回旧分区的报表。
            replacement = member.connect_browser(shop_reports.LX, "replacement", actor="admin", cap=None,
                                                 on_demand=False, previous=rev)
            assert replacement != rev
            with business.console_access(False):
                key = business.handle()
                stale = {"kind": "keywords_7d", "revision": discovered}
                denied = await call(c, key, "data_sources_local_report", stale, error=True)
                assert denied["status_code"] == 409 and "result" not in denied

    asyncio.run(run())
