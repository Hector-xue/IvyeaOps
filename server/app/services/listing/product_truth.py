"""产品真值：用户上传的**多张**真实产品图，每张有角色，出图时按分镜挑合适的几张一起参考。

以前只认一张通过白底检测的图当真值，其余上传的角度图、细节图、包装图全被丢掉 ——
细节特写只能靠模型从一张正面白底图里「猜」侧面和接口长什么样。现在：

- 角色：主图（白底，身份锚点）/ 角度 / 细节 / 包装 / 使用中 / 尺寸参照 / 其他。
  白底检测通过的自动当主图候选，其余默认「其他」，用户可以改。
- 每张分镜：主图永远排第一（唯一的身份锚点），再按分镜类型补 1~2 张最相关的辅助图；
  产品参考最多 3 张，加上版式模板一共不超过 4 张。
- 参考图角色写进提示词：哪几张是**同一件产品**的不同角度（真值），哪一张只是版式模板。

本模块全是纯函数（不读库、不出网），便于单测；存取在 projects.py / shot_plan.py。
"""
from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any, Iterable

ROLES: dict[str, str] = {
    "primary": "主图",
    "angle": "角度",
    "detail": "细节",
    "package": "包装",
    "in_use": "使用中",
    "scale": "尺寸",
    "other": "其他",
}

#: 每种分镜优先补哪些辅助图（按顺序取，取满为止）
_AUX_BY_SHOT: dict[str, tuple[str, ...]] = {
    "white_main": ("angle",),
    "in_box": ("package", "angle"),
    "detail": ("detail", "angle"),
    "hero_feature": ("detail", "angle"),
    "lifestyle": ("in_use", "angle"),
    "trust": ("in_use", "angle"),
    "specs": ("scale", "angle"),
    "aplus_banner": ("angle", "in_use"),
}
_AUX_DEFAULT: tuple[str, ...] = ("angle", "detail")

MAX_PRODUCT_REFS = 3
MAX_TOTAL_REFS = 4


def normalize_role(role: Any) -> str:
    key = str(role or "").strip()
    return key if key in ROLES else "other"


def items(scrape_data: dict, project_id: str) -> list[dict]:
    """上传过的产品图，带角色。主图 = 白底检测选中的那张（或用户指定的）。

    老项目没有 ``product_truth`` 字段：按上传顺序列出，白底选中的当主图，其余「其他」。
    """
    roles = scrape_data.get("product_truth_roles") if isinstance(scrape_data.get("product_truth_roles"), dict) else {}
    primary = str(scrape_data.get("white_product_source") or "")
    out: list[dict] = []
    for path_str in scrape_data.get("uploaded_images") or []:
        name = PurePosixPath(str(path_str).replace("\\", "/")).name
        url = f"/api/listing/images/{project_id}/{name}"
        role = normalize_role(roles.get(name))
        if url == primary:
            role = "primary"
        elif role == "primary":
            role = "angle"        # 主图只能有一张：被别的图顶替了的退成「角度」
        out.append({"filename": name, "url": url, "role": role})
    return out


def set_role(scrape_data: dict, project_id: str, filename: str, role: str) -> dict:
    """改一张图的角色（返回改过的 scrape_data，调用方落库）。设成主图会顶替原来的主图。"""
    role = normalize_role(role)
    names = {i["filename"] for i in items(scrape_data, project_id)}
    if filename not in names:
        raise LookupError(f"没有这张图：{filename}")
    roles = dict(scrape_data.get("product_truth_roles") or {})
    url = f"/api/listing/images/{project_id}/{filename}"
    if role == "primary":
        previous = str(scrape_data.get("white_product_source") or "")
        if previous and previous != url:
            prev_name = PurePosixPath(previous).name
            if prev_name in names:
                roles[prev_name] = "angle"
        scrape_data["white_product_source"] = url
        scrape_data["white_product_source_check"] = {"url": url, "ready": True, "manual": True}
    elif scrape_data.get("white_product_source") == url:
        # 把主图改成别的角色 = 不再有用户指定的主图；交回白底检测重新挑
        scrape_data["white_product_source"] = ""
        scrape_data["white_product_source_check"] = {"ready": False, "reason": "role-changed"}
    roles[filename] = role
    scrape_data["product_truth_roles"] = roles
    return scrape_data


def refs_for_card(truth: Iterable[dict], primary_url: str, shot_type: str, *,
                  max_product_refs: int = MAX_PRODUCT_REFS) -> list[str]:
    """一张分镜用哪几张产品参考：主图第一，再按分镜类型补最相关的辅助图。

    ``primary_url`` 可以是采集来的白底图（用户没上传时），这时辅助图仍从上传里挑。
    """
    if not primary_url:
        return []
    chosen = [primary_url]
    pool = [t for t in truth if t.get("url") and t.get("url") != primary_url]
    for wanted in _AUX_BY_SHOT.get(shot_type, _AUX_DEFAULT):
        for t in pool:
            if len(chosen) >= max_product_refs:
                return chosen
            if t.get("role") == wanted and t["url"] not in chosen:
                chosen.append(t["url"])
                break
    return chosen


def reference_roles_note(product_refs: int, has_template: bool) -> str:
    """告诉生图模型每张参考图是什么。只有一张产品图、没有模板时返回空（沿用老的单图保真前言）。"""
    if product_refs <= 1 and not has_template:
        return ""
    lines = ["REFERENCE IMAGE ROLES — READ CAREFULLY."]
    if product_refs == 1:
        lines.append("REFERENCE 1 is the ONLY PRODUCT TRUTH.")
    else:
        ids = ", ".join(str(i) for i in range(1, product_refs + 1))
        lines.append(
            f"REFERENCES {ids} all show the SAME single sellable product from different angles or details. "
            "REFERENCE 1 is the identity anchor (front, clean background). The others exist ONLY to show "
            "sides, ports, textures, packaging or real-world scale that REFERENCE 1 cannot show. "
            "Never render more than one product unit unless the prompt asks for it, and never blend in "
            "anything that is not visible on these references.")
    if has_template:
        lines.append(
            f"REFERENCE {product_refs + 1} is ONLY A VISUAL TEMPLATE: reuse its content hierarchy, shot category, "
            "camera/view type, subject scale, negative-space map and design density, but do not copy its product "
            "identity, brand, logo, written text, person identity or exact pixels.")
    return "\n".join(lines) + "\n\n"
