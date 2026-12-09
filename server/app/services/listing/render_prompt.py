"""Render Prompt 编译器：把一张图的结构化计划编译成确定性的提示词段落。

提示词整地（去掉内部用语 / 夸张词）、全套配色、出场与版式段落都在这里；不调模型、不碰数据库。
"""
from __future__ import annotations

import json
import re
from typing import Optional
from .common import _clean_text
from .visual_vocab import (
    _DEFAULT_BLUEPRINT_ORDER,
    _INTERNAL_PUBLIC_COPY_RE,
    _LAYOUT_BLUEPRINTS,
    _LAYOUT_DEFAULT_BY_TYPE,
    _LAYOUT_FAMILIES,
    _LAYOUT_PROMPTS,
    _PRESENCE_SCALE,
)


# ─── 提示词整地 ───────────────────────────────────────────────────────────────

def _ground_render_prompt(value: str) -> str:
    """Remove known prompt habits that systematically create synthetic ad art."""
    text = str(value or "").strip()
    replacements = {
        r"\bno neon(?: light trails?)?\b": "avoid stylized lighting",
        r"\bno floating (?:glass )?panels?\b": "avoid decorative overlays",
        r"\bneon light trails?\b": "subtle practical light",
        r"\bneon\b": "stylized colored lighting",
        r"\blight trails?\b": "natural motion blur",
        r"\bcyber(?:punk)?\b": "contemporary",
        r"\bsci[- ]?fi\b": "contemporary",
        r"\bfloating (?:glass )?panels?\b": "clean negative space",
        r"\bhologra(?:m|phic)\w*\b": "subtle graphic depth",
        r"\bfuturistic platform\b": "simple real surface",
        r"\bepic cinematic\b": "natural editorial",
        r"\bhyperreal fantasy\b": "realistic photography",
        r"\b(?:a )?\$?10,?000 commercial photoshoot\b": "restrained ecommerce photography",
        r"\bnational geographic style\b": "documentary photography",
    }
    for pattern, replacement in replacements.items():
        text = re.sub(pattern, replacement, text, flags=re.I)
    return re.sub(r"\s{2,}", " ", text).strip()


def _remove_legacy_textless_directions(value: str) -> str:
    """Remove obsolete 'generate a blank plate' instructions before compiling
    an exact-text final-artwork prompt.

    Existing projects and the deterministic fallback can contain these phrases.
    Keeping them beside the new copy contract gives the image model mutually
    exclusive instructions and is a major source of missing or garbled type.
    """
    text = str(value or "")
    patterns = (
        r"[^.\n]*(?:typography|copy|text)\s+(?:is|will be)\s+(?:added|typeset)\s+(?:later|separately)[^.\n]*[.\n]?",
        r"[^.\n]*(?:reserve|keep)\s+[^.\n]*(?:for later typography|for separately typeset copy)[^.\n]*[.\n]?",
        r"[^.\n]*render\s+no\s+(?:added\s+marketing\s+)?(?:copy|text|words|letters)[^.\n]*[.\n]?",
        r"[^.\n]*\bno\s+(?:added\s+)?(?:text|words|letters|marketing copy)\b[^.\n]*[.\n]?",
        r"[^.\n]*no\s+words,?\s+no\s+icons[^.\n]*[.\n]?",
    )
    for pattern in patterns:
        text = re.sub(pattern, " ", text, flags=re.I)
    return re.sub(r"\s{2,}", " ", text).strip()


def _public_text(value, limit: int) -> Optional[str]:
    """Keep only concise shopper-facing copy; internal chain-of-thought is never art."""
    text = re.sub(r"\s+", " ", str(value or "").strip())
    if not text or _INTERNAL_PUBLIC_COPY_RE.search(text):
        return None
    return text[:limit].rstrip()


def _public_proof(value) -> Optional[str]:
    from app.services.listing_typography import public_proof
    return public_proof(str(value or "")) or None


def _clamped_float(value, default: float, low: float, high: float) -> float:
    try:
        return max(low, min(float(value), high))
    except (TypeError, ValueError):
        return default


def _readable_accent(value: str) -> str:
    text = str(value or "#67C95B").strip().lstrip("#")
    if len(text) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", text):
        return "#67C95B"
    rgb = [int(text[index:index + 2], 16) for index in (0, 2, 4)]
    peak = max(rgb)
    if peak < 150:
        factor = 185 / max(1, peak)
        rgb = [min(230, round(channel * factor)) for channel in rgb]
    return "#" + "".join(f"{channel:02X}" for channel in rgb)


_DEFAULT_SET_PALETTES = {
    "soft_goods": ["#F4F0E8", "#D8C7B5", "#8A6F56", "#4E5B4B", "#282622"],
    "spatial_gear": ["#E9E3D6", "#A7AD8C", "#667151", "#B97645", "#252A23"],
    "rigid_device": ["#EEF1F3", "#C8D0D6", "#657581", "#6E8D72", "#22292E"],
    "category_specific": ["#F2EFE9", "#D7D0C5", "#8A7967", "#66736B", "#292A28"],
}


def _normalise_set_style(style: dict, product_profile: dict) -> dict:
    """Create one concrete, reusable colour grammar for the whole set."""
    source = dict(style) if isinstance(style, dict) else {}
    behaviour = _clean_text(product_profile.get("object_behavior")) or "category_specific"
    requested = " ".join(str(source.get(key) or "") for key in ("palette", "direction"))
    profile_palette = product_profile.get("supporting_palette") or []
    requested += " " + " ".join(str(value) for value in profile_palette)
    colours: list[str] = []
    for value in re.findall(r"#[0-9a-fA-F]{6}\b", requested):
        upper = value.upper()
        if upper not in colours:
            colours.append(upper)
    defaults = _DEFAULT_SET_PALETTES.get(behaviour, _DEFAULT_SET_PALETTES["category_specific"])
    for value in defaults:
        if len(colours) >= 5:
            break
        if value not in colours:
            colours.append(value)
    colours = colours[:5]
    product_colours = [
        _clean_text(value) for value in (product_profile.get("product_colours") or [])
        if _clean_text(value)
    ][:5]
    source.update({
        "direction": _clean_text(source.get("direction")) or (
            f"Product-led {behaviour.replace('_', ' ')} commercial photography with realistic materials"
        ),
        "palette": (
            f"background {colours[0]}; surface {colours[1]}; supporting tone {colours[2]}; "
            f"brand accent {colours[3]}; deep neutral {colours[4]}"
        ),
        "palette_hex": colours,
        "product_colours": product_colours,
        "lighting": _clean_text(source.get("lighting")) or "soft directional key light with consistent neutral white balance",
        "materials": _clean_text(source.get("materials")) or "real category-appropriate materials with restrained supporting props",
        "type_system": _clean_text(source.get("type_system")) or "clean high-contrast ecommerce typography",
        "accent_color": _readable_accent(source.get("accent_color") or colours[3]),
    })
    return source


def _replace_prompt_section(prompt: str, name: str, content: str) -> str:
    """Replace a canonical prompt section so repeated saves never grow prompts."""
    pattern = rf"\s*\[{re.escape(name)}\].*?\[/{re.escape(name)}\]\s*"
    base = re.sub(pattern, " ", str(prompt or ""), flags=re.I | re.S).strip()
    return _ground_render_prompt(f"{base}\n[{name}] {content.strip()} [/{name}]")


def _set_colour_prompt(style: dict, shot_type: str) -> str:
    palette = str(style.get("palette") or "")
    product_colours = ", ".join(style.get("product_colours") or []) or "the exact colours visible in the reference"
    if shot_type == "white_main":
        application = (
            "Amazon main-image exception: use a pure #FFFFFF seamless background with neutral light and a natural soft shadow. "
            "Do not tint the white background or recolour the product."
        )
    else:
        application = (
            "Use these same colours naturally across the background, supporting surface, restrained props, ambient grade and integrated typography. "
            "Not every colour must appear in every frame; preserve the same white balance and visual family without making the set look templated."
        )
    return (
        f"One locked colour system for the entire image set: {palette}. Lighting: {style.get('lighting')}. "
        f"Material direction: {style.get('materials')}. Product colours are immutable ({product_colours}) and are not replaced by the set palette. "
        f"{application}"
    )


# ─── Render Prompt 编译器 ─────────────────────────────────────────────────────
# LLM 只产出紧凑的结构字段（presence/layout/headline/…），最终生图提示词由这里
# 确定性编译。好处：① 策划输出体积降一个量级，截断绝迹；② 版式语言/保真规则/
# 文案合同集中可控，不再依赖模型每次自由发挥出 250 词长文。

def _presence_clause(presence: str, product_scale: float) -> str:
    if presence == "hero":
        return (
            "; the exact reference product is the dominant subject, shown complete and "
            "entirely within the frame — the whole product is visible and never cropped by "
            f"the canvas edges — filling roughly {int(product_scale * 100)}% of the frame"
        )
    if presence == "supporting":
        return (
            "; the exact reference product appears clearly but shares the stage, shown "
            "complete and entirely within the frame — the whole product is visible and never "
            f"cropped by the canvas edges — occupying roughly {int(product_scale * 100)}% of the frame"
        )
    if presence == "environmental":
        return (
            "; the exact reference product appears small and natural within the scene, "
            f"around {max(5, int(product_scale * 100))}% of the frame — the story is the environment, not the device"
        )
    return ""  # absent：版式模板自身已声明产品不出现


def _is_wide_banner(image: dict) -> bool:
    """成图是否为明显宽幅（宽高比≥1.9，如高级 A+ 1464×600）。方形画廊/主图恒为 False。"""
    try:
        width, height = (int(part) for part in str(image.get("size") or "").lower().split("x")[:2])
    except (ValueError, TypeError):
        return False
    return bool(height) and width / height >= 1.9


def _wide_banner_clause(image: dict) -> str:
    """宽幅 A+ 横幅（如高级 A+ 1464×600）的横向编排指令。

    版式模板（poster_hero 等）都是照 1600×1600 近方形画布写的——"顶部标题带 + 下方主视觉"。
    放到 600px 高的宽横幅上没有纵向空间，模型只能塌缩成一条"贴上去"的字幕条，还常把主标题
    整条丢掉（画廊图效果好正是因为方形画布放得下完整版式）。此子句仅在明显宽幅（宽高比≥1.9）
    时追加，方形画廊图完全不受影响。"""
    if not _is_wide_banner(image):
        return ""
    return (
        "WIDE BANNER FORMAT: this is a short, wide A+ hero module, not a square image and not a top caption bar. "
        "Compose it horizontally like a flagship consumer-brand hero banner — the product and its scene occupy one "
        "side of the frame while a fully integrated editorial type block fills the opposing negative space: the "
        "headline large and dominant, the subline one calm line beneath it, the big number oversized as a graphic "
        "anchor when present. The typography is generously sized, vertically centred and part of the composition — "
        "never a thin pasted strip. The photographic background fills the whole canvas edge-to-edge so every corner "
        "is completely covered — no blank, white or unfinished corner anywhere. Keep the headline, the complete "
        "product and every essential element a small safe margin clear of all four edges (a thin outer strip may be "
        "trimmed on delivery), never touching or bleeding past the top, bottom or side edges. Render the complete "
        "headline and subline; do not drop the headline."
    )


def _compile_layout_section(image: dict) -> str:
    layout = str(image.get("layout") or "")
    if layout not in _LAYOUT_FAMILIES:
        layout = _LAYOUT_DEFAULT_BY_TYPE.get(str(image.get("shot_type") or ""), "poster_hero")
    presence = str(image.get("product_presence") or "supporting")
    scale = _clamped_float(image.get("product_scale"), _PRESENCE_SCALE.get(presence, 0.32), 0.04, 0.9)
    big_number = _clean_text(image.get("big_number"))
    template = _LAYOUT_PROMPTS.get(layout, _LAYOUT_PROMPTS["poster_hero"])
    body = template.format(
        text_zone=str(image.get("text_zone") or "top-center"),
        scene=_clean_text(image.get("scene")) or "a realistic category-appropriate setting",
        presence_clause=_presence_clause(presence, scale),
        big_number_clause=(
            f", anchored by the oversized statistic \"{big_number}\" as a bold graphic element"
            if big_number else ""
        ),
    )
    extras = []
    concept = _clean_text(image.get("visual_concept"))
    if concept:
        extras.append(f"Creative concept: {concept}.")
    camera = _clean_text(image.get("camera_direction"))
    if camera:
        extras.append(f"Camera and composition: {camera}.")
    banner = _wide_banner_clause(image)
    if banner:
        extras.append(banner)
    return f"Layout family: {layout}. {body} " + " ".join(extras)


def _compile_presence_section(image: dict, product_profile: dict, product_lock: str) -> str:
    presence = str(image.get("product_presence") or "supporting")
    anchors = ", ".join(
        _clean_text(v) for v in (product_profile.get("fidelity_anchors") or []) if _clean_text(v)
    ) or "silhouette, proportions, colour, material, visible construction, markings"
    behaviour = _clean_text(product_profile.get("object_behavior")) or "category-specific physical behaviour"
    lock = f"{_clean_text(product_lock)}. " if _clean_text(product_lock) else ""
    if presence == "absent":
        return (
            "The physical product does NOT appear in this image. Do not sneak the device, its packaging or its "
            "accessories into the frame. This image shows the outcome, comparison, scenario or information the "
            "buyer cares about — a standard practice on premium listings. Keep every visual physically plausible."
        )
    accessory_rule = (
        "Include every item that belongs to the purchased set, arranged deliberately."
        if str(image.get("shot_type")) == "in_box" else
        "Show ONLY the primary product itself. Do NOT carry packaging, memory cards, cables, manuals or any "
        "loose accessory items from the reference photo into this scene — the reference may be a bundle shot; "
        "everything except the main unit is reference noise here."
    )
    treatment = _clean_text(image.get("product_treatment"))
    treatment_rule = f"Product treatment: {treatment}. " if treatment else ""
    return (
        f"REFERENCE IMAGE 1 is the only immutable product truth. {lock}"
        f"Preserve exactly: {anchors}. Physical behaviour: {behaviour}. {treatment_rule}{accessory_rule} "
        "The complete product must sit fully inside the frame with comfortable margin on every side — show the "
        "whole product, never crop, cut off or let any part of it bleed past the canvas edges, even on wide or "
        "short banner canvases. Change only the environment, camera, composition, lighting and supporting design. "
        "Do not redesign, recolour, relabel, simplify or add parts. Existing logos, labels and printed markings on "
        "the product must remain unchanged."
    )


def _compile_copy_section(image: dict, plan_style: dict) -> str:
    if not image.get("text_on_image"):
        return (
            "This artwork intentionally contains no added marketing copy. Do not render headlines, captions, "
            "letters, numbers, badges, icons, diagrams, app UI or watermarks."
        )
    exact_copy = {
        key: value for key, value in (
            ("eyebrow", image.get("eyebrow")), ("headline", image.get("headline")),
            ("subline", image.get("subline")), ("callout", image.get("callout")),
            ("supporting_text", image.get("supporting_text")),
            ("big_number", image.get("big_number")), ("proof", image.get("proof")),
        ) if _clean_text(value)
    }
    contract = json.dumps(exact_copy, ensure_ascii=False)
    return (
        f"This is final pixel artwork. Render every string in this JSON exactly once and character-for-character: "
        f"{contract}. Do not translate, paraphrase, abbreviate, add, omit or repeat any character. "
        f"Type system: {plan_style.get('type_system')}. Hierarchy: headline dominant, subline one quiet line "
        "beneath it, big_number oversized as a graphic anchor when present, other strings small. Keep all type "
        "inside an 8% safe margin, high contrast, unobstructed, readable at mobile thumbnail size. The typography "
        "is part of the designed composition, never a pasted caption."
    )


def _compile_render_prompt(image: dict, plan_style: dict, product_profile: dict,
                           plan: dict, deliverable: str) -> str:
    """从结构字段确定性编译最终生图提示词。

    用户手改过的 render_prompt 会被保留为开头的自定义描述（剥掉旧 [SECTION] 后的
    余文），其余全部按当前字段重编译——改字段永远生效，改提示词也不丢。
    """
    existing = str(image.get("render_prompt") or "")
    base = existing
    for name in ("SHOT DESIGN", "PRODUCT IDENTITY LOCK", "PRODUCT PRESENCE", "SET COLOR SYSTEM",
                 "USER CREATIVE DIRECTION", "FINAL ARTWORK COPY", "OUTPUT SAFETY"):
        base = re.sub(rf"\s*\[{re.escape(name)}\].*?\[/{re.escape(name)}\]\s*", " ", base, flags=re.I | re.S)
    base = _ground_render_prompt(base)
    if not base:
        size = str(image.get("size") or ("1464x600" if deliverable == "aplus" else "1600x1600"))
        base = (
            f"Create one finished, commercially polished Amazon {'A+ module' if deliverable == 'aplus' else 'listing image'} "
            f"on a {size} canvas. Photorealistic materials, believable light and physics, restrained premium design."
        )
    creative_brief = _clean_text(plan.get("creative_brief"))
    language = _clean_text(plan.get("language")) or "en"
    prompt = base
    prompt = _replace_prompt_section(prompt, "SHOT DESIGN", _compile_layout_section(image))
    prompt = _replace_prompt_section(
        prompt, "PRODUCT PRESENCE",
        _compile_presence_section(image, product_profile, str(plan.get("product_lock") or "")),
    )
    prompt = _replace_prompt_section(
        prompt, "SET COLOR SYSTEM", _set_colour_prompt(plan_style, str(image.get("shot_type") or "")),
    )
    prompt = _replace_prompt_section(
        prompt, "USER CREATIVE DIRECTION",
        (
            f"Highest-priority creative requirement after product identity, factual accuracy and marketplace rules: "
            f"{creative_brief}. Follow it for audience, mood, scene, emphasis, exclusions and design character. "
            if creative_brief else
            "No additional manual creative requirement was supplied; follow the product-specific set direction. "
        ) + f"The requested language for added artwork copy is {language}.",
    )
    if image.get("text_on_image"):
        prompt = _remove_legacy_textless_directions(prompt)
    prompt = _replace_prompt_section(prompt, "FINAL ARTWORK COPY", _compile_copy_section(image, plan_style))
    prompt = _replace_prompt_section(
        prompt, "OUTPUT SAFETY",
        "Do not invent additional copy, claims, certifications, logos, labels, icons, badges, diagrams, app UI or "
        "watermarks. The exact public copy in FINAL ARTWORK COPY is the only added text allowed. Product labels "
        "already visible on the reference product are part of the product and must remain unchanged.",
    )
    return prompt


def _infer_layout_blueprint(item: dict, index: int, shot_type: str) -> str:
    explicit = str(item.get("layout_blueprint") or "").strip()
    if explicit in _LAYOUT_BLUEPRINTS:
        return explicit
    facts = " ".join(str(item.get(key) or "") for key in (
        "headline", "supporting_text", "proof", "selling_point", "buyer_question", "evidence", "scene",
    )).lower()
    if shot_type in {"white_main", "in_box"}:
        return "white_bundle"
    if re.search(r"\b(wi[ -]?fi|bluetooth|app control|remote app)\b", facts) and not re.search(r"\b(no app|no wi[ -]?fi)\b", facts):
        return "connectivity_diagram"
    if re.search(r"\b(night vision|low[- ]?glow|infrared|\d+\s*nm|day (?:or|and) night)\b", facts):
        return "day_night_split"
    if re.search(r"\b(0\.\d+\s*s|trigger speed|burst|fast[- ]?moving|response time)\b", facts):
        return "speed_comparison"
    if re.search(r"\b(ip\d{2}|waterproof|weatherproof|rain|snow|dust|mud|temperature)\b", facts):
        return "environmental_proof"
    if re.search(r"\b(\d+\s*°(?!\s*[fc])|\d+\s*degree|detection angle|pir|field of view|coverage)\b", facts):
        return "coverage_diagram"
    if re.search(r"\b(\d+\s*(?:mp|k)|photo|video|resolution|image quality|detail)\b", facts):
        return "media_proof_split"
    if re.search(r"\b(use cases?|scenarios?|wildlife|hunting|farm|camping|home security|garden|monitoring)\b", facts):
        return "use_case_mosaic"
    return {
        "hero_feature": "media_proof_split", "comparison": "speed_comparison",
        "specs": "coverage_diagram", "lifestyle": "use_case_mosaic",
        "detail": "environmental_proof", "trust": "environmental_proof",
    }.get(shot_type, _DEFAULT_BLUEPRINT_ORDER[min(index, len(_DEFAULT_BLUEPRINT_ORDER) - 1)])
