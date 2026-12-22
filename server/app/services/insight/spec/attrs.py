"""商品原文的结构化读取（纯函数，可单测）：Sorftime ``product_content`` → 统一的商品记录；属性值 → 数值 + 单位。

``product_content`` 的真实形状（2026-12-17 实调 B0C5Z8VCHX，Electric Kettles）::

    {"asin": "...", "main_image": [url, …], "description": "五点<br>五点…",
     "property": ["Brand", "Chefman", "Capacity", "1.8 liters", …],          # 详情页顶部的属性块，键值交替
     "product_info": ["Item Weight", "2.3 pounds", "Wattage", "1500 watts", …],  # 「商品信息」表，键值交替
     "feature": {}, "a_plus_images": [...]}

两张表可能重复同一个键（Capacity 两边都有），以 ``property`` 为准。

单位换算只做常见的几族（容量、功率、重量、长度、电压、时间、件数）：换得出来的程序直接算，模型给的数只用来补
程序换不出来的那些。这样「1.8 liters」不会被模型抄成 1.8 加仑。
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

#: 单位族：标准单位 → 别名 → 换算到标准单位的系数
UNIT_FAMILIES: Dict[str, Dict[str, Any]] = {
    "L": {"family": "volume", "aliases": {
        "l": 1.0, "liter": 1.0, "liters": 1.0, "litre": 1.0, "litres": 1.0, "ltr": 1.0,
        "ml": 0.001, "milliliter": 0.001, "milliliters": 0.001, "millilitre": 0.001, "millilitres": 0.001,
        "fl oz": 0.0295735, "fluid ounces": 0.0295735, "fluid ounce": 0.0295735, "floz": 0.0295735,
        "oz": 0.0295735, "ounces": 0.0295735, "ounce": 0.0295735,
        "qt": 0.946353, "quart": 0.946353, "quarts": 0.946353,
        "gal": 3.78541, "gallon": 3.78541, "gallons": 3.78541, "cup": 0.236588, "cups": 0.236588}},
    "W": {"family": "power", "aliases": {"w": 1.0, "watt": 1.0, "watts": 1.0, "kw": 1000.0, "kilowatt": 1000.0,
                                         "kilowatts": 1000.0}},
    "V": {"family": "voltage", "aliases": {"v": 1.0, "volt": 1.0, "volts": 1.0}},
    "kg": {"family": "weight", "aliases": {
        "kg": 1.0, "kilogram": 1.0, "kilograms": 1.0, "g": 0.001, "gram": 0.001, "grams": 0.001,
        "lb": 0.453592, "lbs": 0.453592, "pound": 0.453592, "pounds": 0.453592,
        "oz": 0.0283495, "ounce": 0.0283495, "ounces": 0.0283495}},
    "cm": {"family": "length", "aliases": {
        "cm": 1.0, "centimeter": 1.0, "centimeters": 1.0, "mm": 0.1, "millimeter": 0.1, "millimeters": 0.1,
        "m": 100.0, "meter": 100.0, "meters": 100.0, "in": 2.54, "inch": 2.54, "inches": 2.54, '"': 2.54, "”": 2.54, "″": 2.54,
        "ft": 30.48, "feet": 30.48, "foot": 30.48}},
    "h": {"family": "time", "aliases": {"h": 1.0, "hr": 1.0, "hrs": 1.0, "hour": 1.0, "hours": 1.0,
                                        "min": 1 / 60, "mins": 1 / 60, "minute": 1 / 60, "minutes": 1 / 60}},
    "mAh": {"family": "battery", "aliases": {"mah": 1.0, "ah": 1000.0}},
    "个": {"family": "count", "aliases": {"count": 1.0, "pcs": 1.0, "pieces": 1.0, "piece": 1.0, "pack": 1.0,
                                         "个": 1.0, "件": 1.0}},
}

#: 这些属性键与选品无关（品牌、编号、条码），不交给模型当参数候选
NOISE_KEYS = frozenset(k.lower() for k in (
    "Brand", "Brand Name", "Manufacturer", "Model Name", "Model Number", "Part Number", "UPC", "EAN",
    "Global Trade Identification Number", "ASIN", "Customer Reviews", "Best Sellers Rank", "Date First Available",
    "Item model number", "Country of Origin", "Is Discontinued By Manufacturer", "Product Care Instructions",
    "Included Components", "Batteries Included?", "Batteries Required?",
))

_NUM = re.compile(r"(\d+(?:[.,]\d+)?)")


def _pairs(flat: Any) -> List[Tuple[str, str]]:
    """["k1","v1","k2","v2",…] → [(k1, v1), …]；字典也收。

    Sorftime 实际给的是 **JSON 字符串**（'["Brand","Chefman",…]'），先解开。"""
    if isinstance(flat, str):
        try:
            flat = json.loads(flat)
        except ValueError:
            return []
    if isinstance(flat, dict):
        return [(str(k).strip(), str(v).strip()) for k, v in flat.items() if str(k).strip()]
    if not isinstance(flat, (list, tuple)):
        return []
    out = []
    for i in range(0, len(flat) - 1, 2):
        k, v = str(flat[i] or "").strip(), str(flat[i + 1] or "").strip()
        if k and v:
            out.append((k, v))
    return out


def bullets_of(description: Any) -> List[str]:
    """product_content.description：五点原文，``<br>`` 分隔，可能带别的 HTML 标签。"""
    raw = str(description or "")
    parts = re.split(r"<br\s*/?>", raw, flags=re.I)
    out = []
    for p in parts:
        t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", p))).strip()
        if t and t not in out:
            out.append(t)
    return out[:8]


def record(content: Any, base: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """product_content（+ 类目 Top100 里那一行）→ 统一记录。

    返回 {asin, title, bullets, attrs: {键: 值}, images: [url…]} 再并上 base（价格、月销、评分、上架日期等）。"""
    c = content if isinstance(content, dict) else {}
    attrs: Dict[str, str] = {}
    for k, v in _pairs(c.get("property")) + _pairs(c.get("product_info")) + _pairs(c.get("feature")):
        if k.lower() in NOISE_KEYS or k in attrs:
            continue
        attrs[k] = v[:200]
    images = [str(u) for u in (c.get("main_image") or []) if isinstance(u, str) and u.startswith("http")]
    out = dict(base or {})
    out.update({
        "asin": str(c.get("asin") or out.get("asin") or "").strip().upper(),
        "title": out.get("title") or "",
        "bullets": bullets_of(c.get("description")),
        "attrs": attrs,
        "images": images[:7] or ([out["image"]] if out.get("image") else []),
    })
    return out


def key_frequency(records: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """属性键在多少个商品里出现、举两个值（给模型定参数口径用）。按出现次数排。"""
    count: Counter = Counter()
    samples: Dict[str, List[str]] = {}
    for r in records:
        for k, v in (r.get("attrs") or {}).items():
            count[k] += 1
            vals = samples.setdefault(k, [])
            if len(vals) < 3 and v not in vals:
                vals.append(v[:60])
    return [{"key": k, "products": n, "examples": samples[k]} for k, n in count.most_common()]


def unit_family(unit: str) -> Optional[str]:
    """标准单位 → 族名；不认识返回 None。"""
    spec = UNIT_FAMILIES.get(unit)
    return spec["family"] if spec else None


def parse_quantity(value: Any, unit: str) -> Optional[float]:
    """属性值换算成 unit（标准单位）。读不出、单位不在这一族返回 None —— 不猜。

    「8.75”L x 6.24”W x 9.45”H」这种多数字的只在 unit 是长度时取第一个；其余多数字的（「120-240V」）取第一个。"""
    spec = UNIT_FAMILIES.get(unit)
    if not spec or value is None:
        return None
    s = _decimal(str(value).strip().lower())
    m = _NUM.search(s)
    if not m:
        return None
    try:
        n = float(m.group(1))
    except ValueError:
        return None
    rest = s[m.end():].strip()
    # 单位就紧跟在数字后面：最长别名优先（fl oz 先于 oz）
    for alias in sorted(spec["aliases"], key=len, reverse=True):
        # 字母单位要整词匹配（「8 lbs」不能当 l）；符号单位（″ ” "）后面紧跟 L/W/H 是常态，不查边界
        if not rest.startswith(alias):
            continue
        if not alias[-1].isalpha() or len(rest) == len(alias) or not rest[len(alias)].isalpha():
            return round(n * spec["aliases"][alias], 4)
    return None


_AXES = {"L": ("length", "depth", "长", "深"), "W": ("width", "宽"), "H": ("height", "tall", "高")}
# 只消费实际长度单位。任意字母会把 4"H 的 H 吃掉，非贪婪匹配又会把 inch 拆成 inc 和 H。
_LENGTH_UNITS = "|".join(map(re.escape, sorted(UNIT_FAMILIES["cm"]["aliases"], key=len, reverse=True)))
_DIM_PART = re.compile(rf"\s*(\d+(?:\.\d+)?)\s*({_LENGTH_UNITS})?\s*([lwhd])?\s*")
_DIM_ORDER = re.compile(r"\b[lwhd](?:\s*[x×*]\s*[lwhd]){1,2}\b", re.I)


def axis_of(*names: str) -> Optional[str]:
    """参数是长 / 宽 / 高里的哪一个（看参数 key 和中文名）；都不是返回 None。"""
    text = " ".join(n.lower() for n in names if n)
    for axis, words in _AXES.items():
        if any(w in text for w in words):
            return axis
    return None


def parse_dimension(value: Any, attr_key: str, axis: str, unit: str = "cm") -> Optional[float]:
    """「8.75”L x 6.24”W x 9.45”H」「7.1 x 5 x 3 inches」→ 取 axis（L / W / H）那一维，换成 unit。

    分量自带 L/W/H 字母就按字母取；不带就按属性键里写的顺序（「Item Dimensions L x W x H」），
    键里也没写就按亚马逊惯例 长 × 宽 × 高。读不出返回 None（交给模型，不猜）。"""
    text = _decimal(str(value or "").strip().lower())
    parts = re.split(r"\s*[x×*]\s*", text)
    if len(parts) not in (2, 3) or unit_family(unit) != "length":
        return None
    parsed = []
    for part in parts:
        m = _DIM_PART.fullmatch(part)
        if not m:
            return None
        parsed.append((m.group(1), m.group(2), (m.group(3) or "").upper().replace("D", "L")))
    labels = [a for _, _, a in parsed]
    known = [a for a in labels if a]
    if len(known) != len(set(known)):
        return None
    if axis in known:
        index = labels.index(axis)
    else:
        named = _DIM_ORDER.search(attr_key or "")
        order = (re.findall("[LWH]", named.group().upper().replace("D", "L"))
                 if named else list("LWH"[:len(parts)]))
        if (len(set(order)) != len(parts) or len(order) != len(parts) or axis not in order
                or any(given and given != inferred for given, inferred in zip(labels, order))):
            return None
        index = order.index(axis)
    num_, u, _ = parsed[index]
    if not u:
        # 只有换算比例唯一时，才把相邻分量的单位视为整组共用。
        units = {v for _, v, _ in parsed if v}
        if len({UNIT_FAMILIES[unit]["aliases"][v] for v in units}) != 1:
            return None
        u = next(iter(units))
    return parse_quantity(f"{num_} {u}", unit)


def _decimal(s: str) -> str:
    """千分位逗号去掉（1,500 → 1500），剩下的逗号当小数点（欧洲站 1,8 l → 1.8）。"""
    s = re.sub(r"(?<!\d)([1-9]\d*),(\d{3})(?!\d)", r"\1\2", s)
    return re.sub(r"(?<=\d),(?=\d)", ".", s)


def first_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = _NUM.search(_decimal(str(value or "")))
    try:
        return float(m.group(1)) if m else None
    except ValueError:
        return None


def pick_attr(attrs: Dict[str, str], wanted: Iterable[str]) -> Optional[str]:
    """按参数登记的来源键（不分大小写）从属性表里取值。"""
    got = pick_attr_item(attrs, wanted)
    return got[1] if got else None


def pick_attr_item(attrs: Dict[str, str], wanted: Iterable[str]) -> Optional[tuple]:
    """同 pick_attr，但连属性键原文一起给（尺寸要看键名里的 L x W x H 顺序）。"""
    low = {k.lower(): (k, v) for k, v in (attrs or {}).items()}
    for w in wanted:
        hit = low.get(str(w).strip().lower())
        if hit and hit[1]:
            return hit
    return None


def is_multi(value: Any) -> bool:
    """「8.75 x 6.24 x 9.45」这种多维的值：不能取第一个数当某一维。"""
    return bool(re.search(r"\d[^\d×*x]*[x×*]\s*\d", str(value or "").lower()))


_TITLE_QUANTITY = {
    unit: re.compile(r"\d+(?:\.\d+)?\s*("
                     + "|".join(map(re.escape, sorted(UNIT_FAMILIES[unit]["aliases"], key=len, reverse=True)))
                     + r")(?!\w)")
    for unit in ("L", "W")
}


def title_quantity(title: str, unit: str) -> Optional[float]:
    """仅补读标题中单一、明确的升/毫升或瓦/千瓦。范围、型号、兼容配件与多规格不作依据。"""
    if not isinstance(title, str) or not title or len(title) > 500 or unit not in _TITLE_QUANTITY:
        return None
    text = _decimal(title.lower())
    if (is_multi(text) or re.search(r"\b(?:fits?|compatible|replacement|spare|accessor(?:y|ies))\b", text)
            or re.search(r"\d\s*(?:[-–—~/+]|to)\s*\d", text)):
        return None
    matches = list(_TITLE_QUANTITY[unit].finditer(text))
    if len(matches) != 1 or re.search(r"[\w./+~–—-]$", text[:matches[0].start()]):
        return None
    match = matches[0]
    if unit == "L" and UNIT_FAMILIES["L"]["aliases"][match.group(1)] not in (1.0, 0.001):
        return None
    return parse_quantity(match.group(), unit)
