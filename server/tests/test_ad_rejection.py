"""A pending review must not replace an earlier rejection. No platform access."""
import asyncio

import pytest


@pytest.mark.parametrize("checkpoint", ["refresh", "refresh_error", "review", "review_error"])
@pytest.mark.parametrize("reject", [True,False])
def test_operator_decision_survives_late_review(tmp_path, monkeypatch, checkpoint, reject):
    from app.core.config import settings
    from app.services import lingxing_operate as op, lingxing_service as gw
    monkeypatch.setattr(settings,"data_dir",tmp_path)
    gw.init_db()
    tid="late-review"
    op._save({"created_at":op._now(),"id":tid,"status":"reviewing","source":"manual",
              "intent":{"op_type":"keyword_bid","sid":7,"target_id":"10","change":{"bid":0.9}}})
    monkeypatch.setattr(op.ad_policy,"verify_candidate",lambda intent:None)
    monkeypatch.setattr(op,"_ticket_guard",lambda ticket:{"ok":True})
    monkeypatch.setattr(op,"fast_lane_decision",lambda intent:{"eligible":checkpoint=="refresh"})
    calls=[]

    async def run():
        started=asyncio.Event()
        release=asyncio.Event()

        async def step(name):
            calls.append(name)
            if checkpoint.startswith(name):
                started.set()
                await release.wait()
            if checkpoint==name+"_error":
                raise RuntimeError("synthetic failure")

        async def snapshot(intent):
            await step("refresh")
            intent["before"]={"bid":1.0}

        async def review(intent):
            await step("review")
            return {"approved":True}

        monkeypatch.setattr(op,"_refresh_live_before",snapshot)
        monkeypatch.setattr(op,"review_intent",review)
        worker=asyncio.create_task(op._process_ticket(tid))
        try:
            await asyncio.wait_for(started.wait(),2)
            if reject:
                await op.reject_ticket(tid)
                before=op.get_ticket(tid)
                assert before["status"]=="rejected" and before["decided_by"]=="human"
        finally:
            release.set()
            await asyncio.wait_for(worker,2)
        after=op.get_ticket(tid)
        if reject:
            assert after==before
        else:
            assert after["status"]==("failed" if checkpoint.endswith("error") else "awaiting_human")
        assert calls==(["refresh"] if checkpoint.startswith("refresh") else ["refresh","review"])

    asyncio.run(run())
