"""按供应商实际日期核对，两个最近七天可能不同。"""

import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440])
def test_ad_report_period(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="""
      window.__metricSnapshot=async url=>{
        if (!url.endsWith('/lingxing-reports/keywords_7d')) return;
        await new Promise(resolve=>setTimeout(resolve,500));
        return {kind:'keywords_7d',fetched:1794096000,period:['2026-11-29','2026-12-05'],
          rows:[{shop:'演示',site:'US',currency:'CAD',word:'lamp',ads_cost:23,ads_sales:120}]};
      }
    """)
    page.goto("/store", width, "&gw=shop&source=web&tab=ads")
    page.wait("document.querySelector('.ads-tbl')")

    def select(label):
        page.js("[...document.querySelectorAll('.ads-toolbar button')].find(b=>b.innerText.trim()==='" + label + "').click()")
        page.wait("document.querySelector('.ads-words')")

    select("关键词投放")
    page.wait("document.querySelector('.ads-board').innerText.includes('日期不同')")
    assert page.js("document.querySelector('.stock-count').innerText.includes('2026-11-29 至 2026-12-05')")
    assert page.js("document.querySelector('.ads-asof').innerText.includes('2026-12-01 至 2026-12-07')")
    page.capture("ad-different-period-" + str(width), ".ads-board")
    select("用户搜索词")
    page.wait("document.querySelector('.ads-words').innerText.includes('reading light')")
    assert not page.js("document.querySelector('.ads-board').innerText.includes('日期不同')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [390, 1440])
def test_ad_profile_unknown_is_not_zero(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="""
      window.__metricSnapshot=url=>url.endsWith('/operations/profile')?{
        period:['2026-12-01','2026-12-07'],finance_period:['2026-11-29','2026-12-05'],
        settlement:{sales:98,currency:'CAD'},market:{},products:[{campaign:'示例',ads_cost:10}],
        queries:[],keywords:[],targets:[],ad_notes:{keywords:'明细与广告商品日期不同，未关联。'},
        fetched:{products:123,keywords:123}
      }:undefined;
    """)
    page.goto("/store", width, "&gw=shop&source=web&tab=inventory")
    page.click(".stp-drill summary")
    page.wait("document.querySelector('.stp-panel .wop select')?.options.length>1")
    page.js("""(()=>{let s=document.querySelector('.stp-panel .wop select');
        s.selectedIndex=1;s.dispatchEvent(new Event('change',{bubbles:true}))})()""")
    page.wait("document.querySelector('.stp-panel .wop').innerText.includes('日期不同')")
    assert page.js("document.querySelector('.stp-panel .wop').innerText.includes('CAD')")
    assert page.js("!document.querySelector('.stp-panel .wop').innerText.includes('关键词 · 0')")
    page.js("[...document.querySelectorAll('.stp-panel .wop button')].find(b=>b.innerText.includes('广告商品')).click()")
    page.wait("document.querySelector('.stp-panel .wop table')?.innerText.includes('币种待核实')")
    page.capture("ad-profile-" + str(width), ".stp-panel .wop")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [390, 1440])
def test_unknown_amounts_are_not_ranked(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=r"""
      window.__metricSnapshot=url=>{
        if(!/lingxing-reports\/(terms_7d|settlement)$/.test(url))return;
        return {kind:url.split('/').at(-1),fetched:1794096000,period:['2026-12-01','2026-12-07'],
          rows:[{word:'first',msku:'first',shop:'A',site:'US',ads_cost:2,clicks:2},
                {word:'second',msku:'second',shop:'B',site:'CA',ads_cost:99,clicks:7}]};
      }
    """)
    page.goto("/store", width, "&gw=shop&source=web&tab=ads")
    page.wait("document.querySelector('.ads-tbl')")
    page.js("[...document.querySelectorAll('.ads-toolbar button')].find(b=>b.innerText.trim()==='用户搜索词').click()")
    page.wait("document.querySelector('.ads-words tbody td b')?.innerText==='first'")
    page.js("[...document.querySelectorAll('.ads-words thead button')].find(b=>b.innerText.trim()==='点击').click()")
    page.wait("document.querySelector('.ads-words tbody td b')?.innerText==='second'")
    page.js("[...document.querySelectorAll('.stp-drill summary')].find(s=>s.innerText.includes('MSKU')).click()")
    page.wait("document.querySelector('.srep-scroll tbody td strong')?.innerText==='first'")
    assert page.js("[...document.querySelectorAll('.srep-scroll thead button')].find(b=>b.innerText.includes('广告花费')).disabled")
    assert not page.errors, page.errors
