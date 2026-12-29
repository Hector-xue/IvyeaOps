"""ECB 欧元历史参考价。管理员单独更新，读报表不联网，不改动供应商日表。"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import tempfile
import time
import threading
import zipfile
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import httpx

from app.core.config import settings
from app.core.errors import ServiceError
from . import values

URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"
TARGETS = ("USD", "CNY", "EUR", "GBP", "JPY", "CAD", "AUD")
_lock = threading.Lock()
current = ContextVar("bi_fx", default=None)


def _file():
    return Path(settings.data_dir) / "bi-ecb.json"


def parse(body):
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        entry, = archive.infolist()
        if entry.file_size > 8_000_000 or not entry.filename.lower().endswith(".csv"):
            raise ValueError
        rows = csv.DictReader(io.StringIO(archive.read(entry).decode("utf-8-sig")))
        if len(set(rows.fieldnames)) != len(rows.fieldnames) or not set(TARGETS).difference({"EUR"}) <= set(rows.fieldnames):
            raise ValueError
        data = {}
        for row in rows:
            day = date.fromisoformat(row["Date"]).isoformat()
            if day in data:
                raise ValueError
            rates = {"EUR": "1"}
            for code in TARGETS:
                if code == "EUR" or row[code] in ("", "N/A"):
                    continue
                x = Decimal(row[code])
                if not x.is_finite() or not Decimal("0.000001") < x < 100000:
                    raise ValueError
                rates[code] = str(x)
            data[day] = rates
        return data


@lru_cache(maxsize=2)
def _load(path, stamp, size):
    return json.loads(path.read_bytes())


def cache():
    path = _file()
    try:
        stat = path.stat()
        return _load(path, stat.st_mtime_ns, stat.st_size)
    except FileNotFoundError:
        return {"rates": {}, "updated": 0}
    except (ValueError, OSError):
        raise ServiceError(503, "无法读取历史汇率缓存，请管理员核对") from None


def refresh():
    with _lock:
        old = cache()
        if time.time() - old["updated"] < 21600:
            return {"through": max(old["rates"]), "cached": True}
        try:
            buf = bytearray()
            with httpx.stream("GET", URL, timeout=20, follow_redirects=False) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) > 2_000_000:
                        raise ValueError
            rates = parse(buf)
            if len(rates) < 4000 or max(rates) < max(old["rates"], default="") or any(
                    not prior.keys() <= rates.get(day, {}).keys() for day, prior in old["rates"].items()):
                raise ValueError
            payload = {"rates": rates, "updated": time.time(), "url": URL, "sha256": hashlib.sha256(buf).hexdigest()}
            path = _file()
            with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
                try:
                    json.dump(payload, f, separators=(",", ":"))
                    f.flush()
                    os.fsync(f.fileno())
                except Exception:
                    f.close()
                    os.unlink(f.name)
                    raise
            os.replace(f.name, path)
            return {"through": max(rates), "cached": False}
        except Exception:
            raise ServiceError(502, "ECB 历史汇率更新失败，保留上次有效报价") from None


class Display:
    def __init__(self, target, original):
        if (target and target not in TARGETS) or (original and original not in values.CURRENCIES) or (target and original):
            raise ServiceError(422, "请选择原报表币种分组或一种显示币种")
        self.target, self.original = target, original
        self.data = cache() if target else {}
        self.through = max(self.data.get("rates", {}), default="")
        self.rates = {}
        self.series = {}

    def quote(self, day, code):
        key = day, code
        if key not in self.rates:
            rate = None
            used = None
            if code == self.target:
                rate, used = Decimal(1), day
            elif code in values.CURRENCIES:
                # 超出缓存最新报价的工作日不能假定休市。周末也不得越过尚缺报价的周五。
                requested = date.fromisoformat(day)
                weekday = requested - timedelta(days=max(0, requested.weekday() - 4))
                if weekday.isoformat() > self.through:
                    self.rates[key] = None, None
                    return self.rates[key]
                # 周末和已被后续报价覆盖的休市日最多回溯 4 天，缺失币种不得跨日报价拼接。
                for n in range(5):
                    d = (date.fromisoformat(day) - timedelta(days=n)).isoformat()
                    rates = self.data["rates"].get(d)
                    if rates:
                        if code in rates and self.target in rates:
                            rate = Decimal(rates[self.target]) / Decimal(rates[code])
                            used = d
                        break
            self.rates[key] = rate, used
        return self.rates[key]

    def convert(self, day, code, amount):
        if amount is None:
            return None
        rate = self.quote(day, code)[0]
        if rate is None:
            return None
        return "0" if amount == 0 else str(Decimal(str(amount)) * rate)

    def evidence(self, rows):
        if not self.target:
            return {}
        entries = []
        for day, code in rows:
            rate, used = self.quote(day, code)
            entries.append({"day": day, "original": code, "rate_day": used, "rate": str(rate) if rate else None})
        return {"fx": {"source": "ECB", "target": self.target, "sha256": self.data.get("sha256"),
                           "missing": sum(not r["rate"] for r in entries), "quotes": entries}}


@contextmanager
def display(target="", original=""):
    state = Display(target, original)
    token = current.set(state)
    try:
        yield state
    finally:
        current.reset(token)
