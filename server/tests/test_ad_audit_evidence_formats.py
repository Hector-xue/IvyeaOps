"""已接受的广告工作簿应可回溯至原始行。"""
from io import BytesIO
from zipfile import ZipFile

import pytest

from app.services import ad_audit, evidence_trace


def _sheet(ext, header, row):
    from openpyxl import Workbook
    book = Workbook()
    book.active.append(header)
    book.active.append(row)
    buf = BytesIO()
    book.save(buf)
    book.close()
    if ext == "xlsx":
        return buf.getvalue()
    # 只用带宏工作簿的容器类型，文件本身不含任何宏。
    out = BytesIO()
    with ZipFile(buf) as xlsx, ZipFile(out, "w") as xlsm:
        for name in xlsx.namelist():
            body = xlsx.read(name)
            if name == "[Content_Types].xml":
                assert b"spreadsheetml.sheet.main+xml" in body
                body = body.replace(b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                                    b"application/vnd.ms-excel.sheet.macroEnabled.main+xml")
            xlsm.writestr(name, body)
    return out.getvalue()


@pytest.mark.parametrize("ext", ["xlsx", "xlsm"])
def test_accepted_upload_retains_evidence(tmp_path, monkeypatch, ext):
    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path)
    header = ["Customer Search Term", "Spend", "Clicks", "Sales"]
    row = ["Desk Light", "11.37", 8, 0]
    job = ad_audit.upload_report("qa." + ext, _sheet(ext, header, row))
    assert job.row_count == 1
    assert not evidence_trace.trace_ad_audit(job.job_id, "Other")["ok"]
    evidence = evidence_trace.trace_ad_audit(job.job_id, "Desk Light")
    assert evidence["ok"] and evidence["columns"] == header
    assert evidence["rows"] == [row] and evidence["file"].endswith("." + ext)


@pytest.mark.parametrize("ext", ["xlsx", "xlsm"])
def test_evidence_tracks_append_remove_and_first_source(tmp_path, monkeypatch, ext):
    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path)
    header = ["Customer Search Term", "Spend", "Clicks", "Sales"]
    row = ["Desk Light", "11.37", 8, 0]

    def source_csv(term):
        return (",".join(header) + "\n" + term + ",0.00,2,0\n").encode()

    job = ad_audit.upload_report("a.csv", source_csv("Book Lamp"))
    a = job.sources[0]["source_id"]
    jid = job.job_id
    mixed = ad_audit.upload_report("b." + ext, _sheet(ext, header, row), job_id=jid)
    b = mixed.sources[1]["source_id"]
    assert mixed.file_name == "a.csv" and a != b
    assert evidence_trace.trace_ad_audit(jid, "Book Lamp")["file"] == f"source_{a}.csv"
    assert evidence_trace.trace_ad_audit(jid, "Desk Light")["rows"] == [row]

    left = ad_audit.remove_source(jid, a)
    assert left.file_name == "b." + ext and [s["source_id"] for s in left.sources] == [b]
    assert not (tmp_path / jid / f"source_{a}.csv").exists()
    assert not evidence_trace.trace_ad_audit(jid, "Book Lamp")["ok"]
    assert evidence_trace.trace_ad_audit(jid, "Desk Light")["file"] == f"source_{b}.{ext}"

    again = ad_audit.upload_report("c.csv", source_csv("Floor Lamp"), job_id=jid)
    c = again.sources[1]["source_id"]
    final = ad_audit.remove_source(jid, b)
    assert final.file_name == "c.csv" and [s["source_id"] for s in final.sources] == [c]
    assert not (tmp_path / jid / f"source_{b}.{ext}").exists()
    assert not evidence_trace.trace_ad_audit(jid, "Desk Light")["ok"]
    assert evidence_trace.trace_ad_audit(jid, "Floor Lamp")["file"] == f"source_{c}.csv"


def test_evidence_excludes_failed_append(tmp_path, monkeypatch):
    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path)
    job = ad_audit.upload_report("a.csv", b"Customer Search Term,Spend\nActual Lamp,1.25\n")

    def storage_error(_):
        raise OSError("synthetic metadata write failure")

    with monkeypatch.context() as patch:
        patch.setattr(ad_audit, "_write_meta", storage_error)
        with pytest.raises(OSError, match="synthetic metadata"):
            ad_audit.upload_report("b.csv", b"Customer Search Term,Spend\nPending Lamp,7.90\n",
                                   job_id=job.job_id)
    assert ad_audit.get_job(job.job_id)["sources"] == job.sources
    assert evidence_trace.trace_ad_audit(job.job_id, "Actual Lamp")["rows"] == [["Actual Lamp", "1.25"]]
    assert not evidence_trace.trace_ad_audit(job.job_id, "Pending Lamp")["ok"]


def test_evidence_legacy_single_source(tmp_path, monkeypatch):
    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path)
    job = ad_audit.AdJob(job_id="beef00112233", file_name="ads.csv", file_ext="csv", status="done")
    ad_audit._write_meta(job)
    (tmp_path / job.job_id / "raw.csv").write_bytes(b"Customer Search Term,Spend\nOld Lamp,12.30\n")
    hit = evidence_trace.trace_ad_audit(job.job_id, "Old Lamp")
    assert hit["ok"] and hit["file"] == "raw.csv"
    assert hit["rows"] == [["Old Lamp", "12.30"]]


def test_evidence_uses_declared_order_for_repeated_terms(tmp_path, monkeypatch):
    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path)
    row = ["Same Lamp", "11.37"]
    job = ad_audit.upload_report("first.xlsx", _sheet("xlsx", ["Customer Search Term", "Spend"], row))
    ad_audit.upload_report("second.csv", b"Customer Search Term,Spend\nSame Lamp,1.25\n", job_id=job.job_id)
    assert evidence_trace.trace_ad_audit(job.job_id, "Same Lamp")["rows"] == [row]
    ad_audit.remove_source(job.job_id, job.sources[0]["source_id"])
    assert evidence_trace.trace_ad_audit(job.job_id, "Same Lamp")["rows"] == [["Same Lamp", "1.25"]]


def test_evidence_skips_non_filename_sources_and_links(tmp_path, monkeypatch):
    monkeypatch.setattr(ad_audit, "AD_AUDIT_ROOT", tmp_path)
    job = ad_audit.upload_report("a.csv", b"Customer Search Term,Spend\nActual Lamp,1.25\n")
    directory = tmp_path / job.job_id
    folder = directory / "source_group"
    folder.mkdir()
    extra = folder / "other.csv"
    extra.write_bytes(b"Customer Search Term,Spend\nUnrelated Lamp,7.90\n")
    (directory / "source_alias.csv").symlink_to(extra)
    job.sources[:0] = [{"file_ext": "csv", "source_id": name} for name in ("alias", "group/other")]
    ad_audit._write_meta(job)
    assert not evidence_trace.trace_ad_audit(job.job_id, "Unrelated Lamp")["ok"]
    assert evidence_trace.trace_ad_audit(job.job_id, "Actual Lamp")["rows"] == [["Actual Lamp", "1.25"]]
