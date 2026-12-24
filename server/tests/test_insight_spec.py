"""产品定义（规格级选品，deep_spec）：属性读取 / 单位换算 / 模型输出清洗 / 分段口径手算 / 离线端到端。

夹具 tests/fixtures/insight/spec 是 2026-12-17 真调 Sorftime 录的：Electric Kettles（node 289753）Top100 取前 30 行、
B0C5Z8VCHX 的 product_content（property / product_info 是 **JSON 字符串**，这是真实形状）。
端到端里别的商品的原文由这一份改容量 / 材质生成，AI 全用假的，日期固定。
"""
from __future__ import annotations

import asyncio
import copy
import json
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any, Dict, List

import pytest

from app.services.insight import ai, doc as D, fetch, jobs, kinds, metrics as M
from app.services.insight.spec import analyze as AN, attrs as A, definition as DF, extract as EX, looks as LK, voc as VC
from app.services.selection import parse as SP

kinds.load()

FIX = Path(__file__).parent / "fixtures" / "insight" / "spec"
TODAY = date(2026, 12, 17)
CONTENT = json.loads((FIX / "product_content.json").read_text(encoding="utf-8"))
CATEGORY = json.loads((FIX / "category_products.json").read_text(encoding="utf-8"))


# ── 读原文 ──────────────────────────────────────────────────────────────────

def test_record_reads_real_product_content_shape():
    r = A.record(CONTENT, base={"asin": "B0C5Z8VCHX", "title": "Chefman", "price": 21.99})
    assert r["attrs"]["Capacity"] == "1.8 liters"          # property 是 JSON 字符串，要解开
    assert r["attrs"]["Wattage"] == "1500 watts"           # product_info 里的也收
    assert "Brand" not in r["attrs"] and "UPC" not in r["attrs"] and "Model Number" not in r["attrs"]
    assert len(r["bullets"]) == 8 and r["bullets"][0].startswith("Fast Boiling")
    assert r["images"][0].startswith("https://") and r["price"] == 21.99


def test_property_wins_over_product_info_for_same_key():
    c = {"property": json.dumps(["Capacity", "1.8 liters"]), "product_info": ["Capacity", "2 liters", "Wattage", "1500 W"]}
    assert A.record(c)["attrs"] == {"Capacity": "1.8 liters", "Wattage": "1500 W"}


@pytest.mark.parametrize("value,unit,want", [
    ("1.8 liters", "L", 1.8), ("1.7 Liters", "L", 1.7), ("34 fl oz", "L", 1.0055), ("1.5 qt", "L", 1.4195),
    ("1500 watts", "W", 1500.0), ("1,500 Watts", "W", 1500.0), ("2.3 pounds", "kg", 1.0433), ("8 lbs", "kg", 3.6287),
    ("8.75”L x 6.24”W x 9.45”H", "cm", 22.225), ("1,8 l", "L", 1.8),
    ("120", "V", None),            # 没写单位：不猜，交给模型
    ("2 l", "kg", None),           # 单位不在这一族
    ("abc", "L", None), (None, "L", None), ("5 W", "nope", None),
])
def test_parse_quantity(value, unit, want):
    assert A.parse_quantity(value, unit) == want


@pytest.mark.parametrize("value,key,axis,want", [
    ("8.75”L x 6.24”W x 9.45”H", "Item Dimensions L x W x H", "H", 24.003),   # 真实样本：高是第三个，不是第一个
    ("8.75”L x 6.24”W x 9.45”H", "Item Dimensions L x W x H", "L", 22.225),
    ("7.1 x 5 x 3 inches", "Product Dimensions", "H", 7.62),                  # 没字母、键里没写：按 长×宽×高
    ("7.1 x 5 x 3 inches", "Item Dimensions D x W x H", "L", 18.034),         # D（深）当长
    ("20 x 15 x 25 cm", "Item Dimensions L x W x H", "W", 15.0),
    ("20 x 15", "Item Dimensions L x W x H", "H", None),                      # 只有两维对不上 → 不猜
    ('4"H x 5"W x 6"L', "Product Dimensions", "H", 10.16),
    ("4”H × 5”W × 6”D", "Item Dimensions L x W x H", "L", 15.24),
    ("4″H × 5″W × 6″L", "Product Dimensions", "H", 10.16),
    ("4cmH x 5cmW x 6cmL", "Product Dimensions", "L", 6.0),
    ("4 x 5 x 6 inch", "Item Dimensions HxWxD", "H", 10.16),
    ("4 x 5 x 6 inch", "Product Dimensions", "H", 15.24),
    ("4 in H x 5 in W x 6 in D", "Product Dimensions", "L", 15.24),
    ("4”H × 5”W × 6”H", "Product Dimensions", "H", None),
    ("4”H × 5” × 6”", "Product Dimensions", "L", None),
    ("4 in x 5 x 6 cm", "Product Dimensions", "W", None),
    ("4 x 5 x 6 x 7 cm", "Product Dimensions", "L", None),
])
def test_parse_dimension_picks_the_right_axis(value, key, axis, want):
    assert A.parse_dimension(value, key, axis) == want


def test_clean_row_never_takes_first_number_of_dimensions():
    attrs = {"Item Dimensions L x W x H": "8.75”L x 6.24”W x 9.45”H"}
    height = {"key": "height", "name": "高度", "type": "number", "unit": "cm", "from": ["Item Dimensions L x W x H"]}
    size = {"key": "size", "name": "尺寸", "type": "number", "unit": "cm", "from": ["Item Dimensions L x W x H"]}
    assert EX.clean_row({}, {"params": [height], "features": []}, {"attrs": attrs})["values"] == {"height": 24.003}
    row = EX.clean_row({"size": 30}, {"params": [size], "features": []}, {"attrs": attrs})
    assert row["values"] == {"size": 30.0} and row["src"]["size"] == "模型"     # 认不出是哪一维：交给模型
    attrs["Item Dimensions L x W x H"] = "12 cm W x 7 cm H x 15 cm D"
    assert EX.clean_row({}, {"params": [height], "features": []}, {"attrs": attrs})["values"] == {"height": 7.0}


def test_key_frequency_counts_products():
    recs = [{"attrs": {"Capacity": "1 L", "Material": "Glass"}}, {"attrs": {"Capacity": "2 L"}}]
    kf = A.key_frequency(recs)
    assert kf[0] == {"key": "Capacity", "products": 2, "examples": ["1 L", "2 L"]}


# ── 模型输出清洗 ─────────────────────────────────────────────────────────────

def test_clean_schema_drops_bad_items():
    s = EX.clean_schema({"params": [
        {"key": "Capacity", "name": "容量", "type": "number", "unit": "L", "from": ["Capacity"]},
        {"key": "power", "name": "功率", "type": "number", "unit": "马力"},           # 单位不认识 → 空单位，参数保留
        {"key": "material", "name": "材质", "type": "category", "options": ["玻璃", "不锈钢", "其他", "玻璃"]},
        {"key": "color", "name": "颜色", "type": "category", "options": ["黑"]},          # 选项不够 2 个 → 丢
        {"key": "x", "name": "", "type": "number"},                                       # 没名字 → 丢
        {"key": "capacity", "name": "容量2", "type": "number"},                            # 重复 key → 丢
        {"key": "y", "name": "Y", "type": "text"},                                        # 类型不对 → 丢
    ], "features": ["自动断电", "自动断电", "防干烧"]})
    assert [p["key"] for p in s["params"]] == ["capacity", "power", "material"]
    assert s["params"][1]["unit"] == ""
    assert s["params"][2]["options"] == ["玻璃", "不锈钢", "其他"]
    assert s["features"] == ["自动断电", "防干烧"]
    assert EX.clean_schema("乱码") == {"params": [], "features": []}


SCHEMA = {"params": [
    {"key": "capacity", "name": "容量", "type": "number", "unit": "L", "from": ["Capacity"]},
    {"key": "material", "name": "材质", "type": "category", "options": ["玻璃", "不锈钢", "塑料", "其他"], "from": ["Material"]},
], "features": ["自动断电", "防干烧", "保温"]}


@pytest.mark.parametrize("title,expected", [
    ("Travel kettle 120V, 450ml, 4 temperature settings", {"capacity": .45}),
    ("Kettle 1.7 Liter, 1500W", {"capacity": 1.7, "wattage": 1500.0}),
    ("Kettle 1.7L,1500W", {"capacity": 1.7, "wattage": 1500.0}),
    ("Kettle (1,5 L) 1.2 kW", {"capacity": 1.5, "wattage": 1200.0}),
    ("Travel kettle 0,450 L", {"capacity": .45}),
    ("Kettle 1.0 L. KP72W", {"capacity": 1.0}),
    ("Kettle 1L or 1.8L", {}),
    ("Kettle 1L-1.8L", {}),
    ("Hot water 0.8 – 1.7L", {}),
    ("Hot water 0.8 to 1.7 L", {}),
    ("Kettle 2 x 450ml", {}),
    ("Kettle 1/2 L", {}),
    ("For spare parts, fits 1.8L kettle", {}),
    ('Cooker 4"L x 6"W x 8"H', {}),
    ("Base K1000W CK-10L, 12oz", {}),
    ("Kettle 1 L (4 cups)", {}),
])
def test_title_only_fills_unambiguous_missing_capacity_and_power(title, expected):
    watt = {"key": "wattage", "name": "功率", "type": "number", "unit": "W", "from": ["Wattage"]}
    schema = {"params": [SCHEMA["params"][0], watt], "features": []}
    row = EX.clean_row({}, schema, {"title": title})
    assert row["values"] == expected
    assert row["src"] == dict.fromkeys(expected, "标题")


def test_title_does_not_override_other_evidence_or_fill_secondary_fields():
    record = {"attrs": {"Capacity": "1.2 L"}, "title": "Kettle 1.5L"}
    assert EX.clean_row({}, SCHEMA, record)["values"] == {"capacity": 1.2}
    record["attrs"] = {}
    assert EX.clean_row({"capacity": .8}, SCHEMA, record)["src"] == {"capacity": "模型"}
    secondary = dict(SCHEMA["params"][0], key="tank_capacity")
    assert not EX.clean_row({}, {"params": [secondary], "features": []}, record)["values"]
    assert not EX.clean_row({}, {"params": [SCHEMA["params"][0],secondary], "features": []}, record)["values"]
    record["attrs"] = {"Capacity": "2"}
    assert not EX.clean_row({}, SCHEMA, record)["values"]
    record["attrs"] = {"Capacity": "1.5"}
    assert EX.clean_row({}, SCHEMA, record)["src"] == {"capacity": "标题"}


def test_clean_row_prefers_attribute_table_and_rejects_invented():
    rec = {"attrs": {"Capacity": "1.7 Liters"}}
    row = EX.clean_row({"capacity": 99, "material": "陶瓷", "features": ["自动断电", "AI 编的"]}, SCHEMA, rec)
    assert row["values"] == {"capacity": 1.7} and row["src"] == {"capacity": "属性表"}   # 属性表赢模型
    assert row["features"] == ["自动断电"]
    row2 = EX.clean_row({"capacity": "1.2", "material": "玻璃"}, SCHEMA, {"attrs": {}})
    assert row2["values"] == {"capacity": 1.2, "material": "玻璃"} and row2["src"]["capacity"] == "模型"
    assert EX.clean_row({"capacity": -3}, SCHEMA, {"attrs": {}})["values"] == {}


# ── 分段口径（手算）─────────────────────────────────────────────────────────

def _p(asin, units, price=20.0, rating=4.5, online="2020-01-01", fba=8.0):
    return {"asin": asin, "units": units, "price": price, "rating": rating, "online_date": online, "fba_fee": fba}


def test_numeric_bins_one_per_value_when_few():
    bins = AN.numeric_bins([1.0, 1.7, 1.7, 1.8])
    assert [b[2] for b in bins] == ["1", "1.7", "1.8"]
    assert all(AN._bin_of(v, bins) == f"{v:g}" for v in (1.0, 1.7, 1.8))


def test_numeric_bins_quantiles_cover_every_value():
    vals = [float(x) for x in range(1, 41)]
    bins = AN.numeric_bins(vals)
    assert len(bins) <= AN.MAX_BINS and bins[0][0] is None and bins[-1][1] is None
    labels = {AN._bin_of(v, bins) for v in vals}
    assert labels == {b[2] for b in bins}


def test_segments_shares_index_and_gap_rule():
    # 10 个商品：1.0 L 三个（月销合计 600）、1.7 L 七个（月销合计 1400）
    prods = [_p(f"A{i}", 200) for i in range(3)] + [_p(f"B{i}", 200) for i in range(7)]
    rows = {p["asin"]: {"values": {"capacity": 1.0 if p["asin"].startswith("A") else 1.7}, "features": []} for p in prods}
    seg = AN.segments(SCHEMA["params"][0], prods, rows, TODAY)
    a, b = seg["segments"]
    assert (a["label"], a["products"], a["supply_share"], a["unit_share"], a["index"]) == ("1", 3, 30.0, 30.0, 1.0)
    assert (b["label"], b["supply_share"], b["unit_share"]) == ("1.7", 70.0, 70.0)
    assert seg["lead"] == "1.7" and seg["gaps"] == [] and seg["coverage"] == 100.0
    # 1.0 L 那三个卖得多 → 销量占比 3×600/(1800+1400)=56.3%，指数 1.88，供给 30% > 25% → 还不算空白段
    for p in prods[:3]:
        p["units"] = 600
    seg = AN.segments(SCHEMA["params"][0], prods, rows, TODAY)
    assert seg["segments"][0]["unit_share"] == 56.2 and seg["segments"][0]["index"] == 1.87
    assert seg["gaps"] == []
    # 再加 5 个 1.7 L：1.0 L 供给降到 3/15=20% → 空白段
    prods += [_p(f"C{i}", 100) for i in range(5)]
    rows.update({p["asin"]: {"values": {"capacity": 1.7}, "features": []} for p in prods[10:]})
    seg = AN.segments(SCHEMA["params"][0], prods, rows, TODAY)
    assert seg["segments"][0]["supply_share"] == 20.0 and seg["gaps"] == ["1"]


def test_segments_too_small_is_not_a_gap():
    prods = [_p("A0", 5000)] + [_p(f"B{i}", 100) for i in range(9)]
    rows = {p["asin"]: {"values": {"capacity": 1.0 if p["asin"] == "A0" else 1.7}, "features": []} for p in prods}
    seg = AN.segments(SCHEMA["params"][0], prods, rows, TODAY)
    assert seg["segments"][0]["index"] > 5 and seg["gaps"] == []      # 只有 1 个商品：个别爆款不算空白段


def test_low_coverage_param_is_reference_only():
    # 10 个商品只有 3 个读得到（30%）：哪怕销量占比很高也不判空白段
    prods = [_p(f"A{i}", 1000) for i in range(3)] + [_p(f"B{i}", 10) for i in range(7)]
    rows = {p["asin"]: {"values": {"capacity": 1.0} if p["asin"].startswith("A") else {}, "features": []} for p in prods}
    seg = AN.segments(SCHEMA["params"][0], prods, rows, TODAY)
    assert seg["coverage"] == 30.0 and seg["reliable"] is False and seg["gaps"] == []


def test_new_products_and_winners():
    prods = [_p("N1", 300, online="2026-06-01"), _p("N2", 10, online="2026-03-01"), _p("O1", 200), _p("O2", 100)]
    rows = {p["asin"]: {"values": {"capacity": 1.0}, "features": ["自动断电"] if p["asin"] != "O2" else []} for p in prods}
    seg = AN.segments(SCHEMA["params"][0], prods, rows, TODAY)
    assert seg["segments"][0]["new"] == 2 and seg["segments"][0]["new_winners"] == 1   # 中位 150，只有 N1 ≥ 150
    fc = {f["feature"]: f for f in AN.feature_coverage(["自动断电", "保温"], prods, rows, TODAY)}
    assert fc["自动断电"]["share"] == 75.0 and fc["自动断电"]["unit_share"] == round(510 / 610 * 100, 1)
    assert (fc["自动断电"]["winners"], fc["自动断电"]["winners_total"]) == (1, 1)
    assert fc["保温"]["share"] == 0.0 and AN.tier(fc["保温"]["share"]) == "少见"


def test_new_vs_old_numbers_and_categories():
    prods = [_p("N1", 1, online="2026-06-01"), _p("N2", 1, online="2026-05-01"), _p("O1", 1), _p("O2", 1), _p("O3", 1)]
    vals = {"N1": (1.7, "玻璃"), "N2": (1.9, "玻璃"), "O1": (1.0, "塑料"), "O2": (1.2, "塑料"), "O3": (1.5, "玻璃")}
    rows = {a: {"values": {"capacity": c, "material": m}, "features": []} for a, (c, m) in vals.items()}
    t = {x["key"]: x for x in AN.new_vs_old(SCHEMA, prods, rows, TODAY)}
    assert (t["capacity"]["new"], t["capacity"]["old"]) == (1.8, 1.2)
    assert (t["material"]["new"], t["material"]["new_share"], t["material"]["old"], t["material"]["old_share"]) == ("玻璃", 100.0, "塑料", 66.7)


def test_price_matrix_cells_sum_to_100():
    prods = [_p(f"P{i}", 10 * (i + 1), price=10 + i) for i in range(20)]
    rows = {p["asin"]: {"values": {"material": ["玻璃", "塑料"][i % 2]}, "features": []} for i, p in enumerate(prods)}
    m = AN.price_matrix(SCHEMA["params"][1], prods, rows)
    total = sum(c["unit_share"] for r in m["rows"] for c in r["cells"].values())
    assert abs(total - 100) < 0.5 and sum(c["products"] for r in m["rows"] for c in r["cells"].values()) == 20


# ── 差评归因 / 外观 / 定义书 ────────────────────────────────────────────────

def test_voc_map_and_segment_rates():
    tm = VC.clean_map({"map": {"容量小": "capacity", "漏水": "nope", "编的": "capacity"}}, ["容量小", "漏水"], ["capacity"])
    assert tm == {"容量小": "capacity", "漏水": None}
    owners = ["A", "A", "A", "A", "B", "B"]          # A 在 1 L 段 4 条差评，B 在 1.7 L 段 2 条
    labels = {"capacity": ({"A": "1", "B": "1.7"}, ["1", "1.7"])}
    out = VC.by_segment({"容量小": [0, 4, 5], "漏水": [2]}, owners, tm, labels)
    assert len(out) == 1                              # 漏水没对上参数：不进归因表
    v = out[0]
    # 1 L 段 1/4 = 25%，1.7 L 段 2/2 = 100%
    assert v["count"] == 3 and v["share"] == 50.0 and v["worst"] == "1.7" and v["best"] == "1"
    assert [(r["segment"], r["rate"], r["products"]) for r in v["segments"]] == [("1", 25.0, 1), ("1.7", 100.0, 1)]
    assert v["reliable"] is False                     # 每段只有 1 个商品：是商品差异，不是参数规律


def test_voc_reliable_needs_two_products_per_segment():
    owners = ["A", "A", "C", "C", "B", "B", "D", "D"]
    labels = {"capacity": ({"A": "1", "C": "1", "B": "1.7", "D": "1.7"}, ["1", "1.7"])}
    v = VC.by_segment({"容量小": [0, 1, 2]}, owners, {"容量小": "capacity"}, labels)[0]
    assert v["reliable"] and v["worst"] == "1" and v["best"] == "1.7"
    assert [(r["segment"], r["rate"], r["products"]) for r in v["segments"]] == [("1", 75.0, 2), ("1.7", 0.0, 2)]


def test_looks_clean_and_cluster():
    items = LK.clean_items({"items": [{"i": 1, "color": "黑色", "style": "复古"}, {"i": 2, "color": "紫红", "style": "简约现代"},
                                      {"i": 9, "color": "黑色"}]}, 2)
    assert items == {1: {"color": "黑色", "style": "复古", "shape": "其他"}, 2: {"color": "其他", "style": "简约现代", "shape": "其他"}}
    looks = {"A": {"color": "黑色"}, "B": {"color": "黑色"}, "C": {"color": "白色"}}
    cl = LK.clusters(looks, [_p("A", 100), _p("B", 100), _p("C", 200, rating=4.0)], "color")
    assert cl[0]["name"] in ("黑色", "白色") and {c["name"]: c["unit_share"] for c in cl} == {"黑色": 50.0, "白色": 50.0}
    assert {c["name"]: c["index"] for c in cl} == {"黑色": 0.75, "白色": 1.5}


def test_definition_is_checked_against_schema():
    d = DF.clean_definition({
        "positioning": "给小户型的快煮壶",
        "specs": [{"param": "capacity", "value": "1.2", "why": "空白段", "evidence": ["1 L 段机会指数 1.9"]},
                  {"param": "material", "value": "陶瓷", "why": "x", "evidence": ["y"]},            # 不在选项
                  {"param": "power", "value": 1500, "why": "x", "evidence": ["y"]},                 # 不是口径里的参数
                  {"param": "material", "value": "玻璃", "why": "x", "evidence": []}],              # 没依据
        "features": {"must": ["自动断电", "编的功能"], "differentiate": ["带滤网"], "skip": ["保温"]},
        "price": {"target": "abc"},
    }, SCHEMA, ["自动断电", "保温"], fallback_price=24.5)
    assert [s["param"] for s in d["specs"]] == ["capacity"] and d["specs"][0]["value"] == 1.2
    assert len(d["dropped"]) == 3
    assert d["features"] == {"must": ["自动断电"], "differentiate": ["带滤网"], "skip": ["保温"]}
    assert d["price"]["target"] == 24.5 and "主流价格带" in d["price"]["why"]


def test_definition_rejects_specs_on_low_coverage_params():
    d = DF.clean_definition({"specs": [{"param": "material", "value": "玻璃", "why": "x", "evidence": ["y"]}]},
                            SCHEMA, [], 20.0, weak={"material": "1/12"})
    assert d["specs"] == [] and "1/12" in d["dropped"][0]


def test_unit_economics_hand_math():
    e = DF.unit_economics(price=30.0, fba=7.0, referral_rate=15, purchase=5.0, freight=1.5, ad_share=10)
    # 30 − 4.5 − 7 − 3 − 5 − 1.5 = 9.0，9 / 30 = 30%
    assert e["ok"] and e["profit"] == 9.0 and e["margin"] == 30.0
    e2 = DF.unit_economics(price=30.0, fba=7.0)
    assert not e2["ok"] and e2["profit"] is None and any("采购价" in m for m in e2["missing"])


# ── 离线端到端 ──────────────────────────────────────────────────────────────

CAPS = [1.0, 1.7, 1.8, 1.8, 1.7, 0.8, 1.8, 1.5, 1.7, 1.8, 1.0, 1.2]
MATS = ["Glass", "Stainless Steel", "Plastic"]


def _content(asin: str, i: int) -> Dict[str, Any]:
    c = copy.deepcopy(CONTENT)
    c["asin"] = asin
    c["property"] = json.dumps(["Brand", "X", "Capacity", f"{CAPS[i % len(CAPS)]} liters", "Material", MATS[i % 3]])
    return c


class SpecSession(fetch.Session):
    log: List[Dict[str, Any]] = []

    def __init__(self) -> None:
        super().__init__(None)
        self.order = [r["asin"] for r in SP.products(CATEGORY)]

    async def call(self, tool: str, args: Dict[str, Any]):
        SpecSession.log.append({"tool": tool, "args": args})
        if tool == "category_products":
            data: Any = CATEGORY
        elif tool == "product_content":
            data = _content(args["asin"], self.order.index(args["asin"]))
        elif tool == "product_reviews":
            data = [{"review_date": f"2026-1{k % 2}-0{k + 1}", "star_rating": 2, "title": f"t{k}", "content": f"bad {k} " * 5}
                    for k in range(4)]
        else:
            data = None
        self.calls.append({"tool": tool, "ok": data is not None, "cost": fetch.COST.get(tool, 0) if data is not None else 0,
                           "error": None})
        return (data, None) if data is not None else (None, f"{tool}: no fixture")


async def spec_structured(task, schema, payload, **kw):
    if task == "连通检查。":
        return {"data": {"ok": True}, "provider": "fake", "error": None}
    if "rows" in schema:                                     # 填值：材质按原文里的英文给，容量故意给错（属性表必须赢）
        rows = {}
        for p in payload["products"]:
            mat = p["attrs"].get("Material", "")
            rows[p["asin"]] = {"capacity": 9.9, "material": {"Glass": "玻璃", "Stainless Steel": "不锈钢"}.get(mat, "塑料"),
                               "features": ["自动断电"] + (["保温"] if mat == "Glass" else [])}
        return {"data": {"rows": rows}, "provider": "fake", "error": None}
    if '"params"' in schema and "features" in schema:        # 定口径
        return {"data": {"params": [
            {"key": "capacity", "name": "容量", "type": "number", "unit": "L", "from": ["Capacity"]},
            {"key": "material", "name": "材质", "type": "category", "options": ["玻璃", "不锈钢", "塑料", "其他"], "from": ["Material"]},
        ], "features": ["自动断电", "保温", "防干烧"]}, "provider": "fake", "error": None}
    if "reviews" in payload:                                  # 差评打标签（一批标得完）
        topics = ["容量小", "漏水", "异味"]
        return {"data": {"topics": topics, "tags": {r["id"]: [topics[i % 3]] for i, r in enumerate(payload["reviews"])}},
                "provider": "fake", "error": None}
    if '"map"' in schema:
        return {"data": {"map": {"容量小": "capacity", "漏水": "material", "异味": "编的"}}, "provider": "fake", "error": None}
    if "positioning" in schema:
        assert "参数分段" in payload and "差评按参数段" in payload     # 定义书拿到的是程序算的事实
        return {"data": {"positioning": "小户型快煮壶", "specs": [
            {"param": "capacity", "value": 1.2, "why": "空白段", "evidence": ["1.2 段机会指数"]},
            {"param": "material", "value": "玻璃", "why": "新品都走玻璃", "evidence": ["新品最多是玻璃"]}],
            "features": {"must": ["自动断电"], "differentiate": ["保温"], "skip": []},
            "looks": {"direction": "黑色玻璃", "why": "x"}, "price": {"target": 29.99, "why": "主流价位"},
            "selling_points": ["1.2L compact"], "risks": ["UL 认证"], "inferences": ["改容量能减少容量小差评是推断"]},
            "provider": "fake", "error": None}
    raise AssertionError(f"没想到的 AI 调用：{schema[:60]}")


@pytest.fixture()
def spec_offline(monkeypatch, tmp_path):
    SpecSession.log = []

    @asynccontextmanager
    async def _open():
        yield SpecSession()

    monkeypatch.setattr(fetch.Session, "open", classmethod(lambda cls, on_spent=None: _open()))
    monkeypatch.setattr(fetch, "configured", lambda: True)
    monkeypatch.setattr(ai, "structured", spec_structured)
    monkeypatch.setattr(M, "beijing_today", lambda: TODAY)
    monkeypatch.setattr(jobs, "root_dir", lambda: tmp_path)

    async def _fx(cur):
        return {"rate": 7.0, "currency": cur, "updated": "2026-12-17", "stale": False}
    from app.services.selection import fx
    monkeypatch.setattr(fx, "cny_per", _fx)
    return tmp_path


class _Ctx(jobs.Ctx):
    def __init__(self) -> None:
        self.meta = {"steps": []}
        self.warnings = []
        self.steps: Dict[str, str] = {}

    def step(self, key, status, note=""):
        self.steps[key] = status

    def spent(self, points):
        pass


def _run(params):
    kind = jobs.KINDS["deep_spec"]
    ctx = _Ctx()
    return asyncio.run(kind.run(ctx, kind.validate(params))), ctx, kind


def test_deep_spec_offline_end_to_end(spec_offline):
    params = {"query": "289753", "site": "US", "sample": 12, "review_top": 3, "vision": False,
              "purchase_cny": 35, "freight_cny": 14}
    res, ctx, kind = _run(params)
    doc = res["doc"]
    # 扣点：nodeId 不用找类目；10 + 12×1 + 3×5 = 37，和预估一致
    assert res["spent"] == 37 == kind.estimate(kind.validate(params))
    assert [c["tool"] for c in SpecSession.log].count("product_content") == 12
    assert ctx.steps["looks"] == "skipped" and ctx.steps["voc"] == "ok" and ctx.steps["ai"] == "ok"
    keys = [s.get("key") for s in doc["sections"]]
    for k in ("verdict", "definition", "params", "matrix", "trend", "features", "voc", "looks", "sample"):
        assert k in keys, k
    # 容量来自属性表（模型给的 9.9 被属性表覆盖）
    seg = next(b for b in next(s for s in doc["sections"] if s["key"] == "params")["blocks"] if "容量" in b["head"][0])
    labels = [r[0]["v"] for r in seg["rows"]]
    # 6 种容量 > 5 段 → 按分位数切；最大值 1.8 落在最后一段，没有 9.9
    assert labels == ["≤1", "1–1.5", "1.5–1.7", ">1.7"] and not any("9.9" in x for x in labels)
    assert sum(r[1]["n"] for r in seg["rows"]) == 12
    # 每个参数各段销量占比加起来是 100%
    for b in next(s for s in doc["sections"] if s["key"] == "params")["blocks"]:
        assert abs(sum(r[3]["n"] for r in b["rows"]) - 100) < 0.5
        # 不到 MIN_SEGMENT 个商品的段不给机会指数（个别爆款的占比会算出很高的指数，被当成机会）
        for r in b["rows"]:
            if r[1]["n"] < AN.MIN_SEGMENT:
                assert r[4]["v"] == "不算" and not r[4].get("tone")   # 「—」在声明里是「数据源没给」，不能借用
    for lines in res["facts"]["参数分段"].values():
        for line in lines["各段"]:
            few = int(line.split("：", 1)[1].split(" 个商品", 1)[0]) < AN.MIN_SEGMENT
            assert ("机会指数 " in line) != few, line
    # 「异味」对到编出来的参数：不出现在归因表
    voc = next(s for s in doc["sections"] if s["key"] == "voc")
    assert all(r[0]["v"] != "异味" for r in voc["blocks"][0]["rows"])
    # 定义书 + 利润：(35+14)/7 = 7.0 元折美元；29.99 − 4.4985 − fba − 4.4985 − 5 − 2
    d = res["definition"]
    assert [s["param"] for s in d["specs"]] == ["capacity", "material"] and d["price"]["target"] == 29.99
    assert res["listing_handoff"]["asin"] and "1.2" in res["listing_handoff"]["description"]
    md = D.to_markdown(doc)
    assert "单件利润" in md and "净利" in md and "以下是推断" in md
    html, xlsx = D.to_html(doc), D.to_xlsx(doc)
    assert html.startswith("<!DOCTYPE html>") and xlsx[:2] == b"PK"


def test_deep_spec_estimate_and_validate():
    kind = jobs.KINDS["deep_spec"]
    assert kind.group == "deep" and kind.extra["module"] == "tools"
    p = kind.validate({"query": "electric kettle", "site": "us"})
    assert (p["sample"], p["review_top"], p["vision"], p["site"]) == (40, 10, True, "US")
    assert kind.estimate(p) == 1 + 10 + 40 + 50
    with pytest.raises(ValueError):
        kind.validate({"query": ""})
    with pytest.raises(ValueError):
        kind.validate({"query": "x", "sample": 500})
    assert kind.validate({"query": "x", "vision": "false"})["vision"] is False


def test_deep_spec_joins_only_distinct_matching_products(spec_offline, monkeypatch):
    """相同 ASIN 只查询一次，不把返回的另一个商品拼上原商品的标题和销量。"""
    call = SpecSession.call
    first = max(SP.products(CATEGORY), key=lambda r: r["units"] or 0)["asin"]

    async def mismatched(self, tool, args):
        data, err = await call(self, tool, args)
        if tool == "category_products":
            data = CATEGORY + CATEGORY
        elif tool == "product_content" and args["asin"] == first:
            data["asin"] = "B0WRONG001"
        return data, err

    monkeypatch.setattr(SpecSession, "call", mismatched)
    res, ctx, _ = _run({"query": "289753", "sample": 12, "review_top": 0, "vision": False})
    requested = [log["args"]["asin"] for log in SpecSession.log if log["tool"] == "product_content"]
    assert len(set(requested)) == len(requested) == 12
    sample = next(s for s in res["doc"]["sections"] if s["key"] == "sample")
    assert len(sample["blocks"][0]["rows"]) == 11 and ctx.steps["fetch"] == "partial"
    assert first not in json.dumps(sample) and "B0WRONG001" not in json.dumps(sample)
    assert res["listing_handoff"]["asin"] == requested[1]
    assert any("重复 ASIN" in x for x in res["warnings"])
    assert any("ASIN 不匹配" in x for x in res["warnings"])


def test_title_evidence_survives_report_rendering(spec_offline, monkeypatch):
    call = SpecSession.call

    async def without_capacity(self, tool, args):
        data, err = await call(self, tool, args)
        if tool == "category_products":
            data = [dict(r, title="Travel kettle, 450ml, 120V") for r in data]
        elif tool == "product_content":
            data = {"asin": args["asin"], "description": "Electric kettle"}
        return data, err

    async def no_model_value(task, schema, payload, **kw):
        if "rows" in schema:
            return {"data": {"rows": {}}}
        return await spec_structured(task, schema, payload, **kw)

    monkeypatch.setattr(SpecSession, "call", without_capacity)
    monkeypatch.setattr(ai, "structured", no_model_value)
    res, _, _ = _run({"query": "289753", "sample": 10, "review_top": 0, "vision": False})
    doc = res["doc"]
    row = next(s for s in doc["sections"] if s["key"] == "sample")["blocks"][0]["rows"][0]
    assert row[6] == {"v": "0.45L", "sub": "标题", "tip": "标题"}
    assert "0.45L（标题）" in D.to_markdown(doc)
    assert "0.45L" in D.to_html(doc)


def test_deep_spec_checks_ai_before_spending_points(spec_offline, monkeypatch):
    """AI 用不了（余额不足 / 额度用完）：直接失败，一个数据源调用都不发。"""
    async def broke(task, schema, payload, **kw):
        return {"data": None, "provider": None, "error": "HTTP 402: Insufficient Balance"}
    monkeypatch.setattr(ai, "structured", broke)
    with pytest.raises(RuntimeError, match="还没扣数据源的点"):
        _run({"query": "289753", "site": "US", "sample": 12})
    assert SpecSession.log == []
