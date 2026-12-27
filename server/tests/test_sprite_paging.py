"""本机会员分页和取消。全部使用合成账号与表格，禁止外连。"""

import asyncio
import json
from contextlib import nullcontext
from urllib.parse import parse_qs, urlsplit

import pytest

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import warehouse
from app.services.data_gateway import cache, member, site_browser, sprite_rank, sprite_research, sprite_terms
from app.services.data_gateway.web_query import ReadUnavailable
from app.services.warehouse import store

ASIN = "B0ABC01234"


@pytest.fixture
def grant(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(site_browser, "window", lambda *a, **k: nullcontext(None))
    monkeypatch.setattr(site_browser, "capture_session", lambda *a: {"cookies": []})
    member.connect_browser(member.SPRITE, json.dumps({"storage": {"cookies": []}}),
                           actor="admin", cap=None, on_demand=True, previous="")
    return member.permission(member.SPRITE)


def _sample(complete=True):
    row = sprite_terms.normalize({"term": "desk lamp", "volume": "123"})
    return {"rows": [row], "total": 1 if complete else 9, "complete": complete, "site": "US", "query": ASIN}


def test_same_account_new_grant_rejects_old_reader_and_write(grant, monkeypatch):
    async def replaced(*args, **kwargs):
        with member._db(True) as c:
            c.execute("UPDATE permissions SET changed=changed+1 WHERE source=?", (member.SPRITE,))
        return _sample()

    monkeypatch.setattr(member, "_browser", replaced)
    with pytest.raises(ServiceError, match="授权"):
        asyncio.run(sprite_terms.get(grant, ASIN, "US", reverse=True))
    addr = cache.address(member.SPRITE, grant["rev"], "web_reverse", ASIN.casefold(), "US")
    assert store.get(addr[0]) is None
    assert not store.observations(addr[0])


def test_partial_reverse_cannot_replace_complete_result(grant, monkeypatch):
    addr = cache.address(member.SPRITE, grant["rev"], "web_reverse", ASIN.casefold(), "US")
    assert cache.remember(addr, {"data": _sample()}, 1)
    monkeypatch.setattr(sprite_terms, "_read", lambda *args: _sample(False))
    with pytest.raises(ServiceError, match="完整"):
        asyncio.run(sprite_terms.get(grant, ASIN, "US", reverse=True, force=True))
    assert store.get(addr[0])[0]["data"] == _sample()
    assert store.get(addr[0])[1] == 1


def test_last_waiter_cancel_stops_only_unshared_fetch(grant, monkeypatch):
    async def run():
        started, stopped, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        claims = []

        async def read(source, cfg, claim, *args, **kwargs):
            claims.append(claim)
            try:
                started.set()
                await release.wait()
                return _sample()
            finally:
                stopped.set()

        monkeypatch.setattr(member, "_browser", read)
        tasks = [asyncio.create_task(sprite_terms.get(grant, ASIN, "US", reverse=True)) for _ in range(2)]
        try:
            await asyncio.wait_for(started.wait(), 3)
            tasks[0].cancel()
            with pytest.raises(asyncio.CancelledError):
                await tasks[0]
            assert not stopped.is_set() and len(claims) == 1
            tasks[1].cancel()
            with pytest.raises(asyncio.CancelledError):
                await tasks[1]
            await asyncio.sleep(0)
            assert stopped.is_set() and not sprite_terms._pending
        finally:
            release.set()
            await asyncio.sleep(0)

    asyncio.run(run())


class Page:
    def __init__(self):
        self.events = []

    def locator(self, *args):
        return self

    def count(self):
        return 1

    def evaluate(self, script):
        self.events.append("scroll")

    def click(self, **kwargs):
        self.events.append("next")

    def request_gc(self):
        self.events.append("gc")


def _rank(monkeypatch, pages, page):
    monkeypatch.setattr(sprite_rank, "_category_page", lambda *args: None)
    monkeypatch.setattr(sprite_rank, "_guard", lambda *args: None)
    monkeypatch.setattr(sprite_rank, "_batch", lambda *args, **kwargs: next(pages))
    monkeypatch.setattr(sprite_research, "_items", lambda rows, *args: rows)
    return sprite_rank.collect(page, "US", lambda: None, lambda *args: None, path="1:2")


def test_repeated_non_adjacent_category_page_is_rejected(monkeypatch):
    rows = ([{"path": "1:2", "category_rank": 10, "asin": asin}] for asin in ("A", "B", "A"))
    with pytest.raises(ReadUnavailable, match="重复"):
        _rank(monkeypatch, ((row, 3) for row in rows), Page())


def test_smaller_category_pages_keep_coverage_and_clean_heap(monkeypatch):
    page = Page()
    rows = ([{"path": "1:2", "category_rank": i + 1, "asin": f"A{i:09d}"}
             for i in range(n * 50, n * 50 + 50)] for n in range(21))
    batch = _rank(monkeypatch, ((row, 1050) for row in rows), page)
    assert batch["pages"] == 21 and batch["scanned"] == batch["available"] == 1050
    assert page.events.count("gc") == page.events.count("next") == 20
    assert page.events.index("gc") < page.events.index("next")


def test_supported_category_page_size_stops_at_sample_limit(monkeypatch):
    rows = ([{"path": "1:2", "category_rank": i + 1, "asin": f"A{i:09d}"}
             for i in range(n * 100, n * 100 + 100)] for n in range(20))
    batch = _rank(monkeypatch, ((row, 3000) for row in rows), Page())
    assert batch["pages"] == 20 and batch["scanned"] == 2000 and batch["available"] == 3000


def test_page_size_change_must_not_split_page(monkeypatch):
    monkeypatch.setattr(sprite_rank, "NODE_ROWS", 3)
    rows = ([{"path": "1:2", "category_rank": i + 1, "asin": f"A{i:09d}"}
             for i in range(n * 2, n * 2 + 2)] for n in range(2))
    with pytest.raises(ReadUnavailable, match="跨过"):
        _rank(monkeypatch, ((row, 100) for row in rows), Page())


def test_category_initial_request_uses_supported_page_size(monkeypatch):
    class Stop(Exception):
        pass

    class Navigation:
        def goto(self, url, **kwargs):
            params = parse_qs(urlsplit(url).query)
            assert params["size"] == ["100"]
            assert params["nodeIdPaths"] == ['["1:2"]'] and params["market"] == ["US"]
            raise Stop

    with pytest.raises(Stop):
        sprite_rank._category_page(Navigation(), "US", lambda: None, "1:2")

def test_reverse_pages_roundtrip_and_release_before_unpack(grant, monkeypatch):
    """合成两页经过实际读取、会话回写、压缩、解压、入库和缓存回查。"""
    from contextlib import contextmanager

    class Synthetic(Page):
        url = sprite_terms.REVERSE
        first = None

        def __init__(self):
            super().__init__()
            self.index = 0
            self.first = self

        def wait_for(self, **kwargs):
            pass

        def wait_for_timeout(self, *args):
            pass

        def input_value(self, **kwargs):
            return "US"

        def get_by_role(self, *args, **kwargs):
            return self

        def goto(self, *args, **kwargs):
            pass

        def click(self, **kwargs):
            self.index += 1
            self.url = sprite_terms.REVERSE + "?q=" + ASIN
            self.events.append("click")

        def locator(self, selector):
            if "ASIN" in selector:
                return Query()
            return self

        def evaluate(self, script):
            if not self.index:
                return None
            i = self.index
            return {"bounds": [i, i, 2], "rows": [{"term": f"word{i}", "volume": str(i * 100)}]}

    class Query:
        def wait_for(self, **kwargs):
            pass

        def fill(self, text):
            assert text == ASIN

        def input_value(self, **kwargs):
            return ASIN

    page = Synthetic()

    @contextmanager
    def window(*args, **kwargs):
        yield page
        page.events.append("closed")

    unpack = sprite_terms.zlib.decompress

    def observe(*args):
        assert "closed" in page.events
        return unpack(*args)

    monkeypatch.setattr(site_browser, "window", window)
    monkeypatch.setattr(sprite_terms.web_query, "_sprite_guard", lambda *a, **k: False)
    monkeypatch.setattr(sprite_terms.web_query, "wait_for_sprite", lambda *a: None)
    from types import SimpleNamespace
    monkeypatch.setattr(sprite_terms, "zlib", SimpleNamespace(compress=sprite_terms.zlib.compress, decompress=observe))
    fresh = asyncio.run(sprite_terms.get(grant, ASIN, "US", reverse=True))
    saved = asyncio.run(sprite_terms.get(grant, ASIN, "US", reverse=True))
    assert page.events == ["click", "gc", "click", "closed"]
    assert fresh["complete"] and fresh["total"] == 2
    assert [row["search_volume"] for row in fresh["rows"]] == [100, 200]
    assert saved == {**fresh, "cached": True}


def test_next_page_memory_pressure_preserves_snapshot(tmp_path, monkeypatch):
    unit = 1024**2
    for name, value in (("memory.high", 1450 * unit), ("memory.max", "max"), ("memory.swap.current", 20 * unit)):
        (tmp_path / name).write_text(str(value))
    (tmp_path / "memory.stat").write_text(f"anon {1200*unit}\nfile {250*unit}\nkernel {15*unit}\n")
    assert site_browser._headroom(tmp_path) == 215 * unit
    monkeypatch.setattr(site_browser.sys, "platform", "linux")
    monkeypatch.setattr(site_browser.Path, "read_text", lambda self: "0::/isolated")
    monkeypatch.setattr(site_browser, "_headroom", lambda group: 215 * unit)
    with pytest.raises(ReadUnavailable, match="未读完") as err:
        site_browser.check_page_capacity()
    assert err.value.stage == "capacity"
    monkeypatch.setattr(site_browser, "_headroom", lambda group: 320 * unit)
    site_browser.check_page_capacity()
