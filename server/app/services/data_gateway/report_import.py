"""Local Lingxing uploads. Bind the preview to the current web account and the exact input.
The original file and attempts belong to the report catalogue. Only validated business
fields enter the same stores used by the dashboards and read-only tools.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
import csv
from datetime import date, datetime, timezone
import hashlib
import hmac
from io import BytesIO, StringIO
import json
import re
import sqlite3
import time
import zipfile
import zlib

from app.core import marketplaces, secrets
from app.core.errors import ServiceError
from app.services import report_currency
from app.services.bi import values
from app.services.warehouse import policy, store
from . import (
    accounts, ad_detail_grid, cache, member, performance, performance_grid, report_file,
    routing, shop_reports, state, store_fields, store_grid,
)

MAX_BYTES = report_file.MAX_BYTES
_AD = {"keywords", "terms", "queries", "products", "targets"}
_EXTRA = {
    "日期": ("日期", "报表日期", "统计日期", "数据日期", "快照日期", "Date", "day", "report_date"),
    "起日": ("报表开始日期", "统计开始日期", "数据开始日期"),
    "止日": ("报表结束日期", "统计结束日期", "数据结束日期"),
    "company_id": ("company_id", "公司ID", "企业ID"),
    "uid": ("uid", "用户ID"),
    "profile": ("profile_id", "profileid", "广告账户ID", "广告账号ID"),
    "group_id": ("group_id", "ad_group_id", "广告组编号", "广告组ID"),
    "group": ("广告组", "广告组名称", "Ad Group Name"),
    "id": ("关键词ID", "投放ID", "广告商品ID", "target_id", "keyword_id", "ad_id"),
    "target": ("目标投放", "投放对象"),
    "word": ("关键词", "投放", "用户搜索词", "搜索词", "Keyword", "Search Term"),
    "匹配方式": ("匹配方式", "匹配类型", "Match Type"),
    "活动ID": ("促销ID", "活动ID"),
}


def _require(ok, message, status=422):
    if not ok:
        raise ServiceError(status, message)


def _clean(v):
    return "" if v is None else store_fields.clean(v)


def _label(v):
    return re.sub(r"\s+", "", _clean(v)).casefold().replace("fba-可售", "fba可售")


def _day(raw):
    if isinstance(raw, datetime):
        return raw.date().isoformat()
    try:
        year, month, day = map(int, re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", _clean(raw)).groups())
        return date(year, month, day).isoformat()
    except (AttributeError, ValueError):
        raise ServiceError(422, "日期无效，请使用年-月-日") from None


def _safe_zip(data):
    with zipfile.ZipFile(BytesIO(data)) as z:
        files = z.infolist()
        limit = 40 * 1024 * 1024
        _require(len(files) <= 512 and sum(i.file_size for i in files) <= limit,
                 "工作簿解压后超过 40 MB 或文件过多", 413)
        names = set()
        for entry in files:
            name = entry.filename.casefold()
            _require(name not in names and not entry.flag_bits & 1 and not name.startswith(("/", "\\"))
                     and ".." not in name.split("/") and not name.endswith((".bin", ".vba"))
                     and not name.startswith(("xl/externallinks/", "xl/embeddings/")),
                     "工作簿存在重复文件、外部引用、加密或宏")
            names.add(name)
            with z.open(entry) as src:
                blob = src.read(limit + 1)
            limit -= len(blob)
            _require(limit >= 0 and len(blob) == entry.file_size, "工作簿解压大小异常", 413)
            if name.endswith((".rels", ".xml")):
                _require(not re.search(br'<!DOCTYPE|<!ENTITY|TargetMode\s*=\s*["\x27]External|<(?:\w+:)?f(?:\s|>)',
                                       blob.replace(b"\0", b""), re.I),
                         "请先移除公式和外部链接，再导入仅含数值的工作簿")
                if name.startswith("xl/worksheets/sheet"):
                    _require(blob.count(b"<c ") <= (store_grid.MAX_ROWS + 1) * report_file.COLUMNS,
                             "单元格过多，请缩小报表范围", 413)
        _require(len([n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)]) == 1,
                 "请每次上传一张报表")


def _cells(data, ext):
    if ext == "csv":
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("gb18030")
        _require("\0" not in text, "CSV 编码异常")
        for row in csv.reader(StringIO(text, newline=""), strict=True):
            yield row, {}
        return
    from openpyxl import load_workbook
    _safe_zip(data)
    with closing(load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)) as book:
        _require(len(book.worksheets) == 1 and book.active.sheet_state == "visible", "只接受一张可见工作表")
        sheet = book.worksheets[0]
        sheet.reset_dimensions()
        for cells in sheet.iter_rows():
            _require(not any(c.data_type in ("f", "e") for c in cells), "请移除公式和错误单元格")
            yield [c.value for c in cells], {i: c.number_format for i, c in enumerate(cells) if c.number_format}


def _table(data, filename):
    ext = filename.rsplit(".", 1)[-1].lower()
    _require(data and ext in ("xlsx", "csv"), "请上传领星导出的 XLSX 或 CSV")
    _require(len(data) <= MAX_BYTES, "报表超过 8 MB，请缩小日期范围", 413)
    rows, head = [], []
    try:
        with closing(_cells(data, ext)) as stream:
            for i, (row, fmt) in enumerate(stream):
                _require(i <= store_grid.MAX_ROWS and len(row) <= report_file.COLUMNS,
                         "报表超过 10000 行或 120 列", 413)
                for v in row:
                    if not isinstance(v, str):
                        continue
                    s = _clean(v)
                    _require(len(s) <= 8192 and not s.startswith(("=", "+", "@"))
                             and not re.match(r"^-(?:[A-Za-z_]+\s*\(|[=\x27@+])", s),
                             f"第 {i+1} 行存在公式或异常长文本")
                if i == 0:
                    head = [_label(v) for v in row]
                    _require(all(head) and len(head) == len(set(head)), "表头有空列或重复列，请核对")
                elif any(_clean(v) for v in row):
                    _require(len(row) <= len(head), f"第 {i+1} 行有未命名的列")
                    rows.append((i + 1, row, fmt))
    except ServiceError:
        raise
    except Exception:
        raise ServiceError(422, "无法解析报表，请核对文件格式、表头和编码") from None
    _require(rows, "报表没有可读的明细行")
    return head, rows


def _type(kind, head):
    kind = {"profit": "settlement", "inventory": "fba", "ads": "campaign"}.get(kind, kind)
    allowed = {"performance", "promotion_calendar", *store_fields.REPORTS, *shop_reports.AD_WINDOWS, *_AD}
    if kind in allowed:
        return kind
    _require(not kind or kind == "auto", "不支持该报表类型")
    keys = set(head)
    if keys & {"fba可售", "可售数量", "fba总库存"} and "msku" in keys and "订单量" not in keys:
        return "fba"
    if {"销量", "订单量", "销售额"} <= keys and keys & {"asin", "子asin"}:
        return "performance"
    if keys & {"结算毛利润", "结算毛利", "毛利", "毛利润"}:
        return "settlement"
    if keys & {"促销名称", "促销活动名称", "活动名称", "优惠券名称"}:
        return "promotion"
    if keys & {"用户搜索词", "搜索词", "searchterm"}:
        return "queries" if keys & {"广告组id", "group_id", "ad_group_id"} else "terms"
    if keys & {"投放id", "target_id"}:
        return "targets"
    if keys & {"关键词", "关键词id", "keyword"}:
        return "keywords"
    if keys & {"广告商品id", "ad_id"}:
        return "products"
    if keys & {"广告活动", "广告活动名称", "campaignname", "campaign"}:
        return "campaign"
    raise ServiceError(422, "暂不能识别表头，请指定报表类型并核对导出列")


def _columns(kind, head):
    base = kind.split("_")[0]
    fields = dict(_EXTRA)
    if base == "performance":
        fields.update({h: (h,) for h in performance_grid.FIELDS})
    else:
        fields.update({v[0]: v for v in store_fields.REPORTS["campaign" if base in _AD else base].values()})
        if base in _AD or base == "campaign":
            fields["活动编号"] = ("活动编号", "广告活动ID", "活动ID", "campaign_id", "campaignid")
            fields["广告类型"] += ("类型",)
    for key, aliases in store_fields.COMMON.items():
        fields["国家" if key == "site" and base == "performance" else aliases[0]] = aliases
    lookup = {_label(alias): key for key, aliases in fields.items() for alias in aliases}
    mapped = {}
    for i, column in enumerate(head):
        key = lookup.get(column)
        if key:
            _require(key not in mapped, f"存在含义重复的列，请仅保留一列{key}")
            mapped[key] = i
    return mapped

def _account(revision):
    grant = shop_reports.check_grant(revision)
    _require(grant["node"] == state.BUILTIN, "请先在工作台登录并核实领星会员身份", 403)
    with state.db() as db:
        row = db.execute("""SELECT session,identity FROM browser_grants JOIN web_accounts USING(source,rev)
                          WHERE source=? AND rev=?""", (routing.LX, revision)).fetchone()
    session = secrets.decrypt(row[0]) if row else ""
    _require(session and accounts.identity(routing.LX, session, include_expired=True) == row[1],
             "无法确认领星账号归属，请重新授权", 403)
    cookies = json.loads(session)["storage"]["cookies"]
    ids = {c["name"]: c["value"] for c in cookies if c["name"] in ("company_id", "uid")
           and c["domain"].lower() in ("erp.lingxing.com", ".erp.lingxing.com", ".lingxing.com")}
    return grant, ids


def _roster(revision, digest):
    stores, codes, profiles = {}, set(), {}
    for code in values.CURRENCIES:
        for rows, _ in performance.snapshot(revision, code).values():
            for row in rows:
                shop = row["shop"]
                _require(stores.setdefault(shop, row["country"]) == row["country"], "已存店铺与国家不符", 409)
                if row.get("export_sha256") == digest:
                    codes.add(code)
    for _, params, payload, _ in store.gateway_rows(routing.LX + "#gateway", "web_shop_report", 0,
                                                   {"revision": revision}):
        if params.get("query") not in shop_reports.AD_WINDOWS:
            continue
        for row in payload.get("data", {}).get("rows", []):
            if row.get("profile_id") and row.get("shop") and row.get("site"):
                profile = str(row["profile_id"])
                pair = (row["shop"].removesuffix("-" + row["site"]), row["site"])
                if profiles.setdefault(profile, pair) != pair:
                    profiles[profile] = None  # 存量广告表归属冲突，不能任选一条。
    return stores, codes, profiles


def _shop(raw, known, base):
    name = store_fields.text_value(raw.get("店铺", ""), "shop")
    site = _clean(raw.get("国家") or raw.get("站点"))
    if not name and base == "fba":
        wh = _clean(raw.get("仓库"))
        matches = [s for s, code in known.items() if wh in (s, s + marketplaces.lookup(code=code)["name"] + "仓")]
        if len(matches) == 1:
            name = matches[0]
    _require(name, "报表缺少可识别的店铺名称")
    part = name.rsplit("-", 1)[-1] if "-" in name else ""
    suffix = marketplaces.lookup(code=part)["code"] if part.isupper() and len(part) == 2 else ""
    country = marketplaces.lookup(site, country=site, code=site)["code"] if site else suffix
    _require(country and (not suffix or suffix == country), "店铺后缀与站点不一致或国家无法核实")
    full = name if suffix else f"{name}-{country}"
    _require(not known or known.get(full) == country, "该店铺不在当前账号已核实的店铺范围内", 403)
    raw["店铺"] = full if base == "performance" else full.removesuffix("-" + country)
    raw["国家" if base == "performance" else "站点"] = country
    return full


def _normalize(base, kind, raw, code, digest, profiles):
    if base == "performance":
        day = raw["日期"]
        _require(code in values.CURRENCIES, "产品表现仅支持报表原币 CNY 或 USD")
        row = performance_grid.normalize(raw, day, day, currency=code, verified_grid=True)
        row.update(currency_source="manual", export_sha256=digest)
        return row
    if base in _AD:
        profile = store_fields.text_value(raw.get("profile", ""), "campaign_id")
        _require(profile and (not profiles or profiles.get(profile) == (raw["店铺"], raw["站点"])),
                 "广告账号编号缺失或与已核实的店铺不符")
        raw.update(profile=profile, msku=raw.get("MSKU"), 类型=raw.get("广告类型", ""))
        if base == "products":
            raw["word"] = raw.get("ASIN")
        mode = {"terms": True, "keywords": False}.get(base, base)
        row = ad_detail_grid.normalize(raw, (profile, raw["店铺"] + "-" + raw["站点"], ""), mode)
        _require(all(k in row for k in ("ads_cost", "ads_sales", "ads_orders", "clicks", "impressions")),
                 "广告明细缺少花费、成交、订单、点击或展示数据")
    else:
        row = store_fields.normalize(base, raw, web_campaign=kind in shop_reports.AD_WINDOWS)
        _require(row and all(k in row for k in store_fields.REQUIRED[base]), "缺少必要业务列或存在无效值")
        if base == "promotion" and raw.get("活动ID"):
            row["promotion_id"] = store_fields.text_value(raw["活动ID"], "promotion_id")
        if base == "settlement":
            _require(row.get("shop") and row.get("asin"), "结算利润缺少店铺或 ASIN")
        if row.get("start") and row.get("end"):
            _require(row["start"] <= row["end"], "活动起止日期颠倒")
    # A local upload cannot independently attest that an attribution window has settled.
    row.pop("attribution_settled", None)
    row.pop("attribution_days", None)
    if code:
        row["currency_source"] = "manual"
    return row


def _row_key(base, row):
    fields = {
        "performance": ("day", "shop", "asin"),
        "fba": ("shop", "site", "warehouse", "msku", "fnsku"),
        "settlement": ("shop", "site", "asin", "msku"),
        "promotion": ("shop", "site", "promotion_id", "promotion", "start", "end", "asin"),
        "campaign": ("shop", "site", "campaign_id" if row.get("campaign_id") else "campaign"),
        "terms": ("profile_id", "word"),
        "queries": ("profile_id", "campaign_id", "group_id", "id", "target", "word", "match"),
    }.get(base, ("profile_id", "campaign_id", "group_id", "id"))
    return tuple(row.get(k) for k in fields)


def _check_grain(base, rows):
    # 比如同 ASIN 的一行总计和两行 MSKU 明细，三条主键不同，直接累加会翻倍。
    optional = {
        "settlement": (("shop", "site", "asin"), "msku"),
        "campaign": (("shop", "site", "campaign"), "campaign_id"),
        "fba": (("shop", "site", "warehouse", "msku"), "fnsku"),
        "promotion": (("shop", "site", "promotion", "start", "end", "asin"), "promotion_id"),
        "queries": (("profile_id", "campaign_id", "group_id", "target", "word", "match"), "id"),
    }
    resolution, profiles = {}, {}
    for row in rows:
        if base in _AD:
            pair = row["shop"], row["site"]
            _require(profiles.setdefault(row["profile_id"], pair) == pair,
                     "同一广告账号对应多个店铺或站点，已保留原报表", 409)
        if base in optional:
            fields, identifier = optional[base]
            key = tuple(row.get(k) for k in fields)
            detailed = bool(row.get(identifier))
            _require(resolution.setdefault(key, detailed) == detailed,
                     "同一业务范围混有汇总与明细或部分编号缺失，请统一统计口径后重试", 409)


def _parse(data, filename, kind, revision, ids, currency, start, end):
    head, table = _table(data, filename)
    kind = _type(kind, head)
    base = kind.split("_")[0]
    mapped = _columns(kind, head)
    _require(not set(head).intersection({"seller_id", "seller_account_id", "sid", "erp_account"}),
             "不能将 OpenAPI 身份列映射到网页会员仓，请使用当前领星会员导出的报表")
    digest = hashlib.sha256(data).hexdigest()
    known, codes, profiles = _roster(revision, digest)
    notes = []
    if not known:
        notes.append("当前账号没有已核实的产品日表，请确认全部店铺归属。")
    code = _clean(currency).upper()
    if codes:
        _require(len(codes) == 1 and (not code or code in codes), "同一原件已录入其他币种", 409)
        code = next(iter(codes))
    if "币种" not in mapped and not codes:
        notes.append("文件没有币种列，请核对报表原币。")
    if base == "performance":
        notes.append("请确认这是全部授权店铺的完整日表。缺失日期不会补零。")
    else:
        notes.append("按同一期间的快照入库，不与其他期间累加。")
    seen, rows, names, days, periods = set(), [], set(), set(), set()
    currency_set = set()
    for line, cells, fmt in table:
        raw = {k: cells[i] for k, i in mapped.items() if i < len(cells) and cells[i] not in (None, "")}
        for key in ("company_id", "uid"):
            _require(key not in mapped or _clean(raw.get(key)) == ids[key], "报表中的账号与当前授权不一致", 403)
        names.add(_shop(raw, known, base))
        declared = _clean(raw.get("币种")).upper()
        if "币种" in mapped:
            _require(declared, f"第 {line} 行缺少币种")
        _require(not (declared and code) or code == declared, "报表币种和指定币种不一致")
        current = declared or code
        money = base not in ("fba", "promotion") or any(
            v[0] in raw for k, v in store_fields.REPORTS.get(base, {}).items() if k in store_fields.MONEY)
        _require((not money and not current) or current in report_currency.SUPPORTED,
                 "请核对原报表币种，文件无币种列时需手动指定")
        currency_set.add(current)
        if current:
            raw["币种"] = current
            for field, col in mapped.items():
                if col not in fmt or field not in raw or field in {"日期", "起日", "止日"}:
                    continue
                marks = re.findall(r"(?:[A-Z]{0,3}[$€£¥₹]|\b[A-Z]{3}\b)", _clean(fmt[col]).replace("\\", ""))
                for mark in marks:
                    _require(store_fields.currency_matches(mark, current), "单元格格式与报表币种冲突")
        if "日期" in mapped:
            raw["日期"] = _day(raw.get("日期"))
            days.add(raw["日期"])
        if "起日" in mapped or "止日" in mapped:
            periods.add((_day(raw.get("起日")), _day(raw.get("止日"))))
        _require(base != "performance" or "日期" in raw, "产品表现必须含逐行日期")
        row = _normalize(base, kind, raw, current, digest, profiles)
        key = _row_key(base, row)
        _require(key not in seen, f"第 {line} 行与本文件已有业务键重复，请先核对")
        seen.add(key)
        rows.append(row)
    _check_grain(base, rows)
    _require(len(currency_set) == 1, "不同报表币种请分别导入")
    code = currency_set.pop()
    if base == "performance" and any(r.get("unallocated") for r in rows):
        notes.append("含未分配的店铺毛利，按原表保留横杠，不计作商品。")
    _require(len(periods) <= 1, "同一报表存在多个统计期间")
    if days and base != "performance":
        _require(len(days) == 1, "非产品表现报表请按单日或完整期间汇总后导入")
    if days:
        periods.add((min(days), max(days)))
    if not periods and base == "promotion" and all(r.get("start") for r in rows):
        periods.add((min(r["start"] for r in rows), max(r["end"] for r in rows)))
    _require(len(periods) <= 1, "日期与报表期间不符")
    if periods:
        first, last = periods.pop()
        _require((not start or _day(start) == first) and (not end or _day(end) == last), "日期与文件不符")
    else:
        _require(start and end, "文件无统计日期，请指定报表起止日期")
        first, last = _day(start), _day(end)
    count = (date.fromisoformat(last) - date.fromisoformat(first)).days + 1
    _require(1 <= count <= 366, "日期颠倒或报表范围超过 366 天")
    if base != "promotion":
        _require(2 <= date.fromisoformat(first).year and last <= datetime.now(timezone.utc).date().isoformat(),
                 "历史报表含未来日期或无效年度")
    if base == "fba":
        _require(count == 1, "库存是时点快照，请填写相同的起止日期")
    if base in _AD and kind == base:
        kind = f"{base}_{count}d"
    if base in _AD or kind in shop_reports.AD_WINDOWS:
        _require(shop_reports.AD_WINDOWS.get(kind) == count, "广告明细仅支持匹配的 1、7、14、30 天窗口")
    if base == "performance":
        performance._check_rows(rows, code)
    return {"kind": kind, "start": first, "end": last, "rows": len(rows), "dates": len(days) or count, "shops": sorted(names),
                "source": "web", "currency": code, "sha256": digest, "warnings": notes}, rows

def _entries(rev, info, rows):
    code, kind = info["currency"], info["kind"]
    period = [info["start"], info["end"]]
    if kind == "performance":
        by_day = defaultdict(list)
        for row in rows:
            by_day[row["day"]].append(row)
        for day, group in sorted(by_day.items()):
            payload = {"rows": group, "channel": "daily-xlsx", "origin": "import", "currency": code,
                           "currency_evidence": "local", "export_sha256": info["sha256"], "export_period": period}
            yield cache.address(routing.LX, rev, performance.METHOD, day, code), payload, performance.TTL
    else:
        origin = "activities" if kind == "promotion_calendar" else "import"
        snapshot = dict(kind=kind, period=period, rows=rows, origin=origin, pages=1, total=len(rows),
                        skipped=0, **shop_reports.amount_quality(kind, rows))
        payload = {"data": snapshot, "revision": 2, "channel": "import", "export_sha256": info["sha256"],
                       "read_started_ns": time.time_ns()}
        yield shop_reports._key(rev, kind), payload, policy.DAY * 90


def _merge(kind, item, prior):
    spec = item if kind == "performance" else item["data"]
    rows = spec["rows"]
    if prior is None:
        return 0
    previous = prior if kind == "performance" else prior["data"]
    old = previous["rows"]
    if kind == "promotion_calendar" and old:
        _require(previous.get("origin") == "activities" and all(r.get("promotion") and r.get("end") for r in old),
                 "订单编码与活动排期不能合并，请保留原日历，另选促销明细导入", 409)
    same_file = prior.get("export_sha256") == item["export_sha256"]
    if same_file:
        # The same bytes can be reinterpreted with a different period, currency
        # or schema. Only matching business keys and values count as duplicates.
        _require(len(rows) == len(old) and previous.get("period") == spec.get("period"),
                 "同一原件的入库行数或期间异常，已保留原记录", 409)
    if kind != "performance":
        earlier = previous.get("period") or []
        period = spec["period"]
        if earlier != period:
            def coverage(items):
                fields = store_fields.COUNTS | store_fields.MONEY
                return {(r.get("shop"), r.get("site"), r.get("warehouse"), key)
                        for r in items for key in fields if r.get(key) is not None}

            _require(len(earlier) == 2 and earlier[1] < period[1] and
                     coverage(old) <= coverage(rows) and
                     {r.get("shop") for r in old} <= {r.get("shop") for r in rows} and
                     not shop_reports.amount_quality(kind, rows),
                     "报表日期较旧、范围不全或关键指标缺失，已保留原记录", 409)
            return 0
        # 老快照的币种可能由站点推断。拼入新版快照会让这些行被误认为已有明确币种。
        _require(not old or prior.get("revision") == 2 or kind == "promotion_calendar",
                 "同一期间的旧报表币种未经核实，无法增量合并，已保留原记录", 409)
    elif prior.get("verified_empty"):
        raise ServiceError(409, "该日已有核实的空表，与导入内容矛盾，已保留原记录")
    elif prior.get("currency_evidence") not in ("local", "verified_export"):
        raise ServiceError(409, "该日已有待核实的旧币种数据，未覆盖原报表")
    base = kind.split("_")[0]
    existing = {_row_key(base, r): r for r in old}
    _require(len(existing) == len(old), "仓内已有重复业务键，请先核对", 409)
    added = []
    for row in rows:
        before = existing.get(_row_key(base, row))
        if before is None:
            added.append(row)
            continue
        ignored = {"export_sha256", "currency_source"}
        _require(all(before.get(k) == row.get(k) for k in (before.keys() | row.keys()) - ignored),
                 "已有同一业务记录，但金额、字段或标识不一致，未覆盖原报表", 409)
    if added:
        _require(not same_file, "同一原件的业务标识发生变化，已保留原记录", 409)
        _require(len(old) + len(added) <= store_grid.MAX_ROWS, "合并后明细超出单表限制", 413)
        spec["rows"] = old + added
        if kind == "performance":
            performance._check_rows(spec["rows"], item["currency"])
            item.pop("export_sha256", None)
            item.pop("export_period", None)
        else:
            _check_grain(base, spec["rows"])
            spec.update(total=len(spec["rows"]), **shop_reports.amount_quality(kind, spec["rows"]))
            item.pop("export_sha256", None)
    return len(rows) - len(added)


def _persist_entry(db, entry, *, observe):
    """Read back both copies before committing. Ignore only a pre-existing daily observation."""
    key = entry[0]
    before = db.total_changes
    archive = db.execute("""INSERT OR IGNORE INTO gateway_history(k,day,source,tool,args,body,fetched_at)
                            SELECT k,date(fetched_at,'unixepoch'),source,tool,args,body,fetched_at
                            FROM entries WHERE k=?""", (key,))
    if not archive.rowcount and db.execute("""
            SELECT 1 FROM entries e WHERE e.k=? AND NOT EXISTS (
                SELECT 1 FROM gateway_history h WHERE h.k=e.k AND h.day=date(e.fetched_at,'unixepoch'))
            """, (key,)).fetchone():
        raise sqlite3.IntegrityError("旧报表未能存档")
    db.execute("INSERT OR REPLACE INTO entries(k,source,tool,args,body,fetched_at,ttl,cost) "
               "VALUES(?,?,?,?,?,?,?,?)", entry)
    if observe:
        # 与在线刷新一致，每天保留最后一份完整快照，含增量补行。
        stamp = datetime.fromtimestamp(entry[5], timezone.utc).date().isoformat()
        observation = (key, stamp, *entry[1:6])
        db.execute("INSERT OR REPLACE INTO gateway_history(k,day,source,tool,args,body,fetched_at) "
                   "VALUES(?,?,?,?,?,?,?)", observation)
        if db.execute("SELECT k,day,source,tool,args,body,fetched_at FROM gateway_history WHERE k=? AND day=?",
                      (key, stamp)).fetchone() != observation:
            raise sqlite3.IntegrityError("报表日观测不一致")
    if (db.total_changes != before + archive.rowcount + 1 + int(observe)
            or db.execute("SELECT k,source,tool,args,body,fetched_at,ttl,cost FROM entries WHERE k=?",
                          (key,)).fetchone() != entry):
        raise sqlite3.IntegrityError("报表快照未能完整保存")


def _run(data, filename, kind, *, revision, actor, currency="", start="", end="", proof=None):
    grant, ids = _account(revision)
    info, rows = _parse(data, filename, kind, revision, ids, currency, start, end)
    commit_now = proof is not None
    writes, prior_hashes, duplicates = [], [], 0
    try:
        with member.report_write(revision, grant), store._lock, closing(store._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if commit_now else "BEGIN")
            for addr, item, ttl in _entries(revision, info, rows):
                found = db.execute("SELECT body,fetched_at FROM entries WHERE k=?", (addr[0],)).fetchone()
                prior_hashes.append([addr[0], hashlib.sha256(found[0]).hexdigest(), found[1]] if found else [addr[0]])
                prior = json.loads(zlib.decompress(found[0])) if found else None
                size = len((item if info["kind"] == "performance" else item["data"])["rows"])
                duplicate = _merge(info["kind"], item, prior)
                duplicates += duplicate
                if duplicate < size:
                    body = zlib.compress(json.dumps(item, ensure_ascii=False, allow_nan=False).encode())
                    writes.append((*addr, body, time.time(), ttl, 0))
            context = [revision, grant["changed"], actor, info, rows, prior_hashes]
            signature = hmac.digest(secrets.master_key(), json.dumps(context, sort_keys=True).encode(), "sha256").hex()
            if commit_now:
                _require(isinstance(proof, str) and re.fullmatch("[a-f0-9]{64}", proof)
                         and hmac.compare_digest(signature, proof), "预览已变化，请重新核对原件、授权和入库范围", 409)
                for entry in writes:
                    _persist_entry(db, entry, observe=info["kind"] != "performance")
    except (sqlite3.Error, zlib.error, KeyError, ValueError, TypeError):
        raise ServiceError(503, "入库校验未完成，请核对本机仓与存储空间，原件已保留") from None
    return {**info, "proof": signature, "duplicates": duplicates,
            "imported": len(rows) - duplicates if commit_now else 0}


def inspect(data, filename, kind="", *, revision, actor, currency="", start="", end=""):
    return _run(data, filename, kind, revision=revision, actor=actor, currency=currency, start=start, end=end)


def commit(data, filename, kind="", *, revision, actor, proof, currency="", start="", end=""):
    _require(proof, "请先预览并确认报表", 409)
    return _run(data, filename, kind, revision=revision, actor=actor, currency=currency, start=start, end=end, proof=proof)
