"""Exercise the last history column using touch and native overflow on the final harness."""
from pathlib import Path
import sys
import pytest
from playwright.sync_api import expect

sys.path.insert(0, str(Path.cwd() / "harness"))
from test_skill_receipts import chromium, screen  # noqa: E402,F401


@pytest.mark.parametrize("screen", [390], indirect=True)
def test_delete_history_by_touch(screen):  # noqa: F811
    p = screen
    p.locator("button").filter(has_text="历史记录").filter(has_text="(4)").tap()
    rows = p.locator("tr").filter(has_text="fixture")
    expect(rows).to_have_count(4)
    target = rows.first.get_by_text("删", exact=True)
    p.evaluate("""() => {
      const row = document.querySelector('tbody tr');
      row.scrollIntoView({block:'center',inline:'start'});
    }""")
    p.wait_for_timeout(500)
    cdp = p.context.new_cdp_session(p)
    y = int(rows.first.bounding_box()["y"] + 14)
    assert 0 < y < 844
    for _ in range(3):
        if target.evaluate("el => el.getBoundingClientRect().right < 390"):
            break
        for i in range(10):
            cdp.send("Input.dispatchTouchEvent", {
                "type":"touchStart" if not i else "touchMove",
                "touchPoints":[{"x":310-i*28, "y":y}]
            })
            p.wait_for_timeout(24)
        cdp.send("Input.dispatchTouchEvent", {"type":"touchEnd","touchPoints":[]})
        p.wait_for_timeout(500)
    assert target.evaluate("""el => {
      const b=el.getBoundingClientRect()
      return b.left>=0 && b.right<=390 && el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))
    }""")
    p.evaluate("window.allowDelete=true")
    rect = target.bounding_box()
    p.touchscreen.tap(rect["x"]+rect["width"]/2, rect["y"]+rect["height"]/2)
    expect(rows).to_have_count(3)
    expect(rows.first).to_contain_text("失败")
    assert p.evaluate("requests.filter(x=>x[2]==='delete').map(x=>x[0])")==["/skill-tools/runs/empty"]
    assert p.evaluate("actions.filter(x=>x[0]==='touchstart' && x[2]==='删').length") == 1
