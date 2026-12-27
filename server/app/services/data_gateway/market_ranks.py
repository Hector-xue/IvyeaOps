"""卖家精灵精准标题样本与小类榜，名次、份额和销售量均在同一组内计算。"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict

from app.core.errors import ServiceError


def _tokens(s):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", s).casefold())


def _contains(title, query):
    needle = " ".join(_tokens(query))
    text = " ".join(_tokens(title))
    return bool(needle) and (" " + needle + " " in " " + text + " " or
                             (not needle.isascii() and needle in text))


def _parents(rows):
    from app.services.selection.source_warehouse import products

    paths, ranks = defaultdict(set), defaultdict(set)
    by_asin = {}
    for row in rows:
        key = row.get("parent_asin") or (row["asin"] if row.get("variations") == 1 else None)
        if not key or row.get("parent_units_30d") is None:
            continue
        if row.get("path"):
            paths[key].add(row["path"])
        if row.get("category_rank"):
            ranks[key].add(row["category_rank"])
        by_asin[row["asin"]] = row
    for product in products(rows, "", ""):
        key = product["parent_asin"]
        source = by_asin[product["asin"]]
        out = {k: product[k] for k in ("asin", "parent_asin", "brand", "title", "units", "price",
                                         "rating", "reviews", "revenue")}
        if len(paths[key]) == 1 and source.get("path"):
            out.update(path=source["path"], category_name=source.get("category_name", ""))
            if len(ranks[key]) == 1:
                out["bsr"] = next(iter(ranks[key]))
        yield out


def _meta(batch):
    return {k: batch[k] for k in ("pages", "scanned", "available", "changing") if k in batch}


def precise(batch, query):
    rows = list(_parents([r for r in batch["items"] if _contains(r.get("title", ""), query)]))
    if not rows:
        raise ServiceError(409, "未能核对精准匹配的父体和销量，已保留上次记录")
    # 同一父体只投一票。以小类榜链接为证据，候选归属相近时不自动猜测。
    counts = Counter(r["path"] for r in rows if r.get("bsr"))
    choices = []
    for path, count in counts.most_common(12):
        names = Counter(r["category_name"] for r in rows if r.get("bsr") and r["path"] == path)
        choices.append({"path": path, "name": names.most_common(1)[0][0], "count": count})
    path = ""
    if choices:
        first = choices[0]
        second = choices[1]["count"] if len(choices) > 1 else 0
        terms = {t.rstrip("s") for t in _tokens(first["name"])}
        named = all(t.rstrip("s") in terms for t in _tokens(query))
        if first["count"] > second and (named or first["count"] >= max(3, 2 * second)):
            path = first["path"]
    return {**_meta(batch), "choices": choices, "path": path, "rows": rows}


def ranked(batch, path):
    # 不使用网页左侧的结果序号、大类 BSR、父体销量推算细类排名。
    rows = [r for r in _parents(batch["items"]) if r.get("path") == path and 1 <= r.get("bsr", 0) <= 100]
    if not rows:
        raise ServiceError(409, "未找到可核实的小类前 100 名，已保留上次记录")
    for r in rows:
        r["rank"] = r["bsr"]
    rows.sort(key=lambda r: (r["rank"], r["parent_asin"]))
    return {**_meta(batch), "rows": rows, "path": path,
            "positions": len({r["rank"] for r in rows})}


_ACCESSORY = re.compile(
    r"\b(?:mounts?|brackets?|straps?|holders?|cables?|power cords?|chargers?|"
    r"security box(?:es)?|battery packs?|solar panels?|cases?|covers?|adapters?|"
    r"(?:memory |sd )?card (?:readers?|viewers?)|mounting kits?)\b"
)


def _accessory(row):
    """同节点可能挂载配件。只认标题主体中的明确品名，不把随附的配件当成商品。"""
    category = unicodedata.normalize("NFKC", row.get("category_name", "")).casefold()
    if not category or _ACCESSORY.search(category) or re.search(r"\b(?:accessories|parts|kits)\b", category):
        return False
    title = unicodedata.normalize("NFKC", row["title"]).casefold()
    head = re.split(r"[,|+;]|\b(?:with|includes?|included|featuring|plus|bundle)\b", title, maxsplit=1)[0]
    noun = _ACCESSORY.search(head)
    if noun:
        # 产品名 + 配件名，或「配件 for 适配机型」。保留本身就是配件类目的商品。
        terms = {w.rstrip("s") for w in _tokens(category) if len(w) >= 3}
        prefix = {w.rstrip("s") for w in _tokens(head[:noun.start()])}
        if terms & prefix or re.search(r"\b(?:for|compatible)\b", head[noun.end():]):
            return True
        if re.search(r"\bcameras?\b", category) and re.search(r"\bcard (?:reader|viewer)s?\b", head):
            return True
    return bool(re.search(r"\bcameras?\b", category) and
                re.search(r"\|\s*universal (?:pan[- ]tilt |tree )?mount\b", title))


def split(batch, path, *, keyword=True):
    main, related = [], []
    for row in batch["rows"]:
        if not path or row.get("path") != path:
            related.append({**row, "reason": "其他类目" if row.get("path") else "归属待核实"})
        elif _accessory(row):
            related.append({**row, "reason": "标题疑似配件"})
        else:
            main.append({**row, "rank": len(main) + 1} if keyword else row)
    return main, related
