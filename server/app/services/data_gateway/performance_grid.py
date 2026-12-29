"""领星统计 → 产品表现。只读已登录的 ASIN 日表，不请求 OpenAPI。"""

from __future__ import annotations

from datetime import date, datetime
import hashlib
from decimal import Decimal
import re
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from app.core import marketplaces
from app.core.errors import ServiceError
from app.services.bi import values
from . import report_file, site_browser, store_fields, store_grid, web_evidence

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
    if page.is_closed() or not site_browser._url_allowed("lingxing", page.url):
        raise unavailable("已离开领星报表，请核对页面")
    store_grid.check_notice(page)
    if page.locator('input[type=password]:visible,iframe[src*="captcha" i]:visible').count():
        raise ServiceError(409, "领星要求登录或验证，请本人核对")
    if urlsplit(page.url).path.rstrip("/") != path:
        raise unavailable("已跳转，请在领星检查登录状态")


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
    # 登录跳转时没有报表分页，单等分页会把验证提示误判为加载超时。
    challenge = page.locator('input[type=password]:visible,input[autocomplete="one-time-code"]:visible,'
                             'iframe[src*="captcha" i]:visible,[id*="captcha" i]:visible')
    denied = site_browser.lingxing_permission_notices(page)
    page.locator(store_grid.PAGER).or_(challenge).or_(denied).first.wait_for(timeout=48000)
    guard(page, check)
    page.set_default_timeout(11500)
    ready(page, check)
    page.wait_for_timeout(1800)
    store_grid.dismiss_guide(page)
    guard(page, check)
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


def _metric(value, key, currency):
    try:
        if key in values.COUNTS:
            return values.number(store_fields.clean(value), key)
        if currency and not store_fields.currency_matches(value, currency):
            raise ValueError("的金额与报表币种不符")
        v = store_fields.numeric(value, key)
        if v is None:
            raise ValueError(f"的 {key} 格式无法识别")
        return values.number(v, key)
    except ValueError as exc:
        raise unavailable(str(exc)) from None


def normalize(row, start, end, *, currency="", verified_grid=False):
    try:
        declared_currency = values.currency_code(row)
    except ValueError as exc:
        raise unavailable(str(exc)) from None
    if currency and (currency not in values.CURRENCIES or declared_currency not in ("", currency)):
        raise unavailable("币种与导出设置不符")
    currency = currency or declared_currency
    asin = store_fields.text_value(row.get("ASIN") or "", "asin")
    # 仅完整日表可能含店铺级未分配毛利。保留供应商原始横杠，不生成商品编号。
    unallocated = verified_grid and row.get("ASIN") == "-"
    if unallocated:
        if any(row.get(k) not in ("", None, "-") for k in ("父ASIN", "品名", "SKU", "MSKU")):
            raise unavailable("未分配行含有商品标识")
        asin = "-"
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
    declared = str(row.get("国家") or "").strip()
    if declared and marketplaces.lookup(declared, country=declared, code=declared)["code"] != country:
        raise unavailable("的国家与店铺站点无法相互核对")
    out = {
        "asin": asin,
        "day": day,
        "shop": shop,
        "country": country,
        "item_name": store_fields.text_value(row.get("品名") or "", "name") or "",
        "parent_asin": store_fields.text_value(row.get("父ASIN") or "", "asin") or "",
    }
    if currency:
        out["currency"] = currency
    for label, key in METRICS.items():
        value = row.get(label)
        if value is None or store_fields.clean(value) in ("", "-", "--", "—"):
            if label in ("销售额", "订单量", "销量"):
                raise unavailable("的关键数值缺失")
            continue
        if key == "cate_rank":
            match = re.search(r"[：:]\s*#?([\d,]+)", str(value))
            if not match:
                continue
            value = match[1]
        out[key] = _metric(value, key, currency)
    if unallocated:
        profits = ("predict_gross_profit", "gross_profit")
        if (any(out.get(k) is None for k in profits)
                or any(out.get(k) for k in METRICS.values() if k not in profits)):
            raise unavailable("未分配行缺少毛利或含有其他业务数值")
        out.update(unallocated=True, item_name="店铺未分配毛利")
    pct = store_fields.numeric(row.get("Buybox赢得率", ""), "margin")
    if pct is not None and 0 <= pct <= 1:
        out["buy_box_percentage"] = pct
    return out


def parse(data, start, end, total, sums, *, currency="", evidence=None):
    if not data or len(data) > report_file.MAX_BYTES:
        raise unavailable("文件为空或超过 8 MB，请缩小日期范围")
    totals = evidence.verify(total) if evidence else None
    if evidence and (evidence.start, evidence.end, evidence.code) != (start, end, currency):
        raise unavailable("网页与文件范围不同")
    rows = {}
    labels = []

    def check_format(cells):
        # Excel 数字格式的单位可揭示冲突，但符号本身不能证明币种。
        if not currency:
            return
        for name, cell in zip(labels, cells):
            if name not in METRICS or cell.value is None:
                continue
            fmt = store_fields.clean(cell.number_format or "")
            # [$-409] 只声明语言。[$USD-409]、裸符号、引号和转义可声明单位。
            fmt = re.sub(r"\[\$([^\]-]*)(?:-[^\]]*)?\]", r" \1 ", fmt)
            fmt = fmt.replace("\\", "").replace('"', " ")
            for mark in re.findall(r"(?<![A-Za-z])(?:[A-Z]{0,3}[$€£¥₹]|[A-Z]{3}(?![A-Za-z]))", fmt):
                if not store_fields.currency_matches(mark, currency):
                    raise unavailable("日表金额格式与报表币种冲突")

    for n, record in enumerate(report_file._rows(data, "xlsx", check_format)):
        if n == 0:
            labels = [re.sub(r"\s+", "", str(x)).replace("FBA-可售", "FBA可售") for x in record]
            aliases = {"币种代码", "currencycode", "currency_code", "currency"}
            labels = ["币种" if key.casefold() in aliases else key for key in labels]
            if (any(labels.count(key) != 1 for key in ["日期", *FIELDS] if key not in EXTRA)
                    or any(labels.count(key) > 1 for key in (*EXTRA, *values.CURRENCY_KEYS))):
                raise unavailable("日表字段不完整，请核对导出模板")
            continue
        if not any(x is not None for x in record):
            continue
        if n > store_grid.MAX_ROWS:
            raise unavailable("超出单次报表大小")
        raw = dict(zip(labels, record))
        # 浏览器入口总会传筛选币种；独立解析无币种的文件不能给行打币种标签。
        if currency and (totals is None or getattr(evidence, "require_file_currency", False)):
            try:
                if values.currency_code(raw) != currency:
                    raise unavailable("日表未返回所选币种，请核对原件。已保留原快照")
            except ValueError:
                raise unavailable("日表币种冲突") from None
        row = normalize(raw, start, end, currency=currency, verified_grid=totals is not None)
        key = (row["day"], row["shop"], row["asin"])
        if key in rows:
            raise unavailable("出现重复的店铺、日期与 ASIN")
        rows[key] = row
    # “有销量、广告、表现数据”会省略无活动日。每行日期已在 normalize 中核对，
    # 仍须有实际记录，且导出行数、销量、订单量和销售额都能与所选区间对上。
    if not rows or len(rows) != total:
        raise unavailable("日表为空或行数与页面不符")
    def agrees(key, expected):
        nums = [Decimal(str(r[key])) for r in rows.values()]
        tolerance = 0 if key in values.COUNTS else Decimal(".005") * (1 + sum(x != 0 for x in nums))
        return expected is not None and abs(sum(nums) - Decimal(str(expected))) <= tolerance

    for name in ("销量", "订单量", "销售额"):
        key = METRICS[name]
        expected = _metric(sums.get(name, ""), key, currency)
        # 金额逐行四舍五入到分，网页合计使用未舍入的金额。
        if not agrees(key, expected):
            raise unavailable(name + "合计与页面不符")
    if totals is not None:
        # 供应商日表常省略币种列。仅接受同一窗口的日表响应、导出请求和逐项金额互证。
        for key, value in totals.items():
            try:
                expected = values.number(value, key)
            except ValueError:
                raise unavailable(f"网页 {key} 汇总异常") from None
            if any(r.get(key) is None for r in rows.values()):
                if key in ("volume", "order_items", "amount"):
                    raise unavailable("关键数值不完整")
                # 无法与页面总计对账的列不能作为已核对的金额发布。
                for row in rows.values():
                    row.pop(key, None)
                continue
            if not agrees(key, expected):
                raise unavailable(f"日表 {key} 与网页合计不符")
        if any(r.get("unallocated") for r in rows.values()):
            for field in ("predict_gross_profit", "gross_profit"):
                if field not in totals or any(r.get(field) is None for r in rows.values()):
                    raise unavailable("无法核对店铺未分配毛利")
        digest = hashlib.sha256(data).hexdigest()
        for row in rows.values():
            row.update(currency_source="asinLists+download", export_sha256=digest)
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
    challenge = page.locator('input[type=password]:visible,input[autocomplete="one-time-code"]:visible,'
                             'iframe[src*="captcha" i]:visible,[id*="captcha" i]:visible')
    denied = site_browser.lingxing_permission_notices(page)
    try:
        page.locator(ROWS + ",.vxe-table--empty-content:visible").or_(challenge).or_(denied).first.wait_for(timeout=38000)
    except Exception:
        store_grid.check_notice(page)
        raise
    guard(page, check, CENTER)
    # 切回已打开的下载中心时，旧筛选可能已过午夜。生成日与要导出的经营日期是两个范围。
    until = time.monotonic() + 35
    reloaded = False
    while time.monotonic() < until:
        page.wait_for_timeout(500)
        guard(page, check, CENTER)
        window = store_grid.period(page)
        if not window or page.locator(".el-loading-mask:visible,.vxe-loading.is--visible:visible").count():
            continue
        today = datetime.now(ZoneInfo(site_browser.REPORT_ZONE)).date().isoformat()
        if not window[0] <= today <= window[1]:
            if reloaded:
                raise unavailable("下载中心的筛选日期不含今天，请检查生成时间")
            page.reload(wait_until="domcontentloaded", timeout=25000)
            reloaded = True
            continue
        # 初次加载也会短暂出现空表。先等分页和可见行一致，再记下旧编号。
        paging = store_grid.paging(page)
        if paging and paging[0] == 1 and paging[1] and page.locator(ROWS).count():
            break
        if (not paging or not paging[1]) and page.locator(".vxe-table--empty-content:visible").count():
            page.wait_for_timeout(1500)
            guard(page, check, CENTER)
            if (page.locator(".vxe-table--empty-content:visible").count()
                    and not page.locator(".el-loading-mask:visible,.vxe-loading.is--visible:visible").count()):
                break
    else:
        raise unavailable("下载中心的日期或任务列表未就绪")
    if not site_browser.logged_in(page, "lingxing"):
        raise unavailable("下载中心未确认登录")


def last_id(page):
    ids = page.locator(ROWS).evaluate_all("rs=>rs.map(r=>r.cells[0].innerText.trim())")
    if not all(re.fullmatch(r"\d{10,24}", i) for i in ids):
        raise unavailable("下载中心的编号无法核对")
    if not ids and not page.locator(".vxe-table--empty-content:visible").count():
        raise unavailable("未能核对下载中心的历史记录")
    return max(map(int, ids), default=0)


def request_export(page, start, end, currency, check, before_submit=None):
    page.locator(".ak-operate-wrapper .lx_table_download:visible").click()
    box = page.locator(DIALOG)
    daily = box.locator(".export-view-type label:visible").filter(has_text=re.compile("^日$"))
    daily.click()
    for name in [*FIELDS, "币种", "货币", "货币代码"]:
        opt = box.locator("label.el-checkbox:visible").filter(has_text=re.compile(r"^\s*" + re.escape(name) + r"\s*$"))
        if name in (*EXTRA, "币种", "货币", "货币代码") and not opt.count():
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
    guard(page, check)
    if before_submit:
        before_submit()
    box.locator(".el-dialog__footer button.el-button--primary:visible").filter(has_text="导出").click()
    box.wait_for(state="hidden", timeout=20000)


def center_rows(page, start, end, check, wanted=""):
    """分页不完整时禁止推断不存在报表。只保留所选日期与类型的编号和状态。"""
    span = start + "~" + end
    name = "产品表现ASIN（" + span + "，全部广告）"
    seen, matches = set(), []
    count = store_grid.paging(page)
    if not count:
        if not last_id(page):
            return []
        raise unavailable("下载中心分页信息不完整")
    number, total, size = count
    if number != 1 or size < 1 or total > 2000:
        raise unavailable("请缩小下载中心任务范围")
    while True:
        guard(page, check, CENTER)
        rows = page.locator(ROWS).evaluate_all(
            """rs=>rs.map(r=>r.cells.length===9?
            [0,1,2,6].map(n=>r.cells[n].innerText.trim()):[])""")
        if len(rows) != min(size, total - len(seen)):
            raise unavailable("下载中心列表未完整加载")
        for row in rows:
            if len(row) != 4 or not re.fullmatch(r"[0-9]{10,24}", row[0]) or row[0] in seen:
                raise unavailable("下载中心编号异常")
            ident, label, period, status = row
            seen.add(ident)
            if label == name and period == span:
                matches.append((ident, status))
        if len(seen) == total or any(i == wanted for i, _ in matches):
            return matches
        number += 1
        page.locator(store_grid.PAGER + " button.btn-next:enabled").click()
        for _ in range(40):
            page.wait_for_timeout(250)
            guard(page, check, CENTER)
            if (store_grid.paging(page) == (number, total, size)
                    and not page.locator(".vxe-loading.is--visible:visible,.el-loading-mask:visible").count()
                    and page.locator(ROWS).count()
                    and page.locator(ROWS).first.locator("td").first.inner_text().strip() not in seen):
                break
        else:
            raise unavailable("下载中心翻页超时")


def download(page, transfer, check, progress):
    job = transfer.job
    until = time.monotonic() + 180
    while time.monotonic() < until:
        matches = center_rows(page, transfer.start, transfer.end, check, job["remote_id"])
        if job["remote_id"]:
            new = [(i, v) for i, v in matches if i == job["remote_id"]]
        else:
            new = [(i, v) for i, v in matches if int(i) > job["_old"]]
        if len(new) > 1:
            raise unavailable("存在多个同名新报表，无法确认下载对象")
        if new:
            ident, status = new[0]
            if not job["remote_id"]:
                transfer.save(remote_id=ident, status="generating")
                if store_grid.paging(page)[0] > 1:
                    center(page, check, initial=True)
                    continue
            if status == "已完成":
                progress(3, 5)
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
            if "失败" in status:
                transfer.save(_remote_failed=True)
                raise unavailable("导出失败")
        page.wait_for_timeout(3000)
        guard(page, check, CENTER)
        paging = store_grid.paging(page)
        if paging and paging[0] == 1:
            page.locator(".lx_table_refresh:visible").click()
            page.wait_for_timeout(1200)
        else:
            center(page, check, initial=True)
    if job["remote_id"]:
        raise unavailable("导出仍未完成，请稍后查看下载中心")
    raise unavailable("下载中心未找到本次导出，请核对任务的生成日期")


def read_pages(page, start, end, currency, check, progress, transfer):
    job = transfer.job
    center(page, check, initial=True)
    progress(1, 5)
    if not (job["remote_id"] or job.get("_submitted")):
        old = last_id(page)
        matches = center_rows(page, start, end, check)
        candidates = [i for i, status in matches if "失败" not in status and i not in transfer.exclude]
        with web_evidence.Performance(page, start, end, currency) as evidence:
            _, total, _ = filters(page, start, end, currency, check)
            verify(page, (start, end), currency, check)
            transfer.save(_summary=evidence.verify_grid(total), _total=total, _sums=footer(page),
                          _old=old, _scope=["day", "purchase", "asin", "HAS_ACTIVITY", "全部店铺", "全部广告"])
            if candidates:
                transfer.save(remote_id=max(candidates, key=int), origin="center", status="generating")
            elif transfer.resume:
                raise unavailable("没有可恢复的原任务，请重新核对下载中心")
            else:
                request_export(page, start, end, currency, check,
                               lambda: transfer.save(_submitted=True, status="generating"))
                evidence.verify(total)
                transfer.save(_export_verified=True)
            page.request_gc()
        center(page, check, initial=True)
    progress(2, 5)
    return download(page, transfer, check, progress)
