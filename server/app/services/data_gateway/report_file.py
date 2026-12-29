"""领星活动明细导入。仅解释第一张表中具有明确含义的列，不保存原文件。"""

from __future__ import annotations

import csv
from io import BytesIO, StringIO
import re
import zipfile

from app.core.errors import ServiceError
from . import shop_reports, store_fields, store_grid

MAX_BYTES = 8 * 1024 * 1024
COLUMNS = 120


def _label(cell):
    return re.sub(r"\s+", "", store_fields.clean(cell)).casefold()


def _rows(data, ext, check_format=None):
    if ext == "csv":
        try:
            txt = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            txt = data.decode("gb18030")
        if "\0" in txt:
            raise ValueError
        yield from csv.reader(StringIO(txt, newline=""), strict=True)
        return
    with zipfile.ZipFile(BytesIO(data)) as z:
        if len(z.infolist()) > 512 or sum(i.file_size for i in z.infolist()) > 40 * 1024 * 1024:
            raise ServiceError(413, "工作簿过大，请导出所需列并缩小报表范围")
    from openpyxl import load_workbook

    book = load_workbook(BytesIO(data), read_only=True, keep_links=False, data_only=True)
    try:
        sheet = book.worksheets[0]
        if (sheet.max_column or 0) > COLUMNS or (sheet.max_row or 0) > store_grid.MAX_ROWS + 1:
            raise ServiceError(413, "工作表超过 10000 行数据或 120 列，请缩小范围")
        if check_format is None:
            yield from sheet.iter_rows(values_only=True, max_col=COLUMNS + 1)
        else:
            for index, cells in enumerate(sheet.iter_rows(max_col=COLUMNS + 1)):
                if index:
                    check_format(cells)
                yield [cell.value for cell in cells]
    finally:
        book.close()


def parse(kind, data, filename):
    if kind not in ("campaign", "promotion"):
        raise ServiceError(422, "仅支持广告活动和促销活动报表")
    ext = filename.rsplit(".", 1)[-1].lower()
    if ext not in ("xlsx", "csv") or not data:
        raise ServiceError(422, "请选择有数据的 CSV 或 XLSX 文件")
    if len(data) > MAX_BYTES:
        raise ServiceError(413, "报表超过 8 MB，请缩小范围")
    names = store_fields.keys(kind)
    lookup = {_label(a): k for k, v in names.items() for a in v}
    required = store_fields.REQUIRED[kind]
    cols = {}
    rows = []
    try:
        for number, row in enumerate(_rows(data, ext)):
            if number > store_grid.MAX_ROWS or len(row) > COLUMNS and any(v is not None for v in row[COLUMNS:]):
                raise ServiceError(413, "最多支持 10000 行数据和 120 列")
            if number == 0:
                for i, title in enumerate(row[:COLUMNS]):
                    key = lookup.get(_label(title))
                    if not key:
                        continue
                    if key in cols:
                        raise ServiceError(422, "存在含义重复的列，请只保留一列" + names[key][0])
                    cols[key] = i
                if any(k not in cols for k in required):
                    raise ServiceError(422, "首行必须包含" + "、".join(names[k][0] for k in required))
                continue
            if not any(v not in (None, "") for v in row):
                continue
            rows.append({names[k][0]: row[i] for k, i in cols.items() if i < len(row)})
    except ServiceError:
        raise
    except Exception:
        raise ServiceError(422, "无法解析文件，请检查文件类型、表头或编码，原报表已保留") from None
    return rows


def ingest(revision, kind, upload):
    shop_reports.check_grant(revision)
    rows = parse(kind, upload.file.read(MAX_BYTES + 1), upload.filename or "")
    return shop_reports.save(revision, kind, rows, origin="import")
