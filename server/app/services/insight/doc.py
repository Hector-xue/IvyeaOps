"""报告的「文档结构」和三种文件渲染。

每份分析报告（市场调研、打法推荐、深度分析）由程序算好之后，存成一份与展示无关的结构：

    doc = {
      "title", "kicker", "verdict": {"label", "tone"} | None, "verdict_text", "score", "score_tone", "meta",
      "sections": [{"title", "n", "desc", "blocks": [块, …]}, …],
    }

块（"t" 区分类型）：
    stats    {"items": [{"label", "value", "hint", "tone"}], "cols"}
    table    {"title", "muted", "head": [...], "rows": [[格, …]], "num": [列号], "nowrap": [列号], "sheet"}
             格 = 文本 / 数字 / None，或 {"v": 显示文本, "n": 原始数字, "tone", "strong", "href", "sub",
                                          "bar": 0–1 条长（页面 / HTML 画在数字下）, "tip": 悬停说明}
             "hide": [列号] 只在页面 / HTML 收起的明细列 —— Excel 和 Markdown 照样有（可筛、可再算）
    bars     {"title", "muted", "rows": [{"label", "value", "text", "sub", "tone", "on"}], "max"}
    columns  {"title", "muted", "points": [[标签, 值], …], "unit", "highlight": [月份]}
    note     {"text", "tone"}
    md       {"text"}                         AI 写的 Markdown
    list     {"items": [文本, …]}
    two      {"left": [块…], "right": [块…]}

页面（前端 InsightReport 组件）、HTML、Markdown、Excel 都从这一份结构渲染，四处的数字天然一致。
这里只排版，不做业务判断。
"""
from __future__ import annotations

import io
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence

TONES = ("good", "warn", "bad", "info", "brand", "muted")


# ── 构造 ─────────────────────────────────────────────────────────────────────

def cell(v: Any, n: Optional[float] = None, *, tone: Optional[str] = None, strong: bool = False,
         href: Optional[str] = None, sub: Optional[str] = None, bar: Optional[float] = None,
         tip: Optional[str] = None) -> Dict[str, Any]:
    """一个带格式的表格格子。v 是显示文本，n 是写进 Excel 的原始数（可再算）。
    bar：0–1 的条长，页面 / HTML 在数字下画一根细条（同列比大小一眼看出）；tip：悬停说明（手机上看不到，别放关键信息）。"""
    out: Dict[str, Any] = {"v": "—" if v is None or v == "" else str(v)}
    if n is not None:
        out["n"] = n
    if tone in TONES:
        out["tone"] = tone
    if strong:
        out["strong"] = True
    if href and str(href).startswith(("http://", "https://")):
        out["href"] = str(href)
    if sub:
        out["sub"] = str(sub)
    if bar is not None:
        out["bar"] = round(max(0.0, min(1.0, float(bar))), 3)
    if tip:
        out["tip"] = str(tip)
    return out


def stat(label: str, value: Any, hint: str = "", tone: Optional[str] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"label": label, "value": "—" if value is None or value == "" else str(value)}
    if hint:
        out["hint"] = hint
    if tone in TONES:
        out["tone"] = tone
    return out


def stats(items: Sequence[Dict[str, Any]], cols: int = 4) -> Dict[str, Any]:
    return {"t": "stats", "items": list(items), "cols": cols}


def table(head: Sequence[str], rows: Sequence[Sequence[Any]], *, title: str = "", muted: str = "",
          num: Sequence[int] = (), nowrap: Sequence[int] = (), sheet: str = "", empty: str = "",
          hide: Sequence[int] = ()) -> Dict[str, Any]:
    """hide：只在页面 / HTML 收起的明细列（主表放不下、又要留给 Excel 筛选的数）。"""
    out: Dict[str, Any] = {"t": "table", "head": list(head), "rows": [list(r) for r in rows],
                           "num": list(num), "nowrap": list(nowrap)}
    if hide:
        out["hide"] = sorted({int(i) for i in hide})
    for key, value in (("title", title), ("muted", muted), ("sheet", sheet), ("empty", empty)):
        if value:
            out[key] = value
    return out


def bars(rows: Sequence[Dict[str, Any]], *, title: str = "", muted: str = "", max_value: Optional[float] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"t": "bars", "rows": list(rows)}
    if title:
        out["title"] = title
    if muted:
        out["muted"] = muted
    if max_value:
        out["max"] = max_value
    return out


def columns(points: Sequence[Sequence[Any]], *, title: str = "", muted: str = "", unit: str = "",
            highlight: Sequence[int] = (), line: bool = False) -> Dict[str, Any]:
    """按时间的一串数。默认画柱（每期各是各的一份：销量、搜索量）；line=True 画线（价格、排名这类水平值）。"""
    out: Dict[str, Any] = {"t": "columns", "points": [[str(p[0]), p[1]] for p in points if p[1] is not None],
                           "unit": unit, "highlight": [int(m) for m in highlight]}
    if line:
        out["line"] = True
    if title:
        out["title"] = title
    if muted:
        out["muted"] = muted
    return out


def note(text: str, tone: Optional[str] = None) -> Dict[str, Any]:
    return {"t": "note", "text": text, **({"tone": tone} if tone in TONES else {})}


def md(text: str) -> Dict[str, Any]:
    return {"t": "md", "text": text}


def items(values: Iterable[str]) -> Dict[str, Any]:
    return {"t": "list", "items": [str(v) for v in values if v]}


def two(left: Sequence[Dict[str, Any]], right: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    return {"t": "two", "left": list(left), "right": list(right)}


def section(title: str, blocks: Sequence[Optional[Dict[str, Any]]], *, n: str = "", desc: str = "",
            key: str = "") -> Dict[str, Any]:
    out: Dict[str, Any] = {"title": title, "blocks": [b for b in blocks if b]}
    if n:
        out["n"] = n
    if desc:
        out["desc"] = desc
    if key:
        out["key"] = key
    return out


# ── 读格子 ───────────────────────────────────────────────────────────────────

def _cv(c: Any) -> str:
    if isinstance(c, dict):
        return str(c.get("v", ""))
    if c is None or c == "":
        return "—"
    return str(c)


def _cn(c: Any) -> Any:
    """写进 Excel 的值：有原始数用原始数，否则显示文本。"""
    if isinstance(c, dict):
        return c["n"] if c.get("n") is not None else c.get("v", "")
    if c is None:
        return ""
    return c


# ── Markdown ─────────────────────────────────────────────────────────────────

def _md_cell(c: Any) -> str:
    text = _cv(c)
    if isinstance(c, dict) and c.get("sub"):
        text += f"（{c['sub']}）"
    return text.replace("|", "/").replace("\n", " ")


def _md_block(b: Dict[str, Any], out: List[str]) -> None:
    t = b.get("t")
    if b.get("title") and t in ("table", "bars", "columns"):
        out += [f"**{b['title']}**" + (f"　{b['muted']}" if b.get("muted") else ""), ""]
    if t == "stats":
        out += ["| 指标 | 数值 | 说明 |", "|---|---:|---|"]
        out += [f"| {s['label']} | {s['value']} | {s.get('hint', '')} |" for s in b["items"]]
        out.append("")
    elif t == "table":
        if not b["rows"]:
            out += [f"_{b.get('empty') or '没有数据'}_", ""]
            return
        nums = set(b.get("num") or [])
        out.append("| " + " | ".join(b["head"]) + " |")
        out.append("|" + "".join("---:|" if i in nums else "---|" for i in range(len(b["head"]))))
        out += ["| " + " | ".join(_md_cell(c) for c in row) + " |" for row in b["rows"]]
        out.append("")
    elif t == "bars":
        out += [f"- {r['label']}：{r.get('text', '')}" + (f"（{r['sub']}）" if r.get("sub") else "")
                + ("　← 主攻" if r.get("on") else "") for r in b["rows"]]
        out.append("")
    elif t == "columns":
        pts = b["points"]
        out += ["，".join(f"{p[0]} {p[1]:,.0f}{b.get('unit', '')}" if isinstance(p[1], (int, float)) else f"{p[0]} {p[1]}"
                         for p in pts), ""]
    elif t == "note":
        out += ["> " + re.sub(r"</?b>", "**", str(b["text"])).replace("\n", "\n> "), ""]
    elif t == "md":
        out += [b["text"].strip(), ""]
    elif t == "list":
        out += [f"- {x}" for x in b["items"]] + [""]
    elif t == "two":
        for sub in list(b.get("left") or []) + list(b.get("right") or []):
            _md_block(sub, out)


def to_markdown(doc: Dict[str, Any]) -> str:
    out: List[str] = [f"# {doc['title']}", ""]
    if doc.get("kicker"):
        out += [doc["kicker"], ""]
    head = []
    if doc.get("verdict"):
        head.append(f"**结论：{doc['verdict']['label']}**" + (f" · {doc['verdict_text']}" if doc.get("verdict_text") else ""))
    if doc.get("score") is not None:
        head.append(f"总分 {doc['score']}")
    if head:
        out += [" · ".join(head), ""]
    if doc.get("meta"):
        out += [doc["meta"], ""]
    for s in doc["sections"]:
        out += [f"## {s.get('n', '')} {s['title']}".replace("##  ", "## "), ""]
        if s.get("desc"):
            out += [s["desc"], ""]
        for b in s["blocks"]:
            _md_block(b, out)
    return "\n".join(out).rstrip() + "\n"


# ── HTML ─────────────────────────────────────────────────────────────────────

def _html_cell(k: Any, c: Any) -> Any:
    if not isinstance(c, dict):
        return c
    inner = k.esc(c.get("v"))
    if c.get("href"):
        inner = f'<a href="{k.esc(c["href"])}" target="_blank" rel="noreferrer">{inner}</a>'
    if c.get("sub"):
        inner += f'<br><span class="muted small">{k.esc(c["sub"])}</span>'
    if c.get("bar") is not None:
        inner += f'<span class="cbar"><i style="width:{float(c["bar"]) * 100:.1f}%"></i></span>'
    if c.get("tip"):
        inner = f'<span title="{k.esc(c["tip"])}">{inner}</span>'
    return k.Cell(k.raw(inner), c.get("tone"), strong=bool(c.get("strong")))


def _visible(b: Dict[str, Any]) -> Dict[str, Any]:
    """页面 / HTML 看的那一份表：去掉 hide 列，num / nowrap 的列号跟着挪。"""
    hide = set(b.get("hide") or ())
    if not hide:
        return b
    keep = [i for i in range(len(b["head"])) if i not in hide]
    pos = {old: new for new, old in enumerate(keep)}
    return {**b, "head": [b["head"][i] for i in keep],
            "rows": [[row[i] for i in keep if i < len(row)] for row in b["rows"]],
            "num": [pos[i] for i in b.get("num") or () if i in pos],
            "nowrap": [pos[i] for i in b.get("nowrap") or () if i in pos], "hide": []}


def _html_block(k: Any, b: Dict[str, Any]) -> str:
    t = b.get("t")
    if t == "stats":
        return k.stats([(s["label"], s["value"], s.get("hint", ""), s.get("tone")) for s in b["items"]],
                       cols=int(b.get("cols") or 4))
    if t == "table":
        b = _visible(b)
        body = k.table(b["head"], [[_html_cell(k, c) for c in row] for row in b["rows"]],
                       num_cols=b.get("num") or (), nowrap_cols=b.get("nowrap") or (),
                       empty=b.get("empty") or "没有数据")
    elif t == "bars":
        body = k.bars(b["rows"], max_value=b.get("max"))
    elif t == "columns":
        body = k.columns(b["points"], unit=b.get("unit", ""), highlight_months=b.get("highlight") or ())
    elif t == "note":
        text = k.raw(re.sub(r"&lt;(/?)b&gt;", r"<\1b>", k.esc(b["text"])))   # 只放行 <b>
        return k.note(text, b.get("tone"))
    elif t == "md":
        return k.md(b["text"])
    elif t == "list":
        return k.bullets(b["items"])
    elif t == "two":
        left = "".join(_html_block(k, x) for x in b.get("left") or [])
        right = "".join(_html_block(k, x) for x in b.get("right") or [])
        return k.two(f'<div class="blk">{left}</div>', f'<div class="blk">{right}</div>')
    else:
        return ""
    if b.get("title"):
        return k.block(b["title"], body, muted=b.get("muted", ""))
    return f'<div class="blk">{body}</div>'


def to_html(doc: Dict[str, Any]) -> str:
    from app.services.insight import html_kit as k

    body = [k.section(s["title"], *[_html_block(k, b) for b in s["blocks"]], n=s.get("n", ""), desc=s.get("desc", ""))
            for s in doc["sections"]]
    verdict = doc.get("verdict")
    return k.page(doc["title"], body, kicker=doc.get("kicker", ""),
                  verdict=(verdict["label"], verdict.get("tone")) if verdict else None,
                  verdict_text=doc.get("verdict_text", ""), score=doc.get("score"),
                  score_tone=doc.get("score_tone"), meta=doc.get("meta", ""))


# ── Excel ────────────────────────────────────────────────────────────────────

def _walk_tables(blocks: Sequence[Dict[str, Any]]) -> Iterable[Dict[str, Any]]:
    for b in blocks:
        if b.get("t") == "two":
            yield from _walk_tables(list(b.get("left") or []) + list(b.get("right") or []))
        elif b.get("t") in ("table", "bars", "columns", "stats"):
            yield b


def to_xlsx(doc: Dict[str, Any]) -> bytes:
    """第一张表是所有指标格的汇总；之后每个表格 / 条形 / 走势一张表，数字是原始值，能再算。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    bold = Font(bold=True)
    used: Dict[str, int] = {}

    def sheet(name: str, head: List[str], rows: List[List[Any]], first: bool = False) -> None:
        base = re.sub(r"[\[\]\*\?/\\:]", " ", name).strip()[:28] or "表"
        used[base] = used.get(base, 0) + 1
        title = base if used[base] == 1 else f"{base[:25]}_{used[base]}"
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append(head)
        for c in ws[1]:
            c.font = bold
        for r in rows:
            ws.append([("" if v is None else v) for v in r])
        for col in ws.columns:
            width = max(len(str(c.value or "")) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(60, max(8, width * 1.3))

    overview: List[List[Any]] = []
    for s in doc["sections"]:
        for b in _walk_tables(s["blocks"]):
            if b["t"] == "stats":
                overview += [[s["title"], x["label"], x["value"], x.get("hint", "")] for x in b["items"]]
    sheet("概览", ["板块", "指标", "数值", "说明"],
          [["报告", doc["title"], (doc.get("verdict") or {}).get("label", ""), doc.get("meta", "")]] + overview, first=True)
    for s in doc["sections"]:
        for b in _walk_tables(s["blocks"]):
            name = b.get("sheet") or b.get("title") or s["title"]
            if b["t"] == "table" and b["rows"]:
                sheet(name, list(b["head"]), [[_cn(c) for c in row] for row in b["rows"]])
            elif b["t"] == "bars" and b["rows"]:
                sheet(name, ["项目", "数值", "显示", "说明"],
                      [[r.get("label"), r.get("value"), r.get("text"), r.get("sub", "")] for r in b["rows"]])
            elif b["t"] == "columns" and b["points"]:
                sheet(name, ["时间", "数值"], [list(p) for p in b["points"]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
