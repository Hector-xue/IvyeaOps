"""配对长表 v1。逐块验证，按单次任务在内存暂存，结束或中断后丢弃。"""
from __future__ import annotations

import json
import re

from . import sprite_fields as fields

WORDS = {"reverse", "mining"}
TABLES = WORDS | {"rivals", "category"}
PATH = re.compile(r"[1-9][0-9]{0,14}(?::[1-9][0-9]{0,14}){0,14}")
RANK_FIELDS = {"asin", "parent_asin", "parent_units_30d", "price", "rating", "review_count",
               "parent_revenue_30d", "category_rank", "path", "category_name", "bsr", "brand", "title"}
TERM_FIELDS = {"keyword", "search_volume", "organic", "ad", "kind", *fields.EXTRA["keyword"]}
LIMIT = {"reverse": 20000, "mining": 20000, "rivals": 300, "category": 2000}
# 单来源串行。跨进程或重启后无法确认先前分片，拒绝续传。
_pending = {}
_coverage = {}


def require(condition):
    if not condition:
        raise ValueError("配对长表的范围、字段或分片与本次任务不符")


def validate(row, kind):
    words = kind in WORDS
    require(isinstance(row, dict) and row.keys() <= (TERM_FIELDS if words else RANK_FIELDS))
    if words:
        require("search_volume" in row and fields.valid_text("word", row.get("keyword")) and len(row["keyword"]) <= 120)
        key = row["keyword"].strip().casefold()
        require(key)
    else:
        require(fields.valid_text("parent_asin", row.get("asin")) and "parent_units_30d" in row)
        key = row["asin"]
    for name, value in row.items():
        if name in {"organic", "ad"}:
            if value is not None:
                require(isinstance(value, dict) and set(value) == {"page", "pos", "of"}
                        and all(type(n) is int and 0 < n < 10**9 for n in value.values())
                        and value["pos"] <= value["of"])
        elif name == "path":
            require(isinstance(value, str) and PATH.fullmatch(value))
        elif name in {"keyword", "kind", "asin", "parent_asin", "brand", "title", "category_name"}:
            require((name == "kind" and value == "") or fields.valid_text(name, value))
        elif name == "search_volume" and value is None:
            continue
        else:
            require((type(value) is int or (name in fields.DECIMAL and type(value) is float))
                    and (-10**12 if name in fields.PERCENT else 0) <= value < 10**12
                    and (name != "rating" or value <= 5) and (name != "category_rank" or value > 0))
    return key


def table(task):
    return task["type"] == "member.sellersprite" and task["params"].get("kind") in TABLES


def receive(task, packet):
    require(table(task) and task["params"].get("_batch_run") and set(packet) == {"offset", "rows"})
    rows = packet["rows"]
    kind = task["params"]["kind"]
    require(type(packet["offset"]) is int and isinstance(rows, list) and 0 < len(rows) <= 100)
    require(len(json.dumps(rows, ensure_ascii=False).encode()) <= 160000)
    previous, seen = _pending.get(task["id"], ([], set()))
    scanned = _coverage.get(task["id"], (0, 0, 0))[0]
    require(packet["offset"] == len(previous) and len(previous) + len(rows) <= scanned)
    keys = {validate(row, kind) for row in rows}
    require(len(keys) == len(rows) and not keys.intersection(seen))
    previous.extend(rows)
    seen.update(keys)
    _pending[task["id"]] = previous, seen
    return len(previous)


def verify(task, result):
    params = task["params"]
    rows, seen = _pending.get(task["id"], ([], set()))
    require(rows and isinstance(result, dict) and params.get("_batch_run"))
    fixed = {"provider": "sellersprite", "revision": 1, "kind": params["kind"],
             "site": params["site"], "query": params["query"], "count": len(rows)}
    require(set(result) == set(fixed) | {"scanned", "available", "pages"}
            and all(result[k] == v for k, v in fixed.items())
            and all(type(result[k]) is int for k in ("count", "revision", "pages", "scanned", "available")))
    kind = params["kind"]
    require((result["scanned"], result["available"], result["pages"]) == _coverage.get(task["id"]))
    require(1 <= result["pages"] <= result["scanned"] <= LIMIT[kind]
            and len(rows) <= result["scanned"] <= result["available"] < 10**9)
    if kind in WORDS:
        require(len(rows) == result["scanned"] == result["available"]
                and any(row["search_volume"] is not None for row in rows))
        require(kind != "mining" or params["query"].casefold() in seen)
    else:
        limit = 3 if kind == "rivals" else 40
        require(result["pages"] <= limit and result["scanned"] <= result["pages"] * 100
                and (result["scanned"] == result["available"] or result["pages"] == limit
                     or result["scanned"] == LIMIT[kind]))
        if kind == "category":
            require(any(row.get("path") == params["query"] and row.get("category_rank") for row in rows))


def register(tid):
    _coverage[tid] = (0, None, 0)


def registered(tid):
    return tid in _coverage


def discard(tid):
    _coverage.pop(tid, None)
    return _pending.pop(tid, ([], set()))[0]


def progress(task, body):
    require(table(task) and task["params"].get("_batch_run") and set(body) == {"scanned", "available"})
    require(type(body["scanned"]) is int and type(body["available"]) is int
            and 0 < body["scanned"] <= LIMIT[task["params"]["kind"]]
            and body["scanned"] <= body["available"] < 10**9)
    kind = task["params"]["kind"]
    require(registered(task["id"]))
    offset, total, pages = _coverage[task["id"]]
    require(task["id"] not in _pending and total in (None, body["available"])
            and 0 < body["scanned"] - offset <= (1000 if kind in WORDS else 100))
    _coverage[task["id"]] = body["scanned"], body["available"], pages + 1
    return f"电脑已扫描 {body['scanned']} / {body['available']} 行，等待整表核对"
