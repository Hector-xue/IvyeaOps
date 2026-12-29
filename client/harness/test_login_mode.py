"""登录与注册切换支持键盘，无表单提交，保留各主题行内布局。"""
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


def _key(page, code, key, vk):
    kwargs = dict(key=key, code=code, windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk)
    page.call("Input.dispatchKeyEvent", type="keyDown", text={"Enter":"\r", "Space":" "}.get(code, ""), **kwargs)
    page.call("Input.dispatchKeyEvent", type="keyUp", **kwargs)


@pytest.mark.parametrize(("width","theme"), [(1440,"ivy-light"), (390,"zhumo-light"), (768,"quiet-dark")])
def test_login_mode_keyboard(page, width, theme):
    page.goto("/login", width, "&as=anon", theme=theme)
    page.wait("document.querySelector('.login-box h1')?.innerText==='欢迎回来'")
    page.js("""window.__submits=0;document.querySelector('.login-box').addEventListener('submit',
        e=>{window.__submits++;e.preventDefault()})""")
    for code,key,vk in (("Enter","Enter",13),("Space"," ",32)):
        for current,desired in (("注册一个","注册账号"),("去登录","欢迎回来")):
            page.js("document.querySelector('#login-pass').focus()")
            _key(page,"Tab","Tab",9)
            assert page.js("document.activeElement.innerText")==current
            assert page.js("""(()=>{const el=document.activeElement, box=el.getBoundingClientRect();
                return box.width>0 && box.width<120 && box.left>=0 && box.right<=innerWidth &&
                    getComputedStyle(el).borderTopWidth==='0px'})()""")
            _key(page,code,key,vk)
            page.wait(f"document.querySelector('.login-box h1')?.innerText==='{desired}'",timeout=3)
            assert page.js("window.__submits===0 && location.pathname==='/login'")
    page.click(".login-switch > *")
    page.wait("document.querySelector('.login-box h1')?.innerText==='注册账号'")
    assert not page.errors
