"""外观设置有明确选中标识。刷新后仍能从界面和辅助属性辨认。"""
import pytest

import test_digital_employee as digital

capture_dir=digital.capture_dir
page=digital.page


@pytest.mark.parametrize(("width","theme"),[(390,"zhumo-light"),(1440,"ivy-light"),(768,"quiet-dark")])
def test_preferences_have_a_visible_selected_state(page,width,theme):
    page.goto("/hub-settings%23appearance",width,theme=theme)
    page.wait("document.querySelectorAll('#appearance .hs-test-btn').length>=6")
    page.js("""for (const name of ['大','中等','始终品牌原色']) {
        const el=[...document.querySelectorAll('#appearance .hs-test-btn')].find(e=>e.innerText.trim()===name);
        el.click();
    }""")
    assert page.js("['zoom','weight','logo'].map(k=>localStorage.getItem('ivyea-ops.ui.'+k))")==["1.15","500","brand"]
    page.js("window.__beforePrefReload=true")
    page.call("Page.reload")
    page.wait("!window.__beforePrefReload && document.querySelectorAll('#appearance .hs-test-btn').length>=6")
    page.call("Input.dispatchMouseEvent",type="mouseMoved",x=0,y=0)
    groups=page.js("""(async()=>{
        await document.fonts.ready;
        await new Promise(resolve=>setTimeout(resolve,500));
        return [...document.querySelectorAll('#appearance .hs-test-row')].map(r=>
            [...r.querySelectorAll('button.hs-test-btn')].map(e=>{
                const s=getComputedStyle(e);
                return {name:e.innerText.trim(),pressed:e.getAttribute('aria-pressed'),inline:!!e.style.color,
                    style:[s.color,s.backgroundColor,s.backgroundImage,s.border,s.fontWeight,s.boxShadow,s.outline,
                           s.textDecoration,getComputedStyle(e,'::before').content,getComputedStyle(e,'::after').content]};
            })).filter(g=>g.length>1);
    })()""")
    assert len(groups)==3,groups
    same=[]
    for group,name in zip(groups,["大","中等","始终品牌原色"]):
        active,=[e for e in group if e["name"]==name]
        other=[e for e in group if e["name"]!=name]
        if any(e["style"]==active["style"] for e in other):
            same.append(name)
    assert not same,same
    for group,name in zip(groups,["大","中等","始终品牌原色"]):
        assert [b["name"] for b in group if b["pressed"]=="true"]==[name]
        assert all(b["pressed"]=="false" for b in group if b["name"]!=name)
    assert not page.errors
