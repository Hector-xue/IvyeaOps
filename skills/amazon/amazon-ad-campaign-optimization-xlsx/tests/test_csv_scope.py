"""区分主 ASIN 与实际文件覆盖范围，不能把缺分母表示为有效的 0%。"""
import csv
import json
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("field,value,word", [
    ("ASIN", "B0QA000022", "ASIN"),
    ("Date", "2026-10-03", "日期"),
    ("Spend", "£20", "币种"),
    ("Sales", 0, "ACOS"),
])
def test_explain_scope_and_missing_basis(tmp_path,field,value,word):
    day = "2026-10-30"
    row = {"Campaign Name": "lamp", "ASIN": "B0QA000015", "Date": day,
           "Orders": 1, "Spend": "$15", "Sales": 100}
    script = Path(__file__).resolve().parents[1] / "scripts/parse_csvs.py"
    path = tmp_path / "SP_qa.csv"
    with path.open("w",newline="",encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file,fieldnames=list(row))
        writer.writeheader()
        if field != "Sales":
            writer.writerow(row)
        writer.writerow({**row,field:value})
    out = tmp_path / "file.json"
    result = subprocess.run([sys.executable, str(script), "--csv", str(path), "--asin", row["ASIN"],
                             "--start-date", day, "--end-date", day, "--out", str(out)],
                            text=True,capture_output=True,timeout=15)
    if field == "Spend":
        assert result.returncode and not out.exists() and word in result.stderr
    else:
        assert result.returncode == 0
        data = json.loads(out.read_text())
        assert word in str(data.get("warnings")) and word in result.stderr
        if field == "Sales":
            assert "acos=0.0%" not in result.stdout and "acos=—" in result.stdout
            assert data["totals"]["sales"] == 0
        else:
            assert data["totals"]["spend"] == 30
