"""Keyword watchlist totals and rows must distinguish a measured zero from unavailable data."""
import json

import pytest
import test_digital_employee as digital


capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440])
def test_keyword_monitor_summary(page, width):
    page.goto("/dashboard?tab=market", width)
    page.wait("[...document.querySelectorAll('.dsx-tab')].some(e=>e.innerText.trim()==='关键词')")
    page.js("""(() => {
        const fallback = window.fetch;
        window.__watch = [];
        window.__choose = title => [...document.querySelectorAll('.dsx-tab')]
            .find(e=>e.innerText.trim()===title).click();
        window.fetch = async (req,opts) => {
            const url=new URL(req.url||req,location.href);
            if(url.pathname!=='/api/home/keywords') return fallback.call(window,req,opts);
            window.__watch.push(url.searchParams.get('data_source'));
            const rows=window.__values.map((v,i)=>({
                id:'K'+i, keyword:'lamp '+i, marketplace:'US', data_source:'sorftime',
                label:'', ts:1780000000000, data_ts:1780000000000,
                data:{detail:{data:{monthly_search_volume:v,competitionIndex:v,
                    recommended_cpc_bid:v,purchaseRate:v===null?null:v/100}},trend:null},
            }));
            return new Response(JSON.stringify(rows),{headers:{'Content-Type':'application/json'}});
        };
    })()""")
    errors = []
    for values, total, competition, cpc in [
        ([0], "0", "0", "$0.00"),
        ([None], "—", "—", "—"),
        ([0, 10], "10", "5", "$5.00"),
        ([0, None], "0", "0", "$0.00"),
        ([None, 10], "10", "10", "$10.00"),
    ]:
        page.js(f"window.__values={json.dumps(values)}; window.__choose('关键词')")
        page.wait("document.querySelectorAll('.kw-tbl tbody tr').length===window.__values.length && "
                  "document.querySelectorAll('.kw-tbl tbody tr td b').length===window.__values.length")
        result = page.js("""(()=>({
            stats:Object.fromEntries([...document.querySelectorAll('.dsx-stat')].map(el=>[
                el.querySelector('.dsx-metric-label').innerText.trim(),
                el.querySelector('.dsx-metric-value').innerText.trim()])),
            rows:[...document.querySelectorAll('.kw-tbl tbody tr')].map(r=>[
                r.querySelector('.kw-text').innerText.trim(),
                ...[...r.cells].slice(1,5).map(td=>td.innerText.trim())])
        }))()""")
        stat = result["stats"]
        assert stat["监控词"] == str(len(values))
        assert stat["已加载"] == f"{len(values)}/{len(values)}"
        assert stat["平均竞争指数"] == competition
        assert stat["平均 CPC"] == cpc
        details = {row[0]: row[1:] for row in result["rows"]}
        for i, value in enumerate(values):
            expected = ["—"] * 4 if value is None else [
                str(value), str(value), f"${value:.2f}", f"{value:.1f}%"
            ]
            assert details[f"lamp {i}"] == expected
        if stat["合计月搜索"] != total:
            errors.append([values, stat["合计月搜索"], total])
        page.js("window.__choose('大盘')")
        page.wait("!document.querySelector('.kw-tbl')")
    sources = page.js("window.__watch")
    assert len(sources) >= 5 and set(sources) == {"sorftime"}
    assert not page.errors
    assert not errors, errors
