"""报告的离线 HTML：一个文件、不连外网、浏览器直接打开就是和页面上同一份报告。

选品、市场调研、打法推荐、深度分析的「下载 HTML」都用这里拼。只放排版件：
页头（结论 + 总分）、区块、指标格、表格、横条、按月柱图、提示条、标签、Markdown 段落。
数字由调用方算好、格式化好再传进来；这里不做任何业务判断。

样式和产品浅色主题一致（常春藤绿、发丝线、留白撑层次），支持打印（分页不切断区块）和手机阅读。
"""
from __future__ import annotations

import html
import re
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple, Union

TONES = ("good", "warn", "bad", "info", "brand", "muted")

_CSS = """
*,*::before,*::after{box-sizing:border-box}
:root{--ink:#141414;--ink2:#3a3d41;--ink3:#61666d;--line:#eceef1;--line2:#dfe2e6;--bg:#f6f7f8;
 --brand:#188042;--fill:#12a150;--good:#00873c;--good-bg:#eaf6ef;--warn:#a15c00;--warn-bg:#fdf6ea;
 --bad:#c2362c;--bad-bg:#fdf1f0;--info:#2d6a7f;--info-bg:#edf4f6;--peak:#e8682c;--track:#eef0f2}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.65 Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",
 "PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
.wrap{max-width:1080px;margin:0 auto;padding:32px 20px 64px}
a{color:var(--brand)}
.hd{background:#fff;border:1px solid var(--line);border-radius:14px;padding:24px 28px;display:flex;gap:24px;align-items:flex-start}
.hd-main{flex:1;min-width:0}
.kicker{color:var(--ink3);font-size:13px}
h1{font-size:24px;line-height:1.35;font-weight:600;margin:4px 0 10px}
.verdict{display:flex;flex-wrap:wrap;gap:8px;align-items:center;color:var(--ink2)}
.meta{margin-top:14px;padding-top:12px;border-top:1px solid var(--line);color:var(--ink3);font-size:12.5px}
.score{flex:none;text-align:center;min-width:92px;padding:10px 14px;border-radius:12px;background:var(--track)}
.score b{display:block;font-size:34px;line-height:1.1;font-weight:600}
.score small{color:var(--ink3);font-size:12px}
.score.good{background:var(--good-bg)}.score.good b{color:var(--good)}
.score.warn{background:var(--warn-bg)}.score.warn b{color:var(--warn)}
.score.bad{background:var(--bad-bg)}.score.bad b{color:var(--bad)}
.sec{background:#fff;border:1px solid var(--line);border-radius:14px;padding:20px 24px;margin-top:16px;break-inside:avoid-page}
.sec>h2{font-size:17px;font-weight:600;margin:0 0 4px;display:flex;gap:8px;align-items:baseline}
.sec>h2 .n{color:var(--brand)}
.sec>.desc{color:var(--ink3);font-size:13px;margin:0 0 14px}
.sec>h2+*:not(.desc){margin-top:14px}
.blk{margin-top:18px}
.blk-hd{font-size:13px;font-weight:600;color:var(--ink2);margin-bottom:8px}
.blk-hd .muted{font-weight:400}
.two{display:grid;grid-template-columns:1fr 1fr;gap:24px}
.two>.blk{margin-top:18px}
.stats{display:grid;grid-template-columns:repeat(var(--cols,4),1fr);border:1px solid var(--line);border-radius:10px;overflow:hidden}
.stat{padding:12px 14px;border-left:1px solid var(--line)}
.stat:first-child{border-left:0}
.stat .l{color:var(--ink3);font-size:12.5px}
.stat .v{font-size:22px;line-height:1.3;font-weight:500;margin-top:2px;word-break:break-word}
.stat .h{color:var(--ink3);font-size:12px;margin-top:2px}
.stat.good .v{color:var(--good)}.stat.warn .v{color:var(--warn)}.stat.bad .v{color:var(--bad)}.stat.info .v{color:var(--info)}
.tw{overflow-x:auto;border:1px solid var(--line);border-radius:10px}
table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;font-weight:500;color:var(--ink3);background:#fafbfb;padding:8px 12px;border-bottom:1px solid var(--line2);white-space:nowrap}
td{padding:8px 12px;border-bottom:1px solid var(--line);vertical-align:top;word-break:break-word}
tr:last-child td{border-bottom:0}
th.num,td.num{text-align:right;white-space:nowrap}
td.nw{white-space:nowrap}
.cbar{display:block;height:3px;margin-top:5px;border-radius:2px;background:var(--line);overflow:hidden;min-width:48px}
.cbar i{display:block;height:100%;background:var(--brand,#188042);border-radius:2px}
td.good{color:var(--good)}td.warn{color:var(--warn)}td.bad{color:var(--bad)}td.info{color:var(--info)}td.muted{color:var(--ink3)}
td.strong,tr.strong td{font-weight:600}
tr.hl td{background:#f6faf7}
.pill{display:inline-block;padding:1px 9px;border-radius:999px;font-size:12px;line-height:20px;background:var(--track);color:var(--ink2);white-space:nowrap}
.pill.good{background:var(--good-bg);color:var(--good)}.pill.warn{background:var(--warn-bg);color:var(--warn)}
.pill.bad{background:var(--bad-bg);color:var(--bad)}.pill.info{background:var(--info-bg);color:var(--info)}
.pill.brand{background:var(--good-bg);color:var(--brand)}
.note{border-radius:10px;padding:10px 14px;margin-top:14px;font-size:13.5px;background:var(--track);color:var(--ink2)}
.note.good{background:var(--good-bg)}.note.warn{background:var(--warn-bg)}.note.bad{background:var(--bad-bg)}.note.info{background:var(--info-bg)}
.note b{color:var(--ink)}
.muted{color:var(--ink3)}
.small{font-size:12.5px}
.bars{display:grid;gap:6px}
.bar{display:grid;grid-template-columns:minmax(80px,30%) 1fr auto;gap:10px;align-items:center;font-size:13px}
.bar .bl{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bar .bt{height:10px;border-radius:5px;background:var(--track);overflow:hidden}
.bar .bt i{display:block;height:100%;border-radius:5px;background:var(--fill)}
.bar .bt i.good{background:var(--fill)}.bar .bt i.bad{background:#e0645a}.bar .bt i.warn{background:#e0a040}.bar .bt i.info{background:#4f8ea3}
.bar.on .bl{font-weight:600}.bar.on .bt{box-shadow:inset 0 0 0 1px var(--brand)}
.bar .bv{text-align:right;white-space:nowrap}
.bar .bs{grid-column:2/4;color:var(--ink3);font-size:12px;margin-top:-4px}
.chart svg{display:block;width:100%;height:auto}
.chart .lg{display:flex;gap:14px;color:var(--ink3);font-size:12px;margin-bottom:6px}
.chart .lg i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.md{font-size:14px}
.md>:first-child{margin-top:0}
.md h1,.md h2,.md h3,.md h4{font-size:15px;font-weight:600;margin:18px 0 6px}
.md h1,.md h2{font-size:16px}
.md p,.md ul,.md ol{margin:6px 0}
.md ul,.md ol{padding-left:22px}
.md table{margin:10px 0;border:1px solid var(--line);border-radius:10px;display:block;overflow-x:auto}
.md blockquote{margin:8px 0;padding:6px 14px;border-left:3px solid var(--line2);color:var(--ink2)}
.md code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px;background:var(--track);padding:1px 5px;border-radius:4px}
.md pre{background:var(--track);padding:10px 12px;border-radius:8px;overflow-x:auto}
.md pre code{background:none;padding:0}
details{margin-top:12px}
summary{cursor:pointer;color:var(--ink2);font-size:13px}
ul.plain{margin:6px 0;padding-left:20px}
.foot{margin-top:28px;color:var(--ink3);font-size:12px;text-align:center}
@media (max-width:640px){
 .wrap{padding:16px 12px 48px}
 .hd{flex-direction:column-reverse;padding:18px;gap:12px}
 .score{display:flex;gap:8px;align-items:baseline;padding:6px 12px;min-width:0}
 .score b{font-size:24px}
 h1{font-size:20px}
 .sec{padding:16px}
 .two{grid-template-columns:1fr;gap:0}
 .stats{grid-template-columns:1fr 1fr}
 .stat{border-left:0;border-top:1px solid var(--line)}
 .stat:nth-child(-n+2){border-top:0}
 .stat:nth-child(2n){border-left:1px solid var(--line)}
 .bar{grid-template-columns:minmax(70px,34%) 1fr auto}
}
@media print{
 body{background:#fff}
 .wrap{max-width:none;padding:0}
 .hd,.sec{border-color:#ddd}
 .tw{overflow:visible}
 details{display:block}
 details>summary{list-style:none}
 a{color:inherit;text-decoration:none}
}
"""


# ── 基础 ─────────────────────────────────────────────────────────────────────

def esc(value: Any) -> str:
    """任何值 → 安全的 HTML 文本；None / 空串显示破折号。"""
    if value is None or value == "":
        return "—"
    return html.escape(str(value), quote=True)


def _tone(tone: Optional[str]) -> str:
    return tone if tone in TONES else ""


class Raw(str):
    """已经是 HTML 的片段（由本模块拼出来的），不再转义。"""


def raw(fragment: str) -> Raw:
    return Raw(fragment)


def _text(value: Any) -> str:
    return value if isinstance(value, Raw) else esc(value)


def fmt_time(iso: Any) -> str:
    """ISO 时间 → 北京时间「2026-12-02 19:06（北京时间）」；解析不了原样返回。
    服务器系统时区不一定是北京（生产机就是美西），所以不用 astimezone() 的本机时区。"""
    if not iso:
        return ""
    from datetime import datetime, timedelta, timezone
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return str(iso)
    if dt.tzinfo is None:
        return dt.strftime("%Y-%m-%d %H:%M")
    return dt.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M") + "（北京时间）"


def pill(text: Any, tone: Optional[str] = None) -> Raw:
    return Raw(f'<span class="pill {_tone(tone)}">{esc(text)}</span>')


# ── 页面骨架 ─────────────────────────────────────────────────────────────────

def page(
    title: str,
    body: Iterable[str],
    *,
    kicker: str = "",
    verdict: Optional[Tuple[str, Optional[str]]] = None,
    verdict_text: str = "",
    score: Any = None,
    score_tone: Optional[str] = None,
    meta: str = "",
) -> str:
    """整页 HTML。verdict=(结论文字, 色调)；score 是右上角的大号总分（不传就不显示）。"""
    head_bits = [f'<div class="kicker">{esc(kicker)}</div>' if kicker else "",
                 f"<h1>{esc(title)}</h1>"]
    if verdict or verdict_text:
        head_bits.append('<div class="verdict">' + (pill(verdict[0], verdict[1]) if verdict else "")
                         + (f"<span>{esc(verdict_text)}</span>" if verdict_text else "") + "</div>")
    if meta:
        head_bits.append(f'<div class="meta">{esc(meta)}</div>')
    score_html = ""
    if score is not None:
        score_html = f'<div class="score {_tone(score_tone)}"><b>{esc(score)}</b><small>总分</small></div>'
    return (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\n"
        f"<title>{esc(title)}</title>\n<style>{_CSS}</style>\n</head>\n<body>\n<main class=\"wrap\">\n"
        f'<header class="hd"><div class="hd-main">{"".join(head_bits)}</div>{score_html}</header>\n'
        + "\n".join(body)
        + '\n<div class="foot">IvyeaOps 生成 · 数字由程序从数据源算出，文字解读只引用这些数字</div>\n'
        "</main>\n</body>\n</html>\n"
    )


def section(title: str, *parts: str, n: str = "", desc: str = "") -> str:
    """一个白底区块。parts 是本模块拼好的片段。"""
    num = f'<span class="n">{esc(n)}</span>' if n else ""
    d = f'<p class="desc">{esc(desc)}</p>' if desc else ""
    return f'<section class="sec"><h2>{num}{esc(title)}</h2>{d}{"".join(p for p in parts if p)}</section>'


def block(title: str, *parts: str, muted: str = "") -> str:
    """区块里的小标题 + 内容。"""
    m = f' <span class="muted">{esc(muted)}</span>' if muted else ""
    return f'<div class="blk"><div class="blk-hd">{esc(title)}{m}</div>{"".join(p for p in parts if p)}</div>'


def two(left: str, right: str) -> str:
    return f'<div class="two">{left}{right}</div>'


def note(text: Any, tone: Optional[str] = None) -> str:
    return f'<div class="note {_tone(tone)}">{_text(text)}</div>'


def para(text: Any, cls: str = "muted small") -> str:
    return f'<p class="{esc(cls)}">{_text(text)}</p>'


def bullets(items: Iterable[Any]) -> str:
    lis = "".join(f"<li>{_text(x)}</li>" for x in items)
    return f'<ul class="plain">{lis}</ul>' if lis else ""


def details(summary: str, inner: str) -> str:
    return f"<details><summary>{esc(summary)}</summary>{inner}</details>" if inner else ""


# ── 数据件 ───────────────────────────────────────────────────────────────────

StatItem = Union[Tuple[str, Any], Tuple[str, Any, str], Tuple[str, Any, str, Optional[str]]]


def stats(items: Sequence[StatItem], cols: int = 4) -> str:
    """一排指标格：(标签, 值[, 小字说明[, 色调]])。"""
    cells = []
    for it in items:
        label, value = it[0], it[1]
        hint = it[2] if len(it) > 2 else ""
        tone = it[3] if len(it) > 3 else None
        h = f'<div class="h">{esc(hint)}</div>' if hint else ""
        cells.append(f'<div class="stat {_tone(tone)}"><div class="l">{esc(label)}</div>'
                     f'<div class="v">{_text(value)}</div>{h}</div>')
    if not cells:
        return ""
    return f'<div class="stats" style="--cols:{max(1, min(cols, len(cells)))}">{"".join(cells)}</div>'


class Cell:
    """表格里需要着色 / 右对齐 / 加粗的格子。"""

    __slots__ = ("value", "tone", "num", "strong")

    def __init__(self, value: Any, tone: Optional[str] = None, *, num: bool = False, strong: bool = False) -> None:
        self.value, self.tone, self.num, self.strong = value, tone, num, strong


def table(head: Sequence[str], rows: Sequence[Sequence[Any]], *, num_cols: Sequence[int] = (),
          nowrap_cols: Sequence[int] = (), empty: str = "没有数据",
          row_class: Optional[Sequence[str]] = None) -> str:
    """表格。num_cols 是右对齐的列序号，nowrap_cols 是不许折行的列（编号、ASIN 之类）；格子可以是 Cell 或 Raw。"""
    if not rows:
        return note(empty)
    nums, nowrap = set(num_cols), set(nowrap_cols)
    ths = "".join(f'<th class="{"num" if i in nums else ""}">{esc(h)}</th>' for i, h in enumerate(head))
    trs = []
    for ri, row in enumerate(rows):
        tds = []
        for i, c in enumerate(row):
            if isinstance(c, Cell):
                cls = " ".join(x for x in ("num" if (c.num or i in nums) else "", "nw" if i in nowrap else "",
                                           _tone(c.tone), "strong" if c.strong else "") if x)
                tds.append(f'<td class="{cls}">{_text(c.value)}</td>')
            else:
                cls = " ".join(x for x in ("num" if i in nums else "", "nw" if i in nowrap else "") if x)
                tds.append(f'<td class="{cls}">{_text(c)}</td>')
        rc = row_class[ri] if row_class and ri < len(row_class) and row_class[ri] else ""
        trs.append(f'<tr class="{esc(rc) if rc else ""}">{"".join(tds)}</tr>')
    return f'<div class="tw"><table><thead><tr>{ths}</tr></thead><tbody>{"".join(trs)}</tbody></table></div>'


def kv_table(rows: Sequence[Tuple[str, Any]]) -> str:
    """两列「指标 / 数值」表。"""
    return table(["指标", "数值"], [[k, v] for k, v in rows], num_cols=(1,))


def bars(rows: Sequence[Dict[str, Any]], max_value: Optional[float] = None) -> str:
    """横条：每行 {label, value, text, sub?, tone?, on?}。"""
    if not rows:
        return note("没有数据")
    top = max_value if max_value else max([float(r.get("value") or 0) for r in rows] + [1.0])
    out = []
    for r in rows:
        v = float(r.get("value") or 0)
        width = max(0.0, min(100.0, v / top * 100)) if top > 0 else 0
        sub = f'<span class="bs">{esc(r["sub"])}</span>' if r.get("sub") else ""
        out.append(
            f'<div class="bar{" on" if r.get("on") else ""}"><span class="bl" title="{esc(r.get("label"))}">'
            f'{esc(r.get("label"))}</span><span class="bt"><i class="{_tone(r.get("tone"))}" '
            f'style="width:{width:.1f}%"></i></span><span class="bv">{esc(r.get("text"))}</span>{sub}</div>')
    return f'<div class="bars">{"".join(out)}</div>'


def _nice_max(v: float) -> float:
    if v <= 0:
        return 1.0
    import math
    mag = 10 ** math.floor(math.log10(v))
    for step in (1, 2, 2.5, 5, 10):
        if v <= step * mag:
            return step * mag
    return 10 * mag


def _short(v: float) -> str:
    a = abs(v)
    if a >= 1e9:
        return f"{v / 1e9:.1f}B".replace(".0B", "B")
    if a >= 1e6:
        return f"{v / 1e6:.1f}M".replace(".0M", "M")
    if a >= 1e3:
        return f"{v / 1e3:.1f}k".replace(".0k", "k")
    return f"{v:.0f}" if v == int(v) else f"{v:.2f}"


def columns(points: Sequence[Tuple[str, Optional[float]]], *, unit: str = "",
            highlight_months: Sequence[int] = (), height: int = 180,
            fmt: Optional[Any] = None) -> str:
    """按时间排好的柱图（月度量用柱）。points=[(标签 YYYY-MM 或 YYYY-MM-DD, 值)]。
    highlight_months 里的月份（1~12）换成橙色，比如旺季。纯 SVG，离线可看、可打印。"""
    pts = [(str(lbl), float(v)) for lbl, v in points if v is not None]
    if len(pts) < 2:
        return note("数据点不够，画不出走势")
    fmt = fmt or (lambda x: f"{x:,.0f}")
    hl = {int(m) for m in highlight_months}
    w, pad_l, pad_r, pad_t, pad_b = 720, 46, 8, 10, 24
    plot_w, plot_h = w - pad_l - pad_r, height - pad_t - pad_b
    vmax = _nice_max(max(v for _, v in pts))
    slot = plot_w / len(pts)
    bw = max(2.0, min(28.0, slot * 0.7))
    parts = [f'<svg viewBox="0 0 {w} {height}" role="img" aria-label="走势">']
    for i in range(5):
        y = pad_t + plot_h - plot_h * i / 4
        parts.append(f'<line x1="{pad_l}" x2="{w - pad_r}" y1="{y:.1f}" y2="{y:.1f}" stroke="#eceef1"/>')
        parts.append(f'<text x="{pad_l - 6}" y="{y + 4:.1f}" font-size="11" fill="#61666d" text-anchor="end">'
                     f'{esc(_short(vmax * i / 4))}</text>')
    any_hl = False
    for i, (lbl, v) in enumerate(pts):
        h = plot_h * max(0.0, v) / vmax
        x = pad_l + slot * i + (slot - bw) / 2
        month = int(lbl[5:7]) if len(lbl) >= 7 and lbl[5:7].isdigit() else 0
        peak = month in hl
        any_hl = any_hl or peak
        parts.append(f'<rect x="{x:.1f}" y="{pad_t + plot_h - h:.1f}" width="{bw:.1f}" height="{h:.1f}" rx="2" '
                     f'fill="{"#e8682c" if peak else "#12a150"}"><title>{esc(lbl)}：{esc(fmt(v))}{esc(unit)}</title></rect>')
    last = len(pts) - 1
    for i in sorted({0, len(pts) // 2, last}):
        # 首尾两个标签贴着各自那一侧对齐，居中会被画布边缘切掉一半
        if i == 0:
            x, anchor = pad_l + slot * i + (slot - bw) / 2, "start"
        elif i == last:
            x, anchor = pad_l + slot * i + (slot + bw) / 2, "end"
        else:
            x, anchor = pad_l + slot * i + slot / 2, "middle"
        parts.append(f'<text x="{x:.1f}" y="{height - 6}" font-size="11" fill="#61666d" text-anchor="{anchor}">'
                     f'{esc(pts[i][0])}</text>')
    parts.append("</svg>")
    legend = ('<div class="lg"><span><i style="background:#12a150"></i>平常月份</span>'
              '<span><i style="background:#e8682c"></i>旺季</span></div>') if any_hl else ""
    return f'<figure class="chart" style="margin:0">{legend}{"".join(parts)}</figure>'


def _escape_md(text: str) -> str:
    """逐行转义 HTML，但保留行首的引用符 >（否则引用块会变成字面的 &gt;）。"""
    out = []
    for line in text.splitlines():
        m = re.match(r"^(\s*(?:>\s?)*)(.*)$", line)
        prefix, rest = (m.group(1), m.group(2)) if m else ("", line)
        # 待办清单「- [ ] xxx」→ 方框符号（markdown 库不认任务列表，会把 [ ] 原样印出来）
        rest = re.sub(r"^([-*+]\s+)\[ \]\s+", "\\1☐ ", rest)
        rest = re.sub(r"^([-*+]\s+)\[[xX]\]\s+", "\\1☑ ", rest)
        out.append(prefix + html.escape(rest, quote=False))
    return "\n".join(out)


def md(text: str) -> str:
    """AI 写的 Markdown 段落 → HTML。正文先转义再渲染，不放行原始 HTML。"""
    if not text:
        return ""
    try:
        import markdown  # type: ignore

        body = markdown.markdown(_escape_md(text), extensions=["tables", "sane_lists"], output_format="html")
    except Exception:  # noqa: BLE001 — 库缺失时降级成纯文本段落，内容照样能读
        body = "".join(f"<p>{html.escape(line)}</p>" for line in text.splitlines() if line.strip())
    return f'<div class="md">{body}</div>'
