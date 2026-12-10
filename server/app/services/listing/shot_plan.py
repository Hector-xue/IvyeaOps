"""整套图计划的质检、规范化、参考图绑定与兜底方案（AI 不可用时依然给出可编辑整套）。
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Optional
from .ai import vision_tier, vision_tier_label
from .common import (
    _approved_copy,
    _build_product_context,
    _cached_white_product_source,
    _clean_text,
    _copy_source,
    _db,
)
from .render_prompt import (
    _clamped_float,
    _compile_render_prompt,
    _normalise_set_style,
    _public_proof,
    _public_text,
    _readable_accent,
)
from .visual_profile import _analysis_notes, _fallback_product_visual_profile
from .visual_vocab import (
    _APLUS_NARRATIVE,
    _APLUS_ROLES,
    _APLUS_TYPE_ORDER,
    _DEFAULT_ROLES,
    _DEFAULT_TYPE_ORDER,
    _GALLERY_NARRATIVES,
    _HYPE_PROMPT_RE,
    _INTERNAL_PUBLIC_COPY_RE,
    _LAYOUT_DEFAULT_BY_TYPE,
    _LAYOUT_FAMILIES,
    _LAYOUT_STYLES,
    _LEGACY_SHOT_TYPE,
    _PRESENCES,
    _PRESENCE_DEFAULT_BY_TYPE,
    _PRESENCE_SCALE,
    _SHOT_TYPES,
    _TEXT_ZONES,
)

logger = logging.getLogger("ivyea.services.listing.visuals")


# ─── 策略质检 ─────────────────────────────────────────────────────────────────

def _creative_plan_quality(images: list[dict], deliverable: str) -> dict:
    """Deterministic strategy QA.  This intentionally does not claim the rendered
    pixels are commercially safe; product fidelity remains a human delivery gate."""
    issues: list[dict] = []

    def add(code: str, message: str, severity: str = "warning") -> None:
        issues.append({"code": code, "message": message, "severity": severity})

    if not images:
        add("empty", "方案中没有可生成的分镜", "error")
    if deliverable == "gallery" and images:
        main = images[0]
        if main.get("shot_type") != "white_main" or main.get("text_on_image"):
            add("main_compliance", "首图必须是纯白底、无文字主图", "error")
        if not 5 <= len(images) <= 8:
            add("gallery_count", "商品套图建议保留 5–8 张", "warning")
    presences = [str(img.get("product_presence") or "supporting") for img in images]
    hero_count = sum(p == "hero" for p in presences)
    if hero_count > 2:
        add("presence_monotony", f"{hero_count} 张都以产品为绝对主体，构图同质化——优秀套图的产品大特写不超过 2 张", "error")
    if deliverable == "gallery" and len(images) >= 5 and not any(p in ("absent", "environmental") for p in presences):
        add("presence_no_story", "整套没有任何成果/场景叙事图（产品缺席或极小的画面），不符合优秀 3C 套图语法", "error")
    layouts = [str(img.get("layout") or "") for img in images]
    for layout in set(layouts):
        if layout and layout != "white_main" and layouts.count(layout) > 2:
            add("layout_repetition", f"版式 {layout} 使用了 {layouts.count(layout)} 次，建议不超过 2 次")
    seen_points: set[str] = set()
    seen_concepts: set[str] = set()
    seen_cameras: set[str] = set()
    for idx, image in enumerate(images):
        point = str(image.get("selling_point") or "").strip().lower()
        if point and point in seen_points:
            add("duplicate_story", f"第 {idx + 1} 张与其他分镜重复表达同一卖点")
        seen_points.add(point)
        if image.get("asset_mode") == "generate":
            concept = re.sub(r"\s+", " ", str(image.get("visual_concept") or "").strip().lower())
            camera = re.sub(r"\s+", " ", str(image.get("camera_direction") or "").strip().lower())
            treatment = str(image.get("product_treatment") or "").strip()
            if not concept or not camera or not treatment:
                add("missing_art_direction", f"第 {idx + 1} 张缺少独立视觉概念、镜头或产品物理处理说明", "error")
            if concept and concept in seen_concepts:
                add("duplicate_visual_concept", f"第 {idx + 1} 张重复使用同一视觉概念", "error")
            if camera and camera in seen_cameras:
                add("duplicate_camera_direction", f"第 {idx + 1} 张重复使用同一镜头构图", "error")
            seen_concepts.add(concept)
            seen_cameras.add(camera)
        if _HYPE_PROMPT_RE.search(str(image.get("render_prompt") or "")):
            add("ai_aesthetic", f"第 {idx + 1} 张仍包含容易产生 AI 感的夸张场景词", "error")
        if len(str(image.get("headline") or "")) > 48:
            add("headline_length", f"第 {idx + 1} 张标题偏长，手机端可读性较差")
        for field in ("headline", "subline", "big_number", "eyebrow", "supporting_text", "proof", "callout"):
            if _INTERNAL_PUBLIC_COPY_RE.search(str(image.get(field) or "")):
                add("internal_copy", f"第 {idx + 1} 张把内部审核说明写进了消费者文案", "error")
                break
        public_copy = [
            str(image.get(field) or "").strip()
            for field in ("eyebrow", "headline", "subline", "big_number", "callout", "supporting_text", "proof")
            if str(image.get(field) or "").strip()
        ]
        if image.get("text_on_image"):
            prompt = str(image.get("render_prompt") or "")
            if not public_copy:
                add("missing_artwork_copy", f"第 {idx + 1} 张启用了图上文字但没有可生成的公开文案", "error")
            else:
                def _in_prompt(value: str) -> bool:
                    # 文案合同以 JSON 形式编译进提示词，含引号/反斜杠的文案会被
                    # 转义（2.0" → 2.0\"）——按转义后形态比对，避免误报。
                    return value in prompt or json.dumps(value, ensure_ascii=False)[1:-1] in prompt
                if "[FINAL ARTWORK COPY]" not in prompt or any(not _in_prompt(v) for v in public_copy):
                    add("copy_not_compiled", f"第 {idx + 1} 张公开文案尚未完整编译进最终生图提示词", "error")
        if image.get("proof") and not _public_proof(image.get("proof")):
            add("invalid_public_proof", f"第 {idx + 1} 张的证明数字不是简短、可公开的事实", "error")
        expected_size = "1464x600" if deliverable == "aplus" else "1600x1600"
        if image.get("size") != expected_size:
            add("canvas_mismatch", f"第 {idx + 1} 张画布必须统一为 {expected_size}", "error")
        if image.get("asset_mode") != "generate":
            add("direct_generation_required", f"第 {idx + 1} 张未使用统一的模型直出策略", "error")
        presence = str(image.get("product_presence") or ("absent" if image.get("show_product") is False else "supporting"))
        if presence != "absent" and not image.get("product_source_url"):
            add("product_pending", f"第 {idx + 1} 张需要上传或采集的产品真值图，禁止无参考生成", "error")
        headline_text = str(image.get("headline") or "").strip()
        if headline_text and (
            headline_text.endswith((":", "-", ",", "：")) or headline_text.startswith("[")
            or re.search(r"\b(?:the|a|an|with|and|to|of|for)$", headline_text, re.I)
        ):
            add("headline_fragment", f"第 {idx + 1} 张标题是截断碎片（\"{headline_text[:30]}\"），必须是完整短语", "error")
        if image.get("requires_source"):
            add("missing_evidence", f"第 {idx + 1} 张依赖未提供的真实证据，应换成有事实支撑的直出画面", "error")
        if idx and not image.get("evidence"):
            add("missing_claim_source", f"第 {idx + 1} 张缺少卖点依据")
        if image.get("final_url"):
            render_qa = image.get("render_qa") if isinstance(image.get("render_qa"), dict) else {}
            if not render_qa:
                add("render_unreviewed", f"第 {idx + 1} 张尚未通过成图质检", "error")
            elif render_qa.get("ready") is not True:
                add("render_failed", f"第 {idx + 1} 张成图质检未通过", "error")
    error_count = sum(i["severity"] == "error" for i in issues)
    score = max(0, 100 - error_count * 22 - (len(issues) - error_count) * 6)
    return {
        "score": score,
        "ready": not error_count and bool(images),
        "issues": issues,
        "note": "策略、公开文案、画布和已生成图片的质检结果；生成图还需通过产品一致性硬门槛并由人工终审。",
    }


# ─── 计划规范化 ───────────────────────────────────────────────────────────────

def _normalize_shot_plan(plan: dict, target_count: int, deliverable: str = "gallery") -> dict:
    """Clamp/repair an LLM visual plan into the shape used by the studio."""
    deliverable = "aplus" if deliverable == "aplus" else "gallery"
    plan_style = plan.get("style") if isinstance(plan.get("style"), dict) else {}
    product_profile = plan.get("product_profile") if isinstance(plan.get("product_profile"), dict) else {}
    if not product_profile and _clean_text(plan.get("product_lock")):
        product_profile = _fallback_product_visual_profile(_clean_text(plan.get("product_lock")))
    profile_anchors = [
        _clean_text(value) for value in (product_profile.get("fidelity_anchors") or [])
        if _clean_text(value)
    ][:8]
    profile_opportunities = [
        _clean_text(value) for value in (product_profile.get("visual_opportunities") or []) if _clean_text(value)
    ]
    profile_interactions = [
        _clean_text(value) for value in (product_profile.get("natural_interactions") or []) if _clean_text(value)
    ]
    default_cameras = [
        "eye-level three-quarter hero with accurate scale",
        "close three-quarter feature view with selective depth of field",
        "honest human-scale use view with natural contact",
        "macro detail connected to the complete product context",
        "slightly elevated comparison view with clear spatial hierarchy",
        "orthographic configuration view with realistic perspective",
        "wide environmental view with deliberate negative space",
        "alternate-side trust close with restrained depth",
    ]
    plan_style = _normalise_set_style(plan_style, product_profile)
    creative_brief = _clean_text(plan.get("creative_brief"))
    artwork_language = _clean_text(plan.get("language")) or "en"
    raw = plan.get("images") if isinstance(plan, dict) else None
    accent_candidates = [
        str(item.get("accent_color")) for item in (raw or [])
        if isinstance(item, dict) and str(item.get("accent_color") or "").strip()
    ]
    set_accent_raw = str(plan_style.get("accent_color") or (
        max(set(accent_candidates), key=accent_candidates.count) if accent_candidates else "#4F8CFF"
    ))
    clean: list[dict] = []
    for i, it in enumerate(raw or []):
        if not isinstance(it, dict):
            continue
        callout = _public_text(it.get("callout"), 90)
        headline = _public_text(it.get("headline"), 48)
        subline = _public_text(it.get("subline"), 110)
        supporting_text = _public_text(it.get("supporting_text"), 90)
        eyebrow = _public_text(it.get("eyebrow"), 24)
        big_number = _public_text(it.get("big_number"), 20)
        proof = _public_proof(it.get("proof"))
        stype = str(it.get("shot_type") or "").strip().lower()
        stype = _LEGACY_SHOT_TYPE.get(stype, stype)
        if stype not in _SHOT_TYPES:
            order = _APLUS_TYPE_ORDER if deliverable == "aplus" else _DEFAULT_TYPE_ORDER
            stype = order[i] if i < len(order) else "hero_feature"
        # 产品出场光谱：策划可指定 hero/supporting/environmental/absent；
        # 不再强制每张图都以产品为主体（对标优秀 3C 套图语法）。
        presence = str(it.get("product_presence") or "").strip().lower()
        if presence not in _PRESENCES:
            presence = _PRESENCE_DEFAULT_BY_TYPE.get(stype, "supporting")
        layout = str(it.get("layout") or "").strip().lower()
        if layout not in _LAYOUT_FAMILIES:
            layout = _LAYOUT_DEFAULT_BY_TYPE.get(stype, "poster_hero")
        if layout == "white_main":
            presence = "hero"
        if layout in {"result_showcase"}:
            presence = "absent"
        show_product = presence != "absent"
        text_zone = str(it.get("text_zone") or it.get("text_pos") or "top-left")
        if text_zone not in _TEXT_ZONES:
            text_zone = "top-left"
        layout_style = str(it.get("layout_style") or "editorial")
        if layout_style not in _LAYOUT_STYLES:
            layout_style = "editorial"
        roles = _APLUS_ROLES if deliverable == "aplus" else _DEFAULT_ROLES
        role = str(it.get("role") or roles[min(i, len(roles) - 1)])
        if deliverable == "gallery" and i == 0:
            role = "主图"
        text_on_image = bool(it.get(
            "text_on_image",
            bool(callout or headline or subline or supporting_text or eyebrow or proof or big_number),
        )) and not (deliverable == "gallery" and i == 0)
        opportunity = profile_opportunities[i % len(profile_opportunities)] if profile_opportunities else f"product-specific {stype}"
        interaction = profile_interactions[i % len(profile_interactions)] if profile_interactions else "natural real-world use"
        visual_concept = _clean_text(it.get("visual_concept")) or f"{opportunity} for {role}"
        camera_direction = _clean_text(it.get("camera_direction")) or default_cameras[i % len(default_cameras)]
        product_treatment = _clean_text(it.get("product_treatment")) or (
            f"{_clean_text(product_profile.get('form_and_scale')) or 'accurate real-world scale and orientation'}; {interaction}"
        )
        expected_size = "1464x600" if deliverable == "aplus" else "1600x1600"
        graphic_labels = [
            _public_text(value, 34) for value in (it.get("graphic_labels") or [])
            if _public_text(value, 34)
        ][:6]
        if not graphic_labels:
            graphic_labels = [value for value in (
                proof,
                _public_text(supporting_text, 34),
            ) if value][:6]
        accent_color = set_accent_raw
        fact_text = " ".join(str(it.get(key) or "") for key in ("scene", "headline", "evidence", "selling_point")).lower()
        if accent_color.upper() == "#4F8CFF" and re.search(r"\b(outdoor|forest|wildlife|hunting|garden|farm|nature)\b", fact_text):
            accent_color = "#67C95B"
        accent_color = _readable_accent(accent_color)
        versions = [v for v in (it.get("versions") or []) if isinstance(v, dict)][-8:]
        base_url = str(it.get("base_url") or "")
        final_url = str(it.get("final_url") or "")
        render_qa = it.get("render_qa") if isinstance(it.get("render_qa"), dict) else None
        human_reviewed = bool(it.get("human_reviewed", False)) and bool((render_qa or {}).get("ready"))
        clean.append({
            "slot": str(it.get("slot") or (("main" if i == 0 else f"sub{len(clean)}") if deliverable == "gallery" else f"aplus_{len(clean) + 1}")),
            "role": role,
            "shot_type": stype,
            "product_presence": presence,
            "layout": layout,
            "show_product": show_product,
            "angle": str(it.get("angle") or ""),
            "scene": str(it.get("scene") or ""),
            "selling_point": (str(it.get("selling_point")).strip() or None) if it.get("selling_point") else None,
            "buyer_question": str(it.get("buyer_question") or ""),
            "evidence": str(it.get("evidence") or ""),
            "headline": headline,
            "subline": subline,
            "big_number": big_number,
            "callout": callout,
            "supporting_text": supporting_text,
            "eyebrow": eyebrow,
            "proof": proof,
            "text_on_image": text_on_image,
            "text_pos": text_zone,  # legacy consumer alias
            "text_zone": text_zone,
            "layout_style": layout_style,
            "layout_blueprint": "",
            "panel_prompts": [],
            "graphic_labels": graphic_labels,
            "theme": str(it.get("theme") or "auto"),
            "accent_color": accent_color,
            "composition": str(it.get("composition") or ""),
            "visual_concept": visual_concept,
            "camera_direction": camera_direction,
            "product_treatment": product_treatment,
            "asset_mode": "generate",
            "manual_template": False,
            "requires_source": False,
            "source_requirement": "使用上传图优先的产品真值参考；仅允许改变场景、镜头、构图、光线、辅助设计和指定图上文案",
            "source_url": "",
            "product_source_url": str(it.get("product_source_url") or ""),
            "template_url": str(it.get("template_url") or ""),
            "template_index": 0,
            "template_analysis": None,
            "background_prompt": "",
            "product_scale": _clamped_float(
                it.get("product_scale"), _PRESENCE_SCALE.get(presence, 0.32), 0.0, 0.9),
            "acceptance_criteria": [str(v) for v in (it.get("acceptance_criteria") or []) if str(v).strip()][:6],
            "size": expected_size,
            "render_prompt": str(it.get("render_prompt") or ""),
            "base_url": base_url,
            "final_url": final_url,
            "versions": versions,
            "render_qa": render_qa,
            "auto_retry_count": 1 if it.get("auto_retry_count") else 0,
            "last_retry_guidance": [
                str(value) for value in (it.get("last_retry_guidance") or []) if str(value).strip()
            ][:6],
            "human_reviewed": human_reviewed,
        })
    if clean and deliverable == "gallery":  # 第一张永远是纯白底无字主图
        clean[0].update(slot="main", role="主图", shot_type="white_main", show_product=True,
                        product_presence="hero", layout="white_main", product_scale=0.85,
                        text_on_image=False, callout=None, headline=None, subline=None,
                        big_number=None, supporting_text=None,
                        eyebrow=None, proof=None, text_zone="top-left", text_pos="top-left",
                        layout_style="minimal", layout_blueprint="",
                        panel_prompts=[], graphic_labels=[], requires_source=False, asset_mode="generate",
                        source_requirement="以上传或采集主图为不可变产品真值，模型直接生成合规纯白底主图")
    # ── 构图配额：防止"张张都是产品大特写"的同质化 ─────────────────────────
    # hero 上限 2（含 white_main）；≥5 张的整套至少 1 张 absent/environmental。
    hero_indexes = [idx for idx, card in enumerate(clean) if card["product_presence"] == "hero"]
    for idx in hero_indexes[2:]:
        clean[idx]["product_presence"] = "supporting"
        clean[idx]["product_scale"] = _PRESENCE_SCALE["supporting"]
    if len(clean) >= 5 and not any(
        card["product_presence"] in ("absent", "environmental") for card in clean
    ):
        # 把最适合"成果/对比"叙事的一张转成 absent（优先 comparison/specs/trust）
        for prefer in ("comparison", "specs", "trust", "lifestyle"):
            for idx, card in enumerate(clean):
                if idx and card["shot_type"] == prefer and not card.get("final_url"):
                    card["product_presence"] = "absent"
                    card["show_product"] = False
                    card["layout"] = "result_showcase" if prefer != "specs" else "spec_grid"
                    card["product_scale"] = 0.0
                    break
            else:
                continue
            break
    # ── 统一编译最终生图提示词（结构字段 → 确定性 prompt）──────────────────
    plan_ctx = {
        "creative_brief": creative_brief,
        "language": artwork_language,
        "product_lock": str(plan.get("product_lock") or "").strip(),
    }
    for card in clean:
        card["render_prompt"] = _compile_render_prompt(
            card, plan_style, product_profile, plan_ctx, deliverable,
        )
    clean = clean[:target_count] if target_count and target_count > 0 else clean[:8]
    normalized = {
        "deliverable": deliverable,
        "planning_mode": "adaptive_direct_text",
        "style": plan_style,
        "product_profile": product_profile,
        "product_lock": str(plan.get("product_lock") or "").strip(),
        "story": str(plan.get("story") or "").strip(),
        "creative_brief": creative_brief,
        "language": artwork_language,
        "template_mode": False,
        "product_source_url": str(plan.get("product_source_url") or ""),
        "template_images": [],
        "template_story": plan.get("template_story") if isinstance(plan.get("template_story"), list) else [],
        "planner": str(plan.get("planner") or ""),
        "images": clean,
        "set_qa": plan.get("set_qa") if isinstance(plan.get("set_qa"), dict) else None,
    }
    if normalized["style"] is not None:
        normalized["style"]["accent_color"] = clean[0]["accent_color"] if clean else _readable_accent(set_accent_raw)
    normalized["quality"] = _creative_plan_quality(clean, deliverable)
    return normalized


def _bind_reference_templates(plan: dict, project_id: str, scrape_data: dict,
                              deliverable: str) -> dict:
    """给每张卡绑定产品真值（presence≠absent 时），并按逆向学习结果绑版式模板。

    - product_source_url：上传优先的白底产品真值；absent 卡不需要（产品不出现）。
    - template_url：template_story 里 shot_type/layout 匹配的竞品图 → 渲染层走
      双参考（REFERENCE 2 = 仅版式模板）。absent 卡不绑（无产品真值可当 REF 1）。
    """
    from . import product_truth
    product_source = _cached_white_product_source(scrape_data)
    truth = product_truth.items(scrape_data, project_id)
    images = plan.get("images") if isinstance(plan.get("images"), list) else []
    story = plan.get("template_story") if isinstance(plan.get("template_story"), list) else []
    plan["product_source_url"] = product_source
    plan["product_truth_count"] = len(truth)
    plan["template_images"] = [t.get("url") for t in story if t.get("url")]
    plan["template_mode"] = bool(plan["template_images"])
    used_template_indexes: set[int] = set()

    def _match_template(image: dict) -> dict | None:
        for t in story:
            if t.get("index") in used_template_indexes or not t.get("url"):
                continue
            if t.get("shot_type") == image.get("shot_type") or t.get("layout") == image.get("layout"):
                return t
        return None

    for image in images:
        if not isinstance(image, dict):
            continue
        previous_product = str(image.get("product_source_url") or "")
        presence = str(image.get("product_presence") or "supporting")

        def invalidate_render() -> None:
            if image.get("final_url"):
                history = list(image.get("versions") or [])
                history.append({
                    "url": image.get("final_url"), "base_url": image.get("base_url") or "",
                    "render_qa": image.get("render_qa"), "created_at": "invalidated-by-source-migration",
                })
                image["versions"] = history[-8:]
            image["base_url"] = ""
            image["final_url"] = ""
            image["render_qa"] = None
            image["human_reviewed"] = False

        image["asset_mode"] = "generate"
        image["show_product"] = presence != "absent"
        image["requires_source"] = False
        image["source_url"] = ""
        image["source_requirement"] = (
            "产品不出现在本张画面（成果/对比/信息版式），文字与数字只能来自已确认文案"
            if presence == "absent" else
            "以上传图优先的产品真值为高保真参考；仅改变场景、镜头、构图、光线、辅助设计和指定图上文案"
        )
        image["product_source_url"] = "" if presence == "absent" else product_source
        # 主图 + 这张分镜最相关的角度/细节图（产品不出场的卡不要）
        image["product_refs"] = ([] if presence == "absent" else
                                 product_truth.refs_for_card(truth, product_source, str(image.get("shot_type") or "")))
        template = None
        if presence != "absent" and str(image.get("shot_type")) != "white_main":
            template = _match_template(image)
        if template:
            used_template_indexes.add(template.get("index"))
            image["template_url"] = str(template.get("url") or "")
            image["template_index"] = int(template.get("index") or 0)
            image["template_analysis"] = {
                "visual_structure": template.get("visual_structure", ""),
                "role": template.get("role", ""),
            }
        else:
            image["template_url"] = ""
            image["template_index"] = 0
            image["template_analysis"] = None
        image["layout_blueprint"] = ""
        image["panel_prompts"] = []
        image["manual_template"] = False
        if (image.get("final_url") and presence != "absent"
                and previous_product and previous_product != product_source):
            invalidate_render()

    quality = _creative_plan_quality(images, deliverable)
    # 把"因能力不足跳过的分析"并进质检结果，走前端已有的 issues 渲染通道，
    # 不再另造一套展示。severity=info 不参与扣分——降级不是方案缺陷。
    notes = _analysis_notes(scrape_data)
    if notes:
        quality["issues"] = list(quality.get("issues") or []) + [
            {"code": n["code"], "message": n["message"], "severity": "info"} for n in notes
        ]
        quality["skipped_analyses"] = notes
    quality["vision_tier"] = vision_tier()
    quality["vision_tier_label"] = vision_tier_label()
    plan["quality"] = quality
    return plan


# ─── 兜底方案（AI 不可用时依然给出可编辑整套）─────────────────────────────────

def _color_directive(color_scheme: str, analysis_data: dict) -> str:
    """Color instruction shared by all prompt builders.

    - explicit scheme  → lock to it across every slot
    - empty / 'auto'   → reuse a palette already locked on the project, else
                         tell the model to pick ONE palette and emit exact hex codes
    Keeping the palette identical across slots (and across single-slot
    regeneration) is what stops the color drift between generated images.
    """
    cs = (color_scheme or "").strip()
    saved = str((analysis_data or {}).get("palette") or (analysis_data or {}).get("visual_style") or "").strip()
    if cs and cs.lower() != "auto":
        return (f"- MANDATORY COLOR PALETTE: Use '{cs}' as the dominant palette for EVERY image — same "
                f"backgrounds, props, lighting and color grading. Express it as 4-6 explicit HEX codes in "
                f"visual_style and reuse those exact codes in every prompt.")
    if saved:
        return (f"- MANDATORY COLOR PALETTE (locked for consistency): {saved}\n  Reuse these EXACT colors in "
                f"every prompt. Do not introduce a new dominant color.")
    return ("- COLOR PALETTE: Choose ONE cohesive palette for the whole set, express it as 4-6 explicit HEX "
            "codes inside visual_style, and apply that SAME hex palette to EVERY image so the set looks unified.")


def _persist_visual_anchor(project_id: str, row, result: dict) -> None:
    """Save product_lock / visual_style / palette onto the project's analysis_data
    so later single-slot regenerations reuse the same product description and colors."""
    if not isinstance(result, dict):
        return
    lock = str(result.get("product_lock") or "").strip()
    style = str(result.get("visual_style") or "").strip()
    if not lock and not style:
        return
    try:
        conn = _db()
        cur = conn.execute("SELECT analysis_data FROM listing_projects WHERE id = ?", (project_id,)).fetchone()
        existing = json.loads(cur["analysis_data"]) if cur and cur["analysis_data"] else {}
        if lock:
            existing["product_lock"] = lock
        if style:
            existing["visual_style"] = style
            existing["palette"] = style
        conn.execute(
            "UPDATE listing_projects SET analysis_data = ?, updated_at = ? WHERE id = ?",
            (json.dumps(existing, ensure_ascii=False), time.time(), project_id),
        )
        conn.commit()
        conn.close()
    except Exception:
        logger.debug("_db 失败（旁路，已忽略）", exc_info=True)


def _auto_product_source(project_id: str, scrape_data: dict) -> str:
    """Choose the one source that passed white-background verification.

    Uploaded files are not automatically trusted: a lifestyle or infographic
    upload is useful evidence but is not the clean product identity anchor this
    workflow requires. upload_product_image stores a passing upload as the
    selected white_product_source, so deliberate verified uploads still win.
    """
    return _cached_white_product_source(scrape_data)


def _extract_fallback_copy(bullet: str) -> tuple[str, str, str]:
    """从一条五点提取 (headline, subline, big_number)。

    优先取 [Bold Header] / "HEADER:" 头部做标题（完整短语），正文首句截为副文案；
    再用正则捞一个可作大数字锚的规格（0.1s / 36MP / IP66 / 120° …）。
    老实现按词数硬切（前 6 词做标题）产出"[Trigger Speed]: A"式碎片，禁止回归。
    """
    text = _clean_text(bullet)
    headline, body = "", text
    m = re.match(r"^\[([^\]]{2,40})\]\s*:?\s*(.*)$", text)
    if not m:
        m = re.match(r"^([A-Z][A-Z0-9 &/\-]{2,34})\s*[:：]\s*(.*)$", text)
    if m:
        headline = _clean_text(m.group(1)).title() if m.group(1).isupper() else _clean_text(m.group(1))
        body = _clean_text(m.group(2))
    else:
        first = re.split(r"[.。;；]", text, 1)[0]
        words = first.split()
        if len(words) <= 5:
            headline = first
    subline = ""
    if body:
        first_clause = re.split(r"[.。;；]", body, 1)[0]
        words = first_clause.split()
        subline = " ".join(words[:14]).rstrip(",，")
        if len(words) > 14:
            subline = ""  # 截不出完整短句就宁可不要
    number = ""
    nm = re.search(
        r"\b(IP\d{2}|\d+(?:\.\d+)?\s?(?:MP|K|fps|s|sec|ft|m|mm|°|%|GB|TB|h|hr|min|mAh|W|Hz|x|X)\b[\w/]*)",
        text,
    )
    if nm:
        number = _clean_text(nm.group(1))[:16]
    return headline[:48], subline[:110], number


def _shot_plan_fallback(row, scrape_data: dict, analysis_data: dict, target_count: int,
                        color_scheme: str, deliverable: str = "gallery",
                        product_profile: Optional[dict] = None) -> dict:
    """LLM 策划不可用时的确定性方案：按内置精品叙事库排布 presence/版式，
    文案从五点结构化提取，提示词交给同一个编译器——兜底也不再千篇一律。"""
    deliverable = "aplus" if deliverable == "aplus" else "gallery"
    n = target_count if target_count and target_count > 0 else (5 if deliverable == "aplus" else 7)
    bullets = [ln[2:] for ln in _approved_copy(row).splitlines() if ln.startswith("- ")]
    if not bullets:
        src_copy = _copy_source(row, scrape_data, analysis_data)
        bullets = src_copy["usp"] + src_copy["bullets"]
    profile = product_profile if isinstance(product_profile, dict) and product_profile else _fallback_product_visual_profile(
        _build_product_context(row, scrape_data, analysis_data)
    )
    behaviour = _clean_text(profile.get("object_behavior")) or "category_specific"
    narrative = (_APLUS_NARRATIVE if deliverable == "aplus"
                 else _GALLERY_NARRATIVES.get(behaviour, _GALLERY_NARRATIVES["category_specific"]))
    steps = list(narrative[:n])
    while len(steps) < n:
        steps.append(("hero_feature", "supporting", "poster_hero", f"卖点 {len(steps)}"))
    scenes = [str(v) for v in (profile.get("scene_families") or []) if str(v).strip()]
    opportunities = [str(v) for v in (profile.get("visual_opportunities") or []) if str(v).strip()]
    camera_directions = [
        "eye-level environmental view with a clear foreground-to-background path",
        "close tactile three-quarter view with selective depth of field",
        "honest human-scale use view with natural contact and posture",
        "quiet editorial wide shot with asymmetrical negative space",
        "macro construction detail anchored to the complete product context",
        "slightly elevated view with clear spatial hierarchy",
        "alternate-side view that does not repeat the hero angle",
    ]
    imgs = []
    copy_cursor = 0
    for i, (stype, presence, layout, role) in enumerate(steps):
        slot = ("main" if i == 0 else f"sub{i}") if deliverable == "gallery" else f"aplus_{i + 1}"
        headline = subline = number = ""
        sp = None
        if not (deliverable == "gallery" and i == 0):
            sp = bullets[copy_cursor % len(bullets)] if bullets else None
            copy_cursor += 1
            if sp:
                headline, subline, number = _extract_fallback_copy(sp)
        imgs.append({
            "slot": slot, "role": role, "shot_type": stype,
            "product_presence": presence, "layout": layout,
            "selling_point": _clean_text(sp) or None,
            "evidence": _clean_text(sp),
            "headline": headline or None, "subline": subline or None,
            "big_number": number or None,
            "text_on_image": bool(headline or subline or number),
            "text_zone": "top-center",
            "scene": scenes[i % len(scenes)] if scenes else "",
            "visual_concept": (opportunities[i % len(opportunities)] if opportunities else f"{role} storytelling"),
            "camera_direction": camera_directions[i % len(camera_directions)],
            "acceptance_criteria": ["产品外观与参考图一致", "版式与整套统一", "手机端文字可读"],
            "size": "1464x600" if deliverable == "aplus" else "1600x1600",
        })
    return _normalize_shot_plan({
        "images": imgs,
        "style": {"palette": color_scheme} if color_scheme else {},
        "product_lock": analysis_data.get("product_lock", ""),
        "product_profile": profile, "planning_mode": "adaptive_direct_text",
    }, n, deliverable)


def _persist_shot_plan(project_id: str, plan: dict, deliverable: str = "gallery") -> None:
    try:
        conn = _db()
        row = conn.execute("SELECT creative_sets FROM listing_projects WHERE id = ?", (project_id,)).fetchone()
        sets = {}
        if row and row["creative_sets"]:
            try:
                sets = json.loads(row["creative_sets"])
            except Exception:
                sets = {}
        deliverable = "aplus" if deliverable == "aplus" else "gallery"
        sets[deliverable] = plan
        if deliverable == "gallery":
            conn.execute(
                "UPDATE listing_projects SET creative_sets=?, shot_plan=?, updated_at=? WHERE id=?",
                (json.dumps(sets, ensure_ascii=False), json.dumps(plan, ensure_ascii=False), time.time(), project_id),
            )
        else:
            conn.execute(
                "UPDATE listing_projects SET creative_sets=?, updated_at=? WHERE id=?",
                (json.dumps(sets, ensure_ascii=False), time.time(), project_id),
            )
        conn.commit()
        conn.close()
    except Exception:
        logger.debug("_db 失败（旁路，已忽略）", exc_info=True)
