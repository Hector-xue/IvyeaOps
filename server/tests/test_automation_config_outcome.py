"""Rejected changes leave the existing automation schedule and parameters untouched."""
import json

import pytest

from app.services import automation as auto, automation_steps as steps, schedules


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(steps.settings, "data_dir", tmp_path)
    monkeypatch.setattr(auto, "_conn_states", lambda: {"ai": "ok", "lingxing": "ok"})
    monkeypatch.setattr(auto, "_tickets", lambda limit=300: [])
    schedules.init_db()
    auto.invalidate()
    yield tmp_path / "automation_state.json"
    auto.invalidate()


@pytest.mark.parametrize("at", ["29:00", "6abc", "16:61"])
@pytest.mark.parametrize("step,key", [("ad_patrol", "days"), ("stock_alert", "warn_days"), ("restock", "lead_days")])
def test_invalid_clock_does_not_partially_save(state, step, key, at):
    steps._update(lambda data: data.update(params={step: {key: 11}}))
    before = state.read_bytes()
    with pytest.raises(auto.StepError):
        auto.configure(step, at=at, params={key: 12}, principal="qa")
    assert state.read_bytes() == before
    assert schedules.list_tasks("", True) == []


def test_both_clock_and_value_persist(state):
    auto.configure("ad_patrol", at="07:41", weekday=0, params={"days": 11}, principal="qa")
    assert json.loads(state.read_text())["params"]["ad_patrol"]["days"] == 11
    task, = schedules.list_tasks("", True)
    assert task["cron"] == "41 7 * * 0" and not task["enabled"]
    with pytest.raises(auto.StepError):
        auto.configure("ad_patrol", at="13:53", params={"days": 31}, principal="qa")
    assert schedules.get_task(task["id"])["cron"] == "41 7 * * 0"
    assert steps.params_of("ad_patrol")["days"] == 11
