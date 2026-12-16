"""产物预览：类型判定、Office 解析、表格转 xlsx、raw 不 inline HTML。"""
from __future__ import annotations

import datetime
import io
import zipfile

import pytest

from app.services import file_preview as fp


def test_kind_table_is_single_source():
    assert fp.kind_of("a.XLSX") == "sheet"
    assert fp.kind_of("a.pptx") == "slides"
    assert fp.kind_of("a.docx") == "doc"
    assert fp.kind_of("a.webm") == "video"
    assert fp.kind_of("a.m4a") == "audio"
    assert fp.kind_of("flow.mmd") == "mermaid"
    assert fp.kind_of("Makefile") == "binary"


def test_html_never_inline():
    """在自己的域上 inline 打开别人生成的 HTML = 执行别人的脚本。"""
    assert fp.inline_mime("a.html") is None
    assert fp.inline_mime("a.htm") is None
    assert all("html" not in m for m in fp.INLINE_MIME.values())
    assert "sandbox" in fp.INLINE_HEADERS["Content-Security-Policy"]
    assert "allow-scripts" not in fp.INLINE_HEADERS["Content-Security-Policy"]


def test_sheet(tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "销量"
    ws.append(["ASIN", "月销", "日期"])
    ws.append(["B0X1", 1234, datetime.date(2026, 12, 1)])
    for i in range(fp.SHEET_MAX_ROWS + 20):
        ws.append(["r", i])
    wb.create_sheet("空表")
    wb.save(tmp_path / "a.xlsx")
    out = fp.payload(tmp_path / "a.xlsx")
    s0, s1 = out["sheets"]
    assert s0["name"] == "销量" and s0["rows"][1] == ["B0X1", 1234, "2026-12-01"]
    assert len(s0["rows"]) == fp.SHEET_MAX_ROWS and s0["truncated"] and s0["total_rows"] > fp.SHEET_MAX_ROWS
    assert s1["rows"] == [] and not s1["truncated"]


def test_slides(tmp_path):
    from pptx import Presentation
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "结论"
    s.placeholders[1].text = "第一点\n第二点"
    s.notes_slide.notes_text_frame.text = "备注"
    prs.save(tmp_path / "b.pptx")
    out = fp.payload(tmp_path / "b.pptx")
    assert out["slides"] == [{"index": 1, "title": "结论", "texts": ["第一点", "第二点"], "notes": "备注"}]


_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def test_docx_to_markdown(tmp_path):
    doc = (f'<w:document {_W}><w:body>'
           '<w:p><w:pPr><w:pStyle w:val="1"/></w:pPr><w:r><w:t>大标题</w:t></w:r></w:p>'
           '<w:p><w:r><w:t>正文</w:t></w:r></w:p>'
           '<w:p><w:pPr><w:numPr/></w:pPr><w:r><w:t>列表项</w:t></w:r></w:p>'
           '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>A|x</w:t></w:r></w:p></w:tc></w:tr>'
           '<w:tr><w:tc><w:p><w:r><w:t>1</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
           '</w:body></w:document>')
    styles = f'<w:styles {_W}><w:style w:styleId="1"><w:name w:val="heading 1"/></w:style></w:styles>'
    with zipfile.ZipFile(tmp_path / "c.docx", "w") as z:
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
    text = fp.payload(tmp_path / "c.docx")["text"]
    assert text.splitlines()[0] == "# 大标题"
    assert "- 列表项" in text and "| A/x |" in text


def test_broken_office_says_why(tmp_path):
    (tmp_path / "bad.docx").write_text("not a zip")
    with pytest.raises(fp.PreviewError, match="有效的 Office"):
        fp.payload(tmp_path / "bad.docx")


def test_too_big_not_parsed(tmp_path, monkeypatch):
    monkeypatch.setattr(fp, "MAX_PARSE_BYTES", 10)
    (tmp_path / "big.xlsx").write_bytes(b"x" * 100)
    with pytest.raises(fp.PreviewError, match="太大"):
        fp.payload(tmp_path / "big.xlsx")


def test_text_truncated(tmp_path, monkeypatch):
    monkeypatch.setattr(fp, "MAX_TEXT_BYTES", 5)
    (tmp_path / "a.mmd").write_text("graph TD; A-->B")
    out = fp.payload(tmp_path / "a.mmd")
    assert out["kind"] == "mermaid" and out["truncated"] and out["text"] == "graph"


def test_rows_to_xlsx_numbers():
    from openpyxl import load_workbook
    data = fp.rows_to_xlsx([["a", "数量"], ["x", "1,234"], ["y", "007"], ["z", "3.5"], ["w", "12%"]], sheet="a/b")
    ws = load_workbook(io.BytesIO(data)).active
    assert ws.title == "ab"
    assert [[c.value for c in r] for r in ws.iter_rows()] == [
        ["a", "数量"], ["x", 1234], ["y", "007"], ["z", 3.5], ["w", "12%"]]


def test_xlsx_route():
    from fastapi.testclient import TestClient

    from app.core import security as sec
    from app.main import app
    app.dependency_overrides[sec.require_user_info] = lambda: {"email": "u@x", "id": 1, "role": "user"}
    try:
        client = TestClient(app)
        _check_xlsx_route(client)
    finally:
        app.dependency_overrides.pop(sec.require_user_info, None)


def _check_xlsx_route(client):
    r = client.post("/api/preview/xlsx", json={"rows": [["a", "b"], ["1", "2"]], "name": "表"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert r.content[:2] == b"PK"
    assert client.post("/api/preview/xlsx", json={"rows": []}).status_code == 400
