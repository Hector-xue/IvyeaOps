"""Ad report dates must include the last uploaded rows in preview, history and agent input."""
from datetime import date
from io import BytesIO, StringIO
import csv
import json

from openpyxl import Workbook, load_workbook
import pytest

from app.services import ad_audit


def _file_content(ext, rows):
    if ext == "csv":
        text = StringIO(newline="")
        csv.writer(text).writerows(rows)
        return text.getvalue().encode("utf-8-sig")
    file = BytesIO()
    wb = Workbook()
    try:
        for row in rows:
            wb.active.append(row)
        wb.save(file)
        return file.getvalue()
    finally:
        wb.close()


@pytest.mark.parametrize("ext", ["csv", "xlsx"])
@pytest.mark.parametrize(("tail", "expected"), [
    ([], "2026-05-02"),
    ([date(2026, 5, 31), date(2026, 4, 28)], "2026-04-28 ~ 2026-05-31"),
])
def test_uploaded_report_date_range(tmp_path, monkeypatch, ext, tail, expected):
    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path)
    days = [date(2026, 5, 2)] * 100 + tail
    rows = [["Date", "Customer Search Term", "Clicks", "Spend"]]
    rows.extend([day, "desk, lamp", 2, 1.25] for day in days)
    content = _file_content(ext, rows)
    job = ad_audit.upload_report(f"lamp.{ext}", content)
    folder = tmp_path / job.job_id
    preview = json.loads((folder / "preview.json").read_text(encoding="utf-8"))
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    source, = meta["sources"]
    raw = folder / f"source_{source['source_id']}.{ext}"
    assert raw.read_bytes() == content
    assert job.status == "uploaded"
    assert job.row_count == preview["row_count"] == meta["row_count"] == source["row_count"] == len(days)
    prompt = ad_audit._build_prompt(job, [(source, raw)])
    where, = [line.strip() for line in prompt.splitlines() if line.strip().startswith("- 日期范围:")]
    observed = (job.date_range, preview["date_range"], meta["date_range"], source["date_range"], where)
    assert observed == (expected, expected, expected, expected, f"- 日期范围: {expected}")


@pytest.mark.parametrize(("header", "value", "expected"), [
    ("Campaign", "2026-06-30", ""),
    ("日期", None, ""),
    ("Start Date", "2026-02-30", ""),
    ("日期", "2026-06-30 02:03:00", "2026-06-30"),
])
def test_unidentified_or_invalid_dates(tmp_path, monkeypatch, header, value, expected):
    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path)
    rows = [[header, "Customer Search Term"], [value, "lamp"]]
    job = ad_audit.upload_report("lamp.csv", _file_content("csv", rows))
    assert job.row_count == 1
    assert job.date_range == expected


def test_append_late_dates_and_export_overview(tmp_path, monkeypatch):
    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path)
    first = [["日期", "Customer Search Term"], ["2026-04-20", "blue lamp"]]
    job = ad_audit.upload_report("SP.csv", _file_content("csv", first))
    rows = [["Start Date", "End Date", "Sponsored Brands"]]
    rows.extend([None, None, "lamp"] for _ in range(100))
    rows.extend([
        ["2026-05-20T09:30:00", "2026-06-02", "desk lamp"],
        ["2026-02-30", "2026-06-01", "reading lamp"],
    ])
    added = ad_audit.upload_report("SB.xlsx", _file_content("xlsx", rows), job_id=job.job_id)
    expected = "2026-05-20 ~ 2026-06-02"
    assert added.date_range == job.date_range == "2026-04-20"
    assert added.sources[1]["date_range"] == expected
    ad_audit.remove_source(job.job_id, added.sources[0]["source_id"])
    status = ad_audit.status_of(job.job_id)
    assert status.row_count == 102
    assert status.date_range == status.sources[0].date_range == expected
    saved, = ad_audit.overview()["items"]
    out = tmp_path / "report.xlsx"
    ad_audit.build_xlsx(out, {"overview": {}}, saved)
    book = load_workbook(out, read_only=True)
    try:
        overview = dict(book["总览"].iter_rows(min_row=2, max_col=2, values_only=True))
        assert overview["日期范围"] == expected
    finally:
        book.close()
