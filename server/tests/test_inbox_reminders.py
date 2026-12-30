"""忽略只改变本人的收件箱提醒，不修改原始审批、工单或已读标记。"""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.core.errors import ServiceError
from app.routers import inbox as routes
from app.services import inbox_service as inbox

USER = {"role": "user", "email": "user@example.test"}


@pytest.fixture
def rows(tmp_path, monkeypatch):
    data = [
        {"kind": "approval", "id": "approval:a", "title": "审批", "level": "warn", "ts": 1, "sticky": True},
        {"kind": "bot", "id": "bot:m:c", "title": "操作", "level": "warn", "ts": 2, "sticky": True},
        {"kind": "schedule", "id": "run:abc", "title": "报告", "level": "info", "ts": 3},
    ]
    monkeypatch.setattr(inbox, "_state_path", lambda: tmp_path / "inbox_state.json")
    monkeypatch.setattr(inbox, "_approvals", lambda principal: [dict(it) for it in data])
    for name in ("_connections", "_alerts", "_schedule_runs", "_bots", "_bot_patrol"):
        monkeypatch.setattr(inbox, name, lambda *args: [])
    monkeypatch.setattr(inbox, "_can_see_mail", lambda admin: False)
    return data


def update(keys, ignored=True, principal=USER):
    body = routes.ReadBody(reminders={"keys": keys, "ignored": ignored})
    return routes.mark_read(body, principal)


def test_personal_ignore_and_restore(rows):
    keys = [it["reminder_key"] for it in routes.inbox(USER)["items"] if it.get("sticky")]
    assert len(keys) == 2
    assert update(keys)["changed"] == 2
    assert update(keys)["changed"] == 0
    assert routes.inbox(USER)["unread"] == 1
    other = dict(USER, email="other@example.test")
    assert routes.inbox(other)["unread"] == 3
    with pytest.raises(ServiceError, match="提醒已变化"):
        update(keys, principal=other)
    assert routes.mark_all_read(USER)["added"] == 1
    result = routes.inbox(USER)
    assert result["unread"] == 0
    assert len(result["ignored"]) == 2
    assert [it["id"] for it in result["items"]] == ["run:abc"]
    assert all(not it["read"] and it["sticky"] for it in result["ignored"])
    assert update(keys, False)["changed"] == 2
    assert routes.inbox(USER)["unread"] == 2
    assert all(it["sticky"] for it in rows[:2])
    assert inbox._read_ids() == ["run:abc"]


def test_stale_or_unavailable_items(rows):
    first = routes.inbox(USER)["items"]
    bot, approval = [it["reminder_key"] for it in first if it.get("sticky")]
    assert update([bot])["changed"] == 1
    rows[1]["ts"] += 100
    assert routes.inbox(USER)["unread"] == 3
    with pytest.raises(ServiceError):
        update([approval, bot])
    rows.pop(0)
    with pytest.raises(ServiceError):
        update([approval])
    with pytest.raises(ServiceError):
        update(["run:abc"])
    assert routes.inbox(USER)["ignored"] == []


def test_recurring_outage_and_failed_detection(rows, monkeypatch):
    issue = {"id": "conn:agent:x", "kind": "connection", "level": "crit",
             "title": "连接中断", "ts": 20, "sticky": True}
    monkeypatch.setattr(inbox, "_connections", lambda admin: [dict(issue)])
    key = routes.inbox(USER)["items"][0]["reminder_key"]
    assert update([key])["changed"] == 1
    issue["ts"] += 30
    with monkeypatch.context() as mp:
        mp.setattr(inbox, "_connections", lambda admin: 1 / 0)
        assert "connections" in routes.inbox(USER)["errors"]
    assert len(routes.inbox(USER)["ignored"]) == 1
    with monkeypatch.context() as mp:
        mp.setattr(inbox, "_connections", lambda admin: [])
        assert not routes.inbox(USER)["ignored"]
    assert routes.inbox(USER)["unread"] == 4


def test_concurrent_read_and_ignore(rows):
    key = routes.inbox(USER)["items"][0]["reminder_key"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        ignore = pool.submit(update, [key])
        read = pool.submit(inbox.mark_read, ["run:abc"])
        assert ignore.result()["changed"] == read.result() == 1
    assert routes.inbox(USER)["unread"] == 1
    state = json.loads(inbox._state_path().read_text())
    assert state["ignored"] == [key]
    assert "审批" not in str(state)
    assert USER["email"] not in str(state)


def test_damaged_file_and_mixed_request_do_not_overwrite(rows):
    key = routes.inbox(USER)["items"][0]["reminder_key"]
    body = routes.ReadBody(ids=["run:abc"], reminders={"keys": [key], "ignored": True})
    with pytest.raises(ServiceError):
        routes.mark_read(body, USER)
    path = inbox._state_path()
    path.write_text('{"read":[],"ignored":false}')
    with pytest.raises(ServiceError):
        update([key])
    assert path.read_text() == '{"read":[],"ignored":false}'
