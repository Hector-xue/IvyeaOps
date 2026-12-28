"""领星 ERP → 广告 → 全部活动。只操作页面筛选与翻页，不调用广告接口。"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from decimal import Decimal
import re
import time
from urllib.parse import urlsplit

from app.core.errors import ServiceError
from . import ad_report_facts, site_browser, store_fields, store_grid

WINDOWS = {"campaign_1d": 1, "campaign_7d": 7, "campaign_14d": 14, "campaign_30d": 30}
HOME = store_grid.ORIGIN + "/erp/home"
MENU = re.compile(r"^\s*广告\s*$")


def unavailable(message):
    return store_grid.unavailable(message, "campaign")


@contextmanager
def loading(step):
    from playwright.sync_api import TimeoutError as PageTimeout

    try:
        yield
    except PageTimeout:
        # Playwright 的原始消息可能携带页面文本和带参数的网址。
        raise unavailable(f"领星广告{step}超时，请稍后刷新") from None


def guard(page, check, expected=site_browser.CAMPAIGN_PATH):
    from ivyea_agent.desk.member import browser

    check()
    if page.is_closed() or site_browser.ads_path(page.url) != expected:
        raise unavailable("领星广告页面已跳转，请从 ERP 广告菜单核对")
    store_grid.check_notice(page)
    if (
        page.locator('input[type=password]:visible,iframe[src*="captcha" i]:visible,[id*="captcha" i]:visible').count()
        or page.get_by_text(browser.WARN).filter(visible=True).count()
    ):
        raise unavailable("广告页面出现登录或安全验证，请在领星核对后重试")


def open_campaigns(erp, check):
    from ivyea_agent.desk.member import browser
    from playwright.sync_api import TimeoutError as ClickTimeout

    check()
    with loading("打开 ERP 首页"):
        erp.goto(HOME, wait_until="commit", timeout=45000)
    entry = erp.locator(".sideBar-container .el-menu-item:visible").filter(has_text=MENU)
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        check()
        erp.wait_for_timeout(350)
        if not erp.is_closed() and site_browser._url_allowed('lingxing', erp.url):
            store_grid.check_login(erp)
        if (
            entry.count() != 1
            or not site_browser.logged_in(erp, "lingxing")
            or urlsplit(erp.url).path.rstrip("/") != "/erp/home"
        ):
            continue
        try:
            browser.guard(erp, "lingxing", "", verify_site=False)
            entry.hover(timeout=2000)
            break
        except browser.Halt as exc:
            store_grid.check_login(erp)
            site_browser.check_warning(exc)
            raise
        except ClickTimeout:
            store_grid.dismiss_guide(erp)
            continue
    else:
        raise unavailable("未能打开领星 ERP 的广告菜单，请核对登录和菜单权限")

    check()
    # ERP 使用新标签页做单点登录。/erp/login 是中转，不能当成登录失效。
    with loading("打开 ERP 广告入口"):
        entry.click(timeout=18000)
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        check()
        erp.wait_for_timeout(400)
        pages = erp.context.pages
        if len(pages) != 2:
            continue
        page = pages[1]
        if site_browser.ads_path(page.url) != "/home":
            continue
        nav = page.locator(".main-title:visible").filter(has_text=MENU)
        if nav.count() == 1:
            break
    else:
        raise unavailable("广告窗口尚未完成领星单点登录，请在 ERP 点击广告核对页面")
    # 菜单文字在首页加载遮罩消失之前就能看见，导航组件还可能重绘。
    # 等到真实子菜单可见为止，仅重试悬停，不重复点击 ERP 或提交查询。
    page.set_default_timeout(16000)
    target = page.locator("a.not-root:visible").filter(has_text=re.compile(r"^\s*全部活动\s*$"))
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        guard(page, check, "/home")
        try:
            nav.hover(timeout=2600)
            target.first.wait_for(timeout=2000)
            break
        except ClickTimeout:
            page.wait_for_timeout(350)
    else:
        raise unavailable("广告首页的全部活动菜单未就绪，请稍后刷新")
    if (
        target.count() != 1
        or target.evaluate("e=>e.origin+e.pathname") != site_browser.ADS_ORIGIN + site_browser.CAMPAIGN_PATH
    ):
        raise unavailable("未核对到领星广告的全部活动入口")
    guard(page, check, "/home")
    with loading("打开全部活动"):
        target.click()
        page.locator("input.campaign-report-date:visible").wait_for(timeout=45000)
    guard(page, check)
    return page


def period(page):
    value = page.locator("input.campaign-report-date:visible").input_value().strip()
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\s+-\s+(\d{4}-\d{2}-\d{2})", value)
    if not match:
        raise unavailable("广告活动报表未显示可核对的起止日期")
    return match.groups()


def options(page, name):
    return page.locator(f'select[name="{name}"]').evaluate(
        """e=>[e.options.length,e.selectedOptions.length,Array.from(e.selectedOptions,o=>o.text.trim())]"""
    )


def select_all(page, name, check):
    root = page.locator(f'.fs-wrap:has(select[name="{name}"])')
    total, selected, _ = options(page, name)
    if not total:
        raise unavailable("广告页暂无可选的站点或店铺")
    if selected == total:
        return
    guard(page, check)
    root.locator(".fs-label-wrap:visible").click()
    all_items = root.locator(".fs-selectAll:visible").filter(has_text=re.compile(r"^\s*全选\s*$"))
    all_items.click()
    guard(page, check)
    root.locator("a.fs-save:visible").filter(has_text=re.compile(r"^\s*确定\s*$")).click()
    page.wait_for_timeout(800)


def scope(page):
    markets, selected, countries = options(page, "country")
    count, active, profiles = options(page, "Profile")
    if not count or not markets or markets != selected or active != count or len(set(profiles)) != count:
        raise unavailable("未选中全部已授权广告店铺或站点，已停止采集")
    return tuple(sorted(countries)), tuple(sorted(profiles))


def wait_for_redraw(page, action):
    # 查询条件和页码会先变，必须等旧表格行被替换，防止读到上次查询。
    before = page.locator(".dataTables_scrollBody #contentTable tbody tr:visible").first.element_handle()
    try:
        action()
        page.wait_for_function("row=>!row.isConnected", arg=before, timeout=24000).dispose()
    finally:
        # ElementHandle 会把已脱离文档的整棵旧表格留在渲染进程中。
        before.dispose()


def filters(page, days, check):
    # 联动下拉框先选站点，等待店铺列表稳定，再选全部店铺。
    guard(page, check)
    page.locator(".dataTables_scrollBody #contentTable tbody tr:visible").first.wait_for(timeout=22000)
    page.locator("input.campaign-report-date:visible").click()
    label = "昨天" if days == 1 else f"最近{days}天"
    page.locator(".daterangepicker .ranges li:visible").filter(has_text=re.compile("^" + label + "$")).click()
    select_all(page, "country", check)
    page.wait_for_timeout(650)
    select_all(page, "Profile", check)
    selected = scope(page)
    dates = period(page)
    if (date.fromisoformat(dates[1]) - date.fromisoformat(dates[0])).days + 1 != days:
        raise unavailable("广告报表日期与选择的时段不符")
    guard(page, check)
    query = page.locator("button.btn-info:visible").filter(has_text=re.compile(r"^\s*查询\s*$"))
    wait_for_redraw(page, query.click)
    return selected, dates


# 只读 DataTables 主表，排除左右克隆列、汇总行、编辑按钮、内嵌表单和操作链接。
# 预算是唯一从输入框显示的指标，只取已确认的价格，编辑中的值不入库。
_READ = r"""() => {
 const one=s=>{const els=document.querySelectorAll(s);return els.length===1?els[0]:null};
 const grid=one('.dataTables_scrollBody table#contentTable');
 const info=one('.dataTables_info'), active=one('.dataTables_paginate .paginate_button.active');
 const size=one('select[name=contentTable_length]');
 if (!grid || !info || !active || !size || !grid.getClientRects().length ||
     [...document.querySelectorAll('.dataTables_processing,.el-loading-mask')].some(e=>e.getClientRects().length)) return null;
""" + ad_report_facts.FACTS + r"""
 const head=Array.from(grid.tHead?.rows[0]?.cells||[],h=>h.innerText.replace(/\s+/g,''));
 const index=key=>head.indexOf(key);
 if (!['广告活动','类型','服务状态','曝光量','点击','花费','广告销售额','广告订单'].every(k=>index(k)>=0)) return null;
 const allowed=['归因窗口','归因状态','币种','货币','币种代码','Currency','店铺','广告活动','有效','类型','服务状态','广告组合','预算','曝光量','点击','花费',
  '广告销售额','直接销售额','广告订单','直接订单','广告销量','CTR','CVR','CPC','ACoS','CPA','广告笔单价','日均超预算时长'];
 if (allowed.some(k=>index(k)!==head.lastIndexOf(k))) return null;
 const rows=[];
 let summary;
 for (const tr of grid.tBodies[0].rows) {
    if(!tr.getClientRects().length)continue;
    const cells=tr.cells, id=tr.getAttribute('data-campaign_id');
    if(cells.length!==head.length)return null;
    if(id==='0' && cells[index('广告活动')].innerText.trim()==='汇总'){
      if(summary)return null;
      summary={};
      for(const k of ['曝光量','点击','广告订单','直接订单','广告销量','花费','广告销售额','直接销售额'])
        if(index(k)>=0)summary[k]=cells[index(k)].innerText.trim();
      continue;
    }
    if (!/^\d{1,24}$/.test(id||'') || id==='0' || !tr.querySelector('.native.select-item'))return null;
    const row={'活动编号':id};
    for(const name of allowed){
      const el=cells[index(name)];
      if (!el)continue;
      let val=el.innerText.trim();
      if(name==='预算'){
        const input=el.querySelector('.bid-panel input.price');
        if(input)val=input.getClientRects().length && input.value===input.getAttribute('data-val')?input.value:'';
      }
      if(name==='广告活动')val=(el.querySelector('a.m-r-5')?.innerText||val).trim();
      if(name==='店铺')val=el.querySelector('span.m-r-5')?.innerText.trim()||'';
      if(name==='有效')val=el.querySelector('.switch-on')?'已启用':el.querySelector('.switch-off')?'已暂停':val;
      if(name==='类型'){
        const [type,target]=val.split('\n');
        val=type;
        if(target)row['投放方式']=target.replace(/^\[|\]$/g,'');
      }
      if(val && val.length<=240)row[name]=val;
    }
    rows.push(row);
 }
 const match=info.innerText.trim().match(/^共\s*([\d,]+)\s*条$/);
 if(!match || !summary)return null;
 return {facts,summary,number:Number(active.innerText),size:Number(size.value),total:Number(match[1].replace(/,/g,'')),rows};
}"""


def normalize_rows(rows, profiles):
    allowed = set(profiles)
    for row in rows:
        profile = row.get("店铺")
        if not profile and len(profiles) == 1:
            profile = profiles[0]
        if not profile or profile not in allowed:
            raise unavailable("广告活动行与已选店铺不匹配")
        name, _, site = profile.rpartition("-")
        if not name or site not in store_fields.CURRENCY:
            raise unavailable("领星广告活动行缺少可核对的店铺站点")
        row["店铺"], row["站点"] = name, site
        row["广告类型"] = row.pop("类型", "")
        row["状态"] = row.pop("有效", "")
        if not row.get("广告活动"):
            raise unavailable("广告活动缺少名称")
    return rows


def verify_summary(raw, summary):
    """金额只在同币种下复算，空值不作为活动金额写回。"""
    try:
        rows = [store_fields.normalize("campaign", r, web_campaign=True) for r in raw]
    except ServiceError:
        raise unavailable("广告活动存在无法核对的金额、计数或币种") from None
    if any(r is None for r in rows):
        raise unavailable("部分活动缺少可核对的店铺、站点或活动标识")
    currencies = {r.get("currency") for r in rows}
    if len(currencies) == 1 and None not in currencies:
        ad_report_facts.currency_for({**summary, "币种": next(iter(currencies))})
    for key in (
        "impressions",
        "clicks",
        "ads_orders",
        "direct_orders",
        "ad_units",
        "ads_cost",
        "ads_sales",
        "direct_sales",
    ):
        if key not in store_fields.COUNTS and (len(currencies) != 1 or None in currencies):
            continue
        column = next((k for k in store_fields.REPORTS["campaign"][key] if k in summary), None)
        if not column:
            continue
        expected = store_fields.numeric(summary[column], key)
        if expected is None:
            continue
        values = [row[key] for row in rows if key in row]
        actual = sum(Decimal(str(value)) for value in values)
        # 仅在页面切换显示币种且逐行核实 cur_currency 后才允许换汇舍入。
        # 每项展示的非零金额至多半分。计数、原币、导入及缺值行不获宽限。
        allowance = Decimal(0)
        if key in store_fields.MONEY and all(row.get("currency_source") == "ad_report_display" for row in rows):
            allowance = Decimal("0.005") * sum(value != 0 for value in values)
        if abs(actual - Decimal(str(expected))) > allowance:
            raise unavailable(f"广告活动的{column}合计与页面汇总不符")


def read_pages(erp, days, check, progress=None):
    with loading("进入广告后台"):
        page = open_campaigns(erp, check)
        # 只读任务不再使用 ERP 主页面。保留上下文和登录态，卸载后台仪表盘。
        erp.goto("about:blank", wait_until="commit")
    with loading("筛选日期、站点和店铺"):
        guard(page, check)
        currency = ad_report_facts.choose_currency(page, check)
        selected, dates = filters(page, days, check)
    rows, seen = [], set()
    number, total, size = 1, None, None
    while True:
        until = time.monotonic() + 22
        last = None
        while time.monotonic() < until:
            guard(page, check)
            data = page.evaluate(_READ)
            if data and data["number"] == number and data["size"] and data["total"]:
                if total is None:
                    total, size = data["total"], data["size"]
                    if not 1 <= size <= 1000 or not 1 <= total <= store_grid.MAX_ROWS:
                        raise unavailable("广告活动总行数超出报表可核对范围")
                if (data["total"], data["size"]) != (total, size):
                    raise unavailable("广告活动的总条数或每页数量已变化")
                batch = data["rows"]
                ids = {r["活动编号"] for r in batch}
                if (
                    batch == last
                    and len(batch) == min(size, total - len(rows))
                    and len(ids) == len(batch)
                    and seen.isdisjoint(ids)
                ):
                    break
                last = batch
            else:
                last = None
            page.wait_for_timeout(360)
        else:
            raise unavailable(f"广告活动第 {number} 页的行数、标识或字段无法核对")
        if scope(page) != selected or period(page) != dates:
            raise unavailable("广告活动的店铺、站点或日期已变化")
        ad_report_facts.apply(data, dates, selected=currency)
        if number == 1 and size < min(100, total):
            # 仅使用页面提供的行数选项。未提供时原样翻页，绝不截断结果。
            pager = page.locator('select[name="contentTable_length"]:visible')
            if pager.count() == 1 and pager.locator('option[value="100"]:enabled').count() == 1:
                guard(page, check)
                with loading("切换每页行数"):
                    wait_for_redraw(page, lambda: pager.select_option("100"))
                size = 100
                continue
        seen.update(ids)
        rows.extend(normalize_rows(batch, selected[1]))
        pages = (total + size - 1) // size
        if progress:
            progress(number, pages)
        if len(rows) == total:
            guard(page, check)
            verify_summary(rows, data["summary"])
            return rows, pages, dates
        guard(page, check)
        with loading(f"打开第 {number + 1} 页"):
            wait_for_redraw(page, page.locator(".dataTables_paginate li.next:not(.disabled) a:visible").click)
        number += 1
