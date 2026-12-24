"""领星广告投放与搜索词分析，逐店核对页面上选中的账号、日期、分页和汇总。"""

from __future__ import annotations

from datetime import date
import re

from . import ads_grid, site_browser, store_fields, store_grid
from .ads_grid import guard, period, unavailable, wait_for_redraw

WINDOWS = {f"{kind}_{days}d": days for kind in ("keywords", "terms") for days in ads_grid.WINDOWS.values()}
SHOP = ".select-shop-contaign .shop-name:visible"
PROFILES = ".shop-list a[data-profile_id]"
ROW = ".dataTables_scrollBody #contentTable tbody tr:visible"
READ = r"""terms=>{
 const grid=document.querySelector('.dataTables_scrollBody #contentTable');
 const info=document.querySelector('.dataTables_info')?.innerText.trim().match(/^共\s*([\d,]+)\s*条$/);
 const number=Number(document.querySelector('.dataTables_paginate .paginate_button.active')?.innerText);
 const size=Number(document.querySelector('select[name=contentTable_length]')?.value);
 if(!grid || !size || document.querySelector('.dataTables_processing')?.getClientRects().length)return null;
 if(!info && grid.querySelector('.dataTables_empty')?.innerText.trim()==='没有匹配结果' && grid.tBodies[0].rows.length===1)return {number:1,size,total:0,rows:[]};
 if(!info)return null;
 const total=Number(info[1].replace(/,/g,''));
 const cols=Array.from(grid.tHead.rows[0].cells,h=>h.innerText.replace(/\s+/g,''));
 const rows=[];
 let summary;
 const search=terms?'用户搜索词':'投放';
 if(![search,'曝光量','点击','花费','广告销售额','广告订单'].every(k=>cols.includes(k)))return null;
 for(const tr of grid.tBodies[0].rows){
   if(!tr.getClientRects().length)continue;
   if(!total && tr.querySelector('.dataTables_empty'))return {number:1,size,total,rows};
   if(tr.cells.length!==cols.length)return null;
   const cell=k=>tr.cells[cols.indexOf(k)];
   const row={};
   for(const name of ['曝光量','点击','花费','广告销售额','直接销售额','广告订单','直接订单','广告销量','CPA','广告组合','服务状态','匹配方式','类型','投放']){
      const value=cell(name)?.innerText.trim();
      if(value && value.length<=240)row[name]=value;
   }
   if(!tr.dataset.id){
     if(summary)return null;
     summary=row;
     continue;
   }
   row.id=tr.dataset.id;
   const word=cell(search);
   row.word=(word.querySelector('.twoLine')||word).innerText.trim();
   if(!terms){
     const [campaign,group]=cell('广告活动/广告组')?.querySelectorAll('a.m-r-5')||[];
     if(!campaign || (!group && !["SB","SBV"].includes(row["类型"])))return null;
     const url=new URL(campaign.href).searchParams;
     if(url.get('id')!==tr.dataset.campaign_id || (group && new URL(group.href).searchParams.get('ad_group_id')!==tr.dataset.group_id))return null;
     row.profile=url.get('profile_id');
     row['活动编号']=tr.dataset.campaign_id;
     row['广告活动']=campaign.innerText.trim();
     if(group){row.group_id=tr.dataset.group_id;row.group=group.innerText.trim()}
     row['状态']=cell('有效')?.querySelector('.switch-on')?'已启用':cell('有效')?.querySelector('.switch-off')?'已暂停':'';
     const bid=tr.querySelector('input.price[data-val_key=bid]');
     if(bid && bid.value===bid.getAttribute('data-val'))row.bid=bid.value;
     row.suggested=tr.cells[cols.findIndex(k=>k.startsWith('建议竞价'))]?.innerText.trim();
   }
   rows.push(row);
 }
 if(total && !summary)return null;
 return {number,size,total,rows,summary};
}"""


def profiles(page):
    pairs = page.locator(PROFILES).evaluate_all(r"""items=>items.map(e=>{
      const clone=e.cloneNode(true);
      clone.querySelectorAll('span').forEach(s=>s.remove());
      return [e.getAttribute('data-profile_id'),clone.textContent.trim(),e.textContent.replace(/\s+/g,'')];
    })""")
    if not pairs or len({v[0] for v in pairs}) != len(pairs) or len({v[2] for v in pairs}) != len(pairs):
        raise unavailable("广告店铺列表为空或存在同名店铺")
    for pid, label, _ in pairs:
        shop, _, site = label.rpartition("-")
        if not store_fields.text_value(pid, "campaign_id") or not shop or site not in store_fields.CURRENCY:
            raise unavailable("未能核对广告店铺的站点和标识")
    return pairs


def selected(page):
    return re.sub(r"\s+", "", page.locator(SHOP).inner_text())


def select_shop(page, profile, check, path):
    pid, _, label = profile
    if selected(page) != label:
        guard(page, check, path)
        page.locator(SHOP).click()
        target = page.locator(f'{PROFILES}[data-profile_id="{pid}"]:visible')
        target.click()
        page.wait_for_function(
            r"""name=>document.querySelector('.select-shop-contaign .shop-name')?.innerText.replace(/\s+/g,'')===name""",
            arg=label,
        )
    page.locator(ROW).first.wait_for()
    guard(page, check, path)
    if selected(page) != label:
        raise unavailable("广告店铺切换未完成")


def query(page, days, terms, check, path):
    page.locator("input.campaign-report-date:visible").click()
    label = "昨天" if days == 1 else f"最近{days}天"
    page.locator(".daterangepicker .ranges li:visible").filter(has_text=re.compile("^" + label + "$")).click()
    dates = period(page)
    if (date.fromisoformat(dates[1]) - date.fromisoformat(dates[0])).days + 1 != days:
        raise unavailable("广告明细的日期范围不符")
    guard(page, check, path)
    if not terms and "关键词" not in page.locator("#TargetType").evaluate("e=>e.selectedOptions[0].text"):
        raise unavailable("投放页没有选中关键词")
    button = page.locator("button.btn-info:visible").filter(
        has_text=re.compile(r"^\s*" + ("查询" if terms else "搜索") + r"\s*$")
    )
    wait_for_redraw(page, button.click)
    pager = page.locator("select[name=contentTable_length]")
    limit = "250" if terms else "100"
    if (
        page.locator(ROW).count() >= int(pager.input_value())
        and int(pager.input_value()) < int(limit)
        and pager.locator(f'option[value="{limit}"]:enabled').count() == 1
    ):
        wait_for_redraw(page, lambda: pager.select_option(limit, force=True))
    # 默认按花费排序时，同额记录可能跨页漂移。先切到文本排序，再逐页核对。
    if page.locator(ROW).count() >= int(pager.input_value()):
        name = "用户搜索词" if terms else "投放"
        col = page.locator(".DTFC_LeftHeadWrapper thead th:visible").filter(
            has_text=re.compile(r"^\s*" + name + r"\s*$")
        )
        if not col.count():
            col = page.locator(".dataTables_scrollHead thead th:visible").filter(
                has_text=re.compile(r"^\s*" + name + r"\s*$")
            )
        if col.count() == 1 and "sorting" in (col.get_attribute("class") or "").split():
            wait_for_redraw(page, col.click)
    return dates


def normalize(raw, profile, terms):
    pid, label, _ = profile
    shop, _, site = label.rpartition("-")
    row = {"shop": shop, "site": site, "currency": store_fields.CURRENCY[site]}
    for key, aliases in store_fields.REPORTS["campaign"].items():
        v = next((raw[a] for a in aliases if raw.get(a)), None)
        if not v:
            continue
        value = store_fields.text_value(v, key) if key in store_fields.TEXT else store_fields.numeric(v, key)
        if value is not None:
            row[key] = value
        elif key in ("impressions", "clicks", "ads_cost", "ads_sales", "ads_orders") and v not in ("-", "--"):
            raise unavailable("广告明细的数值格式无法核对")
    for key, col in (
        ("word", "word"),
        ("ad_type", "类型"),
        ("match", "匹配方式"),
        ("group", "group"),
        ("suggested", "suggested"),
    ):
        if value := store_fields.text_value(raw.get(col, ""), key):
            row[key] = value
    for key in ("id", "group_id"):
        if value := store_fields.text_value(raw.get(key, ""), "campaign_id"):
            row[key] = value
    if terms:
        # 搜索词分析按词聚合，行标识可能就是原词，并非可操作的广告 ID。
        row.pop("id", None)
        count = store_fields.numeric(raw.get("投放", ""), "clicks")
        if count is not None:
            row["target_count"] = count
    else:
        required = (
            ("campaign_id", "campaign")
            if row.get("ad_type") in ("SB", "SBV")
            else ("campaign_id", "campaign", "group_id", "group")
        )
        if raw.get("profile") != pid or not all(row.get(k) for k in required):
            raise unavailable("关键词所在的店铺、活动或广告组不一致")
        bid = store_fields.numeric(raw.get("bid", ""), "bid")
        if bid is not None:
            row["bid"] = bid
    if not row.get("word") or (not terms and not row.get("id")):
        raise unavailable("广告明细缺少可核对的词或记录编号")
    return store_fields.ratios(row)


def read_shop(page, terms, profile, path, dates, check):
    total = size = None
    rows, seen = [], set()
    number = 1
    while True:
        last = None
        for _ in range(20):
            guard(page, check, path)
            data = page.evaluate(READ, terms)
            if data and data["number"] == number:
                if total is None:
                    total, size = data["total"], data["size"]
                    if not 0 <= total <= store_grid.MAX_ROWS or not 1 <= size <= 1000:
                        raise unavailable("广告明细行数超出可核对范围")
                if (data["total"], data["size"]) != (total, size):
                    raise unavailable("广告明细条数发生变化")
                if len(data["rows"]) == min(size, total - len(rows)) and last == data:
                    break
            last = data
            page.wait_for_timeout(400)
        else:
            raise unavailable(f"广告明细第 {number} 页字段或数量未能核对")
        if selected(page) != profile[2] or dates != period(page):
            raise unavailable("广告明细的店铺或日期发生变化")
        for raw in data["rows"]:
            row = normalize(raw, profile, terms)
            key = raw["id"]
            if key in seen:
                raise unavailable("广告明细出现重复记录")
            seen.add(key)
            rows.append(row)
        if len(rows) == total:
            for col, key in (
                ("曝光量", "impressions"),
                ("点击", "clicks"),
                ("花费", "ads_cost"),
                ("广告销售额", "ads_sales"),
                ("广告订单", "ads_orders"),
            ):
                expected = store_fields.numeric(data.get("summary", {}).get(col, ""), key)
                if expected is not None and round(sum(r.get(key, 0) for r in rows), 2) != expected:
                    raise unavailable(f"广告明细的{col}与店铺汇总不符")
            return rows, number
        wait_for_redraw(page, page.locator(".dataTables_paginate li.next:not(.disabled) a:visible").click)
        number += 1


def read_pages(erp, kind, check, progress):
    terms = kind.startswith("terms_")
    path = site_browser.TERM_PATH if terms else site_browser.TARGET_PATH
    page = ads_grid.open_campaigns(erp, check)
    guard(page, check)
    with ads_grid.loading("打开明细页"):
        if terms:
            entry = page.locator(f'a[href*="{path}"]').first
            if entry.evaluate("e=>e.origin+e.pathname") != site_browser.ADS_ORIGIN + path:
                raise unavailable("未找到领星搜索词分析入口")
            page.goto(site_browser.ADS_ORIGIN + path, wait_until="commit", timeout=26000)
        else:
            page.locator("ul.nav-tabs a:visible").filter(has_text=re.compile(r"^\s*投放\s*$")).click()
        page.wait_for_url(site_browser.ADS_ORIGIN + path + "*")
        page.locator(ROW).first.wait_for(timeout=30000)
        guard(page, check, path)
        choices = profiles(page)
    rows, pages, window = [], 0, None
    # 先读取当前店铺，减少一次网页切换。
    current = selected(page)
    choices.sort(key=lambda profile: profile[2] != current)
    for i, profile in enumerate(choices):
        with ads_grid.loading("切换店铺"):
            select_shop(page, profile, check, path)
        with ads_grid.loading("筛选明细"):
            dates = query(page, WINDOWS[kind], terms, check, path)
        if window and dates != window:
            raise unavailable("不同店铺的广告日期不一致")
        window = dates
        with ads_grid.loading("读取明细"):
            batch, count = read_shop(page, terms, profile, path, dates, check)
        rows.extend(batch)
        pages += count
        if progress:
            progress(i + 1, len(choices))
    guard(page, check, path)
    if sorted(choices) != sorted(profiles(page)):
        raise unavailable("广告明细的店铺列表发生变化")
    return rows, pages, window
