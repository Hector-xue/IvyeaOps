"""按任务创建时间决定审计列表的截断顺序。"""
import pytest

from app.services import ad_audit, asin_audit


@pytest.mark.parametrize("index", [0, 1], ids=["ad", "asin"])
@pytest.mark.parametrize("limit", [1, 2, 20])
def test_recent_jobs_not_random_directory_prefix(tmp_path, monkeypatch, index, limit):
    svc = (ad_audit, asin_audit)[index]
    monkeypatch.setattr(svc, "AUDIT_ROOT" if index else "AD_AUDIT_ROOT", tmp_path)
    for day, job_id in enumerate(["f" * 12, "8" * 12, "1" * 12], start=1):
        common = {"job_id": job_id, "created_at": f"2026-04-0{day}T00:00:00+00:00", "status": "done"}
        if index:
            job = svc.Job(asin="B0QA005921", marketplace="US", mode="full", **common)
        else:
            job = svc.AdJob(**common)
        svc._write_meta(job)
    jobs = svc.overview(limit=limit)["items"]
    assert [j["job_id"] for j in jobs] == ["1" * 12, "8" * 12, "f" * 12][:limit]
