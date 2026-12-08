"""报告 HTML 排版件：转义、着色、图表边界、时间。"""
from __future__ import annotations

from app.services.insight import html_kit as k


def test_text_is_escaped_everywhere():
    evil = '<script>alert(1)</script>"'
    page = k.page(evil, [k.section(evil, k.table([evil], [[evil]]), k.stats([(evil, evil, evil)]),
                                   k.bars([{"label": evil, "value": 1, "text": evil}]), k.note(evil),
                                   k.bullets([evil]), desc=evil)], kicker=evil, meta=evil, verdict=(evil, "bad"))
    assert "<script>" not in page and page.count("&lt;script&gt;") >= 8


def test_markdown_keeps_quotes_and_tasks_but_not_raw_html():
    out = k.md("> 引用 <b>粗</b>\n\n- [ ] 待办\n- [x] 完成\n\n| a |\n|---|\n| <img src=x onerror=1> |")
    assert "<blockquote>" in out and "&lt;b&gt;" in out
    assert "☐ 待办" in out and "☑ 完成" in out
    assert "<img" not in out and "<table>" in out
    assert k.md("") == ""


def test_cells_tone_numbers_and_nowrap():
    t = k.table(["#", "名称", "值"], [[10, "A", k.Cell("-3.2", "bad", strong=True)]], num_cols=(2,), nowrap_cols=(0,))
    assert '<td class="nw">10</td>' in t and '<td class="num bad strong">-3.2</td>' in t
    assert "没有数据" in k.table(["a"], [])


def test_columns_need_two_points_and_mark_peaks():
    assert "画不出走势" in k.columns([("2026-01", 5)])
    svg = k.columns([("2026-01", 0), ("2026-02", 10), ("2026-11", None), ("2026-12", 30)], highlight_months=[12])
    assert svg.count("<rect") == 3 and "#e8682c" in svg and "旺季" in svg     # None 不画，12 月是旺季
    assert 'text-anchor="start"' in svg and 'text-anchor="end"' in svg        # 首尾标签不被切


def test_zero_value_bar_and_stats_tone():
    b = k.bars([{"label": "零", "value": 0, "text": "0"}, {"label": "满", "value": 4, "text": "4"}])
    assert "width:0.0%" in b and "width:100.0%" in b
    assert 'class="stat bad"' in k.stats([("断货", 3, "", "bad")])


def test_fmt_time_is_beijing_regardless_of_server_tz():
    assert k.fmt_time("2026-12-02T11:06:40+00:00") == "2026-12-02 19:06（北京时间）"
    assert k.fmt_time("2026-12-02 08:00") == "2026-12-02 08:00"
    assert k.fmt_time("not a time") == "not a time" and k.fmt_time(None) == ""
