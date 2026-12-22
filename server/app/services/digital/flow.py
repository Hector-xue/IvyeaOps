"""固定步骤的 Bot 工作单。依赖、验收、暂停与留痕沿用同一份任务卡。"""

from __future__ import annotations

from app.core.errors import ServiceError
from app.services.bots import model, state, store
from . import daily

STEPS = {
    "selection": ("scout", "选品与产品定义书", "同站点的完整规格报告和参考商品"),
    "spec": ("scout", "决定是否做、按哪个规格做", "本人签定产品规格，创建独立项目"),
    "supply": ("listing", "打样、采购与发货", "本人标记线下准备完成"),
    "content": ("listing", "Listing 文案与套图", "标题、卖点、单图检查和整套检查齐全"),
    "publish": ("listing", "刊登预校验与确认", "从项目提交新建商品，保留实际工单"),
    "verify": ("listing", "发布后回查", "平台证实可售可搜索，或本人登记实查依据"),
    "ads": ("ads", "预算与起步广告", "同一商品和预算结构的四个独立活动 ID"),
    "activate": ("ads", "启用活动与逐日对账", "出现归属本单的真实点击或花费"),
    "day14": ("ads", "第 14 天复盘", "广告员汇总，数据员检查日报缺口"),
    "day30": ("data", "第 30 天复盘", "数据员复核，广告员对比两个时段"),
}


def create(actor, request_id, params, crew):
    label = f"{params['query']} · {params['site']}"
    m = model.new_mission(
        f"推进 {label} 新品上市，逐项确认后提交，按实际投放日报复盘。",
        {"email": actor, "role": "admin"},
        title="新品上市 · " + label,
    )
    prev = []
    for key, (employee, title, check) in STEPS.items():
        c = model.new_card(
            title, check, [check], deps=prev, assignee=crew[employee], program={"workflow": "new_product", "step": key}
        )
        c.update(step=key, employee=employee)
        m["cards"].append(c)
        prev = [c["id"]]
    m["workflow"] = {
        "kind": "new_product",
        "phase": "selection",
        "version": 0,
        "request_id": request_id,
        "query": params["query"],
        "site": params["site"],
        "crew": crew,
        "recaps": {},
    }
    m["started_at"] = model.now()
    wait(m, "准备选品报告", human=False)
    return m


def get(mid, actor):
    m = store.load(mid)
    if not m or (m.get("workflow") or {}).get("kind") != "new_product" or m["owner"]["email"] != actor:
        raise ServiceError(404, "没有这张新品工作单，只有原创建人可以操作")
    return m


def crew_ready(m):
    team = daily.active()
    if len(team) != 4:
        wait(m, "有员工未安装或已停用，请在数字员工和名册中恢复后刷新")
        return False
    w = m["workflow"]
    # 分身被删除重装时，只更新未完成任务，历史验收保留原始分身。
    if w["crew"] != team:
        w["crew"] = team
        for c in m["cards"]:
            if c["status"] not in model.TERMINAL:
                c["assignee"] = team[c["employee"]]
    return True


def current(m):
    phase = m["workflow"]["phase"]
    return next(c for c in m["cards"] if c["step"] == phase)


def save(m, reason=""):
    w = m["workflow"]
    w["version"] += 1
    store.save(m)
    state.event(
        m["id"],
        "workflow",
        reason or w["message"],
        card=next((c["id"] for c in m["cards"] if c["step"] == w["phase"]), ""),
    )


def wait(m, text, *, human=True):
    status = "needs_you" if human else "running"
    w = m["workflow"]
    c = current(m)
    if m["status"] == c["status"] == status and w.get("message") == text:
        return
    at = model.now()
    w["message"] = text
    m["status"] = status
    c.update(
        status=status,
        started_at=c["started_at"] or at,
        updated_at=at,
        last_step=text,
        needs={"kind": "workflow", "text": text, "at": at} if human else None,
    )


def complete(m, text, by="程序核对"):
    c = current(m)
    at = model.now()
    c.update(status="done", summary=text, needs=None, started_at=c["started_at"] or at, updated_at=at, finished_at=at)
    c["reviews"].append({"pass": True, "reason": text, "by": by, "at": at, "fix": ""})
    w = m["workflow"]
    pending = next((x for x in m["cards"] if x["status"] != "done"), None)
    if pending:
        w["phase"] = pending["step"]
        wait(m, pending["goal"], human=False)
    else:
        conclude(m, at)


def conclude(m, at):
    w = m["workflow"]
    partial = any(v["partial"] for v in w["recaps"].values())
    message = "已生成 14 天和 30 天复盘" + ("，有缺失的活动日报，请核对" if partial else "")
    w.update(phase="done", message=message)
    m.update(status="done", finished_at=at, report={"at": at, "text": message, "partial": partial})


def cancel(m):
    at = model.now()
    for c in m["cards"]:
        if c["status"] not in model.TERMINAL:
            c.update(status="skipped", needs=None, updated_at=at, finished_at=at)
    m.update(status="cancelled", finished_at=at)
    m["workflow"].update(phase="cancelled", message="已停止后续步骤。已提交的作业、平台操作和店铺对账设置保持原状")
