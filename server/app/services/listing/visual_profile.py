"""产品视觉画像与参考图分析：看图模型读产品原图和竞品套图，产出可复用的视觉锚点。

看不了图（视觉链降级）时给确定性的兜底画像，并把「哪一步跳过了」记进 scrape_data 供界面说明。
"""
from __future__ import annotations

import re
from typing import Optional
from .ai import _collect_vision, has_semantic_vision, has_vision, vision_tier, vision_tier_label
from .common import (
    IMAGES_DIR,
    _clean_text,
    _img_datauri_from_path,
    _img_datauri_from_url,
    _reference_images,
    _strip_json,
)
from .visual_vocab import (
    _LAYOUT_DEFAULT_BY_TYPE,
    _LAYOUT_FAMILIES,
    _PRESENCES,
    _PRESENCE_DEFAULT_BY_TYPE,
    _SHOT_TYPES,
    _TEXT_ZONES,
)


# ─── 产品视觉画像 ─────────────────────────────────────────────────────────────

def _fallback_product_visual_profile(product_context: str) -> dict:
    """Build a category-aware visual identity when the vision call is unavailable.

    The profile describes how the physical product behaves in an image.  It is
    deliberately not a gallery template: a soft towel, an occupied tent and a
    rigid camera require different scale cues, contact physics and useful shots.
    """
    text = str(product_context or "").lower()
    if re.search(r"\b(towel|bath towel|hand towel|washcloth|microfiber cloth)\b|毛巾|浴巾", text):
        return {
            "category_family": "towel / soft home textile",
            "object_behavior": "soft_goods",
            "form_and_scale": "Flexible rectangular textile shown folded, draped or naturally handled; thickness and edge finish must stay credible.",
            "materials_and_finish": ["visible weave or pile", "soft compressible volume", "real stitched edges"],
            "product_colours": ["preserve the exact textile colour from the reference"],
            "supporting_palette": ["#F4F0E8", "#D8C7B5", "#8A6F56", "#4E5B4B", "#282622"],
            "fidelity_anchors": ["exact colour", "weave or pile character", "border and stitching", "set quantity", "true proportions"],
            "natural_interactions": ["folding", "draping", "drying", "gentle hand contact", "stacked storage"],
            "scene_families": ["quiet bathroom", "linen shelf", "spa-like but lived-in home", "pool or travel bag when supported"],
            "visual_opportunities": ["tactile macro", "layered folds", "absorbency context without fake test data", "colour-coordinated stack", "human scale cue"],
            "avoid": ["rigid floating slab", "impossible folds", "plastic fibres", "invented embroidery", "luxury marble cliché"],
        }
    if re.search(r"\b(tent|camping tent|backpacking tent|canopy|shelter)\b|帐篷|天幕", text):
        return {
            "category_family": "tent / spatial outdoor gear",
            "object_behavior": "spatial_gear",
            "form_and_scale": "Large occupiable shelter whose panel geometry, poles, doors, windows, guy lines and footprint define product identity.",
            "materials_and_finish": ["tensioned technical fabric", "credible seams", "real poles and stakes", "ground contact"],
            "product_colours": ["preserve every fabric and pole colour block from the reference"],
            "supporting_palette": ["#E9E3D6", "#A7AD8C", "#667151", "#B97645", "#252A23"],
            "fidelity_anchors": ["exact silhouette", "panel and door count", "pole architecture", "window placement", "colour blocking", "capacity and packed items only when supported"],
            "natural_interactions": ["pitching", "entering", "resting inside", "ventilating", "packing"],
            "scene_families": ["real campsite", "forest clearing", "open grassland", "car-camping pitch", "interior sleeping setup"],
            "visual_opportunities": ["environmental hero", "human scale", "interior spatial view", "setup sequence", "weather readiness", "packed-versus-pitched story"],
            "avoid": ["changing the tent architecture", "impossible interior volume", "missing guy lines", "floating shelter", "extreme fantasy landscape"],
        }
    if re.search(r"\b(camera|trail cam|action camera|security camera)\b|相机|摄像机|监控", text):
        return {
            "category_family": "camera / compact rigid device",
            "object_behavior": "rigid_device",
            "form_and_scale": "Compact precision device; controls, lenses, screens, ports and mounting orientation are identity-critical.",
            "materials_and_finish": ["real glass optics", "controlled matte surfaces", "precise seams", "credible screen reflections"],
            "product_colours": ["preserve the exact body, lens, control and logo colours from the reference"],
            "supporting_palette": ["#EEF1F3", "#C8D0D6", "#657581", "#6E8D72", "#22292E"],
            "fidelity_anchors": ["lens count and position", "body silhouette", "buttons and ports", "screen and logo placement", "mounting hardware", "included quantity"],
            "natural_interactions": ["mounting", "handheld operation", "field use", "screen review", "packing"],
            "scene_families": ["category-appropriate field location", "restrained technical studio", "real use environment", "gear preparation surface"],
            "visual_opportunities": ["precision hero", "operational close-up", "credible use scale", "captured-result context", "day/night context when supported"],
            "avoid": ["extra lenses", "invented ports", "fake app UI", "oversized device", "neon technology effects"],
        }
    return {
        "category_family": "general consumer product",
        "object_behavior": "category_specific",
        "form_and_scale": "Infer the real product's rigidity, scale, contact points and normal orientation from the white-background source.",
        "materials_and_finish": ["physically accurate material", "credible surface response", "real construction details"],
        "product_colours": ["preserve every exact product colour from the reference"],
        "supporting_palette": ["#F2EFE9", "#D7D0C5", "#8A7967", "#66736B", "#292A28"],
        "fidelity_anchors": ["silhouette", "proportions", "colour", "material", "visible controls or construction", "included quantity"],
        "natural_interactions": ["normal handling", "primary real-world use", "storage or setup"],
        "scene_families": ["real home, workplace or outdoor setting appropriate to the category", "restrained studio"],
        "visual_opportunities": ["material detail", "human scale", "primary use", "benefit-led hero", "configuration or storage"],
        "avoid": ["generic pedestal ad", "impossible physics", "invented features", "decorative AI effects", "unrelated luxury props"],
    }


def _normalise_product_visual_profile(value: dict, fallback: dict) -> dict:
    if not isinstance(value, dict):
        return fallback
    result = dict(fallback)
    for key in ("category_family", "object_behavior", "form_and_scale"):
        cleaned = _clean_text(value.get(key))
        if cleaned:
            result[key] = cleaned[:500]
    for key in (
        "materials_and_finish", "product_colours", "supporting_palette",
        "fidelity_anchors", "natural_interactions", "scene_families", "visual_opportunities", "avoid",
    ):
        items = value.get(key)
        if isinstance(items, list):
            cleaned = [_clean_text(item)[:220] for item in items if _clean_text(item)]
            # 去重（保序、大小写不敏感）。模型很容易在 supporting_palette 这种
            # "给我五个颜色"的位置吐出重复值——实测出过 [白,白,红,红,黑]，
            # 于是生图的背景/承载面/辅助/强调/深中性五个槽位塌成三种颜色，
            # 整套图的层次直接没了。
            seen: set[str] = set()
            deduped = []
            for item in cleaned:
                fold = item.strip().lower()
                if fold in seen:
                    continue
                seen.add(fold)
                deduped.append(item)
            if deduped:
                result[key] = deduped[:10]
    return result


async def _analyze_product_visual_identity(
    scrape_data: dict, product_context: str, white_source: str,
) -> dict:
    """Stage 1 of visual planning: understand this product before designing shots.

    三档视觉下的行为：
      T1/T2（真看得见画面）→ 完整视觉分析，产出全部字段。
      T3（只有本地 CV 读数）→ 照样跑，但走 CV 专用 prompt：只让模型从**测量读数**
        推可推的（配色、形态尺度、比例），其余保留 fallback，并标 source=local_cv。
      无视觉 → fallback。
    此前只有"有/无"两分支，主脑一是纯文本模型就整块 return fallback。
    """
    fallback = _fallback_product_visual_profile(product_context)
    if not has_vision():
        fallback["source"] = "fallback_no_vision"
        return fallback

    candidates: list[str] = []
    for value in [white_source, *_reference_images(scrape_data)[:4]]:
        value = str(value or "").strip()
        if value and value not in candidates:
            candidates.append(value)
    images: list[str] = []
    # User uploads are deliberate product truth and take priority even when the
    # background is not pure white. Feed them to visual identity analysis before
    # scraped gallery images.
    for path_str in (scrape_data.get("uploaded_images") or [])[:2]:
        data_uri = _img_datauri_from_path(str(path_str))
        if data_uri and data_uri not in images:
            images.append(data_uri)
    for value in candidates[:4]:
        data_uri: Optional[str] = None
        if value.startswith("data:"):
            data_uri = value
        elif value.startswith("/api/listing/images/"):
            rel = value.split("/api/listing/images/", 1)[1].split("?", 1)[0]
            parts = [part for part in rel.split("/") if part and part not in {".", ".."}]
            if len(parts) >= 2:
                data_uri = _img_datauri_from_path(str(IMAGES_DIR / parts[0] / parts[-1]))
        else:
            data_uri = await _img_datauri_from_url(value)
        if data_uri and data_uri not in images:
            images.append(data_uri)
    if not images:
        fallback["source"] = "fallback_no_images"
        return fallback

    if not has_semantic_vision():
        # T3：模型拿到的是本地 CV 读数（尺寸/白底/主体占比/主色板/OCR 文本），
        # 不是画面。只准从读数推可推的，其余留空由 fallback 兜——让它照着读数
        # 编"这是个什么产品"会污染后面整条生图链。
        prompt = f"""你正在做电商视觉总监流程的第 1 阶段。你**没有**看到图片本身，
只拿到了对图片的客观测量读数（尺寸、白底判定、主体占比与偏移、k-means 主色板、OCR 文本）。

产品文字资料：
{product_context[:9000]}

只返回 JSON。**只填你能从测量读数或产品文字资料确证的字段，其余一律填空数组或空字符串**：
{{"product_colours":["从主色板里挑出属于产品本身（非背景）的颜色，用 #RRGGBB"],
"supporting_palette":["基于产品色推导的五个 #RRGGBB：背景、承载面、辅助色、强调色、深中性色"],
"form_and_scale":"只在产品文字资料明确写了形态/尺寸时填写，否则填空字符串",
"category_family":"只在产品文字资料明确写了品类时填写，否则填空字符串",
"materials_and_finish":[],"fidelity_anchors":[],"natural_interactions":[],
"scene_families":[],"visual_opportunities":[],"avoid":[]}}

严禁根据颜色或占比数字猜测产品是什么、材质是什么、画面里有什么。猜不出来就留空。"""
        try:
            parsed = _strip_json(await _collect_vision(prompt, images)) or {}
        except Exception:
            parsed = {}
        profile = _normalise_product_visual_profile(parsed, fallback)
        profile["source"] = "local_cv"
        profile["vision_tier"] = vision_tier()
        return profile

    prompt = f"""You are stage 1 of an ecommerce visual-director pipeline. Analyze the PHYSICAL PRODUCT before any gallery is designed.
Image 1 is the white-background product truth when available. Other images are evidence of use and features only.

PRODUCT FACTS:
{product_context[:9000]}

Return JSON only:
{{"category_family":"specific product family","object_behavior":"soft_goods|rigid_device|spatial_gear|wearable|furniture|consumable|other",
"form_and_scale":"physical form, orientation, flexibility and real scale behaviour",
"materials_and_finish":["visible material/finish"],
"product_colours":["exact product colours and colour blocking visible in the references"],
"supporting_palette":["five product-compatible #RRGGBB colours for background, surface, supporting tone, accent and deep neutral"],
"fidelity_anchors":["details that must remain exactly unchanged"],
"natural_interactions":["physically normal ways people/environment contact the product"],
"scene_families":["real settings that reveal value"],
"visual_opportunities":["category-specific photographic ideas, not fixed layouts"],
"avoid":["category-specific visual mistakes and AI failure modes"]}}

Be concrete. A towel must be treated as flexible textile, a tent as occupiable architecture, and a camera as a rigid precision device.
Do not design image slots, do not copy the collected gallery's composition, and do not infer unsupported specifications."""
    try:
        parsed = _strip_json(await _collect_vision(prompt, images)) or {}
    except Exception:
        parsed = {}
    profile = _normalise_product_visual_profile(parsed, fallback)
    profile["source"] = "vision"
    profile["vision_tier"] = vision_tier()
    return profile


def _note_skipped_analysis(scrape_data: dict, stage: str, code: str, message: str) -> None:
    """记下"这一步因为能力不足被跳过了"，挂在 scrape_data 上带出去。

    **为什么必须留痕**：跳过本身是合理降级，但静默跳过不是——用户看到的是一份
    少了版式参考的方案，却完全不知道少了什么、为什么少、怎么补。这正是此前
    `if not has_vision(): return []` 造成的体验：功能像坏了，没有任何解释。
    """
    if not isinstance(scrape_data, dict):
        return
    notes = scrape_data.setdefault("_analysis_notes", [])
    if any(n.get("stage") == stage for n in notes):
        return
    notes.append({"stage": stage, "code": code, "message": message, "severity": "info"})


def _analysis_notes(scrape_data: dict) -> list[dict]:
    if not isinstance(scrape_data, dict):
        return []
    notes = scrape_data.get("_analysis_notes")
    return list(notes) if isinstance(notes, list) else []


_VISION_BATCH = 4


async def _analyze_reference_templates(scrape_data: dict) -> list[dict]:
    """把采集到的竞品套图逐张逆向成可复用的版式语法（借鉴优秀卖家，通道 2）。

    只提取可迁移的销售任务与版式结构（presence/layout/视觉结构），从不复制像素、
    品牌与文案。产出喂给策划器作参考语法，并可为对应卡绑定 template_url 走
    双参考生图（REFERENCE 2 = 仅版式模板）。
    """
    all_refs = _reference_images(scrape_data)
    refs = all_refs[:8]
    if len(all_refs) < 4:
        # 采集图太少不算能力问题，只在确实采到过图时提示；一张都没采到时
        # 用户本来就知道，再报一条只是噪音。
        if all_refs:
            _note_skipped_analysis(scrape_data, "reference_templates", "reference_images_too_few",
                                   f"参考图仅 {len(all_refs)} 张，不足 4 张，竞品版式逆向已跳过。")
        return []
    if not has_semantic_vision():
        # 版式逆向要求真正看懂画面（版式结构、presence、销售任务），本地 CV 读数
        # 做不到。**明确跳过并告知**，不产出假版式——拿 OCR 文字块坐标硬凑一个
        # "左图右字"塞进生图链，比没有更糟。
        _note_skipped_analysis(
            scrape_data, "reference_templates", "no_semantic_vision",
            f"当前视觉能力为「{vision_tier_label()}」，只能量化图片而无法逆向版式，本项已跳过。"
            "配置一个支持视觉的模型即可解锁竞品套图版式复刻。")
        return []
    images: list[tuple[int, str]] = []
    for index, url in enumerate(refs, 1):
        data_uri = await _img_datauri_from_url(url)
        if data_uri:
            images.append((index, data_uri))
    story: list[dict] = []
    allowed_types = _SHOT_TYPES - {"aplus_banner"}
    for offset in range(0, len(images), _VISION_BATCH):
        batch = images[offset:offset + _VISION_BATCH]
        indices = [item[0] for item in batch]
        prompt = f"""你是电商视觉总监。下面是某优秀亚马逊卖家套图中的原始第 {indices[0]}–{indices[-1]} 张。
逐张反推设计逻辑，不评价产品好坏。只返回 JSON：
{{"templates":[{{"index":1,"role":"简短中文角色","shot_type":"white_main|hero_feature|lifestyle|detail|comparison|specs|in_box|trust",
"product_presence":"hero|supporting|environmental|absent","layout":"white_main|poster_hero|result_showcase|split_compare|spec_grid|scenario_mosaic|human_context|in_box_flatlay|detail_macro|trust_close",
"buyer_question":"这张图回答的购买问题","visual_structure":"主体位置/大小、镜头类型、分栏或网格、背景层次、标题区位置","text_zone":"top-left|top-center|top-right|center-left|center-right|bottom-left|bottom-center|bottom-right"}}]}}
要求：index 必须使用原始序号 {indices}；识别图片实际内容；product_presence 按产品在画面中的真实占比判断
（产品不在画面=absent，产品很小=environmental）；忽略图中品牌文案措辞，只提取可迁移的销售任务和版式结构。"""
        try:
            parsed = _strip_json(await _collect_vision(prompt, [item[1] for item in batch])) or {}
        except Exception:
            parsed = {}
        for item in parsed.get("templates", []) if isinstance(parsed, dict) else []:
            if not isinstance(item, dict):
                continue
            try:
                index = int(item.get("index"))
            except (TypeError, ValueError):
                continue
            if index not in indices:
                continue
            shot_type = str(item.get("shot_type") or "hero_feature").strip().lower()
            if shot_type not in allowed_types:
                shot_type = "hero_feature"
            presence = str(item.get("product_presence") or "").strip().lower()
            if presence not in _PRESENCES:
                presence = _PRESENCE_DEFAULT_BY_TYPE.get(shot_type, "supporting")
            layout = str(item.get("layout") or "").strip().lower()
            if layout not in _LAYOUT_FAMILIES:
                layout = _LAYOUT_DEFAULT_BY_TYPE.get(shot_type, "poster_hero")
            text_zone = str(item.get("text_zone") or "top-center")
            if text_zone not in _TEXT_ZONES:
                text_zone = "top-center"
            story.append({
                "index": index,
                "url": refs[index - 1] if 0 < index <= len(refs) else "",
                "role": _clean_text(item.get("role"))[:24],
                "shot_type": shot_type,
                "product_presence": presence,
                "layout": layout,
                "buyer_question": _clean_text(item.get("buyer_question"))[:160],
                "visual_structure": _clean_text(item.get("visual_structure"))[:500],
                "text_zone": text_zone,
            })
    return sorted(story, key=lambda item: item["index"])
