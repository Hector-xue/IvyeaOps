"""Listing 套图的视觉词汇表：图位角色、镜头类型、产品出场光谱、版式家族、内置叙事骨架。

纯常量，供提示词编译（render_prompt）、计划规范化（shot_plan）与套图策划（visuals）共用。
"""
from __future__ import annotations

import re


# ─── 视觉词汇表 ───────────────────────────────────────────────────────────────

_DEFAULT_ROLES = ["主图", "核心利益", "真实使用", "关键细节", "对比证明", "规格/兼容", "包装清单", "信任收口"]
_APLUS_ROLES = ["品牌首屏", "核心利益", "使用方式", "技术/细节", "信任收口"]

_SHOT_TYPES = {
    "white_main", "hero_feature", "lifestyle", "detail", "comparison",
    "specs", "in_box", "trust", "aplus_banner",
}
_LEGACY_SHOT_TYPE = {"feature": "hero_feature", "scene": "lifestyle"}
_DEFAULT_TYPE_ORDER = [
    "white_main", "hero_feature", "lifestyle", "detail",
    "comparison", "specs", "in_box", "trust",
]
_APLUS_TYPE_ORDER = ["aplus_banner", "hero_feature", "lifestyle", "detail", "trust"]
_TEXT_ZONES = {
    "top-left", "top-center", "top-right", "center-left", "center-right",
    "bottom-left", "bottom-center", "bottom-right",
}
_LAYOUT_STYLES = {"editorial", "minimal", "split", "proof", "grid"}

# ─── 产品出场光谱（对标优秀 3C 套图：产品不必张张当主角）────────────────────
# hero: 产品主体 55-75% 画幅；supporting: 25-40% 与场景/面板共存；
# environmental: ≤15% 融入真实场景讲故事；absent: 产品不出现（成果样片/对比/纯规格）。
_PRESENCES = {"hero", "supporting", "environmental", "absent"}
_PRESENCE_SCALE = {"hero": 0.65, "supporting": 0.32, "environmental": 0.10, "absent": 0.0}
_PRESENCE_DEFAULT_BY_TYPE = {
    "white_main": "hero", "in_box": "hero", "detail": "supporting",
    "hero_feature": "supporting", "lifestyle": "environmental",
    "comparison": "absent", "specs": "supporting", "trust": "environmental",
    "aplus_banner": "supporting",
}

# ─── 版式家族（从 DJI/Anker 级 3C 套图语法提炼；服务端编译成确定性段落）──────
_LAYOUT_FAMILIES = {
    "white_main", "poster_hero", "result_showcase", "split_compare", "spec_grid",
    "scenario_mosaic", "human_context", "in_box_flatlay", "detail_macro", "trust_close",
}
_LAYOUT_DEFAULT_BY_TYPE = {
    "white_main": "white_main", "hero_feature": "poster_hero", "lifestyle": "human_context",
    "detail": "detail_macro", "comparison": "split_compare", "specs": "spec_grid",
    "in_box": "in_box_flatlay", "trust": "trust_close", "aplus_banner": "poster_hero",
}

_LAYOUT_PROMPTS = {
    "white_main": (
        "Pure #FFFFFF seamless Amazon main image. The complete product fills 80-90% of the frame, "
        "perfectly lit studio photography with a soft natural contact shadow. No text, no graphics, no props."
    ),
    "poster_hero": (
        "Premium brand poster layout: a clean title band across the {text_zone} area holds the headline in large "
        "confident type with the subline beneath it in one quiet line{big_number_clause}. The remaining canvas is a "
        "single striking commercial visual for this selling point{presence_clause}. Deliberate negative space, "
        "one clear focal point, editorial balance — designed like a top-tier consumer electronics brand page."
    ),
    "result_showcase": (
        "Outcome-first layout: the canvas is dominated by a beautiful, realistic example of what this product "
        "category delivers ({scene}), presented like professionally captured content{big_number_clause}. Title band "
        "in the {text_zone} area with the headline and subline. The physical product itself stays out of frame — "
        "the result is the hero."
    ),
    "split_compare": (
        "Two-panel comparison layout: the canvas splits into two equal side-by-side panels showing the same subject "
        "under the two contrasted conditions, with a small rounded corner tag on each panel and a subtle divider"
        "{big_number_clause}. Headline and subline sit in a title band across the {text_zone} area. Both panels are "
        "realistic photographic content, identical framing, only the contrasted condition differs."
    ),
    "spec_grid": (
        "Dark premium spec-panel layout: a 2x2 (or 1+2) grid of rounded rectangular panels on a deep neutral "
        "background. Each panel pairs one oversized statistic in bold type with a short caption; one panel may hold "
        "a small angled product render{big_number_clause}. Headline across the {text_zone} area. Clean, technical, "
        "high-contrast — like a flagship electronics brand's spec sheet."
    ),
    "scenario_mosaic": (
        "Use-case mosaic layout: one wide primary panel plus two smaller panels beneath it, each a realistic "
        "photograph of a different real usage scenario ({scene}), each with a tiny corner label chip. Headline and "
        "subline in a title band across the {text_zone} area{presence_clause}."
    ),
    "human_context": (
        "Authentic in-use photograph: a real person naturally using the product in {scene}. The environment and the "
        "human moment dominate the frame{presence_clause}; believable posture, natural light, honest scale. Title "
        "band with headline and subline in the {text_zone} area kept visually calm."
    ),
    "in_box_flatlay": (
        "What's-in-the-box flat lay: every included item arranged neatly on a clean seamless background with even "
        "spacing and soft shadows, the main unit largest{presence_clause}. Small caption under each item is allowed "
        "only if listed in the copy contract. Headline across the {text_zone} area."
    ),
    "detail_macro": (
        "Macro craftsmanship shot: an extreme close crop of the real product detail that proves this selling point, "
        "shallow depth of field, tactile material realism{presence_clause}{big_number_clause}. Headline and subline "
        "in the {text_zone} area over calm negative space."
    ),
    "trust_close": (
        "Trust closing layout: a warm, reassuring real-life scene ({scene}) that summarises the ownership "
        "experience{presence_clause}, with a restrained row of small outlined badges only for claims present in the "
        "copy contract. Headline and subline in the {text_zone} area."
    ),
}

# ─── 内置精品套图叙事库（借鉴优秀 3C 卖家；采不到竞品套图时的骨架）───────────
# 每项: (shot_type, presence, layout, 角色)
_GALLERY_NARRATIVES = {
    "rigid_device": [
        ("white_main", "hero", "white_main", "主图"),
        ("hero_feature", "supporting", "poster_hero", "核心利益"),
        ("comparison", "absent", "split_compare", "成果对比"),
        ("specs", "supporting", "spec_grid", "规格一览"),
        ("lifestyle", "environmental", "human_context", "真实使用"),
        ("detail", "supporting", "detail_macro", "关键细节"),
        ("trust", "absent", "scenario_mosaic", "多场景信任"),
        ("in_box", "hero", "in_box_flatlay", "包装清单"),
    ],
    "soft_goods": [
        ("white_main", "hero", "white_main", "主图"),
        ("hero_feature", "supporting", "poster_hero", "核心利益"),
        ("detail", "supporting", "detail_macro", "材质细节"),
        ("lifestyle", "environmental", "human_context", "真实使用"),
        ("comparison", "absent", "split_compare", "效果对比"),
        ("specs", "supporting", "spec_grid", "规格尺寸"),
        ("trust", "environmental", "trust_close", "信任收口"),
        ("in_box", "hero", "in_box_flatlay", "套装内容"),
    ],
    "spatial_gear": [
        ("white_main", "hero", "white_main", "主图"),
        ("lifestyle", "environmental", "human_context", "真实场景"),
        ("hero_feature", "supporting", "poster_hero", "核心利益"),
        ("specs", "absent", "spec_grid", "规格容量"),
        ("detail", "supporting", "detail_macro", "结构细节"),
        ("comparison", "absent", "split_compare", "环境对比"),
        ("trust", "environmental", "scenario_mosaic", "多场景信任"),
        ("in_box", "hero", "in_box_flatlay", "包装清单"),
    ],
}
_GALLERY_NARRATIVES["category_specific"] = _GALLERY_NARRATIVES["rigid_device"]
_APLUS_NARRATIVE = [
    ("aplus_banner", "supporting", "poster_hero", "品牌首屏"),
    ("hero_feature", "absent", "result_showcase", "核心利益"),
    ("lifestyle", "environmental", "human_context", "使用方式"),
    ("detail", "supporting", "detail_macro", "技术/细节"),
    ("trust", "absent", "scenario_mosaic", "信任收口"),
]

_LAYOUT_BLUEPRINTS = {
    "white_bundle", "media_proof_split", "connectivity_diagram",
    "environmental_proof", "coverage_diagram", "speed_comparison",
    "day_night_split", "use_case_mosaic",
}
_DEFAULT_BLUEPRINT_ORDER = [
    "white_bundle", "media_proof_split", "connectivity_diagram",
    "environmental_proof", "coverage_diagram", "speed_comparison",
    "day_night_split", "use_case_mosaic",
]
_BLUEPRINT_PANEL_COUNTS = {
    "white_bundle": 0, "media_proof_split": 2, "connectivity_diagram": 1,
    "environmental_proof": 1, "coverage_diagram": 1,
    "speed_comparison": 1, "day_night_split": 2, "use_case_mosaic": 6,
}
# The studio renders every planned card through the image model.  Keeping this
# set empty is important: review_render must compare generated main/in-box
# images with the product truth instead of treating them as untouched pixels.
_SOURCE_LOCKED_TYPES: set[str] = set()
_INTERNAL_PUBLIC_COPY_RE = re.compile(
    r"\b(approved copy|approved title|product facts?|claim(?:s)?|image should|"
    r"do not fabricate|source material|evidence|supported by|supports? (?:the|this))\b",
    re.I,
)
_HYPE_PROMPT_RE = re.compile(
    r"\b(neon|cyber|sci[- ]?fi|light trails?|floating (?:glass )?panels?|"
    r"hologra(?:m|phic)|futuristic platform|epic cinematic|hyperreal fantasy|"
    r"10,?000 commercial|national geographic style)\b",
    re.I,
)

# Reproduce the real product instead of re-imagining it. The reference photos are
# sent to the image model as actual image inputs at generation time, so URLs in the
# text prompt are useless noise and are explicitly forbidden here.
_FIDELITY_RULE = (
    "- PRODUCT FIDELITY: The real product photos are supplied to the image model directly as image inputs. "
    "Reproduce the product EXACTLY as shown there — identical shape, proportions, colors, materials, logos and "
    "any text printed on the product. Do NOT redesign, recolor, relabel or restyle the product itself; only "
    "change the background, scene, props and lighting. Never put a URL inside the prompt."
)
