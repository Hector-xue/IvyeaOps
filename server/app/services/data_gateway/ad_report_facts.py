"""只读已绘制的广告报表。只取查询期间、匹配判断和币种，不在浏览器外保留请求。"""

from app.core.errors import ServiceError
from app.services.report_currency import SUPPORTED
from . import store_fields, store_grid

CURRENCY_SELECTOR = 'select#ReportCurrency[name="currency"]'

# 与表格读取放在同一轮 evaluate。原始请求只作交叉核对，不单独证明响应币种。
_OPTION = r"""option => {
  if (!option || option.disabled) return null;
  const codes = new Set((option.textContent || "").match(/\b[A-Z]{3}\b/g) || []);
  if (/^[A-Z]{3}$/.test(option.value)) codes.add(option.value);
  return codes.size === 1 ? [...codes][0] : null;
}"""

FACTS = r"""
 const $ = window.jQuery;
 const dt=Array.from($?.fn?.dataTable?.settings||[]).find(x=>x.nTable===grid);
 const req=dt?.oAjaxData, json=dt?.json??dt?.jqXHR?.responseJSON;
 const selector=document.querySelector('select#ReportCurrency[name="currency"]');
 const code=""" + _OPTION + r""";
 const facts=dt?{
   date:typeof req?.report_date==='string'?req.report_date.slice(0,40):null,
   success:[true,1,"1"].includes(json?.successful),
   count:Number(json?.recordsFiltered),
   reply_count:Array.isArray(json?.data)?json.data.length:null,
   reply_codes:Array.isArray(json?.data)?[...new Set(json.data.map(item=>
      /^[A-Z]{3}$/.test(item?.cur_currency)?item.cur_currency:'?'))]:[],
   profile:/^\d{1,24}$/.test(req?.profile_id)?String(req.profile_id):null,
   currency:selector&&selector.value&&selector.value===String(req?.currency)
      ?code(selector.selectedOptions[0]):null
 }:null;
"""


def choose_currency(page, check):
    """活动报表在页面未明确显示币种时才使用经营设置。预算始终单独核对。"""
    from app.services.bi import sync

    selector = page.locator(CURRENCY_SELECTOR)
    if selector.count() != 1:
        return None
    settings = selector.evaluate("""e => {
      const code=""" + _OPTION + """;
      return {selected:code(e.selectedOptions[0]), codes:Array.from(e.options,code)};
    }""")
    if settings["selected"] in SUPPORTED:
        return settings["selected"]
    code = sync.currency()
    if settings["codes"].count(code) != 1:
        return None
    check()
    selector.select_option(index=settings["codes"].index(code), force=True)
    return code


def currency_for(row):
    try:
        return store_fields.currency_for("campaign", row)
    except ServiceError:
        # 只包裹纯字段解析，真实的授权/登录异常仍由浏览器守卫处理。
        raise store_grid.unavailable("广告金额或币种声明有冲突", "campaign") from None


def apply(data, dates, *, profile=None, selected=None):
    facts = data.get("facts")
    if not facts:
        if selected:
            raise store_grid.unavailable("广告显示币种缺少可核对的查询", "campaign")
        return
    if not facts["success"] or facts["count"] != data["total"]:
        raise store_grid.unavailable("广告请求未成功或返回条数与报表不一致", "campaign")
    if facts["date"] != " - ".join(dates):
        raise store_grid.unavailable("广告请求和页面的起止日期不一致", "campaign")
    if profile and profile != facts["profile"]:
        raise store_grid.unavailable("广告请求与选中的店铺不一致", "campaign")
    if selected and facts["currency"] != selected:
        raise store_grid.unavailable("广告查询与选中币种不一致", "campaign")
    if selected:
        # 当前 DataTables 响应在明细前还有一行汇总，同页每行均须明确声明显示币种。
        if facts["reply_count"] != len(data["rows"]) + 1 or facts["reply_codes"] != [selected]:
            raise store_grid.unavailable("广告活动响应与已显示的行数或币种不一致", "campaign")
        for row in data["rows"]:
            # 领星切换显示币种不换算预算。缺独立预算币种时不能用于跨币分析或调价。
            if "预算" in row:
                row["_original_budget"] = row.pop("预算")
            if currency_for(row) not in ("", selected):
                raise store_grid.unavailable("广告活动行与显示币种不一致", "campaign")
            row["币种"] = selected
            row["_currency_source"] = "ad_report_display"
            currency_for(row)
