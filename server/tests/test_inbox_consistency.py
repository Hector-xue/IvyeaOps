"""One inbox read slot per ID, including concurrent browser windows."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from threading import Barrier

import pytest

from app.core.errors import ServiceError
from app.services import inbox_service as inbox


@pytest.fixture
def state(tmp_path, monkeypatch):
    path = tmp_path / "inbox_state.json"
    monkeypatch.setattr(inbox, "_state_path", lambda: path)
    return path


def test_identical_ids_preserve_other_slots(state, monkeypatch):
    monkeypatch.setattr(inbox, "_READ_CAP", 3)
    assert inbox.mark_read(["a", "b"]) == 2
    assert inbox.mark_read(["", "b", "c", "c"]) == 1
    assert json.loads(state.read_text())["read"] == ["a", "b", "c"]
    assert inbox.mark_read(["b", "b", "c"]) == 0
    assert inbox.mark_read(["d"]) == 1
    assert json.loads(state.read_text())["read"] == ["b", "c", "d"]


def test_existing_duplicate_ids_free_space(state, monkeypatch):
    monkeypatch.setattr(inbox, "_READ_CAP", 3)
    state.write_text(json.dumps({"read": ["a", "b", "b"]}))
    assert inbox.mark_read(["c"]) == 1
    assert json.loads(state.read_text())["read"] == ["a", "b", "c"]


def test_simultaneous_mark_read(state):
    ready = Barrier(8, timeout=5)

    def mark(index):
        ready.wait()
        return inbox.mark_read(["shared", str(index)])

    with ThreadPoolExecutor(max_workers=8) as pool:
        added = list(pool.map(mark, range(8)))
    assert sorted(added) == [1] * 7 + [2]
    assert sorted(json.loads(state.read_text())["read"]) == [str(i) for i in range(8)] + ["shared"]


def test_failed_read_does_not_replace_state(state, monkeypatch):
    assert inbox.mark_read(["old"]) == 1
    before = state.read_bytes()
    read = Path.read_text

    def fail(path, *args, **kwargs):
        if path == state:
            raise OSError("temporary read failure")
        return read(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", fail)
        assert inbox._read_ids() == []
        with pytest.raises(ServiceError) as err:
            inbox.mark_read(["new"])
        assert err.value.status_code == 503
    assert state.read_bytes() == before
    assert inbox.mark_read(["new"]) == 1
    assert inbox._read_ids() == ["old", "new"]


@pytest.mark.parametrize("invalid", ["{", "[]", '{"read":"old"}'])
def test_invalid_read_state_is_preserved(state, invalid):
    state.write_text(invalid)
    assert inbox._read_ids() == []
    with pytest.raises(ServiceError) as err:
        inbox.mark_read(["new"])
    assert err.value.status_code == 503
    assert state.read_text() == invalid
