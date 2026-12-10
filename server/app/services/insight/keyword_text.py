"""关键词的文本小工具：归一、分词、复数粗归一、拼写近似、中心词、相关度。

纯函数、不碰数据源和 AI，keywords（分组打分）和以后别的报告都能直接用。
2026-12-09 从 keywords.py 拆出来（那个文件已经 800 多行，取词 / 打分 / 跑任务混在一起）。
"""
from __future__ import annotations

import re
from itertools import permutations
from typing import List, Set, Tuple

# 意图不符：买这类词的人不是来买新品的。命中就整词否定（词组否定）。
INTENT_NEGATIVE = {
    "free", "used", "refurbished", "second hand", "secondhand", "diy", "how to", "tutorial", "pattern", "patterns",
    "template", "repair", "replacement part", "replacement parts", "manual", "instructions", "coupon", "rental",
    "wholesale lot", "pdf", "svg", "printable", "kostenlos", "gebraucht", "anleitung", "gratuit", "occasion",
    "gratis", "usado", "usato", "中古", "無料",
}
# 「主词 + 这些词」通常是在找配件而不是本品（yoga mat towel / yoga mat bag / phone case cleaner）。
# 只认词组的**中心词**（最后一个成分）落在这里、且主词本身的中心词不是它的情况
ACCESSORY_HEADS = {
    "strap", "straps", "bag", "bags", "towel", "towels", "holder", "holders", "cleaner", "spray", "case", "cases",
    "cover", "covers", "rack", "racks", "hanger", "hangers", "carrier", "sling", "wipes", "wipe", "stand", "stands",
    "mount", "mounts", "charger", "cable", "cord", "refill", "refills", "filter", "filters", "battery", "batteries",
    "sticker", "stickers", "decal", "decals", "organizer", "storage", "pouch", "sleeve", "lid", "lids", "tray",
    "replacement", "parts", "accessories", "accessory", "kit", "insert", "inserts", "pad", "pads",
}
STOP = {
    "for", "with", "and", "the", "a", "an", "of", "in", "to", "on", "by", "at", "or", "from", "&", "+", "-",
    "für", "mit", "und", "der", "die", "das", "pour", "avec", "et", "le", "la", "les", "de", "des", "du",
    "per", "con", "e", "il", "di", "da", "y", "el", "para", "con", "en", "の", "用",
}
NOT_PLURAL = {"this", "plus", "less", "news", "lens", "gas", "bus", "yes", "glass", "series", "species", "chaos", "canvas", "atlas", "bias"}
TOKEN = re.compile(r"[^\W_]+", re.UNICODE)

def norm(kw: str) -> str:
    # 词首尾的标点去掉（数据源里有 "yoga mat'" 这种），词中间的 ' - & 保留（women's、non-slip）
    text = re.sub(r"\s+", " ", str(kw or "").strip().lower())
    return " ".join(w for w in (re.sub(r"^[^\w&]+|[^\w&]+$", "", t) for t in text.split(" ")) if w)


def stem(t: str) -> str:
    # 英文复数粗归一：mats → mat、boxes → box；3 个字母以下不动（yes、bus），几个常见非复数词例外
    if len(t) >= 4 and t.isascii() and t not in NOT_PLURAL:
        if t.endswith("ies"):
            return t[:-3] + "y"
        if t.endswith(("ses", "xes", "zes", "ches", "shes")):
            return t[:-2]
        if t.endswith("s") and not t.endswith("ss"):
            return t[:-1]
    return t


def tokens(text: str) -> List[str]:
    return [stem(t) for t in TOKEN.findall(norm(text)) if t not in STOP]


def has_phrase(kw_norm: str, phrase: str) -> bool:
    return re.search(r"(?<![^\W_])" + re.escape(phrase) + r"(?![^\W_])", kw_norm) is not None


def near(t: str, c: str) -> bool:
    """t 是不是 c 的一字之差（拼错 / 多一个字母：matt≈mat、yogo≈yoga）。短词（<3）不做模糊。"""
    if t == c:
        return True
    if min(len(t), len(c)) < 3 or abs(len(t) - len(c)) > 1:
        return False
    if len(t) == len(c):
        diff = [i for i in range(len(t)) if t[i] != c[i]]
        # 一个字母不同（长度≥4 才算，免得 mat≈map）或相邻两个字母对调
        return (len(diff) == 1 and len(t) >= 4) or (
            len(diff) == 2 and diff[1] == diff[0] + 1 and t[diff[0]] == c[diff[1]] and t[diff[1]] == c[diff[0]])
    a, b = (t, c) if len(t) > len(c) else (c, t)
    return any(a[:i] + a[i + 1:] == b for i in range(len(a)))


def alien_script(kw: str, core: Set[str]) -> bool:
    """主词是拉丁字母、这个词却是别的文字（美国站里冒出来的「瑜伽垫」）：判断不了相关性，既不投也不否。"""
    return all(c.isascii() for c in core) and any(ord(ch) > 0x2E7F for ch in kw)


PREP = {"for", "with", "of", "in", "on", "to", "by", "from", "für", "mit", "pour", "avec", "de", "para", "con", "per"}


def head_noun(kw: str) -> str:
    """主词的中心词：英文名词短语的最后一个成分，介词前截断（led desk lamp → lamp；phone case for iphone → case）。"""
    words = norm(kw).split()
    for i, w in enumerate(words):
        if w in PREP and i > 0:
            words = words[:i]
            break
    words = [w for w in words if w not in STOP]
    return stem(words[-1]) if words else ""


def is_junk(kw: str) -> bool:
    """数据源偶尔给出的垃圾词：纯数字、一个字母、没有任何字母的符号串。"""
    letters = sum(ch.isalpha() for ch in kw)
    return letters < 2


def joined_forms(core: Set[str]) -> Set[str]:
    """主词各成分连写的所有排列（集合丢了顺序；成分 ≤3 个才排，多了不做）。单成分不算连写。"""
    if not 2 <= len(core) <= 3:
        return set()
    return {"".join(x) for x in permutations(sorted(core))}


def relevance(kw: str, core: Set[str], context: Set[str]) -> Tuple[float, float]:
    """(相关度 0~1, 主词成分覆盖率)。相关度 = 0.7 × 主词成分覆盖 + 0.3 × 其余成分在产品语境里的比例。

    「覆盖」容忍一字之差（matt≈mat）和连写（yogamat = yoga mat）：买家常这么搜，不能当成无关词去否定。"""
    toks = set(tokens(kw))
    if not toks or not core:
        return 0.0, 0.0
    glued_forms = joined_forms(core)
    glued = {t for t in toks if any(j in t for j in glued_forms)}          # yogamat / yogamats
    hit = set(core) if glued else {c for c in core if any(near(t, c) for t in toks)}
    cov = len(hit) / len(core)
    rest = {t for t in toks - glued if not any(near(t, c) for c in core)}
    ctx = (len(rest & context) / len(rest)) if rest else 1.0
    return round(0.7 * cov + 0.3 * ctx, 3), round(cov, 3)
