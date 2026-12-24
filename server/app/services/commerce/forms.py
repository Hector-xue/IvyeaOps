"""受限表单只从冻结的工单创建，桌面点击后仍待平台查证。"""
from __future__ import annotations

import time

from app.core.errors import ServiceError
from app.services.desk import service as desk

from . import assets, channels, ledger


def send(order):
    p = order["payload"]
    packet = p["packet"]
    app, node = p["app"], p["node_id"]
    why = channels.desktop(node, app)
    if why:
        raise ServiceError(409, why)
    for key in packet.get("images", []):
        assets.load(key, public=False)
    try:
        task = desk.create("desk.form", {"app": app, "packet": ledger.dump({**packet, "expires": time.time()+1800})},
                           title=p["title"], node_id=node, by=order["actor"])
    except desk.DeskError as exc:
        raise ServiceError(exc.status, str(exc)) from None
    return ledger.finish(order, "queued", {"task_id": task["id"]}, follow=30)


def check(order):
    tid = order["receipt"]["task_id"]
    task = desk.detail(tid)
    view = {"task_id": tid, "desktop": task["status"], "result": task["result"], "error": task["error"]}
    if task["status"] not in {"done", "failed", "expired", "cancelled"}:
        return ledger.finish(order, "queued", view, checked=True, follow=30)
    result = task["result"] or {}
    if not isinstance(result, dict):
        result = {}
    submitted = result.get("submitted") is True
    attempted = any(s.get("kind") == "intent" and s.get("action") == "click" for s in task["steps"])
    state = "uncertain" if submitted or attempted else "incomplete" if task["status"] == "done" else "failed"
    if state == "uncertain":
        view["error"] = "请去平台核对提交结果。未收到可验证的平台回执"
    if state == "failed":
        err = str(task.get("error") or "")
        if any(x in err for x in ("验证码", "登录失效", "风控", "账号警告")):
            channels.record("desk", order["payload"]["node_id"], error=err, risk=True)
    return ledger.finish(order, state, view, checked=True)
