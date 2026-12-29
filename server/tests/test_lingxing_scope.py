"""Reject incomplete store ranges before advisory data collection."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.services import lingxing_automation as auto, lingxing_data, lingxing_service as gw


@pytest.mark.parametrize("raw,roster,expected", [
    ("41,41， 42", None, [41, 42]), ("41,x", None, None), ("x", None, None), ("0", None, None),
    ("", {"partial": True}, None), ("", {"stale": True}, None), ("", {"total": 2}, None),
    ("", {"errors": ["missing"]}, None), ("", {"rows": [{"sid": 41}, {"sid": 41}]}, None),
    ("", {"rows": [{"sid": 41}, {}]}, None), ("", {"rows": [{"sid": 41}, {"sid": 42}]}, [41, 42]),
])
def test_scope_rejects_bad_sids_and_partial_lookup(monkeypatch, tmp_path, raw, roster, expected):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    gw.init_db()
    monkeypatch.setattr(gw, "is_master_enabled", lambda: True)
    monkeypatch.setattr(auto._hs, "get", lambda k: raw if k == "lingxing_auto_stores" else None)
    records = {"rows": [{"sid": 41}], **(roster or {})}
    monkeypatch.setattr(lingxing_data, "fetch_dataset", AsyncMock(return_value=records))
    collect = AsyncMock(return_value=[])
    monkeypatch.setattr(auto, "_collect", collect)
    monkeypatch.setattr(auto, "_notify_run", AsyncMock())

    async def exercise():
        monkeypatch.setattr(auto, "_run_lock", asyncio.Lock())
        return await auto.run_once()

    result = auto.get_run(asyncio.run(exercise())["id"])
    if expected:
        assert result["status"] == "done" and result["scope"]["sids"] == expected
        assert collect.await_args.args[0] == expected
    else:
        assert result["status"] == "failed" and result["error"]
        collect.assert_not_awaited()
