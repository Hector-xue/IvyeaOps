"""产物预览：认文件类型、把「网页里看不了」的格式读成能画的结构。

任务台右侧栏的「文件」和 Bot 工作单的产出共用这一份 —— **哪种扩展名算哪一类、哪些类型能
inline 给浏览器，只在这里定**，前端只按 ``kind`` 分发。两边各写一张表迟早会长歪。

叶子模块：只用标准库 + 已装的 openpyxl / python-pptx（都按需 import），不 import 业务层。

| kind     | 前端怎么画                         | 这里给什么                               |
|----------|------------------------------------|------------------------------------------|
| markdown | 正文                               | text                                     |
| csv      | 表格                               | text                                     |
| text     | 等宽原文                           | text                                     |
| html     | 沙箱 iframe（静态 / 运行两档）     | text（**从不 inline 返回 text/html**）   |
| mermaid  | 流程图                             | text                                     |
| image    | <img>                              | 走 raw（inline）                         |
| pdf      | 浏览器阅读器                       | 走 raw（inline）                         |
| video    | <video>                            | 走 raw（inline，支持 Range 拖进度）      |
| audio    | <audio>                            | 走 raw（inline）                         |
| sheet    | 多工作表表格                       | sheets: [{name, rows, total_rows, …}]    |
| slides   | 逐页文字                           | slides: [{index, title, texts, notes}]   |
| doc      | 正文（Word 转成 markdown）         | text（markdown）                         |
| binary   | 只给下载                           | —                                        |
"""
from __future__ import annotations

import logging
import re
import zipfile
from pathlib import Path
from typing import Any, Optional
from xml.etree import ElementTree as ET

logger = logging.getLogger("ivyea.services.file_preview")

#: 文本类预览最多读这么多字节，超了截断并标记 —— 一个 40MB 的 csv 不该把浏览器卡死。
MAX_TEXT_BYTES = 512 * 1024
#: 表格 / 幻灯片 / Word 这类要解析的，文件本身超过这个就不解析了（只给下载），免得一次预览吃掉几百 MB 内存。
MAX_PARSE_BYTES = 30 * 1024 * 1024
SHEET_MAX_ROWS = 500
SHEET_MAX_COLS = 60
SHEET_MAX_SHEETS = 30
SLIDES_MAX = 150

KIND_BY_EXT: dict[str, str] = {
    "md": "markdown", "markdown": "markdown",
    "csv": "csv", "tsv": "csv",
    "json": "text", "yaml": "text", "yml": "text", "toml": "text", "ini": "text",
    "txt": "text", "log": "text", "text": "text",
    "py": "text", "js": "text", "ts": "text", "tsx": "text", "jsx": "text",
    "sh": "text", "sql": "text", "css": "text", "xml": "text", "conf": "text",
    "html": "html", "htm": "html",
    "mmd": "mermaid", "mermaid": "mermaid",
    "png": "image", "jpg": "image", "jpeg": "image", "gif": "image",
    "webp": "image", "bmp": "image", "svg": "image",
    "pdf": "pdf",
    "mp4": "video", "webm": "video", "mov": "video", "m4v": "video", "ogv": "video",
    "mp3": "audio", "wav": "audio", "m4a": "audio", "ogg": "audio", "oga": "audio",
    "aac": "audio", "flac": "audio",
    "xlsx": "sheet", "xlsm": "sheet",
    "pptx": "slides",
    "docx": "doc",
}

#: 走 ``/raw?download=0`` 时 inline 放行的类型。**没有 text/html**：在自己的域上打开别人生成的 HTML
#: 等于执行别人的脚本，HTML 一律拿文本进前端的沙箱 iframe。svg 在里面是因为预览用 <img>，
#: <img> 里的 svg 按规范不跑脚本；raw 响应另带 ``CSP: sandbox`` 兜住「直接粘到地址栏」那条路。
INLINE_MIME: dict[str, str] = {
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
    "webp": "image/webp", "bmp": "image/bmp", "svg": "image/svg+xml",
    "pdf": "application/pdf",
    "mp4": "video/mp4", "webm": "video/webm", "mov": "video/quicktime", "m4v": "video/mp4",
    "ogv": "video/ogg",
    "mp3": "audio/mpeg", "wav": "audio/wav", "m4a": "audio/mp4", "ogg": "audio/ogg", "oga": "audio/ogg",
    "aac": "audio/aac", "flac": "audio/flac",
}

#: 读成文本交给前端的类型
TEXT_KINDS = frozenset({"markdown", "csv", "text", "html", "mermaid"})
#: 服务端解析成结构的类型
PARSED_KINDS = frozenset({"sheet", "slides", "doc"})

#: raw inline 响应统一带的头：沙箱化（不给 allow-scripts）+ 不按内容猜类型
INLINE_HEADERS = {
    "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self' data:; "
                               "media-src 'self'; style-src 'unsafe-inline'",
    "X-Content-Type-Options": "nosniff",
}


def ext_of(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in (name or "") else ""


def kind_of(name: str) -> str:
    return KIND_BY_EXT.get(ext_of(name), "binary")


def inline_mime(name: str) -> Optional[str]:
    return INLINE_MIME.get(ext_of(name))


class PreviewError(Exception):
    """读不了：``str`` 是给用户看的一句话。"""


def payload(path: Path, name: str = "") -> dict[str, Any]:
    """预览要的内容。文本类给 ``text``，表格 / 幻灯片 / Word 给结构；其余（图片、视频…）走 raw，这里只给 kind。

    读失败抛 :class:`PreviewError`（文件坏了、加密了、太大）——说清是哪一种，别只写「加载失败」。
    """
    kind = kind_of(name or path.name)
    out: dict[str, Any] = {"kind": kind, "size": path.stat().st_size}
    if kind in TEXT_KINDS:
        try:
            raw = path.open("rb").read(MAX_TEXT_BYTES + 1)
        except OSError as exc:
            raise PreviewError(f"读不到这个文件：{exc}") from exc
        out["truncated"] = len(raw) > MAX_TEXT_BYTES
        out["text"] = raw[:MAX_TEXT_BYTES].decode("utf-8", "replace")
        return out
    if kind not in PARSED_KINDS:
        return out
    if out["size"] > MAX_PARSE_BYTES:
        raise PreviewError(f"文件有 {out['size'] // 1024 // 1024} MB，太大了不在网页里解析 —— 下载下来用对应软件打开")
    try:
        if kind == "sheet":
            out["sheets"] = read_sheets(path)
        elif kind == "slides":
            out["slides"] = read_slides(path)
        else:
            out["text"] = read_docx(path)
    except PreviewError:
        raise
    except zipfile.BadZipFile as exc:
        raise PreviewError("文件不是有效的 Office 格式（可能损坏了，或者加了密码）") from exc
    except Exception as exc:  # noqa: BLE001 —— 第三方解析库的异常五花八门，统一成一句人话
        logger.warning("预览解析失败 %s：%s", path, exc, exc_info=True)
        raise PreviewError(f"解析不了这个文件：{str(exc)[:200]}") from exc
    return out


# ── Excel ────────────────────────────────────────────────────────────────────

def _cell(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, (int, float, bool)):
        return v
    if hasattr(v, "isoformat"):
        s = v.isoformat()
        return s[:-9] if s.endswith("T00:00:00") else s.replace("T", " ")
    return str(v)


def read_sheets(path: Path) -> list[dict[str, Any]]:
    """每个工作表前 :data:`SHEET_MAX_ROWS` 行。公式取缓存的计算结果（data_only）：
    预览要的是「表里显示的数」，不是公式原文；没被 Excel 打开算过的文件这一格会是空的。"""
    from openpyxl import load_workbook
    wb = load_workbook(str(path), read_only=True, data_only=True)
    try:
        sheets = []
        for ws in wb.worksheets[:SHEET_MAX_SHEETS]:
            rows: list[list[Any]] = []
            total = 0
            width = 0
            for row in ws.iter_rows(values_only=True):
                total += 1
                if len(rows) >= SHEET_MAX_ROWS:
                    continue
                cells = [_cell(v) for v in row[:SHEET_MAX_COLS]]
                while cells and cells[-1] == "":
                    cells.pop()
                width = max(width, len(cells))
                rows.append(cells)
            while rows and not rows[-1]:
                rows.pop()
            sheets.append({
                "name": ws.title, "rows": rows, "total_rows": total,
                "truncated": total > SHEET_MAX_ROWS, "cols": width,
                "cols_truncated": (ws.max_column or 0) > SHEET_MAX_COLS,
            })
        return sheets
    finally:
        wb.close()


# ── PowerPoint ───────────────────────────────────────────────────────────────

def _shape_texts(shape: Any) -> list[str]:
    out: list[str] = []
    if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
        for p in shape.text_frame.paragraphs:
            t = "".join(r.text for r in p.runs).strip()
            if t:
                out.append(("  " * int(p.level or 0)) + t)
    if getattr(shape, "has_table", False) and shape.has_table:
        for r in shape.table.rows:
            cells = [c.text.strip() for c in r.cells]
            if any(cells):
                out.append(" | ".join(cells))
    for sub in getattr(shape, "shapes", []) or []:   # 组合形状
        out.extend(_shape_texts(sub))
    return out


def read_slides(path: Path) -> list[dict[str, Any]]:
    from pptx import Presentation
    prs = Presentation(str(path))
    slides = []
    for i, slide in enumerate(prs.slides, 1):
        if i > SLIDES_MAX:
            break
        title_shape = slide.shapes.title
        title = title_shape.text.strip() if title_shape is not None and title_shape.has_text_frame else ""
        texts: list[str] = []
        for shape in slide.shapes:
            if title_shape is not None and shape.shape_id == title_shape.shape_id:
                continue
            texts.extend(_shape_texts(shape))
        notes = ""
        if slide.has_notes_slide:
            notes = (slide.notes_slide.notes_text_frame.text or "").strip()
        slides.append({"index": i, "title": title, "texts": texts, "notes": notes})
    return slides


# ── Word ─────────────────────────────────────────────────────────────────────

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_HEADING = re.compile(r"^(?:heading|标题)\s*(\d)$", re.I)


def _para_text(p: ET.Element) -> str:
    parts = []
    for node in p.iter():
        if node.tag == _W + "t" and node.text:
            parts.append(node.text)
        elif node.tag == _W + "tab":
            parts.append("\t")
        elif node.tag in (_W + "br", _W + "cr"):
            parts.append(" ")
    return "".join(parts).strip()


def _para_md(p: ET.Element, styles: dict[str, str]) -> str:
    text = _para_text(p)
    if not text:
        return ""
    ppr = p.find(_W + "pPr")
    level = 0
    is_list = False
    if ppr is not None:
        st = ppr.find(_W + "pStyle")
        if st is not None:
            sid = st.get(_W + "val", "")
            m = _HEADING.match(styles.get(sid, sid))
            if m:
                level = min(int(m.group(1)), 4)
            elif sid.lower() == "title":
                level = 1
        is_list = ppr.find(_W + "numPr") is not None
    if level:
        return "#" * level + " " + text
    if is_list:
        return "- " + text
    return text


def _table_md(tbl: ET.Element) -> str:
    rows = []
    for tr in tbl.findall(_W + "tr"):
        cells = []
        for tc in tr.findall(_W + "tc"):
            cells.append(" ".join(t for t in (_para_text(p) for p in tc.iter(_W + "p")) if t).replace("|", "/"))
        rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


def _style_names(zf: zipfile.ZipFile) -> dict[str, str]:
    """样式 id → 样式名（「Heading1」的 id 在中文 Word 里常是一串数字，名字才是「heading 1」）。"""
    try:
        root = ET.fromstring(zf.read("word/styles.xml"))
    except KeyError:
        return {}
    out = {}
    for st in root.iter(_W + "style"):
        name = st.find(_W + "name")
        if name is not None:
            out[st.get(_W + "styleId", "")] = name.get(_W + "val", "")
    return out


def read_docx(path: Path) -> str:
    """Word 正文转 markdown：标题、段落、列表、表格。图片、页眉页脚、批注不要。"""
    with zipfile.ZipFile(str(path)) as zf:
        try:
            raw = zf.read("word/document.xml")
        except KeyError as exc:
            raise PreviewError("这不是 Word 文档（缺正文）") from exc
        styles = _style_names(zf)
    body = ET.fromstring(raw).find(_W + "body")
    if body is None:
        return ""
    blocks: list[str] = []
    size = 0
    for el in body:
        if el.tag == _W + "p":
            md = _para_md(el, styles)
        elif el.tag == _W + "tbl":
            md = _table_md(el)
        else:
            continue
        if md:
            blocks.append(md)
            size += len(md)
            if size > MAX_TEXT_BYTES:
                blocks.append("\n> （内容过长，后面的没显示 —— 下载下来看全文）")
                break
    return "\n\n".join(blocks)


# ── 表格下载成 xlsx（对话里的 markdown 表格「下载 Excel」用）──────────────────

_NUM = re.compile(r"^-?\d{1,15}(\.\d+)?$")


def rows_to_xlsx(rows: list[list[Any]], sheet: str = "Sheet1") -> bytes:
    """一张表写成 xlsx。看着是数字的格子写成数字（不然 Excel 里没法求和），别的原样。"""
    import io

    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = (re.sub(r"[\[\]:*?/\\]", "", sheet) or "Sheet1")[:31]
    for r in rows[:100_000]:
        out = []
        for v in list(r)[:500]:
            s = str(v if v is not None else "")
            t = s.replace(",", "").strip()
            if _NUM.match(t) and not (len(t) > 1 and t.startswith("0") and not t.startswith("0.")):
                out.append(float(t) if "." in t else int(t))
            else:
                out.append(s[:32_000])
        ws.append(out)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
