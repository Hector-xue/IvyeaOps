"""Listing 多张产品真值：角色、每张分镜挑哪几张、参考图角色说明、平台不收多图时的退路。"""
from __future__ import annotations

import asyncio

import pytest

from app.core.errors import ServiceError
from app.services.listing import images as I
from app.services.listing import product_truth as T

PID = "p1"


def _data(*names: str, primary: str = "", roles: dict | None = None) -> dict:
    return {"uploaded_images": [f"/data/listing/{PID}/{n}" for n in names],
            "white_product_source": f"/api/listing/images/{PID}/{primary}" if primary else "",
            "product_truth_roles": roles or {}}


def _url(name: str) -> str:
    return f"/api/listing/images/{PID}/{name}"


def test_old_projects_keep_working_with_one_primary():
    """老项目没有角色表：白底选中的那张是主图，其余「其他」——行为和以前一样只用主图。"""
    items = T.items(_data("a.jpg", "b.jpg", primary="a.jpg"), PID)
    assert [(i["filename"], i["role"]) for i in items] == [("a.jpg", "primary"), ("b.jpg", "other")]
    assert T.refs_for_card(items, _url("a.jpg"), "detail") == [_url("a.jpg")]


def test_each_shot_gets_the_most_relevant_extra_views():
    items = T.items(_data("w.jpg", "side.jpg", "port.jpg", "box.jpg", "hand.jpg", primary="w.jpg",
                          roles={"side.jpg": "angle", "port.jpg": "detail", "box.jpg": "package",
                                 "hand.jpg": "in_use"}), PID)
    w = _url("w.jpg")
    assert T.refs_for_card(items, w, "detail") == [w, _url("port.jpg"), _url("side.jpg")]
    assert T.refs_for_card(items, w, "in_box") == [w, _url("box.jpg"), _url("side.jpg")]
    assert T.refs_for_card(items, w, "lifestyle") == [w, _url("hand.jpg"), _url("side.jpg")]
    # 主图永远第一张、产品参考最多 3 张
    for shot in ("white_main", "hero_feature", "specs", "trust", "aplus_banner", "unknown"):
        refs = T.refs_for_card(items, w, shot)
        assert refs[0] == w and len(refs) <= T.MAX_PRODUCT_REFS and len(set(refs)) == len(refs)
    assert T.refs_for_card(items, "", "detail") == []


def test_scraped_primary_still_gets_uploaded_details():
    """用户只传了细节图、白底主图来自采集：辅助图照样用上。"""
    items = T.items(_data("port.jpg", roles={"port.jpg": "detail"}), PID)
    scraped = "https://m.media-amazon.com/images/I/main.jpg"
    assert T.refs_for_card(items, scraped, "detail") == [scraped, _url("port.jpg")]


def test_setting_a_new_primary_demotes_the_old_one():
    data = _data("a.jpg", "b.jpg", primary="a.jpg")
    data = T.set_role(data, PID, "b.jpg", "primary")
    roles = {i["filename"]: i["role"] for i in T.items(data, PID)}
    assert roles == {"a.jpg": "angle", "b.jpg": "primary"}
    assert data["white_product_source_check"]["manual"] is True
    # 把主图改成别的：交回白底检测
    data = T.set_role(data, PID, "b.jpg", "detail")
    assert data["white_product_source"] == ""
    with pytest.raises(LookupError):
        T.set_role(data, PID, "nope.jpg", "detail")
    assert T.normalize_role("瞎写") == "other"


def test_reference_roles_are_spelled_out_for_the_image_model():
    assert T.reference_roles_note(1, False) == ""          # 单图：沿用老前言，不多一个字
    multi = I._fidelity_preamble("scene", 3, "product", product_refs=3)
    assert "REFERENCES 1, 2, 3 all show the SAME single sellable product" in multi
    with_tpl = I._fidelity_preamble("scene", 3, "template", product_refs=2)
    assert "REFERENCE 3 is ONLY A VISUAL TEMPLATE" in with_tpl and "REFERENCES 1, 2" in with_tpl
    # 一张产品 + 模板：和以前逐字一样
    legacy = I._fidelity_preamble("scene", 2, "template")
    assert legacy.startswith("CRITICAL REFERENCE ROLES") and "REFERENCE 2 is ONLY A VISUAL TEMPLATE" in legacy


def test_provider_that_rejects_many_refs_falls_back_to_two(monkeypatch):
    monkeypatch.setattr(I._im, "source", lambda: "api")
    sent: list[list[str]] = []

    async def materialise(urls):
        return list(urls)

    async def submit(prompt, size, refs, slot):
        sent.append(list(refs))
        if len(refs) > 2:
            raise ServiceError(502, "生图失败（HTTP 400）：平台拒绝了这次请求。平台原话：too many images")
        return "task-1"

    async def wait(project_id, task_id, size, on_tick=None):
        return {"url": "/ok.png", "task": task_id}

    monkeypatch.setattr(I, "_materialise_refs", materialise)
    monkeypatch.setattr(I, "_submit_generation", submit)
    monkeypatch.setattr(I, "_await_generation", wait)
    out = asyncio.run(I.generate_image_core(PID, "p", "s", "1600x1600", ["w", "side", "port", "tpl"],
                                            "template", product_refs=3))
    assert out["url"] == "/ok.png"
    # 第一次全量，被拒后退到「主图 + 模板」
    assert sent == [["w", "side", "port", "tpl"], ["w", "tpl"]]

    sent.clear()

    async def submit_5xx(prompt, size, refs, slot):
        sent.append(list(refs))
        raise ServiceError(502, "生图失败（HTTP 500）：平台那边出错了")
    monkeypatch.setattr(I, "_submit_generation", submit_5xx)
    with pytest.raises(ServiceError):
        asyncio.run(I.generate_image_core(PID, "p", "s", "1600x1600", ["w", "side", "port"], "product"))
    assert len(sent) == 1        # 不是「参考太多」的错，不白白重试
