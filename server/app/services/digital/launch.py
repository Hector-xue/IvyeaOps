"""新品上市。用同一工作单保存进度，恢复只查已登记的作业，不重发有成本的请求。"""

from __future__ import annotations

import asyncio
import copy
import logging
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import ServiceError
from app.services.bots import model, state, store
from app.services.commerce import ledger
from . import daily, delivery, evidence, flow, production

logger = logging.getLogger(__name__)


class Launch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: str = Field(pattern="^[a-zA-Z0-9_-]{16,64}$")
    report_id: str = Field("", pattern="^([a-f0-9]{12})?$")
    query: str = Field("", max_length=120)
    site: str = Field("US", pattern="^[A-Z]{2}$")
    sample: int = Field(40, ge=10, le=100)
    review_top: int = Field(10, ge=0, le=20)
    vision: bool = True
    estimate: int = Field(0, ge=0)
    confirmed: bool = False


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: int = Field(ge=1)
    action: Literal["refresh", "pause", "resume", "cancel", "spec", "supply", "verify", "campaign", "propose"]
    confirmed: bool = False
    choice: str = Field("", max_length=3000)
    mode: Literal["generate", "existing"] = "existing"
    images: int = Field(6, ge=5, le=8)
    confirmation: str = Field("", max_length=80)
    asin: str = Field("", max_length=10)
    note: str = Field("", max_length=1000)
    sid: str = Field("", max_length=100)
    oid: str = Field("", max_length=64)
    identity: str = Field("", max_length=30)


def _selection(m):
    w = m["workflow"]
    report = production.insight.get(w.get("report_id", ""))
    if not report or report["kind"] != "deep_spec" or report["status"] not in ("queued", "running", "done"):
        flow.wait(m, "选品未完成或报告已删除。请在选品页检查，完成后用有效报告另开工作单。没有自动重试")
        return
    if report["status"] != "done":
        flow.wait(m, "选品员正在生成规格报告和产品定义书", human=False)
        return
    w.update(production.definition(report))
    flow.complete(m, f"产品定义书中有 {len(w['definition']['specs'])} 项参考规格", "选品报告")
    flow.wait(m, "请判断是否做这款商品。确认前可以调整规格，不做可终止工作单")


async def _content(m):
    w = m["workflow"]
    for kind, jid in w.get("jobs", {}).items():
        status = production.job_state(w, kind, jid)
        if status == "running":
            flow.wait(m, production.GENERATION[kind] + "，完成后自动核对产物", human=False)
            return
        if status != "done":
            w["generate"] = False
    info = w["materials"] = production.materials(w["project"])
    kind = production.next_job(info)
    if not kind and info["ready"]:
        flow.complete(m, f"文案齐全，{info['reviewed']} 张图片及整套检查已通过，发布前仍需本人审图")
        return
    if not info["own"] or not w["generate"] or not kind or kind in w["jobs"]:
        w["generate"] = False
        flow.wait(m, "请在项目中补全实拍、文案、套图和检查。未重复发起模型任务，完成后点刷新")
        return
    if kind == "render_set" and info["planned"] > w["images"]:
        w["generate"] = False
        flow.wait(m, "套图数量超过已确认上限，请到项目核对和生成")
        return
    # 写前登记。若恰在提交后进程退出，没有返回 ID 的步骤只能由人在项目中复查。
    w["jobs"][kind] = ""
    flow.wait(m, production.GENERATION[kind], human=False)
    flow.save(m)
    job = await production.start(w, kind)
    w["jobs"][kind] = job["id"]
    flow.wait(m, production.GENERATION[kind] + "，完成后自动核对产物", human=False)


async def _advance(m):
    if not flow.crew_ready(m):
        return
    w = m["workflow"]
    try:
        if w["phase"] == "selection":
            _selection(m)
        if w["phase"] == "spec":
            flow.wait(m, "请判断是否做这款商品。确认前可以调整规格，不做可终止工作单")
        if w["phase"] == "supply":
            flow.wait(m, "已挂起。请线下完成打样、采购、发货，并在项目中上传有使用权的实拍")
        if w["phase"] == "content":
            await _content(m)
        if w["phase"] not in ("selection", "spec", "supply", "content"):
            delivery.advance(m)
    except ServiceError as exc:
        flow.wait(m, exc.detail)
    except Exception:
        logger.warning("新品工作单读取失败 %s", m["id"], exc_info=True)
        flow.wait(m, "暂时无法核对原始记录，请检查来源后刷新。未自动重发操作")


async def create(actor, body):
    if not actor:
        raise ServiceError(403, "请先登录")
    async with state.lock("digital-launch"):
        digest = ledger.digest(body.model_dump())
        for existing in store.all_missions():
            w = existing.get("workflow") or {}
            if w.get("request_id") == body.request_id and existing["owner"]["email"] == actor:
                if w["request_digest"] != digest:
                    raise ServiceError(409, "此请求已用于其他内容，请重新打开表单")
                return {"id": existing["id"]}
        crew = daily.active()
        if len(crew) != 4:
            raise ServiceError(409, "新品上市需要四位员工协作，请先恢复已停用的员工")
        params = production.prepare(body, crew["scout"])
        m = flow.create(actor, body.request_id, params, crew)
        w = m["workflow"]
        w.update(request_digest=digest, report_id=body.report_id, reused=bool(body.report_id))
        async with state.lock(m["id"]):
            flow.save(m, "创建新品上市工作单")
            if not body.report_id:
                w["report_id"] = production.insight.create("deep_spec", params)["id"]
            await _advance(m)
            flow.save(m)
        return {"id": m["id"]}


async def _confirm(m, b):
    w = m["workflow"]
    actor = m["owner"]["email"]
    if not b.confirmed:
        raise ServiceError(409, "请本人核对并确认")
    if b.action == "cancel":
        flow.cancel(m)
        return
    if not flow.crew_ready(m):
        raise ServiceError(409, w["message"])
    if b.action == "spec" and w["phase"] == "spec":
        if not b.choice:
            raise ServiceError(422, "请填写决定采用的规格")
        w.update(project=await production.project(w, b.choice), choice=b.choice)
        flow.complete(m, "已确认采用规格并建立独立项目", actor)
    elif b.action == "supply" and w["phase"] == "supply":
        info = production.materials(w["project"])
        if b.mode == "generate" and not info["own"]:
            raise ServiceError(409, "请先在项目上传产品实拍图，用于核对自己的商品")
        w.update(supply_at=time.time(), generate=b.mode == "generate", images=b.images, jobs={})
        flow.complete(
            m, "已完成打样、采购、发货" + ("，已确认生成缺少的内容" if w["generate"] else "，自行准备素材"), actor
        )
    elif b.action == "verify" and w["phase"] == "verify":
        evidence.verify_manually(w, actor, confirmation=b.confirmation, asin=b.asin, note=b.note, sid=b.sid)
    elif b.action == "campaign" and w["phase"] == "ads":
        evidence.record_campaign(w, actor, oid=b.oid, identity=b.identity, confirmation=b.confirmation)
    elif b.action == "propose" and w["phase"] == "activate":
        await delivery.propose(m, b.confirmation)
    else:
        raise ServiceError(409, "步骤已变化，不能跨过确认或重复提交")


async def act(mid, actor, b):
    if not store.valid_id(mid):
        raise ServiceError(404, "工作单不存在")
    async with state.lock(mid):
        m = flow.get(mid, actor)
        w = m["workflow"]
        if b.version != w["version"]:
            raise ServiceError(409, "进度已经更新，请刷新后再操作")
        if m["status"] == "done" and b.action == "refresh":
            delivery.refresh_recaps(m)
        elif m["status"] not in (*model.MISSION_ACTIVE, "paused"):
            raise ServiceError(409, "工作单已结束")
        elif b.action == "pause" and m["status"] != "paused":
            m["status"] = "paused"
            flow.current(m).update(status="ready", needs=None)
            w["message"] = "已暂停。已提交的作业、平台操作和店铺日报不受影响"
        elif b.action == "cancel":
            await _confirm(m, b)
        else:
            if (m["status"] == "paused") != (b.action == "resume"):
                raise ServiceError(409, "请核对暂停状态")
            if b.action not in ("refresh", "resume"):
                await _confirm(m, b)
            await _advance(m)
        flow.save(m)
        return {"id": mid, "version": w["version"]}


async def tick():
    missions = await asyncio.to_thread(
        lambda: [m["id"] for m in store.all_missions() if m.get("workflow") and m["status"] in model.MISSION_ACTIVE]
    )
    for mid in missions:
        try:
            async with state.lock(mid):
                m = store.load(mid)
                if not m or m["status"] not in model.MISSION_ACTIVE or m["workflow"]["phase"] in ("spec", "supply"):
                    continue
                before = copy.deepcopy(m)
                await _advance(m)
                if m != before:
                    flow.save(m)
        except Exception:
            logger.warning("工作单检查失败 %s", mid, exc_info=True)


async def loop():
    while True:
        await asyncio.sleep(30)
        try:
            await tick()
            await asyncio.to_thread(daily.run)
        except Exception:
            logger.warning("员工检查未完成", exc_info=True)
