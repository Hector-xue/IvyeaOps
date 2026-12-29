"""在受控拒绝或失败时给出反馈，刷新用户列表且不自动重发。"""
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize(("width","label","expected"), [
    (1440,"通过","用户不存在"),
    (390,"停用","用户不存在"),
    (768,"启用","用户不存在"),
    (390,"删除","账户操作暂时不可用"),
])
def test_admin_users_failure_feedback(page, width, label, expected):
    page.goto("/users", width, "&qaAdminFailure=1")
    page.wait("document.querySelectorAll('.usx tbody tr').length===4")
    page.js("""window.__dialogs=[];window.alert=s=>window.__dialogs.push(s);
        window.__confirmed=false;window.confirm=()=>window.__confirmed;""")
    click = f"Array.from(document.querySelectorAll('.usx-act button')).find(el=>el.innerText.trim()==='{label}').click()"
    if label=="删除":
        page.js(click)
        assert page.js("!window.__qaAdminFailures")
        page.js("window.__confirmed=true")
    page.js(click)
    page.wait("window.__qaAdminFailures===1")
    page.wait("window.__dialogs.length===1",timeout=3)
    assert expected in page.js("window.__dialogs[0]")
    page.wait("document.querySelectorAll('.usx tbody tr').length===4")
    assert page.js("window.__qaAdminFailures===1 && document.body.innerText.includes('待审批')")
    assert not page.errors
