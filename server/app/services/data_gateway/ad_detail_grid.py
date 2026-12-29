"""领星广告投放与搜索词分析，逐店核对页面上选中的账号、日期、分页和汇总。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import re

from . import ad_report_facts, ads_grid, site_browser, store_fields, store_grid
from .ads_grid import guard, period, unavailable, wait_for_redraw

WINDOWS = {
    f"{kind}_{days}d": days
    for kind in ("keywords", "terms", "queries", "products", "targets")
    for days in ads_grid.WINDOWS.values()
}
# 切换广告店铺会重新加载整张表，首行沿用初次加载的等待上限。
GRID_TIMEOUT_MS = 30000
SHOP = ".select-shop-contaign .shop-name:visible"
PROFILES = ".shop-list a[data-profile_id]"
ROW = ".dataTables_scrollBody #contentTable tbody tr:visible"
READ = r"""mode=>{
 const terms=mode===true,product=mode==='products',query=mode==='queries';
 const grid=document.querySelector('.dataTables_scrollBody #contentTable');
 const infoText=document.querySelector('.dataTables_info')?.innerText.trim();
 const info=infoText?.match(/^共\s*(\d+|\d{1,3}(?:,\d{3})+)\s*条$/);
 const number=Number(document.querySelector('.dataTables_paginate .paginate_button.active')?.innerText);
 const size=Number(document.querySelector('select[name=contentTable_length]')?.value);
 if(!grid?.getClientRects().length || !size || !grid.tHead?.rows.length || grid.tBodies.length!==1 ||
    document.querySelector('.dataTables_processing')?.getClientRects().length)return null;
""" + ad_report_facts.FACTS + r"""
 const total=info?Number(info[1].replace(/,/g,'')):null;
 const cols=Array.from(grid.tHead.rows[0].cells,h=>h.innerText.replace(/\s+/g,''));
 const moneyCodes=['币种','货币','货币代码','币种代码','Currency','CurrencyCode','currency_code'];
 const rows=[];
 let summary;
 const search=product?'ASIN':(terms||query)?'用户搜索词':'投放';
 if(![search,'曝光量','点击','花费','广告销售额','广告订单'].every(k=>cols.includes(k)))return null;
 if([search,...moneyCodes,'归因窗口','归因状态','曝光量','点击','花费','广告销售额','广告订单','直接销售额','CPA']
     .some(k=>cols.indexOf(k)!==cols.lastIndexOf(k)))return {invalidColumns:true};
 const empty=grid.tBodies[0].querySelector('.dataTables_empty');
 if(empty){
   // A zero counter can accompany a failed request. Require a single visible, known empty row.
   if((infoText && total!==0) || grid.tBodies[0].rows.length!==1 || !empty.getClientRects().length ||
      empty.parentElement.innerText.trim()!=='没有匹配结果')return {invalidEmpty:true};
   return {facts,number:1,size,total:0,rows:[]};
 }
 if(!total)return null;
 for(const tr of grid.tBodies[0].rows){
   if(!tr.getClientRects().length)continue;
   if(tr.cells.length!==cols.length)return null;
   const cell=k=>tr.cells[cols.indexOf(k)];
   const row={};
   for(const name of [...moneyCodes,'归因窗口','归因状态','曝光量','点击','花费','广告销售额','直接销售额','广告订单','直接订单','广告销量','CPA','广告组合','服务状态','匹配方式','类型','投放']){
      const value=cell(name)?.innerText.trim();
      if(value && value.length<=240)row[name==='CurrencyCode'?'Currency Code':name]=value;
   }
   if(!tr.dataset.id){
     if(summary)return null;
     summary=row;
     continue;
   }
   row.id=tr.dataset.id;
   row.row_index=tr.sectionRowIndex;
   const word=cell(search);
   row.word=(word.querySelector('.twoLine')||word).innerText.trim();
   if(mode==='targets'){
     const lines=row.word.split('\n').map(s=>s.trim()).filter(Boolean);
     row.word=lines.shift();
     row.expression=lines.join(' · ').slice(0,180);
   }
   if(product||query){
     const a=cell('广告活动')?.querySelector('a[href*="profile_id"]'),g=cell('广告组')?.querySelector('a[href*="ad_group_id"]');
     if(!a||!g)return null;
     const u=new URL(a.href).searchParams,v=new URL(g.href).searchParams;
     if(u.get('profile_id')!==v.get('profile_id')||u.get('id')!==tr.dataset.campaign_id||v.get('ad_group_id')!==tr.dataset.group_id)return null;
     row.profile=u.get('profile_id');row['活动编号']=tr.dataset.campaign_id;
     row['广告活动']=a.innerText.trim();row.group_id=tr.dataset.group_id;row.group=g.innerText.trim();row['类型']='SP';
     if(product){
       const link=word.querySelector('a[href*="/dp/"]');
       row.word=link?.pathname.match(/\/dp\/([A-Za-z0-9]{10})(?:\/|$)/)?.[1]?.toUpperCase();
       if(!row.word||!word.innerText.toUpperCase().includes(row.word))return null;
       row.msku=cell('MSKU')?.innerText.trim().split('\n')[0].trim();
     } else {
       row.id=tr.dataset.target_id||'';
       row.source_key=tr.dataset.id;
       const a=word.querySelector('a.oneLine'),q=a&&new URL(a.href).searchParams.get("k");
       const label=(a||word).innerText.trim();
       row.word=q&&label.includes(q)?q:label.split('\n')[0].trim();
       row.target=cell('投放')?.innerText.trim().split('\n')[0].trim();
       row.bid=tr.querySelector('input.price[data-val_key=bid]')?.getAttribute('data-val');
     }
   }else if(!terms){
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
 return {facts,number,size,total,rows,summary};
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
        # 表头先于明细变化。旧行可能在整页导航时脱离，也可能被原地替换。
        first = page.locator(ROW).first
        old = first.element_handle() if first.count() else None
        try:
            target.click()
            page.wait_for_function(
                r"""name=>document.querySelector('.select-shop-contaign .shop-name')?.innerText.replace(/\s+/g,'')===name""",
                arg=label, timeout=GRID_TIMEOUT_MS,
            ).dispose()
            if old:
                from playwright.sync_api import Error as BrowserError

                try:
                    old.wait_for_element_state("hidden", timeout=GRID_TIMEOUT_MS)
                except BrowserError as exc:
                    # 导航可能在发起 hidden 等待之前已销毁旧 DOM。仅认可明确的脱离错误。
                    if "Element is not attached to the DOM" not in str(exc):
                        raise
        finally:
            if old:
                old.dispose()
    page.locator(ROW).first.wait_for(timeout=GRID_TIMEOUT_MS)
    guard(page, check, path)
    if selected(page) != label:
        raise unavailable("广告店铺切换未完成")


def check_mode(page, terms):
    if terms == "targets" and page.locator("#TargetType").input_value() != "target":
        raise unavailable("投放页没有选中商品投放")
    if not terms and "关键词" not in page.locator("#TargetType").evaluate("e=>e.selectedOptions[0].text"):
        raise unavailable("投放页没有选中关键词")


def query(page, days, terms, check, path, expected=None):
    # 切店时领星可能保留日期或重新加载选择器。已选中的同一时段无需再点。
    if expected is None or period(page) != expected:
        label = "昨天" if days == 1 else f"最近{days}天"
        choice = page.locator(".daterangepicker .ranges li:visible").filter(
            has_text=re.compile(r"^\s*" + label + r"\s*$")
        )
        for _ in range(3):
            guard(page, check, path)
            if not choice.count():
                page.locator("input.campaign-report-date:visible").click()
                page.wait_for_timeout(500)
            if choice.count() == 1:
                choice.click()
                break
        else:
            raise unavailable("广告明细页没有显示指定日期选项")
    dates = period(page)
    if (date.fromisoformat(dates[1]) - date.fromisoformat(dates[0])).days + 1 != days:
        raise unavailable("广告明细的日期范围不符")
    guard(page, check, path)
    if terms == "targets":
        picker = page.locator("#TargetType")
        if picker.input_value() != "target":
            picker.select_option("target", force=True)
    check_mode(page, terms)
    button = page.locator(
        "#Search:visible" if terms in ("products", "queries") else "button.btn-info:visible"
    ).filter(has_text=re.compile(r"^\s*" + ("查询" if terms and terms != "targets" else "搜索") + r"\s*$"))
    wait_for_redraw(page, button.click)
    pager = page.locator("select[name=contentTable_length]")
    # 广告商品、明细页含固定列副本、图片和编辑面板，限制单页 DOM 峰值。
    limit = "100"
    if (
        page.locator(ROW).count() >= int(pager.input_value())
        and int(pager.input_value()) < int(limit)
        and pager.locator(f'option[value="{limit}"]:enabled').count() == 1
    ):
        wait_for_redraw(page, lambda: pager.select_option(limit, force=True))
    # 默认按花费排序时，同额记录可能跨页漂移。先切到文本排序，再逐页核对。
    if page.locator(ROW).count() >= int(pager.input_value()):
        name = "ASIN" if terms == "products" else "用户搜索词" if terms in (True, "queries") else "投放"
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
    row = {"shop": shop, "site": site, "profile_id": pid}
    row.update(store_fields.attribution(raw))
    if code := ad_report_facts.currency_for(raw):
        row["currency"] = code
        if raw.get("_currency_source") == "ad_detail_display":
            row["currency_source"] = "ad_detail_display"
    if (original := store_fields.numeric(raw.get("_original_bid", ""), "bid")) is not None:
        row["original_bid"] = original
    if suggested := store_fields.text_value(raw.get("_original_suggested", ""), "suggested"):
        row["original_suggested"] = suggested
    for key, aliases in store_fields.REPORTS["campaign"].items():
        v = next((raw[a] for a in aliases if raw.get(a) not in (None, "")), None)
        if v is None:
            continue
        value = store_fields.text_value(v, key) if key in store_fields.TEXT else store_fields.numeric(v, key)
        if key == "ads_cost" and value is not None and value < 0:
            raise unavailable("广告花费为负，请核对调整明细")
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
        ("expression", "expression"),
    ):
        if value := store_fields.text_value(raw.get(col, ""), key):
            row[key] = value
    for key in ("id", "group_id"):
        if value := store_fields.text_value(raw.get(key, ""), "campaign_id"):
            row[key] = value
    if terms == "products":
        row["asin"] = store_fields.text_value(raw.get("word", ""), "asin")
        row["msku"] = store_fields.text_value(raw.get("msku", ""), "msku")
        if not row["asin"] or not row["msku"]:
            raise unavailable("广告商品缺少 ASIN 或 MSKU")
    if terms == "queries":
        row["target"] = store_fields.text_value(raw.get("target", ""), "word")
    if terms is True:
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
    if terms == "queries" and not row.get("id"):
        row["unassigned"] = "页面没有唯一投放 ID，仅可分析"
    if not row.get("word") or (terms not in (True, "queries") and not row.get("id")):
        raise unavailable("广告明细缺少可核对的词或记录编号")
    return store_fields.ratios(row)


def read_shop(page, terms, profile, path, dates, check):
    total = size = None
    summary = None
    rows, seen = [], set()
    number = 1
    while True:
        last = None
        for _ in range(20):
            guard(page, check, path)
            data = page.evaluate(READ, terms)
            if data and data.get("invalidColumns"):
                raise unavailable("广告明细列名重复，无法确认金额和计数归属")
            if data and data.get("invalidEmpty"):
                raise unavailable("广告明细没有可核对的空结果，请检查账号权限和报表状态")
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
        check_mode(page, terms)
        if selected(page) != profile[2] or dates != period(page):
            raise unavailable("广告明细的店铺或日期发生变化")
        ad_report_facts.apply(data, dates, profile=profile[0])
        current = data.get("summary") or {}
        if summary is not None and current != summary:
            raise unavailable("广告明细翻页时汇总发生变化")
        summary = current
        for raw in data["rows"]:
            row = normalize(raw, profile, terms)
            key = (
                (raw.get("source_key"), raw["id"], row["group_id"], row["word"])
                if terms == "queries"
                else raw["id"]
            )
            if key in seen:
                raise unavailable("广告明细出现重复记录")
            seen.add(key)
            rows.append(row)
        if len(rows) == total:
            codes = {r.get("currency") for r in rows}
            # 同一广告账户只读取同一份报表。汇总的数值和 $ 符号都可能在换币后保持不变。
            if len(codes) > 1:
                raise unavailable("同一店铺的广告明细币种不一致或部分缺失，请重新读取")
            if len(codes) == 1 and None not in codes:
                code = next(iter(codes))
                if ad_report_facts.currency_for(summary) not in ("", code):
                    raise unavailable("广告明细与汇总币种不一致")
                ad_report_facts.currency_for({**summary, "币种": code})
            for col, key in (
                ("曝光量", "impressions"),
                ("点击", "clicks"),
                ("花费", "ads_cost"),
                ("广告销售额", "ads_sales"),
                ("广告订单", "ads_orders"),
            ):
                if not rows or (key in store_fields.MONEY and (len(codes) != 1 or None in codes)):
                    continue
                value = summary.get(col, "")
                expected = store_fields.numeric(value, key)
                if expected is None:
                    if value not in ("", "-", "--", "—"):
                        raise unavailable(f"广告明细的{col}汇总格式无法核对")
                    continue
                actual = sum(Decimal(str(r[key])) for r in rows if key in r)
                if actual != Decimal(str(expected)):
                    raise unavailable(f"广告明细的{col}与店铺汇总不符")
            return rows, number
        wait_for_redraw(page, page.locator(".dataTables_paginate li.next:not(.disabled) a:visible").click)
        number += 1


def read_pages(erp, kind, check, progress):
    prefix = kind.split("_")[0]
    terms = {"keywords": False, "terms": True}.get(prefix, prefix)
    path = {
        "queries": site_browser.SP_SEARCH,
        "products": site_browser.SP_PRODUCTS,
        True: site_browser.TERM_PATH,
    }.get(terms, site_browser.TARGET_PATH)
    page = ads_grid.open_campaigns(erp, check)
    erp.goto("about:blank", wait_until="commit")
    guard(page, check)
    page.set_default_timeout(12000)
    with ads_grid.loading("打开明细页"):
        if terms in ("products", "queries"):
            if page.locator(f'a[data-href="{path}"]').count() != 1:
                raise unavailable("广告菜单缺少选中的报表")
            pid = page.locator(f'a[href*="{site_browser.TARGET_PATH}"]').first.evaluate(
                "a=>new URL(a.href).searchParams.get('profile_id')"
            )
            if not pid or not pid.isnumeric():
                raise unavailable("无法核对广告店铺")
            page.goto(site_browser.ADS_ORIGIN + path + "?profile_id=" + pid, wait_until="commit", timeout=26000)
        elif terms:
            entry = page.locator(f'a[href*="{path}"]').first
            if entry.evaluate("e=>e.origin+e.pathname") != site_browser.ADS_ORIGIN + path:
                raise unavailable("未找到领星搜索词分析入口")
            page.goto(site_browser.ADS_ORIGIN + path, wait_until="commit", timeout=26000)
        else:
            page.locator("ul.nav-tabs a:visible").filter(has_text=re.compile(r"^\s*投放\s*$")).click()
        page.wait_for_url(site_browser.ADS_ORIGIN + path + "*")
        page.locator(ROW).first.wait_for(timeout=GRID_TIMEOUT_MS)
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
            dates = query(page, WINDOWS[kind], terms, check, path, window)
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
