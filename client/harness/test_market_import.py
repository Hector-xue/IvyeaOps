"""Market history imports give feedback even when transport succeeds."""
import json

import pytest
import test_digital_employee as digital


capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440])
def test_market_receipts(page, width):
    page.goto("/dashboard?tab=market", width)
    page.wait("[...document.querySelectorAll('.mt-actions button')].some(e=>e.innerText==='导入历史'&&!e.disabled)")
    page.js("""(() => {
       const orig=window.fetch;
       window.__tries=0;
       window.fetch=async (req,opts)=>{
         const url=new URL(req.url||req,location.href);
         if(url.pathname!=='/api/home/market-backfill') return orig.call(window,req,opts);
         window.__tries++;
         return new Response(JSON.stringify(window.__reply),{headers:{'Content-Type':'application/json'}});
       };
    })()""")
    missing=[]
    for n,(extra,message) in enumerate([
        ({"sales_error":"private"}, "未能导入历史"),
        ({"market_points":2,"asin_errors":1}, "部分数据未取得"),
        ({"asin_points":3}, "已导入 3 个历史数据点"),
        ({}, "没有新的历史数据点"),
    ], 1):
        response={"sv_error":None,"market_points":0,"asin_points":0,"asin_errors":0,**extra}
        page.js(f"window.__reply={json.dumps(response)}; "
                "[...document.querySelectorAll('.mt-actions button')].find(e=>e.innerText==='导入历史').click()")
        page.wait(f"window.__tries==={n} && [...document.querySelectorAll('.mt-actions button')]"
                  ".some(e=>e.innerText==='导入历史'&&!e.disabled)")
        text=page.js("document.body.innerText")
        assert "private" not in text
        if message not in text:
            missing.append(message)
    assert not missing, missing

@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("write_ok", [True, False])
def test_market_import_and_reload_receipts(page, width, write_ok):
    page.goto("/dashboard?tab=market", width)
    page.wait("[...document.querySelectorAll('.mt-actions button')].some(e=>e.innerText==='导入历史'&&!e.disabled)")
    page.js("window.__postOk=" + ("true" if write_ok else "false"))
    page.js("""(() => {
        const orig=window.fetch;
        window.__ops=[];
        window.fetch=async (req,opts)=>{
            const url=new URL(req.url||req,location.href);
            if(url.pathname==='/api/home/market-backfill'){
                window.__ops.push(opts.method);
                if(!window.__postOk)return new Response(null,{status:503});
                return new Response(JSON.stringify({sv_error:null,asin_errors:0,market_points:3,asin_points:1}),
                                    {headers:{'Content-Type':'application/json'}});
            }
            if(window.__ops.length && url.pathname==='/api/home/market-series'){
                window.__ops.push('GET');
                return new Response(null,{status:503});
            }
            return orig.call(window,req,opts);
        };
        [...document.querySelectorAll('.mt-actions button')].find(e=>e.innerText==='导入历史').click();
    })()""")
    page.wait("window.__ops.length && document.querySelector('.wb-toast') && "
              "[...document.querySelectorAll('.mt-actions button')].some(e=>e.innerText==='导入历史'&&!e.disabled)")
    alerts=page.js("document.querySelector('.wb-toasts').innerText")
    if write_ok:
        assert page.js("window.__ops") == ["POST", "GET"]
        assert "已导入 4 个历史数据点" in alerts
        assert "导入历史失败" not in alerts and "趋势刷新失败" in alerts, alerts
    else:
        assert page.js("window.__ops") == ["POST"]
        assert "导入历史失败" in alerts and "已导入" not in alerts


@pytest.mark.parametrize("action", ["立即记录", "拉近 31 天"])
def test_market_related_reload(page, action):
    page.goto("/dashboard?tab=market", 1440)
    page.wait("[...document.querySelectorAll('.mt-actions button')].some(e=>e.innerText==='立即记录'&&!e.disabled)")
    page.js("""(() => {
        const orig=window.fetch;
        window.__ops=[];
        window.fetch=async (req,opts)=>{
            const url=new URL(req.url||req,location.href);
            if(["/api/home/market-record","/api/home/market-daily-backfill"].includes(url.pathname)){
                window.__ops.push([opts.method,url.pathname]);
                return new Response(JSON.stringify({day:"2026-02-01",recorded_market:2,recorded_asin:1,
                    filled:31,days:31,node_id:"123",error:null}),{headers:{'Content-Type':'application/json'}});
            }
            if(window.__ops.length && url.pathname==='/api/home/market-series'){
                window.__ops.push("GET");
                return new Response(null,{status:503});
            }
            return orig.call(window,req,opts);
        };
    })()""")
    if action == "拉近 31 天":
        page.wait("document.querySelector('.mt-daily input')")
        page.js("""(() => {
            let el=document.querySelector('.mt-daily input');
            Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,'123');
            el.dispatchEvent(new Event('input',{bubbles:true}));
        })()""")
    button = "[...document.querySelectorAll('.mt-actions button,.mt-daily button')].find(e=>e.innerText==="+json.dumps(action)+"&&!e.disabled)"
    page.wait(button)
    page.js(button+".click()")
    page.wait("window.__ops.length===2 && ("+button+")")
    path = "record" if action=="立即记录" else "daily-backfill"
    assert page.js("window.__ops")==[["POST","/api/home/market-"+path],"GET"]
    alerts=page.js("document.querySelector('.wb-toasts')?.innerText||''")
    if action == "拉近 31 天":
        assert "已拉 31 天" in page.js("document.querySelector('.mt-daily-msg').innerText")
    assert "记录失败" not in alerts and "趋势刷新失败" in alerts, alerts


@pytest.mark.parametrize("write_failed", [True, False])
def test_market_error_receipt_then_failed_read(page, write_failed):
    page.goto("/dashboard?tab=market", 390)
    button = "[...document.querySelectorAll('.mt-actions button')].find(e=>e.innerText==='导入历史'&&!e.disabled)"
    page.wait(button)
    payload = {"market_points": 0 if write_failed else 3, "asin_points": 0, "sv_error": "source"}
    page.js("window.__marketResponse=" + json.dumps(payload))
    page.js("""(() => {
        const orig=window.fetch;
        window.__attempts=[];
        window.fetch=async (req,opts)=>{
            const url=new URL(req.url||req,location.href);
            if(url.pathname==='/api/home/market-backfill'){
                window.__attempts.push(opts.method);
                return new Response(JSON.stringify(window.__marketResponse),{headers:{'Content-Type':'application/json'}});
            }
            if(window.__attempts.length && url.pathname==='/api/home/market-series'){
                window.__attempts.push("GET");
                return new Response(null,{status:503});
            }
            return orig.call(window,req,opts);
        };
    })()""")
    page.js(button+".click()")
    page.wait("window.__attempts.length===2 && ("+button+")")
    alerts=page.js("document.querySelector('.wb-toasts').innerText")
    assert page.js("window.__attempts")==["POST","GET"]
    assert ("未能导入历史" if write_failed else "部分数据未取得") in alerts
    assert "趋势刷新失败" in alerts
    assert "无需重复提交" not in alerts, alerts
