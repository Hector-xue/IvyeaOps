"""手机账号卡应给出完整邮箱，避免同名前缀造成授权目标不清。"""
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize(("width","theme"), [(320,"ivy-light"), (390,"zhumo-light"), (680,"quiet-dark")])
def test_account_card_shows_full_email(page, width, theme):
    page.goto("/users", width, theme=theme)
    page.wait("document.querySelectorAll('.usx-email').length===4")
    # Only the width of a real user's value changes. Reuse the actual card DOM and computed styles.
    measured=page.js("""(async()=>{
        const el=document.querySelector('.usx-email');
        const email="member-with-a-long-prefix.and-a-unique-suffix@example.invalid";
        el.textContent=email;
        await document.fonts.ready;
        const cell=el.closest('td'), card=el.closest('.usx-card');
        const range=document.createRange();
        range.selectNodeContents(el);
        const rects=[...range.getClientRects()].map(r=>[r.left,r.right,r.top,r.bottom]);
        const [left,right,bottom]=[cell.getBoundingClientRect().left,
            Math.min(cell.getBoundingClientRect().right,card.getBoundingClientRect().right,innerWidth),
            cell.getBoundingClientRect().bottom];
        return {email:el.innerText===email,rects,left,right,bottom};
    })()""")
    assert measured["email"] and measured["rects"]
    assert all(left>=measured["left"]-1 and right<=measured["right"]+1 and bottom<=measured["bottom"]+1
               for left,right,top,bottom in measured["rects"]), measured
    assert not page.errors
