"""AI 深度分析：全量图片视觉洞察 + 技能增强的结构化产品分析（后台 job）。"""
from __future__ import annotations

import json
import logging
from typing import Optional


from app.core.errors import ServiceError

from .ai import _call_ai, _collect_vision, _load_skill_knowledge, has_vision
from .common import (
    _build_product_context,
    _copy_source,
    _img_datauri_from_path,
    _img_datauri_from_url,
    _keywords_from_text,
    _reference_images,
    _strip_json,
    project_row,
    update_project,
)
from .jobs import JobHandle, start_job

logger = logging.getLogger("ivyea.services.listing.analyze")

# The vision providers cap each call at 4 images, so we batch and aggregate.
_VISION_BATCH = 4


async def _analyze_all_images(scrape_data: dict, on_progress=None,
                              errors: Optional[list[str]] = None) -> str:
    """Vision-analyze EVERY scraped + uploaded image and return an aggregated
    "图片卖点清单" used downstream by analysis / copy / image-prompt generation.

    返回 "" 表示没图或看不了图；**为什么**写进 ``errors``（看不了图、哪几张没下载下来、
    哪一批看图失败），界面照实显示，不再悄悄少一块。
    """
    errors = errors if errors is not None else []
    if not has_vision():
        errors.append("看不了图：全局智能体不能看图，也没配看图模型（系统配置 → 智能体 / 看图模型）")
        return ""

    images: list[str] = []
    missing = 0
    for url in _reference_images(scrape_data):
        d = await _img_datauri_from_url(url)
        if d:
            images.append(d)
        else:
            missing += 1
    for path_str in scrape_data.get("uploaded_images", []) or []:
        d = _img_datauri_from_path(path_str)
        if d:
            images.append(d)
        else:
            missing += 1
    if missing:
        errors.append(f"{missing} 张图读取/下载失败，没参与看图")
    if not images:
        return ""

    total = len(images)
    batch_notes: list[str] = []
    for i in range(0, total, _VISION_BATCH):
        batch = images[i:i + _VISION_BATCH]
        lo, hi = i + 1, i + len(batch)
        if on_progress:
            on_progress(lo, hi, total)
        prompt = (
            f"这是某亚马逊产品的第 {lo}-{hi} 张图片（共 {total} 张）。请逐张分析并提取：\n"
            "① 体现的核心卖点 / 功能点；② 视觉风格 / 构图 / 配色；"
            "③ 使用场景 / 目标人群；④ 可直接复用到文案与图片提示词的要点。\n"
            "用简洁中文分点输出，每张图前标注其序号。"
        )
        try:
            text = await _collect_vision(prompt, batch)
        except Exception as exc:  # noqa: BLE001
            text = ""
            errors.append(f"第 {lo}-{hi} 张看图失败：{str(getattr(exc, 'detail', exc))[:200]}")
        if text:
            batch_notes.append(f"【图 {lo}-{hi}】\n{text}")

    if not batch_notes:
        return ""

    combined = "\n\n".join(batch_notes)
    # Aggregate the per-batch notes into one de-duplicated, prioritized list.
    try:
        summary = await _call_ai(
            "以下是对一组产品图片逐批的视觉分析。请汇总成一份『图片卖点清单』："
            "去重合并、按重要度排序，明确列出可用于 Listing 文案与图片提示词的"
            "卖点、视觉风格与使用场景。\n\n" + combined,
            web_search=False,
        )
        return (summary or "").strip() or combined
    except Exception:
        return combined


def _fallback_analysis(row, scrape_data: dict, analysis_data: dict) -> dict:
    src = _copy_source(row, scrape_data, analysis_data)
    features = src["usp"] + src["bullets"] or [src["description"] or src["title"]]
    return {
        "usp": [f[:120] for f in features[:3]],
        "target_audience": src["audience"],
        "scenarios": ["Primary product use case", "Everyday comparison shopping", "Gift, home, work, travel, or category-relevant use"],
        "keywords": (src["keywords"] + _keywords_from_text(" ".join([src["title"], src["description"], " ".join(src["bullets"])])))[:15],
        "image_strategy": {
            "main": "Show the exact product clearly on a pure white Amazon-ready background.",
            "sub1": "Show the primary buyer outcome in context.",
            "sub2": "Highlight the strongest feature with concise callouts.",
            "sub3": "Clarify size, use, or compatibility from available data.",
            "sub4": "Show details, structure, or material quality.",
            "sub5": "Show included items or value summary.",
            "sub6": "Close with scenarios, trust, or benefit summary.",
        },
        "cosmo_score": "local-fallback",
        "optimization_suggestions": ["补充真实规格和卖点", "上传清晰参考图", "主脑恢复后重新点一次 AI 分析"],
    }


async def run_analyze(project_id: str, handle: Optional[JobHandle] = None) -> dict:
    """技能增强的 AI 结构化分析（含全部图片的视觉分析）。"""

    def progress(stage: str, message: str, value: float) -> None:
        if handle:
            handle.update(stage=stage, message=message, progress=value)

    row = project_row(project_id)
    if not row:
        raise ServiceError(404)

    scrape_data = json.loads(row["scrape_data"]) if row["scrape_data"] else {}
    product_context = _build_product_context(row, scrape_data, {})
    skill_knowledge = _load_skill_knowledge()

    # 0. Vision-analyze EVERY scraped + uploaded image into a selling-point list,
    #    reused downstream by copy + image-prompt generation (stored on the project).
    from .ai import vision_tier_label
    progress("vision", f"看全部产品图（{vision_tier_label()}）…", 0.1)
    vision_errors: list[str] = []
    image_insights = await _analyze_all_images(
        scrape_data,
        on_progress=lambda lo, hi, total: progress(
            "vision", f"看第 {lo}-{hi} 张（共 {total} 张）…", 0.1 + 0.4 * hi / total),
        errors=vision_errors,
    )

    # 1. Skill-enhanced AI analysis
    progress("analyze", "AI 结构化分析中…", 0.65)
    prompt = f"""你是Amazon产品分析专家。基于以下专业知识和产品信息，进行深度分析。

## 专业知识参考
{skill_knowledge[:4000]}

## 产品信息
{product_context}

## 产品图片视觉分析（采集 + 上传的全部图片）
{image_insights or "（这次没有看图结果：" + ("；".join(vision_errors) or "没有图片") + "。不要编造图片内容）"}


请输出结构化分析（JSON格式）：
{{
  "usp": ["核心卖点1", "核心卖点2", "核心卖点3"],
  "target_audience": "目标受众描述",
  "scenarios": ["使用场景1", "使用场景2", "使用场景3"],
  "keywords": ["关键词1", "关键词2", ...最多15个],
  "image_strategy": {{
    "main": "主图策略建议",
    "sub1": "副图1策略(USP概览)",
    "sub2": "副图2策略(对比图)",
    "sub3": "副图3策略(场景图)",
    "sub4": "副图4策略(技术/细节)",
    "sub5": "副图5策略(效果展示)",
    "sub6": "副图6策略(包装/配件)"
  }},
  "cosmo_score": "基于分析的COSMO评分估计(0-100)",
  "optimization_suggestions": ["建议1", "建议2", "建议3"]
}}

直接输出JSON，不要其他文字。"""

    fallback_used = False
    warning = None
    try:
        content = await _call_ai(prompt)
    except ServiceError as e:
        structured = _fallback_analysis(row, scrape_data, {})
        content = json.dumps(structured, ensure_ascii=False)
        fallback_used = True
        # 写清楚这不是 AI 分析：只看到「完成」的人会以为下面那些卖点是模型读出来的
        warning = (f"主脑这次没回答，下面是按采集到的标题和五点用规则拼的基础分析，不是 AI 分析。"
                   f"修好主脑后重新点一次 AI 分析。原因：{str(e.detail)[:220]}")

    combined = {"ai_analysis": content, "image_insights": image_insights,
                "vision_label": vision_tier_label(), "vision_errors": vision_errors}
    if fallback_used:
        combined["fallback"] = True
        combined["warning"] = warning
    # 这里原本是 content.strip().strip("```json").strip("```") —— str.strip(chars)
    # 按**字符集**剥离而不是去前缀，等于把两端所有的 ` j s o n 字符都啃掉，
    # 模型回复稍一变形就会把正文吃掉。同包已有更稳的 _strip_json（定位 {...} 区间），
    # 直接复用。
    combined["structured"] = _strip_json(content)

    progress("save", "保存分析结果…", 0.95)
    update_project(project_id, analysis_data=json.dumps(combined, ensure_ascii=False), status="analyzed")
    return combined


# ── 对外业务入口（路由与 Agent 工具共用）──────────────────────────────────

async def start_ai_analyze(project_id: str):
    """启动 AI 分析后台任务，立即返回 job。"""
    if not project_row(project_id, "id"):
        raise ServiceError(404)
    return start_job("analyze", project_id, {}, lambda handle: run_analyze(project_id, handle))
