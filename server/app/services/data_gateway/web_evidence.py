"""本次浏览器报表的证据。只监听网页自身请求，不发送接口调用或留存凭据。"""
from __future__ import annotations

from urllib.parse import urlsplit

from app.core.errors import ServiceError
from app.services.report_currency import declared
from . import store_grid


HOSTS = {"gw.lingxingerp.com"}


class Report:
    def __init__(self, page, paths):
        self.paths = paths
        self.page = page
        self.invalid = False

    def __enter__(self):
        self.page.on("response", self.observe)
        return self

    def __exit__(self, *_):
        self.page.remove_listener("response", self.observe)

    def observe(self, response):
        try:
            u = urlsplit(response.url)
            if u.path not in self.paths or response.request.method != "POST":
                return
            if (u.scheme != "https" or u.hostname not in HOSTS or u.username is not None
                    or u.port not in (None, 443) or response.status != 200):
                self.invalid = True
                return
            q = response.request.post_data_json
            body = response.json()
            if body["code"] != 1 or not isinstance(q, dict):
                self.invalid = True
                return
            self.accept(u.path, q, body["data"])
        except Exception:
            # Playwright 的异常可能包含地址、请求体和登录信息。
            self.invalid = True

    def mismatch(self):
        raise store_grid.unavailable("网页币种与报表日期、范围或金额无法相互核对", "currency")


GRID = "/bd/productPerformance/asinLists"
EXPORT = "/bd/productPerformance/download"
SETTLEMENT = "/bd/profit/statistics/msku/list"
SUMS = ("volume", "order_items", "amount", "spend", "ad_sales_amount", "predict_gross_profit", "gross_profit")


class Performance(Report):
    def __init__(self, page, start, end, code):
        super().__init__(page, {GRID, EXPORT})
        self.start, self.end, self.code = start, end, code
        self.summary = None
        self.export = None

    def accept(self, path, q, data):
        # 同页初次加载、切币、切时间可能多次请求。只使用最终日表。
        if path == GRID and (q.get("start_date"), q.get("end_date")) != (self.start, self.end):
            return
        scope = tuple(q.get(k) for k in ("start_date", "end_date", "currency_code", "date_view_type",
                                            "date_type", "summary_field", "stat_scope"))
        if path == GRID:
            summary = data["total_sum"]
            codes = {declared(row) for row in data["list"]}
            self.summary = (scope, data["total"], declared(summary), codes,
                            {k: summary.get(k) for k in SUMS})
        elif path == EXPORT:
            if self.export:
                self.invalid = True
            self.export = (scope, q.get("total"))

    def verify_grid(self, total):
        if self.invalid or not self.summary:
            self.mismatch()
        scope, count, code, codes, amounts = self.summary
        if (scope != (self.start, self.end, self.code, "day", "purchase", "asin", "HAS_ACTIVITY")
                or count != total or codes != {self.code} or code != self.code):
            self.mismatch()
        return amounts

    def verify(self, total):
        amounts = self.verify_grid(total)
        if not self.export or self.export[0] != self.summary[0] or self.export[1] != total:
            self.mismatch()
        return amounts


class Settlement(Report):
    """以报表返回的逐行代码绑定每一页，避免用账户币种替代报表返回值。"""

    def __init__(self, page):
        super().__init__(page, {SETTLEMENT})
        self.pages = {}
        self.observed = False
        self.stores = {}
        self.store_fees = set()

    def accept(self, path, q, data):
        self.observed = True
        keys = ("sid", "currency", "currency_code", "storeName", "msku", "asin", "currencyCode", "totalSalesAmount", "totalAdsCost",
                "grossProfit", "totalSalesQuantity")
        records = []
        for r in data["records"]:
            record = {key: r.get(key) for key in keys}
            record["no_product"] = all(k in r and r[k] in (None, "") for k in ("msku", "asin"))
            record["summary"] = any(r.get(k) for k in ("isTotal", "isSummary", "isSubtotal", "isSum"))
            records.append(record)
        key = (q["startDate"], q["endDate"], data["current"])
        entry = (data["total"], data["size"], records)
        if key in self.pages and self.pages[key] != entry:
            self.invalid = True
        self.pages[key] = entry

    def bind(self, rows, window, number, total, size):
        from . import store_fields as f
        if not self.observed and not self.invalid:
            return
        entry = self.pages.pop((*window, number), None)
        if self.invalid or not entry or entry[:2] != (total, size) or len(rows) != len(entry[2]):
            self.mismatch()
        for row, raw in zip(rows, entry[2]):
            # 领星结算利润的广告费分摊允许 MSKU 和 ASIN 同时为空。只认原始
            # /msku/list 分页 records 的明细，不能把店铺小计或字段缺失当作费用。
            name = f.clean(raw["storeName"] or "")
            sid = str(raw["sid"])
            ids = self.stores.setdefault(name, set())
            ids.add(sid)
            is_total = any(f.clean(raw[k] or "") in ("汇总", "小计", "合计", "总计", "Subtotal", "Total")
                           for k in ("storeName", "msku", "asin"))
            if raw["summary"] or is_total or (name in self.store_fees and len(ids) != 1):
                self.mismatch()
            for label, key in (("MSKU", "msku"), ("店铺", "storeName"), ("ASIN", "asin")):
                if (raw["no_product"] and key in ("msku", "asin")
                        and f.clean(row.get(label) or "") in ("-", "--", "—")):
                    row[label] = ""
                if f.clean(row.get(label) or "") != f.clean(raw[key] or ""):
                    self.mismatch()
            for label, key in (("销售额", "totalSalesAmount"), ("广告费", "totalAdsCost"),
                               ("结算毛利润", "grossProfit"), ("销量", "totalSalesQuantity")):
                kind = "units" if label == "销量" else "sales"
                seen = f.numeric(row.get(label, ""), kind)
                value = f.numeric(raw[key], kind)
                if (value is None or seen is None or
                        abs(seen - value) > (0 if label == "销量" else .00500001)):
                    self.mismatch()
            try:
                code = declared(raw)
                if raw["no_product"]:
                    if (not code or not name
                            or not sid.isascii() or not sid.isdigit() or not 0 < int(sid) < 10**24
                            or len(ids) != 1 or name in self.store_fees
                            or f.numeric(raw["totalSalesAmount"], "sales") != 0
                            or f.numeric(raw["totalSalesQuantity"], "units") != 0
                            or not f.numeric(raw["totalAdsCost"], "ads_cost")
                            or not f.numeric(row["广告费"], "ads_cost")):
                        self.mismatch()
                    self.store_fees.add(name)
                    row["_unassigned_ads_fee"] = True
                if code:
                    if any(not f.currency_matches(raw[k], code)
                           for k in ("totalSalesAmount", "totalAdsCost", "grossProfit")):
                        self.mismatch()
                    if f.currency_for("settlement", row) not in ("", code):
                        raise ValueError
                    row["currency_code"] = code
                    row["_currency_source"] = "settlement_record"
                    f.currency_for("settlement", row)
            except (ValueError, ServiceError):
                self.mismatch()
