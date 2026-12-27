"""模型草稿、人审边界、贡献口径及主图复核。只用合成输入。"""
from __future__ import annotations

import asyncio
import io
import json

from PIL import Image
import pytest

from app.services import playbook_synthesis_service as playbook
from app.services.bots import discuss
from app.services.listing import copywriting, visuals
from app.services.selection import engine, sop


def _facts(*, price=28, purchase=11.5, freight=0.0, cpo=None):
    profile = dict(sop.DEFAULT_PROFILE, price=price, purchase_cny=purchase, freight=freight)
    profit = sop.profit_model(profile=profile, band={"median_fba": 4}, all_products=[],
                              purchase_cny_market=None, fx_cny_per_unit=1, keyword={"cpo": cpo},
                              return_rate=None, new6m_avg_units=None)
    facts = engine._facts({"input": {"site": "US", "currency": "USD"}, "profit": profit,
                           "source_label": "Synthetic source",
                           "score": {"verdict_text": "test", "total": 0, "dims": [], "red_lines": []}})
    assert facts["主数据源"] == "Synthetic source"
    return facts["利润"]


def test_selection_program_computes_pre_ad_contribution_separately():
    base = _facts()
    assert base["广告前贡献"] == 8.30
    assert base["广告前贡献率%"] == 29.64
    assert "毛利率%" not in base
    assert base["未计入单件利润"] == ["广告", "退货损失"]
    with_ads = _facts(cpo=3.0)
    assert with_ads["广告前贡献率%"] == 29.64
    assert with_ads["单件利润"] == 7.10
    assert with_ads["未计入单件利润"] == ["退货损失"]
    assert _facts(freight=10)["广告前贡献率%"] == -6.07
    assert _facts(purchase=None)["广告前贡献率%"] is None
    assert _facts(price=0)["广告前贡献率%"] is None


def test_program_uses_unrounded_inputs_for_contribution_ratio():
    # 17.93 × 0.85 − 11.5 − 4 = -0.2595 ; 两位舍入后的金额不可回代。
    assert _facts(price=17.93)["广告前贡献率%"] == -1.45
    # -0.2635 → -1.4696% ，若先舍入到 -0.26 则误得 -1.45%。
    assert _facts(price=17.93, purchase=11.504)["广告前贡献率%"] == -1.47


def test_playbook_native_and_prefetched_bind_metric_and_source():
    args = ("keyword", "example", "US", "30", "18")
    for prompt in (playbook._native_prompt(*args), playbook._fallback_prompt(*args, {})):
        assert "广告前贡献率" in prompt and "毛利率推导" not in prompt
        assert "来源字段" in prompt and "未知" in prompt


@pytest.mark.parametrize("bad", [{"conclusion": ["x"]}, {"conclusion": "x", "disagreements": "abc"},
                                 {"conclusion": "x", "goal": {"run": True}}])
def test_discussion_rejects_malformed_summary(bad):
    assert discuss.parse_summary(json.dumps(bad)) is None


def test_review_prompts_require_independent_calculation():
    prompts = [discuss.turn_prompt("t", "A", ["B"], 1, 2, "x"), discuss.summary_prompt("t", "x")]
    for pair in prompts:
        prompt = " ".join(pair)
        assert "独立复算" in prompt and "来源" in prompt and "广告前贡献率" in prompt


def _draft():
    return {"titles": ["Bottle"] * 5, "highlights": "Navy", "bullets_a": ["Blue"] * 5,
            "bullets_b": ["Navy"] * 5, "search_terms": ["drink", "flask"], "rationale": "R",
            "compliance_notes": []}


def _run_copy(monkeypatch, draft):
    async def generate(prompt, **kwargs):
        return json.dumps(draft)

    monkeypatch.setattr(copywriting, "_call_ai", generate)
    return asyncio.run(copywriting.run_copy_pipeline(marketplace="US", product_type="Bottle", asins=[],
                                                    product_notes="Color Navy", image_paths=[]))["result"]


@pytest.mark.parametrize("change", [{"titles": "bottle"}, {"titles": [None] * 5},
                                    {"bullets_b": ["x"]}, {"highlights": " "},
                                    {"search_terms": [1, "2"]}, {"compliance_notes": "ok"}])
def test_incomplete_copy_never_reported_done(monkeypatch, change):
    with pytest.raises(RuntimeError, match="文案"):
        _run_copy(monkeypatch, dict(_draft(), **change))


def test_unmatched_copy_quotes_remain_visible_as_unverified(monkeypatch):
    result = _run_copy(monkeypatch, dict(_draft(), evidence={"titles": ["Bottle"], "highlights": ["Premium"]}))
    assert any("highlights" in note and "待核" in note for note in result["compliance_notes"])
    assert "Premium" not in str(result["evidence"])
    assert any("人工核对" in note for note in result["compliance_notes"])
    assert result["evidence"]["titles"] == ["Bottle"]


def test_copy_prompt_separates_competitors_from_product_evidence():
    prompt = copywriting._build_listing_prompt("US", "Bottle", "", {}, {"available": True, "data": {"x": 1}})
    assert '"evidence"' in prompt and "Seller Notes" in prompt and "Competitor Data" in prompt


def _review(monkeypatch, image, fmt="PNG", shot_type="white_main", size="1000x1000"):
    buf = io.BytesIO()
    image.save(buf, fmt)

    async def fetch(client, url):
        return buf.getvalue()

    async def no_model(*args):
        return {"available": False}

    monkeypatch.setattr(visuals, "_fetch_image_bytes", fetch)
    monkeypatch.setattr(visuals, "_render_vision_review", no_model)
    return asyncio.run(visuals.review_render_core("p", visuals.ReviewRenderReq(
        url="candidate", shot_type=shot_type, size=size)))


@pytest.mark.parametrize("location", [(0, 534), (213, 999), (998, 187), (531, 0)])
def test_near_white_edge_cannot_be_overridden_by_manual_fallback(monkeypatch, location):
    image = Image.new("RGB", (1000, 1000), "white")
    image.putpixel((500, 500), (0, 0, 0))
    image.putpixel(location, (255, 253, 255))
    result = _review(monkeypatch, image)
    assert not result["ready"] and not result["manual_visual_review_required"]
    assert any(issue["code"] == "nonwhite_border" for issue in result["issues"])
    assert not result["retry_guidance"]
    assert _review(monkeypatch, image, shot_type="lifestyle")["ready"]


def test_main_image_requires_opaque_real_pixels_and_decoded_format(monkeypatch):
    image = Image.new("RGBA", (1000, 1000), "white")
    assert not _review(monkeypatch, image)["ready"]  # 全白画布
    image.paste((1, 2, 3, 255), (200, 50, 800, 950))
    result = _review(monkeypatch, image)
    assert result["ready"] and result["technical"]["format"] == "PNG"
    assert result["manual_visual_review_required"]
    assert not _review(monkeypatch, image, fmt="BMP")["ready"]
    image.putpixel((500, 499), (255, 255, 255, 0))
    assert not _review(monkeypatch, image)["ready"]
    assert not _review(monkeypatch, Image.new("RGB", (512, 512), "blue"), size="512x512")["ready"]


def test_scraped_reference_is_excluded_from_seller_notes():
    scrape = {"manual": {"product_name": "My product"}, "title": "Other product", "bullets": ["Other claim"]}
    seller = copywriting._compose_project_notes({}, scrape)
    assert "My product" in seller and "Other" not in seller
    assert "Other claim" in copywriting._reference_notes(scrape)


def test_broken_image_is_a_hard_failure():
    from app.services.listing_image_compositor import technical_quality
    result = technical_quality(b"not-an-image", "1600x1600", white_main=True)
    assert not result["ready"] and result["issues"][0]["code"] == "invalid_image"
