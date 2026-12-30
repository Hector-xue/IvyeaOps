"""工作单的行级审阅。读写只发生在临时工作单内。"""
import asyncio

import pytest

from app.core.errors import ServiceError
from app.routers.bots import CommentsBody, card_comments
from app.services.bots import service, store
from app.services.bots.model import new_card, new_mission

USER = {"id": 47, "email": "review@example.invalid", "role": "user"}


@pytest.fixture
def review(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "root", lambda: tmp_path)
    mission = new_mission("检查价格带", USER)
    card = new_card("价格带")
    card.update(status="done", git={"commit": "abcd1234", "changed": True, "merged": "",
                                     "files": [{"path": "price.ts"}]})
    mission.update(status="paused", cards=[card])
    store.save(mission)
    return mission["id"], card["id"]


def submit(ids, rows, **extra):
    return asyncio.run(card_comments(*ids, CommentsBody(comments=rows, **extra), USER))


def test_preserves_old_range_and_all_comments(review):
    rows = [{"file": "price.ts", "side": "old", "start_line": 4, "line": 6, "text": "保留原判断"}]
    rows.extend({"file": "price.ts", "line": n, "text": "验" * 820 + f"末尾{n}"} for n in range(1, 42))
    submit(review, rows, expected_commit="abcd1234", text="先确认单位")
    note = store.load(review[0])["cards"][0]["notes"][-1]["text"]
    assert "abcd1234" in note and "旧版第 4–6 行" in note and "保留原判断" in note
    assert "验" * 820 + "末尾41" in note and note.endswith("先确认单位")


def test_legacy_request(review):
    submit(review, [{"file": "price.ts", "line": 8, "text": "修复空值"}])
    assert "第 8 行" in store.load(review[0])["cards"][0]["notes"][-1]["text"]


def test_version_rechecked_inside_update(review, monkeypatch):
    update = service._upd

    async def raced(mid, fn):
        await update(mid, lambda m: m["cards"][0]["git"].update(commit="abcd4321"))
        return await update(mid, fn)

    monkeypatch.setattr(service, "_upd", raced)
    with pytest.raises(ServiceError) as error:
        submit(review, [{"file": "price.ts", "line": 1, "text": "会过期"}], expected_commit="abcd1234")
    assert error.value.status_code == 409
    card = store.load(review[0])["cards"][0]
    assert card["status"] == "done" and not card["notes"]


@pytest.mark.parametrize("case", ["manager", "changed", "merged", "running", "bad_range"])
def test_forbids_unsafe_or_stale_review(review, case):
    mission = store.load(review[0])
    card = mission["cards"][0]
    if case == "manager":
        mission["manager"] = {"busy": False}
    elif case == "changed":
        card["git"]["commit"] = "new"
    elif case == "merged":
        card["git"]["merged"] = "now"
    elif case == "running":
        card["status"] = "running"
    store.save(mission)
    with pytest.raises(ServiceError) as error:
        submit(review, [{"file": "price.ts", "start_line": 4 if case == "bad_range" else 1,
                         "line": 2, "text": "保留旧逻辑"}], expected_commit="abcd1234")
    assert error.value.status_code == (400 if case == "bad_range" else 409)
    assert not store.load(review[0])["cards"][0]["notes"]
