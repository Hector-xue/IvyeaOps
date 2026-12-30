"""从卖家精灵可见的亚马逊榜单链接校验节点与排名，按页读取同一筛选条件。"""
from __future__ import annotations

import json
import re
import time
import zlib
from urllib.parse import parse_qs, urlencode, urlsplit

from app.core.errors import ServiceError
from . import member, site_browser, sprite_fields, sprite_research, web_tables
from .web_query import ReadUnavailable, ensure_sprite_result

TARGET = "https://www.sellersprite.com/v3/product-research"
PERIOD = "bsr_sales_nearly"
PATH = re.compile(r"[1-9][0-9]{0,14}(?::[1-9][0-9]{0,14}){0,14}")
# 限制翻页规模。榜单注明实际覆盖范围，未读到的排名不推断。
# 真实类目页的页长控件为 100。传不支持的页长可能只得到空表框架。
NODE_SIZE = 100
NODE_ROWS = 2000
NODE_PAGES = 40  # 若网页改用较小页长，仍按实际覆盖计数。
TERM_PAGES = 3

# 详情必须紧邻这条商品行。只返回类目路径、榜单节点与名次，网站链接不作为下一次导航地址。
_DETAIL = r"""row=>{
 const tr=row.nextElementSibling;
 if(!tr||!tr.getClientRects().length||tr.cells.length!==1||tr.cells[0].colSpan<=1)return null;
 const paths=[],ranks=[];
 for(const a of tr.querySelectorAll('a[href]')){
   if(!a.getClientRects().length||a.origin!=='https://www.sellersprite.com'||a.pathname!=='/v3/product-research')continue;
   const p=new URL(a.href).searchParams;
   if(p.get('market')!==arg.site||p.get('monthName')!=='bsr_sales_nearly')continue;
   try{
     const nodes=JSON.parse(p.get('nodeIdPaths'));
     if(Array.isArray(nodes)&&nodes.length===1&&typeof nodes[0]==='string'&&nodes[0].length<=240)
       paths.push([nodes[0],a.innerText.trim().slice(0,120)]);
   }catch{}
 }
 for(const rank of tr.querySelectorAll('.product-rank > *')){
   const a=rank.querySelector('a[href]');
   if(!rank.getClientRects().length||!a||a.protocol!=='https:'||![arg.domain,'www.'+arg.domain].includes(a.host))continue;
   const link=a.pathname.match(/^\/gp\/bestsellers\/(?:[^/]+\/)?(\d+)\/?$/);
   const m=rank.innerText.trim().match(/^#([\d,]+)\s+in\s+(.+?)\s*$/i);
   if(link&&m)ranks.push([link[1],m[1],m[2].trim().slice(0,120)]);
 }
 return {paths,ranks};
}"""
_GRID = "arg=>(" + web_tables._GRID + ")(arg," + _DETAIL + ")"


def detail(meta, site):
    if not meta or not meta["paths"]:
        return {}
    paths = meta["paths"]
    path, label = paths[-1]
    if (not PATH.fullmatch(path) or not sprite_fields.valid_text("name", label)
            or any(not path.startswith(p + ":") for p, _ in paths[:-1])):
        return {}
    node = path.split(":")[-1]
    ranks = {(int(n.replace(",", "")), title) for key, n, title in meta["ranks"]
             if key == node and re.fullmatch(r"[1-9]\d{0,8}|[1-9]\d{0,2}(?:,\d{3}){1,2}", n)
             and sprite_fields.valid_text("name", title)}
    out = {"path": path, "category_name": label}
    if len(ranks) == 1:
        out["category_rank"], out["category_name"] = ranks.pop()
    return out


def _guard(page, site, check):
    from ivyea_agent.desk.member import browser, mapping

    check()
    try:
        browser.guard(page, "sellersprite", site, verify_site=False)
        ensure_sprite_result(page)
        if mapping.page_path("sellersprite", page.url) != TARGET:
            raise ReadUnavailable(409, "已离开选产品页面，请核对账号权限")
    except browser.Halt as exc:
        site_browser.check_warning(exc)
        if any(word in str(exc) for word in ("登录", "验证", "警告")):
            raise ServiceError(409, "卖家精灵要求登录或验证，请在我的账号重新授权") from None
        raise ReadUnavailable(409, "请核对卖家精灵页面或站点") from None
    except ValueError:
        raise ReadUnavailable(409, "请核对卖家精灵工具路径") from None


def _ready(page, site, number, *, query="", path="", sorted_page=True):
    from ivyea_agent.desk.member import mapping

    params = parse_qs(urlsplit(page.url).query)
    expected = {"market": site, "monthName": PERIOD, "page": str(number)}
    if query:
        expected["keywords"] = query
        if sprite_research.exact_option(page).locator("input:checked").count() != 1:
            return False
    else:
        expected.update(filterSub="true", symbolFlag="false")
    if sorted_page:
        expected.update({"order[field]": "amz_unit" if query else "bsr_rank", "order[desc]": "true" if query else "false"})
    if any(params.get(k) != [v] for k, v in expected.items()):
        return False
    if not query and params.get("keywords"):
        return False
    if params.get("nodeIdPaths") != [json.dumps([path] if path else [])]:
        return False
    selected = {s.strip() for s in page.locator(".type-wrap button.active:visible").all_inner_texts()}
    return (bool(selected.intersection([site, *mapping.SITES.get(site, ())]))
            and any(re.fullmatch(r"最近\s*30\s*天", text) for text in selected)
            and not page.get_by_text("未登录", exact=True).first.is_visible())


def _batch(page, site, check, number, offset, previous, **filters):
    from ivyea_agent.desk.member import mapping

    end = time.monotonic() + 65
    last = None
    while time.monotonic() < end:
        page.wait_for_timeout(450)
        _guard(page, site, check)
        if page.locator(".el-loading-mask:visible").count() or not _ready(page, site, number, **filters):
            last = None
            continue
        texts = page.locator(".el-pagination:visible").all_inner_texts()
        bounds = re.search(r"([\d,]+)\s*-\s*([\d,]+)\s*/\s*([\d,]+)", texts[0]) if len(texts) == 1 else None
        if not bounds:
            last = None
            continue
        first, tail, total = (int(n.replace(",", "")) for n in bounds.groups())
        if first != offset + 1 or tail < first or tail > total:
            last = None
            continue
        grid = sprite_research._raw(page, _GRID, site=site, domain=mapping.DOMAINS[site])
        signature = site_browser.grid_signature(grid)
        if len(grid) != tail - offset or signature == previous:
            last = None
            del grid
            continue
        if (signature, total) == last:
            return grid, total
        last = signature, total
        del grid
    if page.get_by_text("未登录", exact=True).first.is_visible():
        raise site_browser.LoginExpired(409, "卖家精灵要求登录，请重新授权")
    raise ReadUnavailable(409, f"第 {number} 页未能核对站点、匹配方式或表格，请稍后刷新")


def _category_page(page, site, check, path):
    if not PATH.fullmatch(path):
        raise ReadUnavailable(422, "请核对商品类目")
    params = {"market": site, "monthName": PERIOD, "nodeIdPaths": json.dumps([path]),
              "size": NODE_SIZE, "page": 1, "filterSub": "true", "symbolFlag": "false"}
    check()
    page.goto(TARGET + "?" + urlencode(params), wait_until="domcontentloaded", timeout=30000)
    _batch(page, site, check, 1, 0, None, path=path, sorted_page=False)
    # 工具页初始化会将 URL 中的排序还原成子体销量。使用页面控件设置，并核对每一页。
    selectors = page.locator(".filter-sort-popover .el-select:visible")
    for i, name in enumerate(("BSR排名", "升序")):
        _guard(page, site, check)
        if selectors.nth(i).locator("input").input_value() != name:
            selectors.nth(i).click()
            page.locator(".el-select-dropdown:visible .el-select-dropdown__item").filter(
                has_text=re.compile(r"^\s*" + name + r"\s*$")).click()
            page.wait_for_timeout(350)
    _guard(page, site, check)
    site_browser.prepare_sprite_page(page, check)
    page.locator(".filter-sort-popover:visible").get_by_text("确定", exact=True).click()


def collect(page, site, check, progress, *, query="", path="", batches=None):
    if query:
        sprite_research._lookup(page, query, site, check)
    else:
        _category_page(page, site, check, path)
    limit = TERM_PAGES if query else NODE_PAGES
    items, total, offset, before = [], None, 0, None
    seen_asins = set()
    for number in range(1, limit + 1):
        grid, size = _batch(page, site, check, number, offset, before, query=query, path=path)
        # 无供应商快照标记。已发现结果集漂移就不能继续拼接。
        if total is not None and size != total:
            raise ReadUnavailable(409, "商品总数在翻页时变化，已保留上次记录")
        if path and offset + len(grid) > NODE_ROWS:
            raise ReadUnavailable(409, "类目榜分页跨过读取上限，未发布不完整的分页")
        total = size
        offset += len(grid)
        # 跨页父体重复是正常变体。缺父体销量等行会被 _items 筛掉，先查原表子体。
        page_ids = set()
        for row in grid:
            ids = sprite_research._child_ids(row)
            if len(ids) == 1:
                if ids & page_ids or ids & seen_asins:
                    raise ReadUnavailable(409, "商品分页存在重复子体，已保留上次记录")
                page_ids.update(ids)
        data = sprite_research._items(grid, site, detail)
        # 兼容由字段适配器识别出的其他商品列。
        for row in data:
            if row["asin"] in seen_asins:
                raise ReadUnavailable(409, "商品分页存在重复子体，已保留上次记录")
            seen_asins.add(row["asin"])
        seen_asins.update(page_ids)
        progress(number, offset, total)
        if path and not any(x.get("path") == path and x.get("category_rank") for x in data) and number == 1:
            raise ReadUnavailable(409, "网页未显示该节点的小类排名，已保留上次记录")
        if batches is None:
            items.extend(data)
        else:
            batches.append(zlib.compress(json.dumps(data, ensure_ascii=False).encode(), 1))
        del data
        if offset == total or number == limit or (path and offset >= NODE_ROWS):
            break
        _guard(page, site, check)
        nxt = page.locator(".el-pagination:visible button.btn-next:visible:enabled")
        if nxt.count() != 1:
            raise ReadUnavailable(409, "未找到下一页，已保留上次记录")
        before = site_browser.grid_signature(grid)
        del grid
        site_browser.prepare_sprite_page(page, check)
        nxt.evaluate("e=>e.scrollIntoView({block:'center',behavior:'instant'})")
        check()
        nxt.click(timeout=20000)
    return {"items": items, "pages": number, "scanned": offset, "available": total, "changing": False}


async def fetch(grant, site, progress, *, query="", path=""):
    if not member.direct(member.SPRITE, grant) or site not in member.SITES or bool(query) == bool(path):
        raise ServiceError(409, "请核对卖家精灵账号、站点和类目")
    if query:
        sprite_research.validate(query)

    def read(session, check):
        saved = json.loads(session)
        try:
            batches = []
            with site_browser.window(member.SPRITE, storage=saved["storage"]) as page:
                result = collect(page, site, check, progress, query=query, path=path, batches=batches)
                check()
                saved["storage"] = site_browser.capture_session("sellersprite", page)
            for block in batches:
                check()
                result["items"].extend(json.loads(zlib.decompress(block)))
            return result, json.dumps(saved, ensure_ascii=False)
        except ServiceError:
            raise
        except Exception as exc:
            raise ReadUnavailable(409, "卖家精灵商品榜读取中断，请稍后重试") from exc

    claim = member._reserve(member.SPRITE, grant, time.time())
    return await member._browser(member.SPRITE, grant, claim, read, timeout=720)
