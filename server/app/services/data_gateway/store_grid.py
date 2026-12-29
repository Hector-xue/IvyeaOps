"""通过领星报表控件读取完整分页，校验页码、周期、行标识和行数。"""

from __future__ import annotations

from datetime import date
import re
import time
from urllib.parse import urlsplit

from app.core.errors import ServiceError
from . import listing_grid, site_browser, store_fields
from .web_query import ReadUnavailable

PATHS = {"settlement": "/erp/mreport/ProfitStatisticsNew", "fba": "/erp/msupply/fbaInventory"}
ORIGIN = "https://erp.lingxing.com"
PAGER = ".el-pagination:visible"
MAX_ROWS = 10000


def unavailable(msg, stage="report_grid"):
    return ReadUnavailable(409, msg + "。已保留之前的记录", stage)


def check_login(page):
    # 同时出现密码框和权限拒绝时，不能授予过期会话的本机历史读取权限。
    site_browser.check_lingxing_permission(page)
    # 密码框也可能是敏感操作二次认证。验证挑战优先，不靠表单单独认领旧账。
    address = urlsplit(page.url)
    path = address.path + "/" + address.fragment.split("?", 1)[0].lstrip("/")
    if (re.search(r"/(?:verify|mfa|challenge|two-factor)(?:/|$)", path, re.I)
            or page.locator('input[autocomplete="one-time-code"]:visible,[id*="captcha" i]:visible,'
                            'iframe[src*="captcha" i]:visible').count()
            or page.get_by_text(re.compile(
                r"安全验证|人机验证|请输入.{0,8}验证码|verify you are human|two[- ]factor authentication|"
                r"enter (?:the |your )?verification code", re.I
            )).filter(visible=True).count()):
        raise site_browser.SessionReview(409, "领星要求登录或验证，请本人核对后重新登录")
    password = page.locator('input[type=password]:visible').count()
    if page.get_by_text(re.compile(
        r"请(?:先|重新)登录|登录(?:已)?(?:过期|失效)|session (?:has )?expired|sign in to continue", re.I
    )).filter(visible=True).count() or (password and re.search(r"/(?:login|signin|sign-in)(?:/|$)", path, re.I)):
        raise site_browser.LoginExpired(409, "领星登录已过期，请重新登录后继续采集")
    if password:
        raise site_browser.SessionReview(409, "领星要求登录或验证，请本人核对后重新登录")


def check_notice(page):
    """Do not accept a previous grid under a visible failure or authentication notice."""
    if page.get_by_text(re.compile(r"访问频繁|too many requests", re.I)).filter(visible=True).count():
        raise site_browser.SessionReview(409, "领星提示访问频繁，已暂停查询并保留会话，请本人核对")
    check_login(page)
    if (page.locator(".el-message--error:visible,.el-notification--error:visible,.alert-danger:visible").count()
            or page.locator('[role="alert"]:visible,[role="dialog"]:visible').filter(
                has_text=re.compile(r"失败|异常|错误|无权|没有权限|权限不足|访问频繁|error|failed|access denied", re.I)
            ).count()):
        raise unavailable("领星报表提示错误，请检查权限和筛选条件")


def paging(page):
    bar = page.locator(PAGER)
    if bar.count() != 1:
        return None
    view = bar.evaluate("""e=>{
        const el=e.querySelector('li.number.active,li.number.is-active');
        const size=e.querySelector('.el-pagination__sizes input');
        return [el?.innerText.trim(),e.innerText,size?.value||''];
    }""")
    total = re.search(r"共\s*([\d,]+)\s*条", view[1])
    size = re.search(r"(\d+)\s*条\s*/\s*页", view[2] or view[1])
    if not view[0] or not view[0].isdigit() or not total or not size:
        return None
    return int(view[0]), int(total[1].replace(",", "")), int(size[1])


def period(page):
    dates = page.locator(".el-range-input:visible").evaluate_all("els=>els.map(e=>e.value.trim())")
    if len(dates) != 2:
        return None
    try:
        a, b = (date.fromisoformat(d.replace("/", "-")) for d in dates)
    except ValueError:
        return None
    return (a.isoformat(), b.isoformat()) if a <= b else None


def guard(page, check, kind):
    from ivyea_agent.desk.member import browser, mapping

    check()
    try:
        browser.guard(page, "lingxing", "", verify_site=False)
        check_notice(page)
        if mapping.page_path("lingxing", page.url).rstrip("/") != ORIGIN + PATHS[kind]:
            raise unavailable("领星未进入所选报表，请核对菜单和账号授权", "report_navigation")
    except browser.Halt as exc:
        check_login(page)
        site_browser.check_warning(exc)
        raise ServiceError(409, "领星需要登录或安全验证，请本人核对") from None


def identity(row):
    return tuple(row.get(field, "") for field in ("MSKU", "ASIN", "店铺", "国家", "仓库", "FNSKU"))


def move_inventory(page, position):
    viewport = page.locator(".vxe-table--main-wrapper .vxe-table--body-wrapper:visible")
    if viewport.count() != 1:
        return False
    moved = viewport.evaluate(
        """(e,x)=>{
        if (e.scrollWidth-e.clientWidth<2100) return false;
        if (e.scrollLeft===x) return true;
        e.scrollLeft=x;
        return "moved";
    }""",
        position,
    )
    if moved == "moved":
        page.wait_for_timeout(300)
    return bool(moved)


def append_age(page, rows, size):
    # 横向虚拟列按完整商品标识对齐。无法唯一确定对应行时不填库龄。
    fields = store_fields.keys("fba")
    labels = [a for names in fields.values() for a in names]
    original = {identity(r) for r in rows}
    for position, field in ((2700, "days"), (4300, "awd_available")):
        if not move_inventory(page, position):
            return
        extra = listing_grid.read(page, labels, size, required=[fields["msku"], fields[field]])
        groups = {identity(r): r for r in extra}
        if len(groups) == len(extra) == len(rows) and set(groups) == original:
            for r in rows:
                for col, value in groups[identity(r)].items():
                    r.setdefault(col, value)


def ready_rows(page, kind, number, total, size):
    if (number, total, size) != paging(page) or page.locator(
        ".el-loading-mask:visible,.vxe-loading.is--visible:visible"
    ).count():
        return []
    if kind == "fba":
        move_inventory(page, 1080)
    keys = store_fields.keys(kind)
    required = [keys[k] for k in store_fields.REQUIRED[kind]]
    columns = [alias for aliases in keys.values() for alias in aliases]
    rows = listing_grid.read(page, columns, size, required=required)
    if len(rows) != min(size, total - size * (number - 1)):
        return []
    return rows


def dismiss_guide(page):
    # 指引、更新公告可能先后叠放。认证、条款、权限提示和其他对话框均不点。
    active = page.locator(".el-dialog__wrapper.init-dialog:visible")
    if active.count():
        top = active.evaluate_all(
            "els=>els.map((e,i)=>[Number(getComputedStyle(e).zIndex)||0,i]).sort((a,b)=>b[0]-a[0])[0][1]"
        )
        box = active.nth(top)
        heading = box.locator(".el-dialog__header")
        if heading.count() != 1 or heading.inner_text().strip() not in (
            "【结算利润】功能升级指引",
            "【结算利润】更新公告",
        ):
            raise unavailable("领星报表出现需要本人确认的弹窗", "report_dialog")
        action = box.locator(".el-dialog__footer button:visible").filter(
            has_text=re.compile(r"^\s*(?:下一条|我?知道了|完成|关闭)(?:\s*\d+\s*/\s*\d+)?\s*$")
        )
        if action.count() != 1:
            raise unavailable("请先在领星关闭结算利润页的更新指引", "report_guide")
        action.click(timeout=3500)
        return True
    tip = page.locator(".driver-popover:visible")
    if tip.count() == 1:
        finish = tip.locator(".driver-popover-next-btn:visible").filter(
            has_text=re.compile(r"^\s*(我?知道了|完成)\s*$")
        )
        close = tip.locator(".driver-popover-close-btn:visible,.driver-close-btn:visible")
        if finish.count() == 1 or close.count() == 1:
            (finish if finish.count() == 1 else close).click(timeout=3000)
            return True
    return False


def read_pages(page, kind, check, progress=None, *, evidence=None):
    started = time.monotonic()
    end = started + 35
    initial = None
    while time.monotonic() < end:
        page.wait_for_timeout(450)
        try:
            guard(page, check, kind)
            initial = paging(page)
            if initial and initial[1] and (kind != "settlement" or period(page)):
                break
        except Exception as exc:
            if not site_browser.transient_error(exc):
                raise
    else:
        raise unavailable("没有读到可核对的分页和日期，请检查当前筛选条件", "report_pager")
    number, total, size = initial
    if number != 1 or not 0 < size <= 1000 or not 0 < total <= MAX_ROWS:
        raise unavailable("请从第一页读取并缩小报表范围", "report_range")
    window = period(page) if kind == "settlement" else None
    result = []
    pages = (total + size - 1) // size
    seen = set()
    for number in range(1, pages + 1):
        if progress:
            progress(number, pages)
        if number > 1:
            guard(page, check, kind)
            button = page.locator(PAGER).locator("button.btn-next:visible")
            if button.count() != 1 or not button.is_enabled() or paging(page) != (number - 1, total, size):
                raise unavailable("领星下一页按钮或总数已变化", "report_next")
            # 领星导览有时在第一次点击期间出现。只关闭明确的导览按钮，不强制点穿遮罩。
            from playwright.sync_api import TimeoutError as ClickTimeout

            for _ in range(14):
                guard(page, check, kind)
                try:
                    if dismiss_guide(page):
                        page.wait_for_timeout(550)
                        continue
                    if paging(page) != (number - 1, total, size):
                        break
                    button.click(timeout=1800)
                    break
                except ClickTimeout:
                    continue
            else:
                raise unavailable("报表分页被弹窗遮挡，未能翻页", "report_overlay")
        last = None
        until = time.monotonic() + (22 if number == 1 else 14)
        while time.monotonic() < until:
            page.wait_for_timeout(350)
            guard(page, check, kind)
            rows = ready_rows(page, kind, number, total, size)
            if not rows:
                last = None
                continue
            if rows == last:
                keys = {identity(r) for r in rows}
                if len(keys) == len(rows) and keys.isdisjoint(seen):
                    seen.update(keys)
                    break
            last = rows
        else:
            raise unavailable(f"第 {number} 页的行数或字段无法核对，请检查报表列", "report_rows")
        if window and window != period(page):
            raise unavailable("领星报表日期已变化", "report_window")
        if kind == "fba":
            append_age(page, rows, size)
        if evidence is not None:
            evidence.bind(rows, window, number, total, size)
        result.extend(rows)
    guard(page, check, kind)
    if len(result) != total or paging(page) != (pages, total, size):
        raise unavailable("领星报表总行数发生变化", "report_count")
    return result, pages, window
