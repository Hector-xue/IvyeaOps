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
 const display_selected=!!selector?.value;
 const display_code=display_selected?code(selector.selectedOptions[0]):null;
 const details=Array.isArray(json?.data)?json.data.slice(1):[];
 const matchesProfile=item=>/^\d{1,24}$/.test(item?.profile_id)
   && String(item.profile_id)===String(req?.profile_id);
 const facts=dt?{
   display_selected,display_code,
   currency_conflict:selector!==null && req?.currency!=null && selector.value!==String(req.currency),
   same_draw:/^[1-9]\d*$/.test(req?.draw) && String(req.draw)===String(json?.draw),
   draw_conflict:req?.draw!=null && json?.draw!=null && String(req.draw)!==String(json.draw),
   detail_profiles_match:details.length>0&&details.every(matchesProfile),
   detail_profile_conflict:details.some(item=>item?.profile_id!=null&&!matchesProfile(item)),
   date:typeof req?.report_date==='string'?req.report_date.slice(0,40):null,
   success:[true,1,"1"].includes(json?.successful),
   count:Number(json?.recordsFiltered),
   reply_count:Array.isArray(json?.data)?json.data.length:null,
   reply_codes:Array.isArray(json?.data)?[...new Set(json.data.map(item=>
      /^[A-Z]{3}$/.test(item?.cur_currency)?item.cur_currency:'?'))]:[],
   profile:/^\d{1,24}$/.test(req?.profile_id)?String(req.profile_id):null,
   currency:display_selected && req?.currency!=null && selector.value===String(req.currency)?display_code:null
 }:display_selected?{display_selected,display_code,missing_request:true}:null;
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


def _detail_currency(data, facts):
    """明细使用本页的证据。显示金额的换算不证明竞价或建议竞价也已换算。"""
    if facts.get("detail_profile_conflict"):
        raise store_grid.unavailable("广告明细响应与所选店铺不符", "campaign")
    summary = data.get("summary") or {}
    selected = facts.get("currency")
    replies = facts.get("reply_codes", [])
    # 显示选择器和请求没有完成双向核对时，也不能拿行内显示币种给原币竞价定价。
    if selected or facts.get("display_selected"):
        for row in data["rows"]:
            for name in ("bid", "suggested"):
                if name in row:
                    row["_original_" + name] = row.pop(name)
    declarations = {currency_for(r) for r in [summary, *data["rows"]]} - {""}
    declarations.update(code for code in replies if code != "?")
    if facts.get("display_code"):
        declarations.add(facts["display_code"])
    if selected:
        declarations.add(selected)
    if len(declarations) > 1:
        raise store_grid.unavailable("广告明细行、汇总或响应币种不一致", "campaign")
    if not selected:
        return
    if not (selected in SUPPORTED and facts.get("same_draw") and facts.get("detail_profiles_match")
            and facts.get("reply_count") == len(data["rows"]) + 1 and replies == [selected]):
        return
    currency_for({**summary, "币种": selected})
    for row in data["rows"]:
        row["币种"] = selected
        row["_currency_source"] = "ad_detail_display"
        currency_for(row)


def apply(data, dates, *, profile=None, selected=None):
    facts = data.get("facts")
    if not facts or facts.get("missing_request"):
        if selected:
            raise store_grid.unavailable("广告显示币种缺少可核对的查询", "campaign")
        if profile and facts:
            _detail_currency(data, facts)
        return
    if facts.get("currency_conflict"):
        raise store_grid.unavailable("广告查询与选中币种不一致", "campaign")
    # 明细缺序号时不继承显示币种。序号明确不同则连计数也属于另一轮请求。
    if facts.get("draw_conflict"):
        raise store_grid.unavailable("广告报表请求序号与响应不一致", "campaign")
    if not facts["success"] or facts["count"] != data["total"]:
        raise store_grid.unavailable("广告请求未成功或返回条数与报表不一致", "campaign")
    if facts["date"] != " - ".join(dates):
        raise store_grid.unavailable("广告请求和页面的起止日期不一致", "campaign")
    if profile and profile != facts["profile"]:
        raise store_grid.unavailable("广告请求与选中的店铺不一致", "campaign")
    if profile and not selected:
        _detail_currency(data, facts)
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
