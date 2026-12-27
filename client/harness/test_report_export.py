"""用真实 React 报告和 CSV Blob 核对三列数据及空值。"""
import csv
import io
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("path", ["/market", "/playbook"])
def test_report_table_and_csv_preserve_cells(page, path):
    verify_export(page, path, "")


@pytest.mark.parametrize("path", ["/market", "/playbook"])
@pytest.mark.parametrize("extra", ["&qaPipe=1", "&qaFence=1"])
def test_report_markdown_variants(page, path, extra):
    verify_export(page, path, extra)


def verify_export(page, path, extra):
    page.goto(path, 390, "&qaTable=1" + extra)
    row = "[...document.querySelectorAll('.rh-inline .rh-row')].find(e=>e.innerText.includes('qa-table'))"
    page.wait(row)
    page.js(row + ".click()")
    page.wait("document.querySelector('.market-report-body')?.innerText.includes('USD')")
    page.wait("document.querySelector('.market-report-body .md-table tbody')")
    cells = page.js("[...document.querySelectorAll('.market-report-body tr')].map(r=>[...r.cells].map(c=>c.innerText.trim()))")
    page.js("""(() => {
        const create=URL.createObjectURL.bind(URL)
        URL.createObjectURL=blob=>{window.qaCsv=blob.text();return create(blob)}
        document.addEventListener('click', e=>{if(e.target.download)e.preventDefault()},true)
    })()""")
    page.click(".market-btn-dl")
    page.click(".market-dl-ext.csv")
    rows = [r for r in csv.reader(io.StringIO(page.js("window.qaCsv").lstrip("\ufeff")), strict=True) if r]
    expected = [["商品", "净额", "币种"], ["lamp | LED", "12.34", "USD"], ["stand", "0.00", "USD"], ["test", "", "CAD"]]
    assert cells == expected
    assert rows == [["# Q5, US"], *expected]
    assert not page.errors
