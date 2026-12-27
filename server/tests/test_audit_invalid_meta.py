"""An unreadable audit record must not hide the rest of an existing history."""
import json

import pytest

from app.services import ad_audit, asin_audit


@pytest.mark.parametrize(("service", "field"), [(ad_audit, "AD_AUDIT_ROOT"), (asin_audit, "AUDIT_ROOT")])
@pytest.mark.parametrize("broken", ["{", "[1]", '"value"', "42", "true"])
def test_audit_history_ignores_nonrecords(service, field, broken, tmp_path, monkeypatch):
    monkeypatch.setattr(service, field, tmp_path)
    record = {"job_id": "000000000001", "asin": "B0TEST0001", "marketplace": "US",
              "status": "done", "created_at": "2026-04-05T02:00:00+00:00"}
    for name, content in [(record["job_id"], json.dumps(record)), ("ffffffffffff", broken)]:
        folder = tmp_path / name
        folder.mkdir()
        (folder / "meta.json").write_text(content, encoding="utf-8")
    assert [r["job_id"] for r in service.overview(1)["items"]] == [record["job_id"]]
    assert service.get_job("ffffffffffff") is None
    assert (tmp_path / "ffffffffffff" / "meta.json").read_text(encoding="utf-8") == broken
