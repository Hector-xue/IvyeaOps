"""从合成 CSV 到模型输入和重新打开的八张表，区别无分母和真实 0。"""
from pathlib import Path
import sys

from openpyxl import load_workbook
import pytest


SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))
from build_xlsx import build
from parse_csvs import build_aggregated
sys.path.pop(0)


def sample(tmp_path, rows):
    source = tmp_path / "SP-performance.csv"
    source.write_text("Campaign Name,Customer Search Term,Impressions,Clicks,Spend,Orders,Sales\n"
                      + "".join(row + "\n" for row in rows), encoding="utf-8-sig")
    data = build_aggregated([source], "B0QA000015", "US", "2026-10-01", "2026-10-07")
    risk = (SKILL / "templates/risk_text.md").read_text(encoding="utf-8")
    output = build({"meta": data["meta"]}, data, risk, tmp_path / "sample.xlsx")
    book = load_workbook(output, data_only=True)
    assert len(book.worksheets) == 8
    return data, {r[0]: r[3:7] for r in book.worksheets[0].values if r[0] in {"No", "Free", "no", "free", "合计"}}


@pytest.mark.parametrize("field", ["No", "合计"])
def test_zero_order_does_not_have_a_cost_per_order(tmp_path, field):
    _, rows = sample(tmp_path, ["No,no,100,10,30,0,0"])
    assert rows[field][:2] == ("—", "—"), rows


def test_zero_spend_with_clicks_is_known(tmp_path):
    _, rows = sample(tmp_path, ["Free,free,100,5,0,1,10"])
    assert rows["Free"][:2] == ("0.00", "0%")
    assert rows["free"][:3] == ("0.00", "0%", "5%"), rows


def test_zero_impressions_no_activity_shares(tmp_path):
    _, rows = sample(tmp_path, ["No,no,0,0,0,0,0"])
    assert rows["no"][:3] == ("—", "—", "—"), rows
    assert rows["No"] == rows["合计"] == ("—", "—", "—", "—")


def test_empty_and_paid_groups_remain_distinct_for_model(tmp_path):
    data, rows = sample(tmp_path, ["No,no,0,0,0,0,0", "Free,free,100,5,10,1,20"])
    assert data["totals"]["acos"] == 0.5 and data["totals"]["cpo"] == 10
    assert rows["合计"][:2] == ("10.00", "50%")
    for field in ("by_campaign", "by_keyword", "top30_search_terms"):
        empty, paid = sorted(data[field], key=lambda r: r["spend"])
        assert empty["cpo"] == empty["acos"] == 0  # 保留旧版数字字段
        assert set(empty.get("undefined_metrics", [])) == {"ctr", "cvr", "acos", "cpo"}
        assert not paid.get("undefined_metrics")
    assert not data["totals"].get("undefined_metrics")
    assert any("CPO" in warning for warning in data["warnings"])


def test_totals_without_orders_but_with_clicks(tmp_path):
    data, _ = sample(tmp_path, ["No,no,100,10,30,0,0"])
    assert data["totals"]["ctr"] == 0.1 and data["totals"]["cvr"] == 0
    assert set(data["totals"].get("undefined_metrics", [])) == {"cpo", "acos"}
