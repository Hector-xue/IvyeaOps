"""Windows 配对电脑单次只读长表。运行 python sprite_node.py --help 查看参数。"""
from __future__ import annotations

import argparse
import ctypes
import getpass
import json
import re
import sys
import time
import zlib
from urllib.parse import urlsplit

import httpx
import psutil

from app.core.errors import ServiceError
from app.services.data_gateway import member, site_browser, sprite_rank, sprite_terms, sprite_wire
from app.services.data_gateway.sprite_dispatch import _items


def unlocked():
    # Windows 锁屏/安全桌面或无权限时拒绝取数。普通终端用户使用交互桌面。
    if sys.platform != "win32":
        return False
    from ctypes import wintypes
    user = ctypes.WinDLL("user32")
    user.OpenInputDesktop.restype = wintypes.HANDLE
    user.CloseDesktop.argtypes = [wintypes.HANDLE]
    user.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                               wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    desktop = user.OpenInputDesktop(0, False, 0x0101)  # DESKTOP_SWITCHDESKTOP | DESKTOP_READOBJECTS
    if not desktop:
        return False
    try:
        name = ctypes.create_unicode_buffer(128)
        needed = wintypes.DWORD()
        return bool(user.GetUserObjectInformationW(desktop, 2, name, ctypes.sizeof(name), ctypes.byref(needed))
                    and name.value.casefold() == "default")
    finally:
        user.CloseDesktop(desktop)


def ensure(condition):
    if not condition:
        raise ServiceError(409, "读取取消、超时、锁屏、内存不足或返回字段需要核对")


def collect(storage, params, check, progress):
    query, site, kind = (params[k] for k in ("query", "site", "kind"))
    counts, batches = [], []
    def step(scanned, available):
        check()
        ensure(available is not None and scanned <= sprite_wire.LIMIT[kind])
        counts.append(scanned)
        progress(scanned, available)

    with site_browser.read_guard(check), site_browser.window(member.SPRITE, storage=storage) as page:
        check()
        if kind in sprite_wire.WORDS:
            data = sprite_terms._read(page, query, site, kind == "reverse", check, batches=batches,
                                      full=True, progress=step)
            ensure(data["complete"])
            rows, available = data["rows"], data["total"]
        else:
            filters = {"path": query} if kind == "category" else {"query": query}
            data = sprite_rank.collect(page, site, check, lambda _, n, total: step(n, total),
                                       batches=batches, **filters)
            rows, available = data["items"], data["available"]
        check()
    # 浏览器退出后再逐块展开，不与渲染器争用内存。
    for batch in batches:
        check()
        rows.extend(json.loads(zlib.decompress(batch)))
    return rows, counts[-1], available, len(counts)


def execute(post, task, site, storage, confirm):
    params = task["params"]
    tid = task["id"]
    ensure(re.fullmatch("t_[a-f0-9]{16}", tid))
    base = "tasks/" + tid + "/"
    kind = params["kind"]
    ensure(task["type"] == "member.sellersprite" and kind in sprite_wire.TABLES
           and params["site"] == site and set(params) == {"site", "kind", "expires", "query"})
    query = params["query"]
    ensure(_items("paired_" + kind, site, [query]) == [query])
    ensure(type(params["expires"]) is int and 0 < params["expires"] - time.time() <= member.TERMS_TIMEOUT)
    def report(action, **body):
        out = post(base + "report", {"kind": action, "body": body})
        ensure(out.get("cancel") is False)
        return out

    last = 0.0
    def check():
        nonlocal last
        ensure(unlocked() and params["expires"] > time.time() and psutil.virtual_memory().available >= 256 * 1024**2)
        if time.monotonic() - last > 2:
            report("check")
            last = time.monotonic()

    report("start")
    try:
        ensure(confirm(f"{site} · {kind} · {query}，允许本次只读查询和结果回传？输入 YES 确认 ") == "YES")
        check()
        def progress(scanned, available):
            report("sprite_progress", scanned=scanned, available=available)
        rows, scanned, available, pages = collect(storage, params, check, progress)
        keys = sprite_wire.TERM_FIELDS if kind in sprite_wire.WORDS else sprite_wire.RANK_FIELDS
        for offset in range(0, len(rows), 32):
            check()
            block = [{k: v for k, v in row.items() if k in keys} for row in rows[offset:offset+32]]
            for row in block:
                sprite_wire.validate(row, kind)
            ensure(report("sprite_rows", offset=offset, rows=block)["accepted"] == offset + len(block))
        check()
        result = {"provider": "sellersprite", "revision": 1, "site": site, "kind": kind, "query": query,
                  "pages": pages, "count": len(rows), "scanned": scanned, "available": available}
        ensure(post(base + "finish", {"ok": True, "result": result})["status"] == "done")
    except Exception:
        # 失败只传类别，不向服务器发送浏览器异常、网址或页面文字。
        post(base + "finish", {"ok": False})
        raise


def login(page):
    # 同步 Playwright 须持续处理路由事件，不能在浏览器打开时阻塞在终端输入。
    page.goto(site_browser.LOGIN[member.SPRITE], wait_until="domcontentloaded", timeout=24000)
    end = time.monotonic() + 300
    while time.monotonic() < end:
        ensure(unlocked())
        page.wait_for_timeout(500)
        if site_browser.view(page, member.SPRITE, True, [])["ready"]:
            try:
                return json.loads(site_browser.authorize(page, member.SPRITE))["storage"]
            except site_browser.LoginPending:
                continue
    raise ServiceError(408, "本机登录等待超时")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("origin", help="自己的工作台 HTTPS 源，例如 https://ops.example.org")
    cli.add_argument("site", choices=sorted(member.SITES))
    args = cli.parse_args()
    origin = urlsplit(args.origin)
    ensure(origin.scheme == "https" and origin.hostname and origin.username is None
           and origin.path in ("", "/") and not origin.query and not origin.fragment and unlocked())
    ensure(sys.stdin.isatty())
    token = getpass.getpass("专用配对电脑令牌（不会保存） ")
    ensure(re.fullmatch(r"ivnode_[A-Za-z0-9_-]{43}", token))
    sys.stdout.write("请在本机浏览器中完成登录。登录后自动收起，查询前还需本人确认。\n")
    with site_browser.window(member.SPRITE, native=True) as page:
        storage = login(page)
    with httpx.Client(base_url=args.origin.rstrip("/") + "/api/desk-node/", trust_env=False,
                      headers={"Authorization": "Bearer " + token}, timeout=30) as client:
        def post(path, body):
            return client.post(path, json=body).raise_for_status().json()

        ensure(unlocked())
        hello = {"platform": sys.platform, "version": "sprite-1", "types": ["member.sellersprite"],
                 "apps": [], "locked": False,
                 "member_scopes": [f"sellersprite:{k}:{args.site}" for k in sorted(sprite_wire.TABLES)]}
        post("hello", hello)
        sys.stdout.write("在工作台的「我的账号」中授权该电脑，并在 10 分钟内提交一张长表。\n")
        end = time.monotonic() + 600
        try:
            while time.monotonic() < end:
                ensure(unlocked())
                job = post("poll?wait=10", {})["task"]
                if job:
                    execute(post, job, args.site, storage, input)
                    sys.stdout.write("回执已接收，请在工作台核对入仓结果。\n")
                    return
            sys.stdout.write("等候超时，未查询。\n")
        finally:
            # 让服务端接收终态、核对本地写入。此后不再领单，节点心跳自动过期。
            if not unlocked():
                post("hello", {**hello, "locked": True})


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit(f"读取未完成（{type(exc).__name__}）。请在工作台核对任务，勿自动重试。")
