"""领星统计 → 产品表现。只读已登录的 ASIN 日表，不请求 OpenAPI。"""

from __future__ import annotations

from datetime import date
import re
import time
from urllib.parse import urlsplit

from . import report_file, site_browser, store_fields, store_grid

URL = store_grid.ORIGIN + "/erp/productExpressionNew"
SELLING = "所选时间内有销量、广告、表现数据的商品"
METRICS = {
    "销量": "volume",
    "订单量": "order_items",
    "销售额": "amount",
    "净销售额": "net_amount",
    "B2B销售额": "b2b_amount",
    "促销销量": "promotion_volume",
    "促销订单量": "promotion_orders",
    "促销销售额": "promotion_amount",
    "促销折扣": "promotion_discount",
    "Sessions-Total": "sessions_total",
    "PV-Total": "page_views_total",
    "展示": "impressions",
    "点击": "clicks",
    "广告花费": "spend",
    "广告销售额": "ad_sales_amount",
    "广告订单量": "ad_order_quantity",
    "订单毛利润": "predict_gross_profit",
    "结算毛利润": "gross_profit",
    "退款量": "return_count",
    "退货量": "return_goods_count",
    "评分": "avg_star",
    "评论数": "reviews_count",
    "大类排名": "cate_rank",
    "FBA可售": "afn_fulfillable_quantity",
    "FBA库存可售天数": "available_days",
}
METRICS.update({"SP广告费": "ads_sp_cost", "SD广告费": "ads_sd_cost", "SB广告费": "shared_ads_sb_cost"})
FIELDS = ["ASIN", "店铺", "国家", "父ASIN", "品名", "Buybox赢得率", *METRICS]
EXTRA = ("促销销量", "促销订单量")
CENTER = "/erp/muser-v3/downloadCenter"
DIALOG = ".el-dialog__wrapper.output-dialog:visible"
ROWS = ".vxe-table--main-wrapper tr.vxe-body--row:visible"
SCOPE = ".ak-search-wrapper .stat-scope-filter:visible"
CURRENCY = ".ak-search-wrapper > .el-select.el-select--fit-content:visible"
DAILY = ".ak-operate-wrapper label.el-checkbox:visible"
RANGE = ".el-date-range-picker:visible"


def unavailable(msg):
    return store_grid.unavailable("领星产品表现" + msg, "performance")


def guard(page, check, path="/erp/productExpressionNew"):
    check()
    if (
        page.is_closed()
        or urlsplit(page.url).path.rstrip("/") != path
        or not site_browser._url_allowed("lingxing", page.url)
        or page.locator('input[type=password]:visible,iframe[src*="captcha" i]:visible').count()
    ):
        raise unavailable("已跳转或出现验证，请在领星检查登录状态")


def ready(page, check):
    until = time.monotonic() + 45
    while time.monotonic() < until:
        guard(page, check)
        page.wait_for_timeout(430)
        if store_grid.dismiss_guide(page):
            continue
        if (
            store_grid.paging(page)
            and store_grid.period(page)
            and not page.locator(".el-loading-mask:visible,.vxe-loading.is--visible:visible").count()
        ):
            return store_grid.paging(page)
    raise unavailable("未显示有效的分页和日期")


def select(page, control, option):
    # ERP 把当前值渲染在输入框上方，选择标签中心并核实实际命中的控件。
    point = control.evaluate("""e=>{
        const rect=e.getBoundingClientRect(),x=rect.left+20,y=rect.top+rect.height/2;
        const top=document.elementFromPoint(x,y);
        return top && (e.contains(top) || top.matches('.fake-select-label')) ? [x,y]:null
    }""")
    if not point:
        raise unavailable("筛选器被遮挡")
    page.mouse.click(*point)
    page.locator(".el-select-dropdown__item:visible").filter(
        has_text=re.compile(r"^\s*" + re.escape(option) + r"\s*$")
    ).click()


def pick_date(page, day, check):
    picker = page.locator(RANGE)
    for _ in range(36):
        guard(page, check)
        panels = picker.locator(".el-date-range-picker__content:visible")
        months = panels.evaluate_all(
            r"""els=>els.map(e=>e.querySelector('.el-date-range-picker__header')?.innerText.trim())"""
        )
        visible = []
        for value in months:
            match = re.fullmatch(r"(\d{4})\s*年\s*(\d{1,2})\s*月", value or "")
            if not match:
                raise unavailable("的日历月份无法识别")
            visible.append(tuple(map(int, match.groups())))
        if len(visible) != 2:
            raise unavailable("未出现双月日历")
        goal = (day.year, day.month)
        if goal in visible:
            panels.nth(visible.index(goal)).locator("td.available:not(.disabled):visible").filter(
                has_text=re.compile(r"^\s*" + str(day.day) + r"\s*$")
            ).click()
            page.wait_for_timeout(350)
            return
        side = 0 if goal < visible[1] else 1
        arrow = "left" if goal < visible[side] else "right"
        panels.nth(side).locator(f"button.arrow-{arrow}.lx_arrow_down_rev:enabled").click()
        page.wait_for_timeout(220)
    raise unavailable("未能定位所选月份")


def filters(page, start, end, currency, check):
    page.goto(URL, wait_until="commit", timeout=45000)
    page.locator(store_grid.PAGER).first.wait_for(timeout=48000)
    page.set_default_timeout(11500)
    ready(page, check)
    page.wait_for_timeout(1800)
    store_grid.dismiss_guide(page)
    alert = page.locator(".el-dialog__wrapper.store-auth-alert-dialog:visible").filter(
        has=page.locator(".el-dialog__title", has_text="店铺授权异常提醒")
    )
    if alert.count() == 1:
        alert.locator("button.el-dialog__headerbtn:visible").click()
        alert.wait_for(state="hidden")
    if not site_browser.logged_in(page, "lingxing"):
        raise unavailable("尚未确认登录")
    for selector, value in [(CURRENCY, currency), (SCOPE, SELLING)]:
        control = page.locator(selector)
        if control.locator("input.el-input__inner").first.input_value() != value:
            guard(page, check)
            select(page, control, value)
            page.wait_for_timeout(950)
            ready(page, check)
    if store_grid.period(page) != (start, end):
        page.locator(".el-range-input:visible").first.click()
        page.locator(RANGE).first.wait_for()
        pick_date(page, date.fromisoformat(start), check)
        pick_date(page, date.fromisoformat(end), check)
        page.wait_for_timeout(1200)
        ready(page, check)
    daily = page.locator(DAILY).filter(has_text="按天显示")
    if not daily.locator("input").is_checked():
        guard(page, check)
        daily.click()
        page.wait_for_timeout(1300)
    first, total, size = ready(page, check)
    if first != 1 or not 0 < total <= store_grid.MAX_ROWS:
        raise unavailable("没有可校验的首屏记录或记录过多")
    return ready(page, check)


def verify(page, dates, currency, check):
    guard(page, check)
    if (
        store_grid.period(page) != dates
        or not page.locator(DAILY).filter(has_text="按天显示").locator("input").is_checked()
        or page.locator(CURRENCY).locator("input.el-input__inner").first.input_value() != currency
        or page.locator(SCOPE).locator("input.el-input__inner").first.input_value() != SELLING
        or not page.locator(".ak-search-wrapper .el-select:visible").filter(has_text="全部店铺").count()
        or page.locator(".el-tabs__item.is-active:visible").filter(has_text=re.compile(r"^\s*ASIN\s*$")).count() != 1
        or page.locator(".ak-operate-wrapper .el-select:visible").filter(has_text="店铺汇总").count() != 1
    ):
        raise unavailable("的日期、店铺或统计维度不符")


def normalize(row, start, end):
    asin = store_fields.text_value(row.get("ASIN") or "", "asin")
    day = row.get("日期")
    shop = store_fields.text_value(row.get("店铺") or "", "shop")
    if (
        not asin
        or not shop
        or not isinstance(day, str)
        or not start <= day <= end
        or store_fields.text_value(day, "start") != day
    ):
        raise unavailable("存在无法核对的 ASIN、日期或店铺")
    name, _, country = shop.rpartition("-")
    if not name or not re.fullmatch("[A-Z]{2}", country):
        raise unavailable("无法识别店铺所属站点")
    out = {
        "asin": asin,
        "day": day,
        "shop": shop,
        "country": country,
        "item_name": store_fields.text_value(row.get("品名") or "", "name") or "",
        "parent_asin": store_fields.text_value(row.get("父ASIN") or "", "asin") or "",
    }
    for label, key in METRICS.items():
        value = row.get(label)
        if value in (None, "", "-", "--"):
            if label in ("销售额", "订单量", "销量"):
                raise unavailable("的关键数值缺失")
            continue
        if key == "cate_rank":
            match = re.search(r"[：:]\s*#?([\d,]+)", str(value))
            if not match:
                continue
            value = match[1]
        v = store_fields.numeric(value, key)
        if v is None:
            raise unavailable("的" + label + "格式无法识别")
        out[key] = v
    pct = store_fields.numeric(row.get("Buybox赢得率", ""), "margin")
    if pct is not None and 0 <= pct <= 1:
        out["buy_box_percentage"] = pct
    return out


def parse(data, start, end, total, sums):
    if not data or len(data) > report_file.MAX_BYTES:
        raise unavailable("文件为空或超过 8 MB，请缩小日期范围")
    rows = {}
    for n, record in enumerate(report_file._rows(data, "xlsx")):
        if n == 0:
            labels = [re.sub(r"\s+", "", str(x)).replace("FBA-可售", "FBA可售") for x in record]
            if any(labels.count(key) != 1 for key in ["日期", *FIELDS] if key not in EXTRA):
                raise unavailable("日表字段不完整，请核对导出模板")
            continue
        if not any(x is not None for x in record):
            continue
        if n > store_grid.MAX_ROWS:
            raise unavailable("超出单次报表大小")
        row = normalize(dict(zip(labels, record)), start, end)
        key = (row["day"], row["shop"], row["asin"])
        if key in rows:
            raise unavailable("出现重复的店铺、日期与 ASIN")
        rows[key] = row
    expected_days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    if len(rows) != total or len({r["day"] for r in rows.values()}) != expected_days:
        raise unavailable("日表日期或行数与页面不符")
    for name in ("销量", "订单量", "销售额"):
        key = METRICS[name]
        expected = store_fields.numeric(sums.get(name, ""), key)
        # 金额逐行四舍五入到分，网页合计使用未舍入的金额。
        tolerance = 0.005 * (total + 1) if key == "amount" else 0
        if expected is None or abs(sum(r[key] for r in rows.values()) - expected) > tolerance:
            raise unavailable(name + "合计与页面不符")
    return list(rows.values())


def footer(page):
    return page.evaluate(r"""()=>{const root=document.querySelector(".vxe-table--main-wrapper");
    const labels=[...root.querySelectorAll("th")].map(e=>e.innerText.replace(/\s+/g,""));
    const cells=[...root.querySelectorAll(".vxe-table--footer tr:first-child td")];
    return Object.fromEntries(["销量","订单量","销售额"].map(k=>[k,cells[labels.indexOf(k)]?.innerText.trim()||""]))}""")


def center(page, check, *, initial=False):
    if initial:
        page.goto(store_grid.ORIGIN + CENTER, wait_until="commit", timeout=45000)
    else:
        page.locator(".lx_tab_download:visible").click()
    page.wait_for_url(store_grid.ORIGIN + CENTER + "**", timeout=35000)
    page.locator(ROWS + ",.vxe-table--empty-content:visible").first.wait_for(timeout=38000)
    page.wait_for_timeout(1250)
    guard(page, check, CENTER)
    if not site_browser.logged_in(page, "lingxing"):
        raise unavailable("下载中心未确认登录")


def last_id(page):
    ids = page.locator(ROWS).evaluate_all("rs=>rs.map(r=>r.cells[0].innerText.trim())")
    if not all(re.fullmatch(r"\d{10,24}", i) for i in ids):
        raise unavailable("下载中心的编号无法核对")
    if not ids and not page.locator(".vxe-table--empty-content:visible").count():
        raise unavailable("未能核对下载中心的历史记录")
    return max(map(int, ids), default=0)


def request_export(page, start, end, currency, check):
    page.locator(".ak-operate-wrapper .lx_table_download:visible").click()
    box = page.locator(DIALOG)
    daily = box.locator(".export-view-type label:visible").filter(has_text=re.compile("^日$"))
    daily.click()
    for name in FIELDS:
        opt = box.locator("label.el-checkbox:visible").filter(has_text=re.compile(r"^\s*" + re.escape(name) + r"\s*$"))
        if name in EXTRA and not opt.count():
            continue
        if "is-checked" not in opt.get_attribute("class"):
            opt.click()
    guard(page, check)
    values = box.locator(".el-select:visible input.el-input__inner").evaluate_all("es=>es.map(e=>e.value)")
    dates = box.locator(".el-range-input:visible").evaluate_all("es=>es.map(e=>e.value)")
    labels = box.locator("label.el-checkbox.is-checked:visible").all_inner_texts()
    if (
        dates != [start, end]
        or currency not in values
        or "ASIN" not in values
        or not box.locator(".export-view-type .is-active:visible").filter(has_text="日").count()
        or not box.locator(".el-select:visible").filter(has_text="全部店铺").count()
        or not box.locator(".el-select:visible").filter(has_text="全部广告").count()
        or not (set(FIELDS) - set(EXTRA)).issubset({x.strip() for x in labels})
    ):
        raise unavailable("导出设置与经营分析不符")
    box.locator(".el-dialog__footer button.el-button--primary:visible").filter(has_text="导出").click()
    box.wait_for(state="hidden", timeout=20000)


def download(page, old, start, end, check):
    # 列表里总表和日表同名。只读取本次提交后新出现、日期和维度完全一致的唯一任务。
    span = start + "~" + end
    name = "产品表现ASIN（" + span + "，全部广告）"
    until = time.monotonic() + 95
    while time.monotonic() < until:
        guard(page, check, CENTER)
        matches = page.locator(ROWS).evaluate_all(
            """(rs,[name,span])=>rs.filter(r=>
            r.cells.length===9 && r.cells[1].innerText.trim()===name &&
            r.cells[2].innerText.trim()===span).map(r=>[r.cells[0].innerText.trim(),r.cells[6].innerText.trim()])""",
            [name, span],
        )
        new = [(i, v) for i, v in matches if i.isdigit() and int(i) > old]
        if len(new) > 1:
            raise unavailable("存在多个同名新报表，无法确认下载对象")
        if new:
            ident, state = new[0]
            if state == "已完成":
                row = page.locator(ROWS).filter(
                    has=page.locator("td:first-child", has_text=re.compile("^" + ident + "$"))
                )
                with page.expect_download(timeout=30000) as event:
                    row.locator("button:visible").filter(has_text="下载").click()
                file = event.value
                if not site_browser.performance_file(file.url):
                    file.cancel()
                    raise unavailable("下载地址异常")
                path = file.path()
                guard(page, check, CENTER)
                if path.stat().st_size > report_file.MAX_BYTES:
                    raise unavailable("超过 8 MB，请缩小范围")
                return path.read_bytes()
            if "失败" in state:
                raise unavailable("导出失败")
        page.wait_for_timeout(3000)
        guard(page, check, CENTER)
        page.locator(".lx_table_refresh:visible").click()
        page.wait_for_timeout(1200)
    raise unavailable("导出超时")


def read_pages(page, start, end, currency, check, progress):
    center(page, check, initial=True)
    old = last_id(page)
    progress(1, 3)
    _, total, _ = filters(page, start, end, currency, check)
    verify(page, (start, end), currency, check)
    sums = footer(page)
    request_export(page, start, end, currency, check)
    center(page, check)
    progress(2, 3)
    data = download(page, old, start, end, check)
    return parse(data, start, end, total, sums)
