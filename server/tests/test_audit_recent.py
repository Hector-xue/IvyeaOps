"""Both ASIN and ad audit histories must limit by creation time, independent of random job IDs."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from app.services import ad_audit, asin_audit


def _recent_jobs(root, count):
    latest = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
    expected = []
    for offset in range(count):
        job = f"{offset + 1:012x}"
        folder = root / job
        folder.mkdir()
        meta = {
            "job_id": job,
            "created_at": (latest - timedelta(minutes=offset)).isoformat(),
            "asin": "B0DEMO0100",
            "status": "done",
            "marketplace": "US",
        }
        (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        expected.append(job)
    return expected


@pytest.mark.parametrize(("module", "field"), [(ad_audit, "AD_AUDIT_ROOT"), (asin_audit, "AUDIT_ROOT")])
@pytest.mark.parametrize("count", [4, 21])
def test_audit_history_latest_first(tmp_path, monkeypatch, module, field, count):
    monkeypatch.setattr(module, field, tmp_path)
    jobs = _recent_jobs(tmp_path, count)
    broken = tmp_path / "ffffffffffff"
    broken.mkdir()
    (broken / "meta.json").write_text("{", encoding="utf-8")
    assert [x["job_id"] for x in module.overview()["items"]] == jobs[:20]
    assert [x["job_id"] for x in module.overview(100)["items"]] == jobs


def test_latest_asin_audits_from_larger_history(tmp_path, monkeypatch):
    from app.routers.asin import _audits

    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", tmp_path)
    jobs = _recent_jobs(tmp_path, 101)
    assert [x["job_id"] for x in _audits("B0DEMO0100")] == jobs[:10]


def test_asin_history_filters_before_limiting_other_products(tmp_path, monkeypatch):
    from app.routers.asin import _audits

    # 101 种商品，时间与任务号同序。目标 ASIN 的唯一记录排在全站第 101。
    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", tmp_path)
    start = datetime(2026, 5, 10, 12, tzinfo=timezone.utc)
    for offset in range(101):
        asin_audit._write_meta(asin_audit.Job(
            job_id=f"{offset + 1:012x}", asin=f"B0{offset:08d}", marketplace="US",
            mode="full", status="done", created_at=(start + timedelta(minutes=offset)).isoformat(),
        ))
    assert [row["job_id"] for row in _audits("B000000000")] == ["000000000001"]
    assert [row["job_id"] for row in _audits("B000000100")] == ["000000000065"]
    assert _audits("B000000101") == []
