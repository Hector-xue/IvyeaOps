"""工作台自己的会员浏览器。每次登录都是空窗口，取数只装载该来源当前授权的会话。"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import os
import re
import shlex
import shutil
import sys
import tempfile
import time
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

from app.core.errors import ServiceError
from . import web_query

LOGIN = {
    "web:sellersprite": "https://www.sellersprite.com/cn/w/user/login",
    "web:helium10": "https://members.helium10.com/user/signin",
    "web:lingxing": "https://erp.lingxing.com/",
}
# 只跟随站内正常工具链接。登录后的菜单优先于固定入口，绝不接受客户端提供的网址。
TOOLS = {
    "sellersprite": {"asin": ("Competitor Lookup|查竞品|竞品查询", "/v3/competitor-lookup"),
                     "keyword": ("Keyword Mining|关键词挖掘", "/v3/keyword-miner")},
    "helium10": {"asin": ("Black Box", "/black-box"), "keyword": ("Magnet|Cerebro and Magnet", "/magnet")},
    "lingxing": {"asin": ("Listing|Listing列表|Listing 列表|商品列表", "/erp/listing")},
}
_DOMAINS = {"sellersprite": "sellersprite.com", "helium10": "helium10.com", "lingxing": "lingxing.com"}
# 登录页的样式、图片与站点使用的验证服务。第三方不得成为主页面。
_ASSETS = ("distributetop.com", "lingxingerp.com", "captcha.qcloud.com", "captcha.gtimg.com", "cdn.prod.website-files.com", "alicdn.com", "aliyuncs.com", "ssl-images-amazon.com", "cloudfront.net",
           "googleapis.com", "gstatic.com", "recaptcha.net", "google.com", "geetest.com", "geevisit.com",
           "hcaptcha.com", "challenges.cloudflare.com", "captcha-delivery.com", "amazonaws.com", "amazon.com",
           "jsdelivr.net", "sellersprite.cn", "h10.me", "fontawesome.com", "bootstrapcdn.com")
_EXCLUDE = re.compile(r"password|passwd|pwd|remember|loginform|accountinfo|profile|history|analytics|formdata", re.I)


class SessionReview(ServiceError):
    """供应商限制或身份未确认。暂停使用，保留密文等待本人处理。"""


# 只看可见告警和独立错误页。表格中的商品名、搜索词以及未授权的其他菜单不能证明撤权。
_LX_DENIED = re.compile(
    r"店铺授权异常(?:提醒)?|authorization revoked|(?:店铺|账号|账户)?(?:权限|授权)(?:已经?)?(?:失效|变更|变化|过期|到期|被?撤销|被?收回)"
    r"|无权(?:限|访问|查看|操作|[，。！]|$)|没有(?:访问|查看|操作)?权限|未获授权|权限不足|拒绝访问|访问被拒"
    r"|(?:账号|账户)(?:已被?|被)(?:停用|禁用|冻结)|密码(?:已经?被?)(?:修改|更改|变更|重置)"
    r"|access denied|403\s*forbidden|permission denied|insufficient permissions?|password (?:has been |was )?(?:changed|reset)",
    re.I,
)


def lingxing_permission_notices(page):
    notices = page.locator(
        '[role="alert"]:visible,[role="dialog"]:visible,.el-dialog:visible,.el-message:visible,'
        '.el-notification:visible,.el-message-box:visible,.alert-danger:visible,.el-message--error:visible,'
        '.el-notification--error:visible,h1:visible,h2:visible'
    ).filter(has_text=_LX_DENIED)
    # 403 页面可能只有一句文字，没有对话框或分页。
    plain = page.locator(
        "body:visible:not(:has(*)),body>:is(div,main):only-child:visible:not(.no-auth):not(:has(*))"
    ).filter(
        has_text=re.compile(r"^\s*(?:403\s*[-:：]?\s*)?(?:" + _LX_DENIED.pattern + r"|无权)[。！.!]?\s*$", re.I))
    return page.locator(".store-auth-alert-dialog:visible").or_(notices).or_(plain)


LX_PERMISSION_REVIEW = "领星店铺授权或账号权限异常，已暂停读取，请本人核对授权"
_WITHDRAWN = re.compile(
    r"撤销|收回|冻结|禁用|停用|密码.*(?:修改|更改|重置)|revoked|password (?:has been |was )?(?:changed|reset)",
    re.I,
)


def check_lingxing_permission(page):
    notices = lingxing_permission_notices(page)
    if notices.count():
        if notices.filter(has_text=_WITHDRAWN).count():
            raise SessionReview(409, "领星提示撤权或账号安全变更，已暂停读取，请本人核对")
        raise SessionReview(409, LX_PERMISSION_REVIEW)


def check_warning(exc):
    # 配对端协议将 HTTP/业务 429、401、403 及安全提示合并。DOM 警告也包含限频。
    if any(hint in str(exc) for hint in ("访问受限", "账号警告")):
        raise SessionReview(409, "网站限制访问或需要验证，已暂停查询并保留会话，请本人核对") from None


class LoginExpired(SessionReview):
    """登录已失效，停止联网。与授权撤销、身份不符及风控复核分开处理。"""


class LoginPending(SessionReview):
    """仅在当前登录窗口可继续时使用。不得将登录输入或页面文字带出窗口。"""

    def __init__(self, reason):
        detail = "网站尚未保留登录状态，请在网站完成验证。" if reason == "storage" else "网站还在确认登录状态，请在原窗口继续。"
        super().__init__(409, detail)
        self.reason = reason


def _under(name, domain):
    return name == domain or name.endswith("." + domain)


def _url_allowed(provider, url, main=True):
    from ivyea_agent.desk.member import mapping
    try:
        u = urlsplit(url)
        if u.scheme != "https" or u.username is not None or u.port not in (None, 443) or not u.hostname:
            return False
    except ValueError:
        return False
    if main:
        return u.hostname in mapping.SOURCES[provider]["hosts"]
    return any(_under(u.hostname, d) for d in (_DOMAINS[provider], *_ASSETS))


# 只有 ERP「广告」菜单的只读报表任务能打开这个窗口。普通登录、查询的站点规则保持不变。
ADS_ORIGIN = "https://ads.lingxing.com"
CAMPAIGN_PATH = "/ad_report/profile/campaign/index"
TARGET_PATH = "/ad_report/profile/target/index"
TERM_PATH = "/ad_report/analyze/search_term/index"
SP_SEARCH = "/ad_report/search_term_st/profile/index"
SP_PRODUCTS = "/ad_report/ad/profile/index"
SP_CREATE = "/ad_report/campaign/generate/index"
SP_DETAIL = "/ad_report/analyze/search_term_keyword/index"
SP_SKU = "/ad_report/analyze/search_term_product_ad/index"


def operation_path(url,ads):
    try:
        u=urlsplit(url)
        if u.scheme!="https" or u.fragment or ".." in u.path or "%" in u.path:
            return False
        if ads:
            return u.netloc=="ads.lingxing.com" and bool(ads_path(url) or
                re.fullmatch(r"/ad_report/(?:campaign|ad_group|ad|target|keyword|negative_keyword)/(?:generate|create|index|search_term|negative|keyword|product|detail)/index",u.path))
        return u.netloc=="erp.lingxing.com" and bool(re.fullmatch(r"/erp/(?:[\w-]+/)*(?:listing|publish|listingPublish|listingEdit|publishListing)(?:/[\w-]+)*/?",u.path,re.I))
    except ValueError:
        return False

def performance_file(url):
    try:
        u = urlsplit(url)
        name = unquote(u.path).rsplit("/", 1)[-1]
        return (u.scheme == "https" and u.netloc == "report-dl.lingxing.com"
                and "产品表现" in name and name.endswith(".xlsx"))
    except ValueError:
        return False


# 下载中心按北京时间记录生成时间，默认筛选的末日却来自浏览器本地日历。
REPORT_ZONE = "Asia/Shanghai"


def ads_path(url):
    try:
        u = urlsplit(url)
        if u.scheme == "https" and u.netloc in ("ads.lingxing.com", "ads.lingxing.com:443"):
            if u.path in ("/erp/login", "/home", CAMPAIGN_PATH, TARGET_PATH, TERM_PATH, SP_SEARCH, SP_PRODUCTS, SP_DETAIL, SP_SKU):
                return u.path
    except ValueError:
        pass
    return ""


@contextmanager
def _launch_options(driver, native):
    from app.core.browser_path import _browser_bin
    binary = _browser_bin()
    if not binary and sys.platform.startswith("linux"):
        bundled = Path("/opt/ivyea-browsers")
        binary = next((str(f) for f in sorted(bundled.glob("chromium-*/chrome-linux*/chrome"), reverse=True)
                       if os.access(f, os.X_OK)), None)
    if not binary and Path(driver.chromium.executable_path).is_file():
        binary = driver.chromium.executable_path
    if not binary:
        raise ServiceError(503, "工作台缺少内置浏览器，请更新工作台。已连接的接口仍可用")
    opts = {"headless": not native, "executable_path": binary, "chromium_sandbox": True, "timeout": 20000}
    # 服务可能以 root 运行。只让无特权的浏览器进程访问临时用户目录，保留 Chromium 沙箱。
    if not sys.platform.startswith("linux") or os.geteuid():
        yield opts
        return
    import pwd
    user = pwd.getpwnam("nobody")
    priv = shutil.which("setpriv")
    if not priv:
        raise ServiceError(503, "当前服务器无法隔离网页登录，请检查工作台运行环境")
    with tempfile.TemporaryDirectory(prefix="ivyea-web-", dir="/var/tmp") as tmp:
        folder = Path(tmp)
        home = folder / "home"
        home.mkdir(mode=0o700)
        os.chown(home, user.pw_uid, user.pw_gid)
        launcher = folder / "browser"
        # Playwright 用管道连接浏览器。替换它生成的 root 私有目录，保持调试端口关闭。
        launcher.write_text(
            '#!/bin/bash\nset -eu\ncd "$HOME"\nargs=()\nfor arg in "$@"; do\n'
            '  case "$arg" in --user-data-dir=*) arg="--user-data-dir=$HOME/profile";; esac\n'
            '  args+=("$arg")\ndone\n'
            f'exec {shlex.quote(priv)} --reuid={user.pw_uid} --regid={user.pw_gid} --clear-groups '
            f'{shlex.quote(binary)} "${{args[@]}}"\n', encoding="utf-8")
        launcher.chmod(0o755)
        folder.chmod(0o711)
        yield {**opts, "executable_path": str(launcher), "env": {
            "HOME": str(home), "TMPDIR": str(home), "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
        }}


_readers = threading.BoundedSemaphore(1)
_reader = threading.local()


@contextmanager
def read_guard(check):
    previous = getattr(_reader, "check", None)
    _reader.check = check
    try:
        yield
    finally:
        _reader.check = previous


@contextmanager
def _slot(background):
    if not background:
        yield
        return
    check = getattr(_reader, "check", None)
    # 有派发记录的查询按其自身截止时间排队，等待期间同样响应撤权与取消。
    if check:
        while not _readers.acquire(timeout=0.25):
            check()
    elif not _readers.acquire(timeout=10):
        raise web_query.ReadUnavailable(409, "浏览器繁忙，等待超时，请稍后重试", "capacity")
    try:
        if check:
            check()
        yield
    finally:
        _readers.release()


def _headroom(group):
    # 只计算本单元的非文件缓存压力。被换出的匿名页在翻页或 GC 时仍会调回。
    limits = [(group / name).read_text().strip() for name in ("memory.high", "memory.max")]
    ceiling = min((int(n) for n in limits if n.isdecimal()), default=None)
    if ceiling is None:
        return None
    stat = dict(line.split() for line in (group / "memory.stat").read_text().splitlines())
    swap = group / "memory.swap.current"
    used = int(stat["anon"]) + int(stat.get("shmem", 0)) + int(stat.get("kernel", 0))
    if swap.exists():
        used += int(swap.read_text())
    return ceiling - used


def check_page_capacity():
    """避免在低内存单元中同时保留旧表、框架状态和下一张表。"""
    if not sys.platform.startswith("linux"):
        return
    try:
        name = next((line[3:] for line in Path("/proc/self/cgroup").read_text().splitlines()
                     if line.startswith("0::/")), None)
        if not name or ".." in Path(name).parts:
            return
        free = _headroom(Path("/sys/fs/cgroup") / name.lstrip("/"))
    except (OSError, ValueError, KeyError):
        # 无可见的 cgroup v2 控制器时仍受原任务时限及系统限制。
        return
    if free is not None and free < 256 * 1024**2:
        raise web_query.ReadUnavailable(503, "翻页内存不足，本次未读完，已保留上次结果", "capacity")


def grid_signature(rows):
    # 跨页只保存可比较的指纹，不继续持有整张旧表。
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).digest()


def prepare_sprite_page(page, check):
    # 上一页的临时对象先交还渲染器。实际翻页前再核对原容量阈值和授权。
    check()
    page.request_gc()
    check_page_capacity()
    check()


def _check_storage(provider, storage):
    # new_context 在挂载路由守卫前就装入状态，必须在这里核对恢复来源。
    from ivyea_agent.desk.member import mapping

    origins = {"https://" + host for host in mapping.SOURCES[provider]["hosts"]}
    try:
        valid = (isinstance(storage, dict)
                 and all(item["origin"] in origins and not item.get("indexedDB")
                         for item in storage.get("origins", []))
                 and all(_under(cookie["domain"].lstrip("."), _DOMAINS[provider])
                         for cookie in storage.get("cookies", [])))
    except (TypeError, AttributeError, KeyError):
        valid = False
    if not valid:
        raise SessionReview(503, "会话与当前网页来源不符，已停止恢复，请核对授权记录")


def _watch_reader(browser, marker, check):
    """只在授权不再有效且正常退出受阻时回收本次读取专属的 Chromium。"""
    import psutil
    from playwright.sync_api import Error as BrowserError

    log = logging.getLogger(__name__)
    stop = threading.Event()
    try:
        session = browser.new_browser_cdp_session()
        try:
            rows = session.send("SystemInfo.getProcessInfo")["processInfo"]
        finally:
            session.detach()
        pid, = [item["id"] for item in rows if item["type"] == "browser"]
        process = psutil.Process(pid)
        owner = psutil.Process()
    except (BrowserError, psutil.Error, OSError, KeyError, TypeError, ValueError):
        log.warning("Cannot identify reader process. Cooperative cleanup only")
        return stop.set

    def watch():
        while not stop.wait(0.5):
            try:
                check()
            except ServiceError:
                break
            except Exception as exc:
                # 锁等待、临时读失败均非已撤权证据，不能据此强制退出。
                log.warning("Reader lease unavailable (%s)", type(exc).__name__)
                continue
        if stop.wait(1):
            return
        try:
            # 直接从本次浏览器获取 PID，不按名字或端口搜索。再核对启动参数、
            # 私有管道、父进程链及创建时间。psutil.kill 也检查 PID 是否复用。
            args = process.cmdline()
            if (marker not in args or "--remote-debugging-pipe" not in args
                    or any(arg.startswith("--type=") for arg in args)
                    or owner not in process.parents() or not process.is_running()):
                log.warning("Reader ownership not verified. Cooperative cleanup only")
                return
            if not stop.is_set():
                process.kill()
                log.warning("Closed stalled browser after reader lease expired")
        except psutil.NoSuchProcess:
            return
        except (psutil.Error, OSError) as exc:
            log.warning("Reader cleanup pending (%s)", type(exc).__name__)

    threading.Thread(target=watch, name="sprite-read-guard", daemon=True).start()
    return stop.set


@contextmanager
def window(source, *, storage=None, native=False, mobile=False, campaign=False, report_download=False, operator=False):
    from app.core.browser_driver import activate_driver
    from playwright.sync_api import Error as BrowserError, sync_playwright
    activate_driver()
    allow_ads = campaign and source == "web:lingxing" and storage is not None and not native
    operator = operator and source == "web:lingxing" and storage is not None and not native
    report = report_download and source == "web:lingxing" and storage is not None and not native
    provider = source.split(":")[1]
    if storage is not None:
        _check_storage(provider, storage)
    reading = storage is not None and not operator and not native and provider in ("lingxing", "sellersprite")
    with _slot(storage is not None and not operator), sync_playwright() as driver, _launch_options(driver, native) as opts:
        if report and "env" in opts:
            # 沙箱进程不能写入 Playwright 的 root 私有临时目录。
            opts["downloads_path"] = str(Path(opts["env"]["HOME"]) / "reports")
        if reading and provider == "sellersprite":
            # 无图片的后台读取避免触发懒加载失败循环，降低渲染器内存占用。
            opts["args"] = [*opts.get("args", []), "--blink-settings=imagesEnabled=false",
                            "--disable-smooth-scrolling", "--js-flags=--optimize-for-size"]
        check = getattr(_reader, "check", None) if reading and provider == "sellersprite" else None
        if check:
            marker = "--ivyea-reader=" + secrets.token_hex(16)
            opts["args"].append(marker)
        browser = driver.chromium.launch(**opts)
        stop_watch = None
        try:
            if check:
                stop_watch = _watch_reader(browser, marker, check)
            compact = not native and storage is None
            viewport = {"width": 1440, "height": 900} if storage is not None else {"width": 1160, "height": 710}
            if compact:
                viewport = {"width": 360 if mobile else 440, "height": 594 if provider == "sellersprite" else 710}
            ctx = browser.new_context(accept_downloads=report, service_workers="block", storage_state=storage,
                                      timezone_id=REPORT_ZONE if report else None,
                                      locale="zh-CN", viewport=viewport)
            def route(r):
                req = r.request
                if reading and req.resource_type in ("image", "media"):
                    r.abort()
                    return
                try:
                    main = req.is_navigation_request() and req.frame.parent_frame is None
                except BrowserError:
                    # 弹窗第一次导航时，Playwright 还没有对应 frame。按主页面验证。
                    main = True
                # URL 重定向同样经过下方的页面检查。登录页以外无外部导航入口。
                if main and operator:
                    if operation_path(req.url, allow_ads) or (allow_ads and req.url==LOGIN[source]+"erp/home"):
                        r.continue_()
                    else:
                        r.abort()
                    return
                if _url_allowed(provider, req.url, main) or (main and allow_ads and ads_path(req.url)) or (main and report and performance_file(req.url)):
                    r.continue_()
                else:
                    r.abort()
            ctx.route("**/*", route)
            # Playwright 默认截留匹配的 WebSocket，只有显式 connect_to_server 才会外连。
            # 1.60 的这个回调运行在调度协程中，在此同步 close 会让调度线程自旋。
            ctx.route_web_socket("**/*", lambda _socket: None)
            page = ctx.new_page()
            page.set_default_timeout(4500)
            if allow_ads:
                def on_popup(pop):
                    if len(ctx.pages) != 2 or (pop.url not in ("", "about:blank") and not ads_path(pop.url)):
                        pop.close()
                        return
                    pop.on("popup", lambda child: child.close())
                page.on("popup", on_popup)
            elif report:
                # 下载中心用空白弹窗启动浏览器下载，提前关闭会取消 XLSX。
                def on_download(pop):
                    if len(ctx.pages) != 2 or pop.url not in ("", "about:blank") and not performance_file(pop.url):
                        pop.close()
                        return
                    pop.on("popup", lambda child: child.close())
                page.on("popup", on_download)
            elif not operator:
                page.on("popup", lambda pop: pop.close())
            try:
                yield page
            except (ServiceError, BrowserError):
                # 部分页面会先跳转或等待分页超时。不能把同时出现的权限拒绝当作普通掉线。
                if reading and provider == "lingxing":
                    for tab in ctx.pages:
                        try:
                            if not tab.is_closed() and (_url_allowed(provider, tab.url) or ads_path(tab.url)):
                                check_lingxing_permission(tab)
                        except BrowserError:
                            continue  # 窗口已切换，保留原来的失败。
                raise
            finally:
                if browser.is_connected():
                    ctx.close()
        finally:
            try:
                if browser.is_connected():
                    browser.close()
            except BrowserError:
                if browser.is_connected():
                    raise
            finally:
                if stop_watch:
                    stop_watch()


def capture_session(provider, page):
    """保留站内会话，排除第三方身份和记住密码等表单偏好。绝不读取网页输入值。"""
    if provider == "lingxing":
        # Listing 及重新登录也须在保存结果前核对，不能复用带拒绝提示的旧表格。
        check_lingxing_permission(page)
    raw = page.context.storage_state()
    cookies = [c for c in raw["cookies"] if _under(c["domain"].lstrip("."), _DOMAINS[provider])
               and not _EXCLUDE.search(c["name"]) and not _EXCLUDE.search(c["value"])]
    origins = []
    for item in raw["origins"]:
        if _url_allowed(provider, item["origin"]):
            values = [v for v in item["localStorage"] if not _EXCLUDE.search(v["name"])
                      and not _EXCLUDE.search(v["value"]) and len(v["value"]) <= 65536]
            if values:
                origins.append({"origin": item["origin"], "localStorage": values})
    if not cookies and not origins:
        raise LoginPending("storage")
    return {"cookies": cookies, "origins": origins}


def tool_link(page, provider, kind):
    """只接受工具菜单中唯一的站内路径。折叠菜单也可能已放入 DOM。"""
    from ivyea_agent.desk.member import mapping
    names, _ = TOOLS[provider][kind]
    paths = {
        "sellersprite": {"asin": "competitor-lookup", "keyword": "keyword-miner"},
        "helium10": {"asin": "black-?box", "keyword": "magnet|cerebro"},
        "lingxing": {"asin": "listing"},
    }
    links = page.locator("a[href]").filter(has_text=re.compile(r"^\s*(?:" + names + r")\s*$", re.I))
    choices = set()
    hrefs = links.evaluate_all("els=>els.slice(0, 9).map(a=>a.href)")
    if len(hrefs) > 8:
        return None
    for href in hrefs:
        if not isinstance(href, str):
            continue
        try:
            address = mapping.page_path(provider, href)
        except ValueError:
            continue
        if re.search(paths[provider][kind], address, re.I):
            choices.add(address)
    return next(iter(choices)) if len(choices) == 1 else None


def _tools(page, provider):
    from ivyea_agent.desk.member import mapping
    root = "https://" + mapping.SOURCES[provider]["hosts"][0]
    return {kind: tool_link(page, provider, kind) or mapping.page_path(provider, root + path)
            for kind, (_, path) in TOOLS[provider].items()}


def _login_state(page, provider):
    """需要登录后独有的导航或账号菜单。空白页、登录表单和验证页不能作为依据。"""
    if page.is_closed() or not _url_allowed(provider, page.url):
        return "closed"
    if page.locator('input[type=password]:visible,input[autocomplete="one-time-code"]:visible,iframe[src*="captcha" i]:visible').count():
        return "form"
    address = urlsplit(page.url)
    path = address.path + "/" + address.fragment.split("?", 1)[0].lstrip("/")
    if re.search(r"/(login|signin|sign-in|register|verify|mfa|challenge|two-factor)(?:/|$)", path, re.I):
        return "login"
    markers = {
        "lingxing": "店铺管理|业务报表|订单管理|运营日志|我的店铺|销售看板|店铺授权|Listing|Store Management",
        "sellersprite": "会员中心|个人中心|我的套餐|我的账号|My Account|Member Center|User Center",
        "helium10": "My Account|My Dashboard|My List|My Products|我的账户|我的产品",
    }
    text = page.locator("body").inner_text(timeout=2000)
    if re.search(r"未登录|登录过期|账号异常|人机验证|安全验证|请先登录|请重新登录|请输入.{0,8}验证码|"
                 r"verify you are human|sign in to continue|session (?:has )?expired|"
                 r"enter (?:the |your )?verification code|two[- ]factor authentication", text, re.I):
        return "verification"
    if provider == "lingxing":
        # 登录后可能只有折叠的一级导航，销售菜单里的 Listing 要悬停才出现。
        labels = set(text.split())
        if {"首页", "销售"} <= labels and len(labels & {"FBA", "仓库", "采购", "统计", "产品"}) >= 2:
            return "ready"
        # 小窗口会折叠菜单。必须同时是 ERP 业务路由和多个可见的后台导航项。
        if (re.search(r"/erp/(?:home|(?:[^/]+/)?listing)(?:/|$)", path, re.I)
                and page.locator(".ak-sidebar-item:visible").count() >= 2):
            return "ready"
    if provider == "sellersprite":
        account = page.locator("button.profile-trigger:visible")
        if account.count() == 1:
            label = account.inner_text().strip()
            if label and not re.search(r"登录|注册|login|sign[ -]?(?:in|up)|log in|guest|游客|加载", label, re.I):
                return "ready"
    if re.search(r"(?:^|\n)\s*(?:退出登录|退出登陆|Sign Out|Log Out|" + markers[provider] +
                 r")\s*(?:\n|$)", text, re.I) or page.locator(
            'a[href*="/logout" i]:visible,a[href*="/signout" i]:visible,[data-testid="user-menu"]:visible').count():
        return "ready"
    return "navigation"


def logged_in(page, provider):
    return _login_state(page, provider) == "ready"


def transient_error(exc):
    from playwright.sync_api import Error, TimeoutError
    return isinstance(exc, TimeoutError) or (isinstance(exc, Error) and any(hint in str(exc) for hint in (
        "Execution context was destroyed", "because of a navigation", "Cannot find context",
        "Protocol error (Page.captureScreenshot): Unable to capture screenshot",
        "net::ERR_", "Frame was detached", "Target page, context or browser has been closed",
    )))


def view(page, source, native, events):
    try:
        return _view(page, source, native, events)
    except Exception as exc:
        if not transient_error(exc) or page.is_closed() or not _url_allowed(source.split(":")[1], page.url):
            raise
        # 点击登录后可能正好切页、页面字体迟到。只刷新后续画面，绝不重放用户操作。
        return {"native": native, "ready": False, "domain": urlsplit(page.url).hostname, "pending": True}


def _view(page, source, native, events):
    provider = source.split(":")[1]
    if page.is_closed():
        raise ServiceError(409, "登录窗口已关闭，请重新登录")
    if not _url_allowed(provider, page.url):
        raise ServiceError(409, "未能打开指定网站的登录页，请稍后重试")
    ready = logged_in(page, provider)
    if not ready and not native:
        for action, value in events:
            if not _url_allowed(provider, page.url):
                raise ServiceError(409, "登录页已跳转，请重新登录")
            if action == "click":
                page.mouse.click(*value)
            elif action in ("move", "down", "up"):
                page.mouse.move(*value)
                if action == "down":
                    page.mouse.down()
                elif action == "up":
                    page.mouse.up()
            elif action == "scroll":
                page.mouse.wheel(0, value)
            elif action == "text":
                page.keyboard.insert_text(value)
            elif action == "key":
                page.keyboard.press(value)
    data = {"native": native, "ready": ready, "domain": urlsplit(page.url).hostname}
    if not ready and not native:
        if events and logged_in(page, provider):
            data["ready"] = True
            return data
        frame = page.screenshot(type="jpeg", quality=78, timeout=4000)
        if not _url_allowed(provider, page.url):
            raise ServiceError(409, "登录窗口已离开原网站")
        if logged_in(page, provider):
            data["ready"] = True
        else:
            data["image"] = base64.b64encode(frame).decode("ascii")
    return data


def return_to_workbench(page, *, restore=False):
    """原生窗口在确认前收起。网站需要本人继续操作时恢复原窗口。"""
    try:
        cdp = page.context.new_cdp_session(page)
        window_id = cdp.send("Browser.getWindowForTarget")["windowId"]
        state = "normal" if restore else "minimized"
        cdp.send("Browser.setWindowBounds", {"windowId": window_id, "bounds": {"windowState": state}})
        cdp.detach()
        if restore:
            page.bring_to_front()
    except Exception:
        # 一些桌面环境不允许程序最小化窗口，用户仍可切回工作台。
        return


def authorize(page, source, *, timeout=6):
    provider = source.split(":")[1]
    # 从出现菜单到完成路由和本地会话写入可能还有一次跳转。只等待当前页面，
    # 不重放输入和确认，若回到登录表单或安全验证，立即交还原窗口。
    deadline = time.monotonic() + timeout
    while True:
        if page.is_closed() or not _url_allowed(provider, page.url):
            raise ServiceError(409, "登录窗口已关闭或已离开原网站，请重新登录")
        try:
            reason = _login_state(page, provider)
            if reason == "ready":
                url = page.url
                page.wait_for_timeout(350)
                reason = _login_state(page, provider)
                if reason == "ready" and page.url == url:
                    tools = _tools(page, provider)
                    storage = capture_session(provider, page)
                    reason = _login_state(page, provider)
                    if reason == "ready" and page.url == url:
                        return json.dumps({"storage": storage, "tools": tools}, ensure_ascii=False)
                if reason == "ready":
                    reason = "navigation"
        except LoginPending as exc:
            reason = exc.reason
        except Exception as exc:
            if not transient_error(exc) or page.is_closed():
                raise
            reason = "navigation"
        if reason == "closed" or page.is_closed() or not _url_allowed(provider, page.url):
            raise ServiceError(409, "登录窗口已关闭或已离开原网站，请重新登录")
        if reason in {"form", "login", "verification"} or time.monotonic() >= deadline:
            raise LoginPending(reason)
        page.wait_for_timeout(300)


# 卖家精灵把站点做成自绘下拉框。用同一控件里的两个站点确认用途，
# 只读取实际选中的项。关键词页还有时间范围等其它下拉框。
_SPRITE_DROPDOWN = ('.el-select-dropdown:has(.el-select-dropdown__item span:text-is("美国站"))'
                    ':has(.el-select-dropdown__item span:text-is("日本站"))')
_SPRITE_SITE = ".el-select:visible:has(" + _SPRITE_DROPDOWN + ")"


class _QueryPage:
    """复用电脑端的只读核对规则。仅在进入工具页时选择本次查询的站点。"""

    def __init__(self, page, site, provider, check):
        self.page, self.site, self.provider, self.check = page, site, provider, check

    def __getattr__(self, key):
        return getattr(self.page, key)

    def locator(self, selector, **kwargs):
        loc = self.page.locator(selector, **kwargs)
        if self.provider == "sellersprite" and selector == "select:visible option:checked":
            select = _SPRITE_SITE if self.page.locator(_SPRITE_SITE).count() else _SPRITE_DROPDOWN
            custom = self.page.locator(select + " .el-select-dropdown__item.selected span")
            return loc.or_(custom)
        return loc

    def get_by_text(self, text, **kwargs):
        loc = self.page.get_by_text(text, **kwargs)
        # 关键词挖掘结果旁的词频列表可能含 in、it 等词。只在核对站点时排除词频项。
        # 安全警告仍在整个页面检查，站点控件和结果行照常验证。
        if (self.provider == "sellersprite" and isinstance(text, re.Pattern)
                and text.fullmatch("US") and text.fullmatch("CA")
                and urlsplit(self.page.url).path.rstrip("/") == TOOLS["sellersprite"]["keyword"][1]):
            return loc.and_(self.page.locator(":not(.word > span.name)"))
        return loc

    def get_by_role(self, role, **kwargs):
        from ivyea_agent.desk.member import browser
        loc = self.page.get_by_role(role, **kwargs)
        if self.provider == "sellersprite" and role == "button" and kwargs.get("name") is browser.SUBMIT:
            # ASIN 搜索按钮含图标，按可见文字同时核对，多个匹配仍由公共规则拒绝。
            return loc.or_(self.page.locator("button:visible").filter(has_text=re.compile(r"^\s*立即查询\s*$")))
        return loc

    def _sprite_site(self, labels):
        from ivyea_agent.desk.member import browser
        from playwright.sync_api import TimeoutError as BrowserTimeout

        menu = self.page.locator(_SPRITE_SITE)
        try:
            menu.first.wait_for(state="visible", timeout=4000)
        except BrowserTimeout:
            return  # 标准 select 或新布局由公共核对规则处理。
        if menu.count() != 1:
            raise browser.Halt("无法核对站点")
        selected = menu.locator(".el-select-dropdown__item.selected span")
        if selected.count() == 1 and (selected.text_content() or "").strip() in labels:
            return
        menu.click()
        names = re.compile(r"^(?:" + "|".join(map(re.escape, labels)) + r")$")
        target = self.page.locator(".el-select-dropdown__item:visible").filter(has_text=names)
        if target.count() != 1:
            raise browser.Halt("找不到唯一站点")
        target.click()

    def goto(self, target, **kwargs):
        from ivyea_agent.desk.member import mapping
        self.page.goto(target, **kwargs)
        if not _url_allowed(self.provider, self.page.url):
            raise ServiceError(409, "网站要求重新登录，请在我的账号重新授权")
        labels = (self.site, mapping.DOMAINS[self.site], *mapping.SITES.get(self.site, ()))
        if self.provider == "sellersprite":
            web_query.wait_for_sprite(self, target, self.site, self.check)
            if not self.page.locator("select:visible").count():
                self._sprite_site(labels)
        for sel in self.page.locator("select:visible").all()[:12]:
            options = [v.strip() for v in sel.locator("option").all_text_contents()]
            matches = list(set(options).intersection(labels))
            if len(matches) == 1 and len(set(options).intersection(set(mapping.DOMAINS) | set(mapping.DOMAINS.values())
                    | {s for group in mapping.SITES.values() for s in group})) >= 2:
                sel.select_option(label=matches[0])
                break


def lookup(source, session, kind, query, site, shop, check):
    from ivyea_agent.desk.member import browser
    provider = source.split(":")[1]
    saved = json.loads(session)
    recipe = {"page": saved["tools"][kind], "shop": shop}
    with window(source, storage=saved["storage"]) as page:
        try:
            tool = _QueryPage(page, site, provider, check)
            if provider == "sellersprite":
                values, channel = web_query.sprite_lookup(tool, kind, query, site, recipe["page"], check)
            else:
                values, channel = browser.lookup(tool, provider, kind, query, site, recipe, check)
        except browser.Halt as e:
            reason = str(e)
            check_warning(e)
            if "登录" in reason or "验证" in reason or "警告" in reason:
                raise ServiceError(409, "网站要求登录或验证，请在「我的账号」重新登录后再查") from None
            if "站点" in reason:
                raise web_query.ReadUnavailable(409, f"无法核实 {site} 站点，已停止查询。请核对账号的站点权限", "site") from None
            if "查询框" in reason or "查询按钮" in reason:
                raise web_query.ReadUnavailable(409, "未找到可用的查询框和按钮，尚未提交。请核对账号的工具权限", "controls") from None
            raise web_query.ReadUnavailable(409, "未能核对网页结果，请检查站点、查询条件和账号权限") from None
        check()
        return ({"provider": provider, "kind": kind, "query": query, "site": site, "shop": shop,
                 "values": values, "channel": channel, "revision": 1},
                json.dumps({**saved, "storage": capture_session(provider, page)}, ensure_ascii=False))
