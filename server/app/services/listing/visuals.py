"""套图美术指导：产品画像 → 整套策划 → 提示词编译 → 质检门槛。

复核（单图/整套）走统一视觉链（stream_vision），不再直连 apimart /messages
（该端点恒 403，老实现导致复核永远"未返回"）。
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import time
from typing import Optional

import httpx
from pydantic import BaseModel

from app.core.errors import ServiceError

from .ai import (
    _call_ai,
    _collect_vision,
    has_vision,
)
from .common import (
    _approved_copy,
    _build_product_context,
    _clean_text,
    _detect_white_product_source,
    _fetch_image_bytes,
    _strip_json,
    project_row,
    update_project,
)
from .jobs import JobHandle, start_job
from .visual_vocab import (
    _APLUS_NARRATIVE,
    _GALLERY_NARRATIVES,
    _INTERNAL_PUBLIC_COPY_RE,
    _SOURCE_LOCKED_TYPES,
)
from .render_prompt import _public_proof
from .visual_profile import (
    _analyze_product_visual_identity,
    _analyze_reference_templates,
    _fallback_product_visual_profile,
)
from .shot_plan import (
    _bind_reference_templates,
    _color_directive,
    _normalize_shot_plan,
    _persist_shot_plan,
    _persist_visual_anchor,
    _shot_plan_fallback,
)

logger = logging.getLogger("ivyea.services.listing.visuals")


class PlanImageSetReq(BaseModel):
    target_count: int = 0           # 0 = let the AI pick (5–8); else exact count
    color_scheme: str = ""
    language: str = "en"            # callout language hint (for typography)
    deliverable: str = "gallery"    # gallery | aplus; both use the same engine
    visual_tone: str = "natural"    # natural | studio | editorial
    brief: str = ""


class ReviewRenderReq(BaseModel):
    url: str
    size: str = "1600x1600"
    slot: str = ""
    role: str = ""
    shot_type: str = ""
    layout_blueprint: str = ""
    eyebrow: str = ""
    headline: str = ""
    subline: str = ""
    big_number: str = ""
    callout: str = ""
    supporting_text: str = ""
    proof: str = ""
    source_url: str = ""
    show_product: bool = True
    product_presence: str = "supporting"   # hero|supporting|environmental|absent
    product_fidelity_anchors: list[str] = []


class ReviewSetReq(BaseModel):
    deliverable: str = "gallery"


# ─── 整套策划（后台 job）─────────────────────────────────────────────────────

async def run_plan_image_set(project_id: str, body: PlanImageSetReq,
                             handle: Optional[JobHandle] = None) -> dict:
    """Plan either a gallery or A+ set through the same evidence-led engine."""

    def progress(stage: str, message: str, value: float) -> None:
        if handle:
            handle.update(stage=stage, message=message, progress=value)

    row = project_row(project_id)
    if not row:
        raise ServiceError(404)
    scrape_data = json.loads(row["scrape_data"]) if row["scrape_data"] else {}
    analysis_data = json.loads(row["analysis_data"]) if row["analysis_data"] else {}
    product_context = _build_product_context(row, scrape_data, analysis_data)
    ref_images = scrape_data.get("reference_images", []) or scrape_data.get("imageUrls", [])
    ref_text = "\n".join(ref_images[:3]) if ref_images else "(no reference images)"
    progress("white", "校验白底产品真值…", 0.08)
    try:
        white_source, white_report = await asyncio.wait_for(
            _detect_white_product_source(project_id, scrape_data), timeout=120,
        )
    except Exception:
        white_source, white_report = "", []
    scrape_data["white_product_source"] = white_source
    scrape_data["white_product_source_check"] = {
        "ready": bool(white_source),
        "selected": white_source,
        "candidates": white_report,
    }
    try:
        update_project(project_id, scrape_data=json.dumps(scrape_data, ensure_ascii=False))
    except Exception:
        logger.debug("update_project 失败（旁路，已忽略）", exc_info=True)
    progress("identity", "分析产品视觉身份…", 0.25)
    try:
        product_profile = await asyncio.wait_for(
            _analyze_product_visual_identity(scrape_data, product_context, white_source), timeout=150,
        )
    except Exception:
        product_profile = _fallback_product_visual_profile(product_context)
    product_profile_text = json.dumps(product_profile, ensure_ascii=False, indent=2)
    img_sp = analysis_data.get("image_insights", "")
    approved = _approved_copy(row)
    color_directive = _color_directive(body.color_scheme, analysis_data)
    deliverable = "aplus" if body.deliverable == "aplus" else "gallery"
    # 通道 2：竞品套图逆向学习。采到 ≥4 张（通常是优秀卖家的完整套图）且视觉可用
    # 时，把每张的版式语法逆向出来喂给策划器——借结构，不借像素。
    plan_template_story: list[dict] = []
    if deliverable == "gallery":
        # 参考图数量与视觉能力两道闸都收在 _analyze_reference_templates 里，
        # 这里**不要**再复制一份：闸在外面时，"没有视觉能力"这条路根本进不了函数，
        # 于是跳过原因也就没人记录——用户看到的又是一份莫名其妙少了东西的方案。
        progress("templates", "逆向学习竞品套图版式…", 0.32)
        try:
            plan_template_story = await asyncio.wait_for(
                _analyze_reference_templates(scrape_data), timeout=180,
            )
        except Exception:
            plan_template_story = []
    max_count = 6 if deliverable == "aplus" else 8
    n = max(0, min(int(body.target_count or 0), max_count))
    count_rule = (
        f"Produce EXACTLY {n} modules." if n else
        ("Produce 4–6 A+ modules." if deliverable == "aplus" else "Choose 5–8 images; default to 7 when the facts support it.")
    )
    deliverable_rules = (
        "A+ modules use a wide 1464x600 canvas. Build one brand story across a banner, primary benefit, "
        "usage/education, detail or comparison, and trust close. Do not create a white Amazon main image."
        if deliverable == "aplus" else
        "The first image is the Amazon white main image. The remaining images form a mobile-first sales story."
    )

    behaviour = _clean_text(product_profile.get("object_behavior")) or "category_specific"
    narrative = (_APLUS_NARRATIVE if deliverable == "aplus"
                 else _GALLERY_NARRATIVES.get(behaviour, _GALLERY_NARRATIVES["category_specific"]))
    narrative_text = "\n".join(
        f"  {i + 1}. shot_type={s} · product_presence={p} · layout={l} · 角色={r}"
        for i, (s, p, l, r) in enumerate(narrative[: n or len(narrative)])
    )
    template_story = plan_template_story or []
    template_text = ""
    if template_story:
        template_text = "\n## COMPETITOR GALLERY GRAMMAR (reverse-engineered from a top seller — reuse the STRUCTURE, never the pixels/brand)\n" + "\n".join(
            f"  {t.get('index')}. {t.get('role')} · {t.get('shot_type')} · presence≈{t.get('product_presence', 'supporting')} · {t.get('visual_structure', '')[:120]}"
            for t in template_story[:8]
        )

    prompt = f"""You are a senior ecommerce creative director planning a commercially usable Amazon {deliverable} set. {count_rule}

Study how flagship 3C brands (DJI / Anker level) build galleries: only 1-2 images show the product as the dominant
subject. The rest rotate the spotlight — outcome showcases, A/B comparisons, oversized spec numbers, real humans in
real scenes, use-case mosaics — under ONE consistent title band, type system and palette. Plan that calibre of set.

## PRODUCT INFO
{product_context}

## DRAFT LISTING COPY (wording suggestions only)
Do not treat a generated draft, scraped listing, or model analysis as seller approval.
Use only claims and numbers explicitly supported by the seller's product facts. Omit unsupported claims.
{approved or "(none — derive concise phrases from the bullets/selling points above; never invent numbers)"}

## PRODUCT VISUAL IDENTITY
{product_profile_text}

## VISUAL ANALYSIS OF COLLECTED IMAGES
{img_sp or "(not available)"}
{template_text}

## RECOMMENDED NARRATIVE SKELETON (adapt to the facts; reorder/replace when justified)
{narrative_text}

## FIELD RULES
- product_presence: hero (product dominant, ≤2 per set incl. the white main) | supporting (25-40% of frame) |
  environmental (small in a real scene) | absent (product not in frame — outcome/comparison/spec panels).
  At least one image must be absent or environmental. {deliverable_rules}
- layout: white_main | poster_hero | result_showcase | split_compare | spec_grid | scenario_mosaic |
  human_context | in_box_flatlay | detail_macro | trust_close. Do not use the same layout more than twice.
- headline: a COMPLETE punchy phrase of 2-5 words (like "Stunning Low-Light Performance"). Never a truncated
  sentence fragment. subline: one supporting line ≤14 words. big_number: an exact spec anchor from seller
  facts (e.g. "0.1s", "36MP", "IP66") or empty. proof: optional short public numeric fact.
- evidence: the exact product fact this image relies on. Do not plan images whose claims have no supporting fact.
- scene / visual_concept / camera_direction: ≤20 words each, concrete and different for every image.
- text_zone: top-left|top-center|top-right|center-left|center-right|bottom-left|bottom-center|bottom-right.
- Tone requested: {body.visual_tone}. Manual requirement (highest priority after facts): {body.brief or "none"}.
  Artwork language: {body.language}.
{color_directive}

## OUTPUT — return ONLY this JSON, no commentary. Keep every string SHORT; do not write long render prompts —
the rendering pipeline compiles final image prompts from these fields.
{{"style":{{"direction":"...","palette":"background #RRGGBB; surface #RRGGBB; supporting tone #RRGGBB; brand accent #RRGGBB; deep neutral #RRGGBB","lighting":"...","materials":"...","type_system":"...","accent_color":"#RRGGBB"}},
 "story":"one sentence sales narrative",
 "product_lock":"strict appearance description of the sellable product",
 "images":[
   {{"slot":"...","role":"...","shot_type":"...","product_presence":"hero|supporting|environmental|absent",
    "layout":"...","buyer_question":"...","selling_point":"...","evidence":"...",
    "headline":"...","subline":"...","big_number":"...","proof":"",
    "scene":"...","visual_concept":"...","camera_direction":"...","text_zone":"top-center"}}
 ]}}"""

    progress("plan", "AI 创意总监策划整套方案…", 0.4)
    parsed = None
    for attempt in range(2):
        try:
            raw = await asyncio.wait_for(
                _call_ai(prompt if attempt == 0 else (
                    prompt + "\n\nREMINDER: your previous reply could not be parsed. "
                    "Return ONLY the JSON object — no explanations, no markdown fences."
                ), web_search=False),
                timeout=240,
            )
        except (ServiceError, asyncio.TimeoutError):
            raw = ""
        parsed = _strip_json(raw)
        if parsed and isinstance(parsed.get("images"), list) and parsed["images"]:
            break
        if attempt == 0 and handle:
            handle.update(stage="plan", message="策划输出解析失败，重试一次…", progress=0.55)
        parsed = None
    progress("compile", "编译与质检方案…", 0.85)
    used_fallback = True
    plan = None
    if parsed:
        parsed["product_profile"] = product_profile
        parsed["planning_mode"] = "adaptive_direct_text"
        parsed["creative_brief"] = body.brief
        parsed["language"] = body.language
        parsed["template_story"] = template_story
        parsed["template_images"] = []
        plan = _normalize_shot_plan(parsed, n, deliverable)
        used_fallback = not plan["images"]
    if used_fallback:
        plan = _shot_plan_fallback(
            row, scrape_data, analysis_data, n, body.color_scheme, deliverable, product_profile,
        )
        plan["creative_brief"] = body.brief
        plan["language"] = body.language
        plan["template_story"] = template_story
        plan["template_images"] = []
        # 兜底同样把手动创意与语言编译进每张提示词，而不是静默丢弃最高优先级输入
        plan = _normalize_shot_plan(plan, n, deliverable)
    plan["planner"] = "fallback" if used_fallback else "ai"
    plan = _bind_reference_templates(plan, project_id, scrape_data, deliverable)
    _persist_shot_plan(project_id, plan, deliverable)
    _persist_visual_anchor(project_id, row, {"product_lock": plan.get("product_lock"),
                                             "visual_style": json.dumps(plan.get("style") or {}, ensure_ascii=False)})
    return {"ok": True, "plan": plan, "fallback": used_fallback, "deliverable": deliverable}


# ─── 成图复核（统一视觉链）────────────────────────────────────────────────────

def _vision_datauri(raw: bytes) -> str:
    """Downsize review inputs so visual QA is fast and bounded."""
    from PIL import Image
    image = Image.open(io.BytesIO(raw)).convert("RGB")
    image.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=86, optimize=True)
    return f"data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode()}"


async def _render_vision_review(candidate: bytes, source: bytes | None, body: ReviewRenderReq) -> dict:
    """Use a vision model as an art director, not as the generator grading itself."""
    if not has_vision():
        return {"available": False, "reason": "visual_review_provider_unconfigured"}
    expected_copy = {
        key: value for key, value in (
            ("eyebrow", body.eyebrow), ("headline", body.headline), ("subline", body.subline),
            ("big_number", body.big_number), ("callout", body.callout),
            ("supporting_text", body.supporting_text), ("proof", body.proof),
        ) if str(value or "").strip()
    }
    images = ([_vision_datauri(source)] if source else []) + [_vision_datauri(candidate)]
    prompt = (
        "You are a strict senior ecommerce art director and Amazon image QA reviewer. "
        "Reject generic AI-looking scenes, pasted typography, incorrect product geometry, unreadable copy, "
        "weak selling-point communication, fake evidence and layouts that do not look commercially designed. "
        + ("Image 1 is the exact product/source truth; image 2 is the candidate listing image. "
           if source else "The single image below is the candidate listing image (no source reference supplied). ")
        + "Product fidelity is an identity check, not a general similarity score. OCR every added artwork string carefully.\n\n"
        f"Role: {body.role}; shot type: {body.shot_type}; product should appear: {body.show_product}; "
        f"intended product presence: {body.product_presence} "
        f"({'the product is intentionally small in a real scene — do not penalize its modest size, but its visible identity must still match the source' if body.product_presence == 'environmental' else 'the product is intentionally absent from this frame — treat any appearance of the device as an error' if body.product_presence == 'absent' else 'the product is a primary subject'}). "
        f"legacy structured blueprint: {body.layout_blueprint or 'none'}. "
        f"EXPECTED ADDED ARTWORK COPY (exact JSON): {json.dumps(expected_copy, ensure_ascii=False)}. "
        "Every expected string must appear exactly once, character-for-character, with no misspelling, paraphrase, "
        "translation, omission, duplication or extra marketing text. Existing labels printed on the source product are "
        "immutable product details and are not unexpected artwork copy. If expected JSON is empty, there must be no "
        "added headline, caption, number, badge or marketing text. "
        f"Product fidelity anchors: {', '.join(body.product_fidelity_anchors[:8]) or 'silhouette, proportions, colour, material and visible details'}. "
        + ("The source photo may be a bundle shot; loose accessory items in it (memory cards, cables, straps, manuals, "
           "packaging) are reference noise for this shot — do NOT penalize their absence; judge only the primary product. "
           if body.shot_type not in ("in_box", "white_main") else
           "This shot represents the purchased set: included accessories and their quantity must match the source. ")
        + "When product should appear is true, compare every visible primary-product part against the source: silhouette, proportions, "
        "colour blocking, material, seams, openings, controls, logo/label placement. Any redesign, "
        "missing/extra part, changed geometry or materially wrong detail is a fatal issue. When product should appear is false, "
        "do not penalize its intentional absence and return product_fidelity 100. "
        "Return JSON only: {\"scores\":{\"product_fidelity\":0-100,\"realism\":0-100,"
        "\"composition\":0-100,\"typography\":0-100,\"copy_accuracy\":0-100,\"commercial_readiness\":0-100},"
        "\"copy_check\":{\"exact\":true|false,\"unexpected_copy\":true|false,\"transcribed\":[\"...\"]},"
        "\"fatal_issues\":[\"...\"],\"improvements\":[\"...\"],\"verdict\":\"pass|fail\"}. "
        "Use pass only when every visible product detail matches the source, copy is concise and consumer-facing, "
        "all expected copy is exact, the layout has deliberate hierarchy, and the image could ship on a strong brand "
        "listing without repair."
    )
    text = await asyncio.wait_for(_collect_vision(prompt, images), timeout=180)
    parsed = _strip_json(text)
    return {"available": bool(parsed), "result": parsed or {}, "raw": (text or "")[:500]}


async def review_render_core(project_id: str, body: ReviewRenderReq) -> dict:
    """Technical + visual review.  A generated image cannot self-declare success."""
    source_locked = body.shot_type in _SOURCE_LOCKED_TYPES and bool(body.source_url)
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            candidate = await _fetch_image_bytes(client, body.url)
            source = await _fetch_image_bytes(client, body.source_url) if body.source_url and not source_locked else None
    except Exception as exc:  # noqa: BLE001
        raise ServiceError(502, f"读取成图失败：{exc}") from exc

    from app.services.listing_image_compositor import technical_quality
    technical = technical_quality(candidate, body.size,
                                  white_main=body.shot_type == "white_main" or body.slot == "main")
    issues = list(technical["issues"])
    public_values = [body.eyebrow, body.headline, body.callout, body.supporting_text, body.proof]
    if any(_INTERNAL_PUBLIC_COPY_RE.search(str(value or "")) for value in public_values):
        issues.append({"code": "internal_copy", "severity": "error",
                       "message": "成图文案包含内部审核说明，禁止交付"})
    if body.proof and not _public_proof(body.proof):
        issues.append({"code": "invalid_proof", "severity": "error",
                       "message": "证明数字不是简短、面向消费者的事实"})

    # Exact source artwork needs technical checks only; no model should second-
    # guess seller-owned pixels. All generated/composited art receives vision QA.
    vision = {"available": False, "reason": "exact_source_asset"}
    if not source_locked and not any(issue.get("severity") == "error" for issue in issues):
        try:
            vision = await _render_vision_review(candidate, source, body)
        except Exception as exc:  # noqa: BLE001
            vision = {"available": False, "reason": str(exc)[:240]}
        if vision.get("available"):
            result = vision.get("result") or {}
            scores = result.get("scores") if isinstance(result.get("scores"), dict) else {}
            fatal = [str(value) for value in (result.get("fatal_issues") or []) if str(value).strip()]
            improvements = [str(value) for value in (result.get("improvements") or []) if str(value).strip()]

            def score_value(key: str) -> int:
                try:
                    return max(0, min(100, round(float(scores.get(key, 0)))))
                except (TypeError, ValueError):
                    return 0

            product_fidelity = score_value("product_fidelity")
            visual_scores = [score_value(key) for key in (
                "realism", "composition", "typography", "commercial_readiness",
            )]
            retry_notes = [*fatal, *improvements]
            fidelity_floor = 80 if body.product_presence == "environmental" else 92
            if source and body.show_product and product_fidelity < fidelity_floor:
                issues.append({"code": "product_fidelity_failed", "severity": "error",
                               "message": f"产品外观一致性 {product_fidelity}/100，低于硬门槛 {fidelity_floor}"})
                retry_notes.append(
                    "Rebuild the product from the source reference without changing silhouette, proportions, colour, material, visible construction, labels or part count."
                )
            expected_copy = [
                str(value).strip() for value in public_values if str(value or "").strip()
            ]
            copy_check = result.get("copy_check") if isinstance(result.get("copy_check"), dict) else {}
            copy_accuracy = score_value("copy_accuracy")
            copy_failed = (
                (bool(expected_copy) and (copy_accuracy < 96 or copy_check.get("exact") is not True))
                or (not expected_copy and copy_check.get("unexpected_copy") is True)
            )
            if copy_failed:
                issues.append({"code": "artwork_copy_failed", "severity": "error",
                               "message": "图中文字与目标文案不完全一致，存在错字、漏字、重复或额外文字"})
                if expected_copy:
                    retry_notes.append(
                        "Preserve the composition but redraw the typography. Render exactly once and character-for-character: "
                        + " | ".join(expected_copy)
                    )
                else:
                    retry_notes.append("Remove every added headline, caption, number and marketing badge; preserve source-product labels only.")
            if result.get("verdict") != "pass" or fatal or min(visual_scores or [0]) < 80:
                issues.append({"code": "visual_review_failed", "severity": "error",
                               "message": fatal[0] if fatal else "成图审美、真实性或商业完成度未达标"})
                if not fatal and not improvements:
                    retry_notes.append("Improve realism, visual hierarchy, intentional negative space and commercial finish while preserving the product exactly.")
            vision["retry_guidance"] = retry_notes[:6]
        else:
            fidelity_required = bool(source and body.show_product)
            # 机审不可用不再一票否决：降级为人工复核门槛（勾选"已核对"即视为通过），
            # 否则视觉 provider 断供时整个工作台会像之前那样被 70 分 error 卡死。
            issues.append({
                "code": "product_fidelity_unverified" if fidelity_required else "visual_review_unavailable",
                "severity": "warning",
                "message": ("产品一致性机审未运行，请务必人工核对产品外观后勾选「已核对」"
                            if fidelity_required else "远程审美复核未返回，必须由人工完成审美复核"),
            })
    elif not source_locked:
        vision = {"available": False, "reason": "deterministic_quality_failure"}

    errors = [issue for issue in issues if issue.get("severity") == "error"]
    score_values = (vision.get("result") or {}).get("scores") if vision.get("available") else {}
    score_numbers = []
    for value in (score_values or {}).values():
        try:
            score_numbers.append(max(0, min(100, round(float(value)))))
        except (TypeError, ValueError):
            continue
    score = round(sum(score_numbers) / len(score_numbers)) if score_numbers else (
        100 if source_locked and technical["ready"] else (70 if technical["ready"] else 0)
    )
    return {
        "ready": not errors,
        "score": score,
        "issues": issues,
        "technical": technical,
        "vision": vision,
        "retry_guidance": vision.get("retry_guidance") or [],
        "manual_visual_review_required": not errors and not source_locked and not vision.get("available"),
        "reviewed_at": time.time(),
    }


def _contact_sheet(items: list[bytes]) -> bytes:
    from PIL import Image, ImageDraw, ImageOps
    tile = 360
    cols = min(3, max(1, len(items)))
    rows = (len(items) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tile, rows * tile), "#E9EAEC")
    draw = ImageDraw.Draw(sheet)
    for index, raw in enumerate(items):
        image = Image.open(io.BytesIO(raw)).convert("RGB")
        fitted = ImageOps.fit(image, (tile - 12, tile - 12), Image.Resampling.LANCZOS)
        x, y = (index % cols) * tile + 6, (index // cols) * tile + 6
        sheet.paste(fitted, (x, y))
        draw.rectangle((x + 8, y + 8, x + 42, y + 38), fill=(0, 0, 0))
        draw.text((x + 19, y + 14), str(index + 1), fill=(255, 255, 255))
    output = io.BytesIO()
    sheet.save(output, "JPEG", quality=88, optimize=True)
    return output.getvalue()


async def _set_vision_review(sheet: bytes, plan: dict) -> dict:
    if not has_vision():
        return {"available": False, "reason": "visual_review_provider_unconfigured"}
    roles = [str(item.get("role") or item.get("slot") or "") for item in plan.get("images") or []]
    prompt = (
        "Act as a demanding ecommerce creative director reviewing this numbered contact sheet as ONE Amazon "
        "image set. Judge it against strong premium-brand listings. Reject sets that are merely unrelated AI "
        "renders, repeat the same product pose, use inconsistent aspect ratios/type scales/colour grading, have "
        "no visual narrative, contain pasted-looking copy, or fail to demonstrate the promised buyer benefit. "
        f"Intended sequence: {' | '.join(roles)}. Story: {plan.get('story') or ''}.\n\n"
        "Return JSON only: {\"scores\":{\"suite_cohesion\":0-100,\"design_system\":0-100,"
        "\"story_progression\":0-100,\"commercial_readiness\":0-100},\"fatal_issues\":[\"...\"],"
        "\"improvements\":[\"...\"],\"verdict\":\"pass|fail\"}. Pass requires every score >=80 and no "
        "fatal issue. Do not be generous."
    )
    text = await asyncio.wait_for(_collect_vision(prompt, [_vision_datauri(sheet)]), timeout=180)
    parsed = _strip_json(text)
    return {"available": bool(parsed), "result": parsed or {}, "raw": (text or "")[:500]}


async def run_review_image_set(project_id: str, deliverable: str,
                               handle: Optional[JobHandle] = None) -> dict:
    """Review the contact sheet so isolated acceptable images cannot masquerade as a coherent set."""
    deliverable = "aplus" if deliverable == "aplus" else "gallery"
    row = project_row(project_id, "creative_sets")
    if not row:
        raise ServiceError(404, "project not found")
    try:
        sets = json.loads(row["creative_sets"] or "{}")
        plan = sets.get(deliverable) or {}
    except Exception:
        plan = {}
    images = plan.get("images") or []
    complete = [item for item in images if item.get("final_url")]
    failed_individual = [item for item in complete if not (item.get("render_qa") or {}).get("ready")]
    issues: list[dict] = []
    if len(complete) != len(images) or not images:
        issues.append({"code": "incomplete_set", "severity": "error", "message": "整套图片尚未全部完成"})
    if failed_individual:
        issues.append({"code": "individual_failures", "severity": "error",
                       "message": f"仍有 {len(failed_individual)} 张未通过单图质检"})
    vision = {"available": False, "reason": "set_not_ready"}
    if not issues:
        if handle:
            handle.update(stage="review", message="AI 创意总监整套审阅中…", progress=0.5)
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                raws = await asyncio.gather(*[_fetch_image_bytes(client, item["final_url"]) for item in complete])
            vision = await _set_vision_review(_contact_sheet(raws), plan)
        except Exception as exc:  # noqa: BLE001
            vision = {"available": False, "reason": str(exc)[:240]}
        if vision.get("available"):
            result = vision.get("result") or {}
            scores = result.get("scores") if isinstance(result.get("scores"), dict) else {}
            values = [int(value) for value in scores.values() if str(value).isdigit()]
            fatal = [str(value) for value in (result.get("fatal_issues") or []) if str(value).strip()]
            if result.get("verdict") != "pass" or fatal or min(values or [0]) < 80:
                issues.append({"code": "suite_review_failed", "severity": "error",
                               "message": fatal[0] if fatal else "整套设计一致性和叙事未达到商业标准"})
        else:
            issues.append({"code": "suite_review_unavailable", "severity": "warning",
                           "message": "远程整套审美复核未返回，必须由人工检查套图一致性"})
    scores = (vision.get("result") or {}).get("scores") if vision.get("available") else {}
    values = [int(value) for value in (scores or {}).values() if str(value).isdigit()]
    set_qa = {
        "ready": not any(issue.get("severity") == "error" for issue in issues),
        "score": round(sum(values) / len(values)) if values else (70 if not any(
            issue.get("severity") == "error" for issue in issues) else 0),
        "issues": issues,
        "vision": vision,
        "reviewed_at": time.time(),
    }
    plan["set_qa"] = set_qa
    _persist_shot_plan(project_id, plan, deliverable)
    return {"set_qa": set_qa, "plan": plan, "deliverable": deliverable}


# ── 对外业务入口（路由与 Agent 工具共用）──────────────────────────────────

async def start_plan_image_set(project_id: str, body: PlanImageSetReq):
    """启动整套策划后台任务，立即返回 job。"""
    if not project_row(project_id, "id"):
        raise ServiceError(404)
    return start_job(
        "plan", project_id, body.model_dump(),
        lambda handle: run_plan_image_set(project_id, body, handle),
    )


async def save_creative_set(project_id: str, body: dict):
    """Persist storyboard edits, generated URLs, versions and review state."""
    if not project_row(project_id, "id"):
        raise ServiceError(404, "project not found")
    deliverable = "aplus" if body.get("deliverable") == "aplus" else "gallery"
    raw_plan = body.get("plan") if isinstance(body.get("plan"), dict) else {}
    target_count = len(raw_plan.get("images") or [])
    plan = _normalize_shot_plan(raw_plan, target_count, deliverable)
    _persist_shot_plan(project_id, plan, deliverable)
    return {"ok": True, "plan": plan}


async def start_review_image_set(project_id: str, body: ReviewSetReq):
    """整套复核也走后台 job（视觉链可能要几十秒）。"""
    if not project_row(project_id, "id"):
        raise ServiceError(404)
    return start_job(
        "review_set", project_id, body.model_dump(),
        lambda handle: run_review_image_set(project_id, body.deliverable, handle),
    )
