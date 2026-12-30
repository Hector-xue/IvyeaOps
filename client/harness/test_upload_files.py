"""任务台和服务器终端的真实上传入口，假回执只在验证台启用。"""
import base64
import json
from io import BytesIO
from zipfile import ZipFile

import pytest

import test_digital_employee as d

capture_dir = d.capture_dir
page = d.page


def submit(page, selector, name, event="change"):
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        z.writestr("sample.txt", "file body")
    fixture = json.dumps([selector, name, base64.b64encode(buf.getvalue()).decode(), event])
    page.js("""(() => {
      const [selector, name, body, event] = %s;
      const dt = new DataTransfer(), el = document.querySelector(selector);
      dt.items.add(new File([Uint8Array.from(atob(body), c => c.charCodeAt(0))], name, {type:"application/zip"}));
      if (event === "change") {
        if (el.accept) throw new Error("选择框仍限制格式");
        el.files = dt.files;
        el.dispatchEvent(new Event(event, { bubbles: true }));
      } else {
        el.dispatchEvent(new DragEvent(event, { bubbles: true, cancelable: true, dataTransfer: dt }));
      }
    })()""" % fixture)


@pytest.mark.parametrize("width", [1280, 390])
def test_file_upload(page, width):
    for route in ("console", "terminal"):
        page.goto("/" + route, width, "&qaUpload=1", height=844)
        console = route == "console"
        selector = ".cc-composer input[type=file]" if console else ".terminal-workbench-page input[type=file],.tmx-tb input[type=file]"
        page.wait(f"document.querySelector('{selector}')")
        page.js("window.__holdUpload=true")
        if not console and width < 500:
            page.click("button.terminal-unified-chip:last-of-type")
            page.wait("document.querySelector('.terminal-mobile-sheet')?.innerText.includes('上传文件')")
            page.click(".terminal-mobile-sheet button:last-child")
        submit(page, selector, "上传测试-文件原件示例.zip")
        page.wait("document.querySelector('progress[aria-label=文件上传进度]')?.value===46")
        page.js("window.__holdUpload=false")
        receipt = ".cc-doc" if console else ".th-upload-toast"
        page.wait(f"document.querySelector('{receipt}')?.innerText.includes('复制路径')")
        assert page.js(f"document.querySelector('{receipt}')?.innerText.includes('.zip')")
        assert page.js("window.__uploadRoute") == ("/ivyea-agent/session-files" if console else "/terminal/upload-file")
        assert page.js("window.__uploadSignature") == [80, 75, 3, 4]
        assert page.js("document.documentElement.scrollWidth<=innerWidth+1")
        page.js("Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async p=>window.__copied=p}})")
        page.click(receipt + " .cc-doc-keep")
        page.wait("window.__copied?.endsWith('.zip')")
        page.capture("upload-" + route + str(width), receipt)
        if console:
            assert page.js("document.querySelector('.cc-doc a').download.endsWith('.zip')")
            submit(page, ".cc-composer textarea", "second.zip", event="drop")
            page.wait("document.querySelectorAll('.cc-doc a').length===2")
