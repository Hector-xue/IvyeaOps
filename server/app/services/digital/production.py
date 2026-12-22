"""新品工作单使用原有的规格分析、Listing 项目与后台作业。仅复用有据可查的产物。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.core.errors import ServiceError
from app.services.bots import personas
from app.services.insight import jobs as insight
from app.services.listing import copywriting, images, jobs, projects, visuals
from app.services.listing.publishing import LOCALES

GENERATION = {"copy": "生成 Listing 文案", "plan": "策划套图", "render_set": "生成套图并审图"}


def reports():
    return [
        {
            "id": r["id"],
            "title": r["title"],
            "site": r["params"]["site"],
            "query": r["params"]["query"],
            "at": r["created_at"],
        }
        for r in insight.list_jobs(kinds=["deep_spec"], limit=50)
        if r["status"] == "done"
    ]


def prepare(body, scout):
    if body.report_id:
        meta = insight.get(body.report_id)
        if not meta or meta["kind"] != "deep_spec" or meta["status"] != "done":
            raise ServiceError(409, "只能使用已完成的规格级选品报告")
        definition(meta)
        params = meta["params"]
    else:
        if not body.confirmed:
            raise ServiceError(409, "需要确认选品估算扣点和模型调用")
        kind = insight.KINDS["deep_spec"]
        try:
            params = insight.clean_params(
                kind,
                {
                    "site": body.site,
                    "query": body.query,
                    "sample": body.sample,
                    "review_top": body.review_top,
                    "vision": body.vision,
                    "agent": (personas.get(scout) or {}).get("engine", ""),
                },
            )
        except ValueError as e:
            raise ServiceError(422, str(e)) from e
        if params["site"] != body.site or kind.estimate(params) != body.estimate:
            raise ServiceError(409, "站点或预计点数已变化，请重新估算并确认")
        ok, reason = insight.ready_for(kind, params)
        if not ok:
            raise ServiceError(409, reason)
    if params["site"] not in LOCALES:
        raise ServiceError(422, "该站点暂不支持刊登")
    return params


def definition(meta):
    result = meta.get("result") or {}
    d = result.get("definition") or {}
    ref = result.get("listing_handoff") or {}
    if (
        not d.get("specs")
        or not re.fullmatch("[A-Z0-9]{10}", ref.get("asin", ""))
        or ref.get("marketplace") != meta["params"]["site"]
    ):
        raise ServiceError(409, "报告缺少有效规格或同站点参考商品，请在选品页检查数据")
    return {"definition": d, "reference": ref["asin"], "spent": meta.get("spent"), "unit": meta.get("unit", "点")}


async def project(w, choice):
    # 样本 ASIN 只用于参考，未确认的竞品功能、卖点、目标价一概不写进自己的产品事实。
    obj = await projects.create_project(projects.CreateProjectReq(asin=w["reference"], marketplace=w["site"]))
    projects.save_product_info(obj["id"], projects.ProductInfoReq(product_name=w["query"], description=choice))
    return obj["id"]


def _json(data):
    return json.loads(data) if isinstance(data, str) and data else data or {}


def materials(pid):
    row = projects.get_project(pid)
    info = _json(row.get("scrape_data"))
    own = any(Path(path).is_file() for path in info.get("uploaded_images", []))
    copy = _json(row.get("copy_result"))
    plan = _json(row.get("creative_sets")).get("gallery") or {}
    gallery = plan.get("images") or []
    rendered = sum(bool(i.get("final_url")) for i in gallery)
    reviewed = sum(bool(i.get("final_url") and (i.get("render_qa") or {}).get("ready")) for i in gallery)
    return {
        "own": own,
        "copy": bool(copy.get("titles") and (copy.get("bullets_a") or copy.get("bullets_b"))),
        "planned": len(gallery),
        "rendered": rendered,
        "reviewed": reviewed,
        "ready": bool(gallery and reviewed == len(gallery) and (plan.get("set_qa") or {}).get("ready")),
    }


def next_job(status):
    if not status["copy"]:
        return "copy"
    if not status["planned"]:
        return "plan"
    if status["rendered"] < status["planned"]:
        return "render_set"
    return ""


async def start(w, kind):
    pid = w["project"]
    note = "仅使用实拍与用户确认的以下规格。参考商品不能代表本品。\n" + w["choice"]
    if kind == "copy":
        return await copywriting.start_project_copy(pid, copywriting.ProjectCopyReq(extra_notes=note))
    if kind == "plan":
        lang = LOCALES[w["site"]][0].split("_")[0]
        return await visuals.start_plan_image_set(
            pid, visuals.PlanImageSetReq(target_count=w["images"], language=lang, brief=note)
        )
    if kind == "render_set":
        return await images.start_render_set(pid, images.RenderSetReq(only_missing=True))
    raise ValueError("未知的制作步骤")


def job_state(w, kind, jid):
    j = jobs.get_job(jid) if jid else None
    if not j or j.get("project_id") != w["project"] or j.get("kind") != kind:
        return "missing"
    return j["status"]
