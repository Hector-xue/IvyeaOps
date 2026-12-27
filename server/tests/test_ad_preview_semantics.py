"""Boundary cases for the file format hint, reporting period and blank lines."""
from io import BytesIO
from openpyxl import Workbook
import pytest

from app.services import ad_audit


def test_rejection_lists_each_accepted_format(tmp_path, monkeypatch):
    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path)
    with pytest.raises(ValueError) as failure:
        ad_audit.upload_report("report.xls", b"Date,Clicks\n2026-05-02,4\n")
    assert all(ext in str(failure.value) for ext in ("xlsm", "xlsx", "csv"))
    assert not list(tmp_path.glob("*/meta.json"))


@pytest.mark.parametrize("ext", ["csv", "xlsx"])
@pytest.mark.parametrize("kind", ["all_rows", "last_updated", "blank_line"])
def test_preview_uses_ad_reporting_dates_and_nonempty_records(tmp_path, monkeypatch, ext, kind):
    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path)
    rows = [["Date", "Customer Search Term", "Clicks"], ["2026-04-11", "LED", 0], ["2026-04-12", "lamp", 1]]
    if kind == "last_updated":
        for row, val in zip(rows, ["Last Updated", "2026-07-15", "2026-07-17"]):
            row.append(val)
    if kind == "blank_line":
        rows.insert(2, ["", " ", ""])
    if ext == "csv":
        raw = ("\n".join(",".join(map(str, row)) for row in rows) + "\n").encode()
    else:
        book = Workbook()
        stream = BytesIO()
        try:
            for row in rows:
                book.active.append(row)
            book.save(stream)
        finally:
            book.close()
        raw = stream.getvalue()
    job = ad_audit.upload_report("report." + ext, raw)
    assert job.date_range == "2026-04-11 ~ 2026-04-12"
    assert job.row_count == 2
