"""一次性登录窗口。每个窗口的浏览器对象始终留在同一线程。"""
from __future__ import annotations

import logging
import os
import secrets
import sys
import threading
import time
from concurrent.futures import Future, TimeoutError
from queue import Empty, Queue
from urllib.parse import urlsplit

from app.core.errors import ServiceError
from . import member, site_browser, state

logger = logging.getLogger(__name__)
TTL = 300
_lock = threading.Lock()
_active = {}
_KEYS = {"Tab", "Shift+Tab", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown",
         "Enter", "Backspace", "Delete", "Home", "End", "Control+a"}


def native_window(origin):
    try:
        address = urlsplit(origin)
        if not address.hostname or address.username is not None or address.path or address.query or address.fragment:
            raise ValueError
    except ValueError:
        raise ServiceError(403, "请从工作台打开登录页") from None
    local = address.hostname in ("localhost", "127.0.0.1", "::1")
    if address.scheme != "https" and not (local and address.scheme == "http"):
        raise ServiceError(403, "请用 HTTPS 或在运行工作台的电脑上打开本机地址后登录")
    return local and (sys.platform in {"win32", "darwin"} or bool(os.environ.get("DISPLAY") and os.geteuid()))


def _events(values):
    if not isinstance(values, list) or len(values) > 50:
        raise ServiceError(422, "登录窗口操作过多")
    for pair in values:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ServiceError(422, "无效的登录操作")
        op, v = pair
        if op in ("click", "move", "up", "down") and isinstance(v, list) and len(v) == 2 and all(
                type(n) is int and 0 <= n < limit for n, limit in zip(v, (1160, 710))):
            yield op, v
        elif op == "scroll" and type(v) is int and abs(v) <= 1200:
            yield op, v
        elif op == "key" and isinstance(v, str) and v in _KEYS:
            yield op, v
        elif op == "text" and isinstance(v, str) and len(v) <= 256 and v.isprintable():
            yield op, v
        else:
            raise ServiceError(422, "只接受登录窗口内的输入操作")


class Login:
    def __init__(self, source, actor, origin, native, mobile):
        self.source, self.actor, self.origin = source, actor, origin
        self.native, self.mobile = native, mobile
        self.key = secrets.token_urlsafe(24)
        self.until = time.monotonic() + TTL
        self.queue = Queue()
        self.closed = threading.Event()
        self.busy = threading.Lock()
        with state.db() as c:
            self.previous = member._get(c, source)["rev"]

    def close(self):
        self.closed.set()
        with _lock:
            _active.pop(self.key, None)
        self.queue.put(None)

    def run(self):
        future = None
        stage = "start"
        pending = 0
        try:
            task = self.queue.get(timeout=10)
            if not task:
                return
            payload, future = task
            with site_browser.window(self.source, native=self.native, mobile=self.mobile) as page:
                page.goto(site_browser.LOGIN[self.source], wait_until="domcontentloaded", timeout=24000)
                ready = False
                stage = "view"
                while not self.closed.is_set() and time.monotonic() < self.until:
                    if payload.get("approve") is True:
                        stage = "approve"
                        try:
                            if not ready:
                                raise site_browser.LoginPending("not_ready")
                            session = site_browser.authorize(page, self.source)
                        except site_browser.LoginPending as exc:
                            # 保留原来的浏览器与过期时间。下一步只刷新画面，用户须再次确认。
                            logger.info("web login source=%s stage=approve resume=%s", self.source, exc.reason)
                            ready = False
                            if self.native:
                                site_browser.return_to_workbench(page, restore=True)
                            future.set_result({"resume": True, "detail": exc.detail})
                        else:
                            if self.closed.is_set() or time.monotonic() >= self.until:
                                break
                            stage = "save"
                            revision = member.connect_browser(
                                self.source, session, actor=self.actor, cap=payload["cap"],
                                on_demand=payload["on_demand"], previous=self.previous,
                            )
                            future.set_result({"connected": True, "revision": revision})
                            return
                    else:
                        stage = "view"
                        result = site_browser.view(page, self.source, self.native, payload.get("events", []))
                        pending = pending + 1 if result.get("pending") else 0
                        if pending >= 4:
                            raise ServiceError(504, "网站连续多次未能显示登录页面，请稍后重试")
                        ready = result["ready"]
                        if ready and self.native:
                            site_browser.return_to_workbench(page)
                        future.set_result({**result, "id": self.key})
                    task = payload = result = None
                    task = self.queue.get(timeout=max(0, self.until - time.monotonic()))
                    if not task:
                        return
                    payload, future = task
        except Empty:
            pass
        except ServiceError as exc:
            logger.info("web login source=%s stage=%s status=%s", self.source, stage, exc.status_code)
            if future and not future.done():
                future.set_exception(ServiceError(exc.status_code, exc.detail))
        except Exception as exc:
            logger.info("web login source=%s stage=%s error=%s", self.source, stage, type(exc).__name__)
            # Playwright 异常可能回显页面内容、键盘事件或 URL，不能交给日志或前端。
            if future and not future.done():
                future.set_exception(ServiceError(409, "未能打开或继续网页登录，请检查网站连接后重试"))
        finally:
            self.close()
            if future and not future.done():
                future.set_exception(ServiceError(409, "登录窗口已关闭，请重新登录"))

    def ask(self, payload):
        if not self.busy.acquire(False):
            raise ServiceError(409, "登录窗口正在处理上一次操作")
        try:
            future = Future()
            self.queue.put((payload, future))
            return future.result(timeout=50)
        except TimeoutError:
            logger.warning("web login source=%s timeout", self.source)
            self.close()
            raise ServiceError(504, "登录窗口超时，请重试") from None
        finally:
            self.busy.release()


def command(source, actor, origin, payload):
    native = native_window(origin)
    member.registered(source)
    if not actor or not isinstance(payload, dict):
        raise ServiceError(403, "请使用管理员账号登录工作台")
    action = payload.get("action")
    if action == "start":
        login = Login(source, actor, origin, native, payload.get("mobile") is True)
        with _lock:
            if any(s.source == source for s in _active.values()):
                raise ServiceError(409, "这个网站已有登录窗口。请返回原窗口，或等五分钟后重试")
            _active[login.key] = login
        threading.Thread(target=login.run, name="warehouse-login", daemon=True).start()
        return login.ask({})
    with _lock:
        login = _active.get(str(payload.get("id") or ""))
    if not login or (login.actor, login.source, login.origin) != (actor, source, origin):
        raise ServiceError(410, "登录窗口已失效，请重新登录")
    if action == "cancel":
        login.close()
        return {"closed": True}
    if time.monotonic() >= login.until:
        raise ServiceError(410, "登录窗口已过期，请重新登录")
    if action == "approve":
        cap, demand = payload.get("cap", 10), payload.get("on_demand", False)
        if (payload.get("approved") is not True or type(cap) is not int or not 1 <= cap <= 40
                or type(demand) is not bool or (demand and source not in member.LABELS)):
            raise ServiceError(422, "请核对授权及每日上限")
        return login.ask({"approve": True, "cap": cap, "on_demand": demand})
    if action == "view":
        if native and payload.get("events"):
            raise ServiceError(422, "请直接在打开的网站内完成登录")
        return login.ask({"events": list(_events(payload.get("events", [])))})
    raise ServiceError(422, "未知的登录操作")
