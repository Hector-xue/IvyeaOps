"""知识卡接口返回残缺数据时，不能把旧正文写到另一条卡片。"""
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440])
def test_incomplete_read_cannot_redirect_save(page, width):
    page.goto("/brain", width, "&tab=pages&qaBrain=1")
    digital.enter(page, ".brx-md", "lamp A")
    page.click(".brx-file-main")
    page.wait("document.body.innerText.includes('知识正文未返回')")
    page.click(".brx-editor-hd button")
    page.click(".brx-editor-hd button:last-child")
    assert page.js("document.querySelector('.brx-md').value") == "lamp A"
    assert not page.errors, page.errors
    page.wait("document.body.innerText.includes('请先选择')")
    assert not page.js("window.__qaWrites?.length")


@pytest.mark.parametrize("width", [390, 1440])
def test_partial_knowledge_reply_keeps_path_and_body(page, width):
    page.goto("/brain", width, "&tab=pages&qaBrain=1")
    page.wait("document.body.innerText.includes('知识正文未返回')")
    page.js("window.__qaRead='full'")
    page.click(".brx-file-main")
    page.wait("document.querySelector('.brx-md').value==='Initial QA'")
    target = page.js("document.querySelector('.brx-editor-path').innerText")
    digital.enter(page, ".brx-md", "lamp A")
    page.js("window.__qaRead='partial'")
    page.click(".brx-file:nth-of-type(2) .brx-file-main")
    page.wait("document.body.innerText.includes('知识正文未返回')")
    assert page.js("document.querySelector('.brx-md').value") == "lamp A"
    assert page.js("document.querySelector('.brx-editor-path').innerText") == target
    page.js("window.__qaMissingReceipt=true")
    page.click(".brx-editor-hd button")
    page.wait("document.body.innerText.includes('未确认保存')")
    assert "已保存到知识库目录" not in page.js("document.body.innerText")
    page.js("window.__qaMissingReceipt=false")
    page.click(".brx-editor-hd button")
    page.wait("document.body.innerText.includes('已保存到知识库目录')")
    assert page.js("window.__qaWrites") == [{"path": target, "content": "lamp A"}] * 2
    assert not page.errors


@pytest.mark.parametrize("replace", [False, True])
def test_late_knowledge_read_cannot_overwrite_draft(page, replace):
    page.goto("/brain", 390, "&tab=pages&qaBrain=1&qaLate=1")
    page.wait("window.__qaRelease")
    if replace:
        page.js("window.__qaRead='full'")
        page.click(".brx-file:nth-of-type(2) .brx-file-main")
        page.wait("document.querySelector('.brx-md').value==='Initial QA'")
    selected = page.js("document.querySelector('.brx-editor-path').innerText")
    digital.enter(page, ".brx-md", "lamp B")
    page.js("window.__qaRelease()")
    page.js("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))")
    assert page.js("document.querySelector('.brx-md').value") == "lamp B"
    assert page.js("document.querySelector('.brx-editor-path').innerText") == selected
    assert not page.errors
