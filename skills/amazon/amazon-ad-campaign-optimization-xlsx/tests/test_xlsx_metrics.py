"""从合成原始报表到实际 XLSX 单元格。花销和销售额均为同一来源 USD。"""
from pathlib import Path
import sys

from openpyxl import load_workbook
import pytest

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))
from build_xlsx import build
from parse_csvs import build_aggregated
sys.path.remove(str(SCRIPT_DIR))


def render(tmp_path, spend, sales, days=7):
    path = tmp_path / "SP-fixture.csv"
    path.write_text("Campaign Name,Customer Search Term,Impressions,Clicks,Spend,Orders,Sales\n"
                    f"QA,solar lamp,150,18,{spend},1,{sales}\n", encoding="utf-8-sig")
    agg = build_aggregated([path], "B0QA000015", "US", "2026-10-01", f"2026-10-{days:02}")
    risk = (SCRIPT_DIR.parent / "templates/risk_text.md").read_text(encoding="utf-8")
    result = build({"meta": agg["meta"]}, agg, risk, tmp_path / "report.xlsx")
    book = load_workbook(result, data_only=True)
    assert len(book.worksheets) == 8
    return book


@pytest.mark.parametrize(("spend", "sales", "expected"), [
    (30, 10, "300%"), (25, 100, "25%"), (0, 10, "0%"), (12, 0, "—")
])
def test_ratio_in_generated_campaign_total_and_keyword(tmp_path, spend, sales, expected):
    sheet = render(tmp_path, spend, sales).worksheets[0]
    rows = {row[0]: row[4] for row in sheet.values if row[0] in ("QA", "合计", "solar lamp")}
    assert rows == {"QA": expected, "合计": expected, "solar lamp": expected}


@pytest.mark.parametrize("days", [7, 21, 30])
def test_budget_window_matches_input(tmp_path, days):
    sheet = render(tmp_path, 25, 100, days).worksheets[5]
    assert sheet["A3"].value.startswith(f"{days}天花费对比")


def test_legacy_percentage_strings_and_partial_denominator(tmp_path):
    rows = [{"campaign": "SP", "spend": 15, "orders": 1, "acos": "12.5%", "sales": 120},
            {"campaign": "SB", "spend": 30, "orders": 1, "acos": 138}]
    plan = {"diagnosis": {"campaign_efficiency": rows},
            "negatives": {"groups": [{"section_title": "A", "items": []}]}}
    risk = (SCRIPT_DIR.parent / "templates/risk_text.md").read_text(encoding="utf-8")
    result = build(plan, {"meta": {"days": 30}}, risk, tmp_path / "legacy.xlsx")
    sheets = load_workbook(result, data_only=True).worksheets
    assert [sheets[0][f"E{i}"].value for i in (5, 6, 7)] == ["12.5%", "138%", "—"]
    assert "30天浪费($)" in str(list(sheets[3].values))
