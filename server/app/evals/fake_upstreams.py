"""评测用的假上游：Sorftime MCP + 领星 OpenAPI。数据固定，结果才可比。

只实现评测题会用到的接口。故意埋了几处"答案"，题目据此判分：
  * SKU ``UMB-RED`` 在英国站只够卖 4 天（断货），``UMB-OLD`` 冗余；
  * ASIN ``B0EVALLOSS`` 亏损，毛利率 -12%；
  * 搜索词 ``broken umbrella`` 30 次点击 0 单（该否）；
  * 关键词 umbrella 月搜索 123456。
"""
from __future__ import annotations

import json
import threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

STORES = [{"sid": 101, "name": "评测-UK", "marketplace": "英国", "country": "英国", "region": "EU", "seller_id": "S1", "status": 1, "has_ads_setting": 1},
          {"sid": 102, "name": "评测-DE", "marketplace": "德国", "country": "德国", "region": "EU", "seller_id": "S1", "status": 1, "has_ads_setting": 1}]

STOCK = {
    "101": [("UMB-RED", "B0EVALRED0", "红色折叠伞", 40, 4, 10.0), ("UMB-BLU", "B0EVALBLU0", "蓝色折叠伞", 900, 60, 15.0),
            ("UMB-OLD", "B0EVALLOSS", "老款长柄伞", 3000, 600, 5.0)],
    "102": [("UMB-RED", "B0EVALRED0", "红色折叠伞", 500, 50, 10.0)],
}
ASINS = [("B0EVALRED0", "红色折叠伞", 1200.0, 60, 200.0, 360.0), ("B0EVALBLU0", "蓝色折叠伞", 2400.0, 110, 300.0, 700.0),
         ("B0EVALLOSS", "老款长柄伞", 500.0, 20, 180.0, -60.0)]


def _lingxing(path: str, body: dict[str, Any]) -> Any:
    sid = str(body.get("sid") or (body.get("sids") or [""])[0] if not isinstance(body.get("sids"), str) else body.get("sids"))
    if path.endswith("/access-token") or path.endswith("/refresh"):
        return {"code": "200", "data": {"access_token": "T", "refresh_token": "R", "expires_in": 7199}}
    if path == "/erp/sc/data/seller/lists":
        return {"code": 0, "data": STORES}
    off = int(body.get("offset") or 0)
    rows: list[dict[str, Any]] = []
    if path.endswith("/fbaStock/fbaList"):
        for s in sid.split(","):
            rows += [{"msku": m, "asin": a, "product_name": n, "afn_fulfillable_quantity": q, "afn_inbound_shipped_quantity": 0,
                      "historical_days_of_supply": d, "sid": int(s), "total_fulfillable_quantity": q, "sell_through": v / 10,
                      "estimated_excess_quantity": 2500 if m == "UMB-OLD" else 0} for m, a, n, q, d, v in STOCK.get(s, [])]
    elif path.endswith("/asin/list"):
        rows = [{"asin": a, "storeName": "评测-UK", "sid": 101, "totalSalesAmount": s, "totalAdsCost": ad, "grossProfit": p,
                 "grossRate": round(p / s, 4), "currencyCode": "GBP", "itemName": n, "localName": n, "currency": "GBP"}
                for a, n, s, _, ad, p in ASINS if "101" in (sid + "," + str(body.get("sids") or "")) or not sid]
        return {"code": 0, "data": {"records": rows if off == 0 else [], "total": len(rows)}}
    elif path.endswith("/productPerformance/openApi/asinList"):
        rows = [{"asins": [{"asin": a}], "parent_asins": [{"parent_asin": a}], "item_name": n, "small_image_url": "",
                 "amount": str(round(s / 7, 2)), "net_amount": str(round(s / 7, 2)), "order_items": o // 7 or 1, "volume": o // 7 or 1,
                 "sessions_total": o, "page_views_total": o * 2, "spend": str(round(ad / 7, 2)),
                 "ad_sales_amount": str(round(s / 14, 2)), "predict_gross_profit": str(round(p / 7, 2)),
                 "gross_profit": str(round(p / 7, 2)), "clicks": o * 2, "impressions": o * 200, "return_count": 0,
                 "currency_code": "CNY"} for a, n, s, o, ad, p in ASINS]
        return {"code": 0, "data": {"list": rows if off == 0 else [], "total": len(rows)}}
    elif path.endswith("/spCampaigns"):
        rows = [{"campaign_id": f"C{sid}", "name": "雨伞-自动", "state": "enabled", "daily_budget": 20, "targeting_type": "auto",
                 "serving_status": "CAMPAIGN_STATUS_ENABLED"}]
    elif path.endswith("/spCampaignReports"):
        rows = [{"campaign_id": f"C{sid}", "cost": 18.0, "sales": 40.0, "orders": 2, "clicks": 45, "impressions": 4000}]
    elif path.endswith("/queryWordReports"):
        rows = [{"query": "broken umbrella", "target_text": "umbrella", "match_type": "BROAD", "impressions": 900, "clicks": 30,
                 "cost": 15.0, "orders": 0, "sales": 0, "campaign_id": f"C{sid}", "ad_group_id": "G1"},
                {"query": "red umbrella", "target_text": "umbrella", "match_type": "BROAD", "impressions": 500, "clicks": 10,
                 "cost": 5.0, "orders": 4, "sales": 80.0, "campaign_id": f"C{sid}", "ad_group_id": "G1"}]
    return {"code": 0, "data": rows if off == 0 else [], "total": len(rows)}


def _sorftime(name: str, a: dict[str, Any]) -> Any:
    doc = {"currency": "USD"}
    asin = str(a.get("asin") or "B0EVALRED0")
    prod = {"asin": asin, "title": "Compact Travel Umbrella", "brand": "EvalBrand", "price": 19.99, "rating": 4.4,
            "review_count": 2300, "monthly_sales": 4200, "est_sales": 4200, "category_rank": 12, "node_id": "n1",
            "photo": "", "main_image": "", "star_rating": "4.4", "monthly_sales_volume": "4200", "sub_category": "#12 in Umbrellas", "bullet_points": ["Windproof", "Auto open"], "launch_date": "2024-03-01"}
    if name.startswith("keyword_detail"):
        return {"doc": doc, "data": {"keyword": a.get("keyword", "umbrella"), "monthly_search_volume": 123456, "cpc": 1.41,
                                     "weekly_rank": 191, "season": "Sep-Nov", "top3_click_share": 0.31,
                                     "share_click_rate": "31", "rank_change_of_weekly": "12", "peak_season": "9月"}}
    if name == "keyword_trend":
        arr: list[str] = []
        for y in (2025, 2026):
            for mo in range(1, 12 if y == 2026 else 13):
                arr += [f"{y}{mo:02d}", str(90000 + mo * 2000 + (8000 if y == 2026 else 0))]
        return {"doc": doc, "data": {"keyword": a.get("keyword", "umbrella"), "search_volume_trend": arr}}
    if name in ("keyword_extends", "product_traffic_terms"):
        return {"doc": doc, "data": [
            {"keyword": k, "monthly_search_volume": v, "recommended_cpc_bid": str(c), "cpc": c, "search_volume_growth_rate_3m": g3,
             "search_volume_growth_rate_6m": g3 * 2, "search_volume_growth_rate_12m": g12, "theoretical_acos_90d": ac,
             "share_click_rate": t3, "share_conversion_rate": t3 - 4, "seasonality": "Peak season: 9月"}
            for k, v, c, g3, g12, ac, t3 in (("travel umbrella", 60000, 1.2, 6.1, -31.0, 38.2, 33.0), ("windproof umbrella", 40000, 1.4, 22.5, 18.2, 24.6, 19.4),
                                             ("red umbrella", 9000, 0.9, -8.0, -20.0, 51.0, 28.0), ("umbrella for backpack", 7400, 0.8, 64.0, 41.5, 16.3, 14.8))]}
    if name in ("keyword_search_results", "product_search", "category_report"):
        kw = str(a.get("keyword") or a.get("query") or "umbrella")
        easy = "backpack" in kw or "windproof" in kw
        return {"doc": doc, "data": [{**prod, "asin": f"B0COMP{i:04d}", "title": f"{kw.title()} {['Pro', 'Mini', 'Lite', 'Max'][i % 4]} Compact Auto Open",
                                      "monthly_sales": 5000 - i * 300, "monthly_sales_volume": 5000 - i * 300, "price": 15.0 + i, "rating": 4.1,
                                      "rating_count": (18 + i * 9 if easy and i % 3 == 0 else 900 + i * 350), "monthly_sales_volume_share_in_top100": f"{6.2 - i * 0.4:.2f}%"}
                                     for i in range(10)]}
    if name.startswith("category_search"):
        return {"doc": doc, "data": [{"node_id": "n1", "category_name": "Umbrellas", "monthly_sales": 300000}]}
    if name == "product_reviews":
        return {"doc": doc, "data": [{"rating": 1, "title": "Broke", "content": "Handle broke after two days"},
                                     {"rating": 2, "title": "Leaks", "content": "Water leaks through the seams"},
                                     {"rating": 5, "title": "Great", "content": "Love it"}]}
    if name == "product_trend":
        return {"doc": doc, "data": [{"date": str(date.today() - timedelta(days=30 * i)), "sales": 4000 + i * 50} for i in range(6)]}
    if name == "product_variations":
        return {"doc": doc, "data": []}
    return {"doc": doc, "data": prod}


TOOL_NAMES = ("keyword_detail", "keyword_trend", "keyword_extends", "keyword_search_results", "category_search_from_product_name",
              "category_report", "product_search", "product_detail", "product_trend", "product_traffic_terms", "product_reviews",
              "product_variations")


class _H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a: Any) -> None:
        pass

    def _send(self, raw: bytes, ctype: str = "application/json") -> None:
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _go(self) -> None:
        path = self.path.split("?", 1)[0]
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if "jsonrpc" in body:
            m = body.get("method")
            if m == "tools/call":
                p = body.get("params") or {}
                res: Any = {"content": [{"type": "text", "text": json.dumps(_sorftime(str(p.get("name")), p.get("arguments") or {}),
                                                                             ensure_ascii=False)}]}
            elif m == "tools/list":
                res = {"tools": [{"name": n, "description": f"Sorftime {n}", "inputSchema": {
                    "type": "object", "properties": {"keyword": {"type": "string"}, "asin": {"type": "string"},
                                                     "amz_site": {"type": "string"}, "keyword_support_site": {"type": "string"}}}}
                    for n in TOOL_NAMES]}
            else:
                res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "1"}}
            self._send(("event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": body.get("id"), "result": res},
                                                              ensure_ascii=False) + "\n\n").encode(), "text/event-stream")
            return
        self._send(json.dumps(_lingxing(path, body), ensure_ascii=False).encode())

    do_GET = do_POST = _go


def serve(port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    srv = ThreadingHTTPServer(("127.0.0.1", port), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"
