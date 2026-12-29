"""只读浏览器里当前可见、能与唯一表头对齐的单元格。未登记列不离开页面。"""
from __future__ import annotations

import re
from decimal import Decimal
from . import sprite_fields

# 固定列副本、隐藏行和虚拟列表中无法核对的行都不拼接。
_GRID = r"""({allowed,keys,limit},detail)=>{
  const visible=e=>e.getClientRects().length && getComputedStyle(e).visibility==='visible';
  const text=e=>e.innerText.trim();
  const rows=[];
  for (const table of document.querySelectorAll('table,[role=table],[role=grid]')) {
    if(!visible(table))continue;
    if(table.closest('.el-table__fixed,.el-table__fixed-right,.vxe-table--fixed-wrapper,.ant-table-fixed-left,.ant-table-fixed-right'))continue;
    let head=table;
    if(!table.querySelector('th,[role=columnheader]')){
      const grid=table.closest('.el-table,.vxe-table,.ant-table');
      const sibling=grid && [...grid.querySelectorAll('.el-table__header-wrapper table,.vxe-table--header-wrapper table,.ant-table-header table')].filter(visible);
      if(sibling?.length!==1)continue;
      head=sibling[0];
    }
    const heads=[...head.querySelectorAll('thead th,th[scope=col],[role=columnheader],tr:first-child>th')]
      .filter(e=>visible(e)&&!e.matches('.gutter,.col--gutter,.ant-table-cell-scrollbar'))
      .map(e=>text(e).replace(/^(产品信息|关键词)[\s/]*数据解释$/,'$1')
        .replace(/\s*\/\s*/g,'/').replace(/\s*\n\s*/g,'/')
        .replace(/(?<=[\u4e00-\u9fffA-Z0-9])[\u00a0 ]+(?=[\u4e00-\u9fff0-9])/g,''));
    if(!heads.some(h=>keys.includes(h)) || heads.length>100 || heads.some((h,i)=>allowed.includes(h)&&heads.indexOf(h)!==i))continue;
    const fields=heads.map((h,i)=>allowed.includes(h)?i:-1).filter(i=>i>=0);
    for (const row of table.querySelectorAll('tr,[role=row]')) {
      if(!visible(row)||row.closest('table,[role=table],[role=grid]')!==table)continue;
      const cells=[...row.querySelectorAll(':scope>td,:scope>[role=cell],:scope>[role=gridcell]')].filter(visible);
      if(!cells.length||cells.length!==heads.length||cells.some(c=>c.colSpan>1||c.rowSpan>1))continue;
      const values=Object.fromEntries(fields.map(i=>{
        // 关键词旁有标签、中文翻译和跳转按钮，只取网站单独标出的原词。
        if(heads[i]==='关键词'){
          const terms=[...cells[i].querySelectorAll('.cell .info .title span.el-tooltip')].filter(visible);
          if(terms.length)return [heads[i],terms.length===1?text(terms[0]):''];
        }
        return [heads[i],text(cells[i])];
      }));
      if(detail)values.__detail=detail(row);
      rows.push(values);
      if(rows.length>limit)return rows;
    }
  }
  return rows;
}"""


def _columns(provider, kind):
    from ivyea_agent.desk.member import mapping
    return [label for aliases in mapping.SOURCES[provider][kind].values() for label in aliases]


def listing_rows(page, labels, limit):
    from . import listing_grid
    columns = _columns("lingxing", "asin") + list(labels) + ["MSKU/FNSKU", "价格", *listing_grid.COMBINED]
    if page.locator(".vxe-table .vxe-table--fixed-left-wrapper:visible").count():
        rows = listing_grid.read(page, columns, limit)
    else:
        rows = page.evaluate(_GRID, {"allowed": columns, "keys": ["ASIN"], "limit": limit})
    for row in rows:
        listing_grid.unpack(row)
        if "MSKU/FNSKU" in row:
            # 保留空缺的第一行，不把只有 FNSKU 的单行当作 MSKU。
            parts = row.pop("MSKU/FNSKU").splitlines()
            if len(parts) == 2 and parts[0].strip("- ") and not ({"MSKU", "Merchant SKU"} & row.keys()):
                row["MSKU"] = parts[0].strip()
        if "价格" in row and not ({"Price", "售价"} & row.keys()):
            row["售价"] = row.pop("价格")
    return rows


_INFO = ("产品信息", "商品信息", "Product Information", "Product Info")
_SALES = ("月销量/增长率", "月销量/增长数/增长率", "Monthly Sales/Growth Rate")
_CHILD = ("子体月销量", "子体月销量/增长率", "Child Monthly Sales")
_UNITS = ("子体销量", "子体销量/子体销售额", "子体销量子体销售额")
_VOLUME = ("月搜索量/增长率", "月搜索量增长率")
_MARKET = ("站点", "市场", "国家", "marketplace", "countryCode", "site")


def sprite_rows(page, kind, query, site, stats=None):
    from ivyea_agent.desk.member import mapping

    keys = list(mapping.SOURCES["sellersprite"][kind][kind])
    allowed = _columns("sellersprite", kind) + list(_MARKET)
    if kind == "asin":
        keys.extend(_INFO)
        allowed.extend((*_INFO, *_SALES, *_CHILD, *_UNITS, *sprite_fields.PRODUCT))
    else:
        allowed.extend((*_VOLUME, *sprite_fields.KEYWORD))
    rows = page.evaluate(_GRID, {"allowed": allowed, "keys": keys, "limit": 120})
    if len(rows) > 120:
        return []
    # 当前查竞品表头没有写周期，必须另外确认筛选器。不能把历史月份当作最近 30 天。
    units = any(any(k in row for k in _UNITS) for row in rows)
    recent = False
    if units or kind == "asin" and any("销量(父)/增长率" in row for row in rows):
        selected = page.locator(".el-select.date-select:visible .el-select-dropdown__item.selected").all_text_contents()
        recent = len(selected) == 1 and re.sub(r"\s+", "", selected[0]) in {"最近30天", "近30天"}
    if stats is not None:
        stats.update(rows=len(rows), units=units, recent=recent)
    return sprite_matches(rows, kind, query, site, recent=recent, stats=stats)


def _first_metric(key, raw):
    lines = [s.strip() for s in raw.splitlines()]
    if key in _VOLUME:
        lines = [s for s in lines if s]
    if key in _UNITS[1:]:
        # 第二行是金额。缺第一行、单位模糊、仅剩一个数字时都不能推断件数。
        if len(lines) != 2 or not re.fullmatch(
            r"(?:[A-Z]{0,3}[$£€¥￥₹])?\s*\d[\d,]*(?:\.\d+)?[KM]?\+?|--?|N/A", lines[1], re.I
        ):
            return None
    elif len(lines) != 1 and not (
        len(lines) == 2 and key in (*_SALES, *_CHILD, *_VOLUME)
        and re.fullmatch(r"[+−-]?[\d,.]+%|--?", lines[1])
    ):
        return None
    return lines[0]


def _minimum_units(value):
    """卖家精灵子体购买量如 300+、8K+。只保留下限，绝不传给点估计字段。"""
    if not value or len(value) > 22:
        return None
    hit = re.fullmatch(r"([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+(?:\.[0-9]+)?)\s*([KM]?)\s*\+", value.upper())
    if not hit:
        return None
    n = Decimal(hit[1].replace(",", "")) * {"": 1, "K": 1000, "M": 1000000}[hit[2]]
    return int(n) if 0 < n < 10**12 and n == int(n) else None


def _product_ids(info):
    # 详情列会在子 ASIN 后显示“畅销”，下一行另有父 ASIN。标签与标识可因折行分开。
    text = re.sub(r"[\u200b\ufeff]", "", info)
    text = re.sub(r"(ASIN[ \t]*[:：]?)\s*\n\s*", r"\1 ", text, flags=re.I)
    for line in text.splitlines():
        hit = re.fullmatch(r"(?:(父体?|子体?)?\s*ASIN\s*[:：]?\s*)?([A-Z0-9]{10})(?:\s*畅\s*销)?", line.strip(), re.I)
        if hit:
            yield (hit[1] or "").startswith("父"), hit[2].casefold()


def sprite_matches(rows, kind, query, site, *, recent=False, stats=None):
    """商品信息里只认单独标出的 ASIN，销量与增长率同列时只认首行。"""
    from ivyea_agent.desk.member import mapping

    fields = mapping.SOURCES["sellersprite"][kind]
    sites = {s.casefold() for s in (site, mapping.DOMAINS[site], *mapping.SITES.get(site, ()))}
    matched = []
    if stats is not None:
        stats.update(parent=False, identified=0)
    for row in rows:
        if any(row[k].casefold() not in sites for k in _MARKET if k in row):
            continue
        ids = [row[k].casefold() for k in fields[kind] if k in row]
        parents = set()
        if kind == "asin":
            for key in _INFO:
                for parent, asin in _product_ids(row.get(key, "")):
                    if not parent:
                        ids.append(asin)
                    else:
                        parents.add(asin)
                        if stats is not None and asin == query.casefold():
                            stats["parent"] = True
        elif "关键词" in row and "\n" in row["关键词"]:
            ids = [row["关键词"].splitlines()[0].strip().casefold()]
        if stats is not None and ids:
            stats["identified"] += 1
        if not ids or set(ids) != {query.casefold()}:
            continue
        item = {k: v for k, v in row.items() if k not in _MARKET}
        item[kind] = query
        item.update(sprite_fields.fields(row, kind, recent))
        if "review_count" in item:
            item["reviews"] = item.pop("review_count")
        if len(parents) == 1:
            item["parent_asin"] = parents.pop().upper()
        if kind == "asin":
            # 子体列缺失数值时，不能拿整组销量替代。
            names = [k for k in (*_CHILD, *_UNITS) if k in row] or [
                k for k in (*fields["est_sales"], *_SALES) if k in row]
            for key in fields["est_sales"]:
                item.pop(key, None)
            if len(names) == 1 and (names[0] not in _UNITS or recent):
                value = _first_metric(names[0], row[names[0]])
                if names[0] in (*_UNITS, *_CHILD) and (minimum := _minimum_units(value)) is not None:
                    item["est_sales_min"] = minimum
                elif value is not None:
                    item["monthlySales"] = value
                if names[0] in _UNITS[1:] and value is not None:
                    amount = row[names[0]].splitlines()[1].strip()
                    floor = _minimum_units(re.sub(r"^(?:[A-Z]{0,3}[$£€¥￥₹])\s*", "", amount))
                    if floor:
                        item["child_revenue_min"] = floor
        elif any(k in row for k in _VOLUME):
            names = [k for k in (*fields["monthly_search_volume"], *_VOLUME) if k in row]
            for key in fields["monthly_search_volume"]:
                item.pop(key, None)
            if len(names) == 1:
                value = _first_metric(names[0], row[names[0]])
                if value is not None:
                    item["monthlySearchVolume"] = value
        matched.append(item)
    return matched
