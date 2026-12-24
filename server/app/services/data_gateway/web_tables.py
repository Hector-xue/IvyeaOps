"""只读浏览器里当前可见、能与唯一表头对齐的单元格。未登记列不离开页面。"""
from __future__ import annotations

import re

# 固定列副本、隐藏行和虚拟列表中无法核对的行都不拼接。
_GRID = r"""({allowed,keys,limit})=>{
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
      .map(e=>text(e).replace(/\s*\/\s*/g,'/').replace(/\s*\n\s*/g,'/').replace(/(?<=[\u4e00-\u9fffA-Z0-9]) +(?=[\u4e00-\u9fff0-9])/g,''));
    if(!heads.some(h=>keys.includes(h)) || heads.length>100 || heads.some((h,i)=>allowed.includes(h)&&heads.indexOf(h)!==i))continue;
    const fields=heads.map((h,i)=>allowed.includes(h)?i:-1).filter(i=>i>=0);
    for (const row of table.querySelectorAll('tr,[role=row]')) {
      if(!visible(row)||row.closest('table,[role=table],[role=grid]')!==table)continue;
      const cells=[...row.querySelectorAll(':scope>td,:scope>[role=cell],:scope>[role=gridcell]')].filter(visible);
      if(!cells.length||cells.length!==heads.length||cells.some(c=>c.colSpan>1||c.rowSpan>1))continue;
      rows.push(Object.fromEntries(fields.map(i=>[heads[i],text(cells[i])])));
      if(rows.length>limit)return rows;
    }
  }
  return rows;
}"""


def _columns(provider, kind):
    from ivyea_agent.desk.member import mapping
    return [label for aliases in mapping.SOURCES[provider][kind].values() for label in aliases]


def listing_rows(page, labels, limit):
    columns = _columns("lingxing", "asin") + list(labels) + ["MSKU/FNSKU", "价格"]
    rows = page.evaluate(_GRID, {"allowed": columns, "keys": ["ASIN"], "limit": limit})
    for row in rows:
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
_MARKET = ("站点", "市场", "国家", "marketplace", "countryCode", "site")


def sprite_rows(page, kind, query, site):
    from ivyea_agent.desk.member import mapping

    keys = list(mapping.SOURCES["sellersprite"][kind][kind])
    allowed = _columns("sellersprite", kind) + list(_MARKET)
    if kind == "asin":
        keys.extend(_INFO)
        allowed.extend((*_INFO, *_SALES, *_CHILD))
    rows = page.evaluate(_GRID, {"allowed": allowed, "keys": keys, "limit": 120})
    if len(rows) > 120:
        return []
    return sprite_matches(rows, kind, query, site)


def sprite_matches(rows, kind, query, site):
    """商品信息里只认单独标出的 ASIN，销量与增长率同列时只认首行。"""
    from ivyea_agent.desk.member import mapping

    fields = mapping.SOURCES["sellersprite"][kind]
    sites = {s.casefold() for s in (site, mapping.DOMAINS[site], *mapping.SITES.get(site, ()))}
    matched = []
    for row in rows:
        ids = [row[k].casefold() for k in fields[kind] if k in row]
        if kind == "asin":
            for key in _INFO:
                for line in row.get(key, "").splitlines():
                    hit = re.fullmatch(r"(?:ASIN\s*[:：]?\s*)?([A-Z0-9]{10})", line.strip(), re.I)
                    if hit:
                        ids.append(hit[1].casefold())
        if not ids or set(ids) != {query.casefold()}:
            continue
        if any(row[k].casefold() not in sites for k in _MARKET if k in row):
            continue
        item = {k: v for k, v in row.items() if k not in _MARKET}
        item[kind] = query
        if kind == "asin":
            # 子体列缺失数值时，不能拿整组销量替代。
            names = [k for k in _CHILD if k in row] or [k for k in (*fields["est_sales"], *_SALES) if k in row]
            for key in fields["est_sales"]:
                item.pop(key, None)
            if len(names) == 1:
                value = row[names[0]].splitlines()
                if value and (len(value) == 1 or names[0] in (*_SALES, *_CHILD) and len(value) == 2
                              and re.fullmatch(r"[+−-]?[\d,.]+%|--?", value[1].strip())):
                    item["monthlySales"] = value[0].strip()
        matched.append(item)
    return matched
