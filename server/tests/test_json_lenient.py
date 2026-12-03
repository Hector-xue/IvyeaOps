"""模型写的 JSON：只修能安全修的毛病，修不好返回 None。"""
from __future__ import annotations

from app.core import json_lenient as J


def test_valid_json_is_untouched():
    assert J.loads('{"a": "x \\"q\\" y", "b": [1, 2]}') == {"a": 'x "q" y', "b": [1, 2]}


def test_ascii_quotes_inside_chinese_text():
    # 2026-12-03 广告审计实跑原样：一句「增长点就在"厚"这个属性上」让 520 行结构化结果整块丢掉
    raw = '{"title": "厚款词族", "reasoning": "增长点就在"厚"这个属性上，别混在宽词里", "n": 3}'
    assert J.loads(raw) == {"title": "厚款词族", "reasoning": '增长点就在"厚"这个属性上，别混在宽词里', "n": 3}


def test_quote_right_before_a_closer_still_closes_the_string():
    raw = '{\n  "a": "说的是"厚"",\n  "b": ["x", "y"]\n}'
    assert J.loads(raw) == {"a": '说的是"厚"', "b": ["x", "y"]}


def test_trailing_commas_and_raw_newlines():
    assert J.loads('{"a": [1, 2,], "b": "第一行\n第二行",}') == {"a": [1, 2], "b": "第一行\n第二行"}


def test_commas_inside_strings_are_not_touched():
    assert J.loads('{"a": "x, ]", "b": 1,}') == {"a": "x, ]", "b": 1}


def test_unfixable_returns_none():
    assert J.loads('{"a": 1') is None and J.loads("not json") is None and J.loads(None) is None
