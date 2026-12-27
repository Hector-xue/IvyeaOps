"""Recently imported files must be both applied and readable by their card ID."""
import pytest


@pytest.fixture
def front(monkeypatch):
    from app.services import brain_front as service
    from app.routers import brain
    legacy = {"id": "local", "saved_path": "old/doc.md", "created_at": "2020-02-03T08:00:00+00:00"}
    monkeypatch.setattr(service.bc, "list_uploads", lambda limit: {"uploads": [legacy]})
    monkeypatch.setattr(service, "_ivyea_front_door", lambda: True)
    return service, brain, legacy


def test_recent_card_path_is_readable_and_keeps_old_records(front, monkeypatch):
    service, brain, legacy = front
    card = {"id": "user.qalamp", "source_url": "ivyea-upload://new/lamp.md"}
    upload = {"id": "new", "filename": "lamp.md", "created_at": "2026-12-26 17:11:22",
              "card_id": card["id"], "source_url": card["source_url"], "size": 13, "raw_path": "private"}
    pending = dict(upload, id="pending", source_url="ivyea-upload://pending/lamp.md")
    data = {"ok": True, "cards": [card], "history": [pending, upload, dict(upload)]}
    monkeypatch.setattr(service.ia, "knowledge_files", lambda limit: data)
    monkeypatch.setattr(service.ia, "knowledge_card", lambda key: {"card": {card["id"]: {"body": "9 units"}}[key]})
    first, old = brain.uploads(10)["uploads"]
    assert old == legacy
    assert first["id"] == "new" and first["size"] == 13 and first["import_status"] == "ok"
    assert "raw_path" not in first
    assert brain.read_file(first["saved_path"])["content"] == "9 units"
    assert brain.uploads(1)["uploads"] == [first]
    data["cards"] = []
    assert brain.uploads(10)["uploads"] == [legacy]


@pytest.mark.parametrize("mode", ["offline", "unavailable", "invalid", "unconfirmed"])
def test_recent_uploads_falls_back_to_legacy(front, monkeypatch, mode):
    service, brain, legacy = front
    monkeypatch.setattr(service, "_ivyea_front_door", lambda: mode != "offline")

    def files(limit):
        assert mode != "offline"
        if mode == "unavailable":
            raise service.ia.IvyeaAgentUnavailable("offline")
        if mode == "invalid":
            return {"ok": True, "history": None}
        return {"ok": True, "cards": [], "history": [{"id": "draft", "card_id": "user.unconfirmed"}]}

    monkeypatch.setattr(service.ia, "knowledge_files", files)
    assert brain.uploads(3)["uploads"] == [legacy]
