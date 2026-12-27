"""Distinct valid names, including histories saved with the old directory layout."""
import json

import pytest

from app.services import skill_repo, skill_runs as runs

FIRST = "qa5/lamp"
SECOND = "qa5_lamp"


def save(name, n):
    return runs.record_run(skill_name=name, user="qa", params={}, output=f"明细 {n}",
                           provider="local", runtime="synthetic", status="done",
                           started_at=1780000000 + n, elapsed_s=0)


@pytest.fixture
def history(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "STUDIO_ROOT", tmp_path)
    monkeypatch.setattr(runs, "_MAX_PER_SKILL", 2)
    for name in (FIRST, SECOND):
        skill_repo.validate_skill_name(name)
    folder = tmp_path / "runs" / "qa5_lamp"
    folder.mkdir(parents=True)
    for name, key in [(FIRST, "first"), (SECOND, "second")]:
        row = {"id": key, "skill_name": name, "output": "旧记录 " + key}
        (folder / (key + ".json")).write_text(json.dumps(row), encoding="utf-8")
    return folder


def test_mixed_old_folder_lists_by_exact_name_before_limit(history):
    for name, expected in [(FIRST, "first"), (SECOND, "second")]:
        assert [r["id"] for r in runs.list_runs(name, limit=1)] == [expected]
        assert runs.get_run(name, expected)["output"] == "旧记录 " + expected


def test_get_rejects_other_skill(history):
    assert runs.get_run(FIRST, "second") is None


def test_delete_preserves_other_skill(history):
    assert not runs.delete_run(FIRST, "second")
    assert runs.get_run(SECOND, "second")["output"] == "旧记录 second"
    assert runs.delete_run(SECOND, "second")
    assert runs.get_run(SECOND, "second") is None


def test_cap_and_pruning_are_per_skill(history):
    for path in history.glob("*.json"):
        # Construct a list of earlier records, in the same format as the runtime.
        path.rename(path.with_name("20000101-" + path.name))
    for n in range(3):
        save(FIRST, n)
    assert (history / "20000101-second.json").is_file()
    assert [r["preview"] for r in runs.list_runs(FIRST)] == ["明细 2", "明细 1"]
    rec = save(SECOND, 4)
    assert runs.get_run(SECOND, rec["id"])["output"] == "明细 4"
    assert [r["preview"] for r in runs.list_runs(FIRST)] == ["明细 2", "明细 1"]


def test_concurrent_skill_history_cannot_replace_other_skill(history, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from types import SimpleNamespace

    monkeypatch.setattr(runs, "_MAX_PER_SKILL", 20)
    ready = Barrier(8, timeout=5)
    # All starts share a second and a short ID prefix. Records must remain independent.
    suffix = iter(range(500))
    monkeypatch.setattr(runs, "uuid", SimpleNamespace(
        uuid4=lambda: SimpleNamespace(hex="aaaaaa" + str(next(suffix)).zfill(26))))

    def start(i):
        ready.wait()
        name = FIRST if i % 2 else SECOND
        return runs.record_run(skill_name=name, user="qa", params={}, output=str(i),
                               provider="local", runtime="synthetic", status="done",
                               started_at=1780000000, elapsed_s=0)

    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = list(pool.map(start, range(8)))
    assert len({row["id"] for row in jobs}) == len(jobs)
    for row in jobs:
        assert runs.get_run(row["skill_name"], row["id"]) == row


def test_unidentified_record_is_not_removed_or_exposed(history):
    malformed = history / "unknown.json"
    malformed.write_text("[]")
    assert runs.get_run(SECOND, "unknown") is None
    assert not runs.delete_run(SECOND, "unknown")
    assert [row["id"] for row in runs.list_runs(SECOND)] == ["second"]
    assert malformed.is_file()
