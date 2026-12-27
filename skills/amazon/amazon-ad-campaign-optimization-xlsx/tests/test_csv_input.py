"""禁止重复报表和非法时间窗。错误数值不能向工作簿或分析模型传零。"""
import csv
from pathlib import Path
import sys

import pytest

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))
from parse_csvs import build_aggregated
sys.path.remove(str(SCRIPT_DIR))


def aggregate(tmp_path, spend, *, duplicate=False, end="2026-10-30"):
    path = tmp_path / "SP_one.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Campaign Name", "Spend", "Orders", "Sales"])
        writer.writerow(["lamp", spend, 12, "$2,400.00"])
        writer.writerow(["总计", "ignored", "-", "N/A"])
    paths = [path] * (2 if duplicate else 1)
    return build_aggregated(paths, "B0QA000015", "US", "2026-10-30", end)


@pytest.mark.parametrize("value", ["broken", "NaN", "+inf", "-inf", "1e1000"])
def test_invalid_numbers_stop_aggregation(tmp_path, value):
    with pytest.raises(ValueError):
        aggregate(tmp_path, value)


@pytest.mark.parametrize("options", [{"duplicate": True}, {"end": "2026-10-01"}])
def test_invalid_report_inputs_are_not_combined(tmp_path, options):
    with pytest.raises(ValueError):
        aggregate(tmp_path, 50, **options)


def test_same_day_and_localized_amount(tmp_path):
    agg = aggregate(tmp_path, "$1,200.00")
    assert agg["meta"]["days"] == 1
    assert agg["totals"]["spend"] == 1200 and agg["totals"]["acos"] == .5


@pytest.mark.parametrize("row",["lamp,12,2", "lamp,12,1.5,20", "lamp,12%,2,20", "lamp,12,2,20,unexpected"])
def test_ambiguous_row_does_not_report_normal_data(tmp_path, row):
    path=tmp_path/"SP_lamp.csv"
    path.write_text("Campaign Name,Spend,Orders,Sales\n"+row+"\n",encoding="utf-8-sig")
    reason = "百分比" if "%" in row else "整数" if "1.5" in row else "列数"
    with pytest.raises(ValueError, match=reason):
        build_aggregated([path], "B0QA000015", "US", "2026-10-30", "2026-10-30")
