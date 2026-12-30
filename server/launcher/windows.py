"""Window and shell integration for the Windows desktop bundle."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
import logging
import os
from pathlib import Path
import stat
import threading
import time
from uuid import UUID, uuid4

log = logging.getLogger("ivyeaops_server")


def enable_dpi():
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        ctypes.windll.user32.SetProcessDPIAware()


def round_window(hwnd, width, height, scale):
    # DWM can leave undecorated windows square. Clip only this window, in device pixels.
    user, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    gdi.CreateRoundRectRgn.restype = ctypes.c_void_p
    diameter = round(32 * scale)
    region = gdi.CreateRoundRectRgn(0, 0, width + 1, height + 1, diameter, diameter)
    if not region:
        log.warning("无法建立启动器圆角")
    elif not user.SetWindowRgn(hwnd, ctypes.c_void_p(region), 1):
        # On success the window manager owns the region.
        gdi.DeleteObject(ctypes.c_void_p(region))
        log.warning("无法应用启动器圆角")


def install_icons(hwnd, icon, scale, previous):
    user = ctypes.windll.user32
    user.LoadImageW.restype = ctypes.c_void_p
    user.SendMessageW.restype = ctypes.c_ssize_t
    for kind, logical in ((0, 16), (1, 32)):
        size = round(logical * scale)
        image = user.LoadImageW(None, str(icon), 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
        if not image:
            log.warning("启动器未载入 %d 像素图标", size)
            continue
        user.SendMessageW(hwnd, 0x80, kind, ctypes.c_void_p(image))  # WM_SETICON
        if kind in previous:
            user.DestroyIcon(ctypes.c_void_p(previous[kind]))
        previous[kind] = image


# Use the Unicode shell interfaces, including on a non-Chinese Windows desktop.
# WScript.Shell can reject valid target paths outside the system code page.
def _guid(value):
    return ctypes.create_string_buffer(UUID(value).bytes_le, 16)


def _desktop():
    folder = _guid("B4BFCC3A-DB2C-424C-B029-7FE99A87C641")  # FOLDERID_Desktop
    value = ctypes.c_wchar_p()
    ctypes.oledll.shell32.SHGetKnownFolderPath(folder, 0, None, ctypes.byref(value))
    try:
        if not value.value or not Path(value.value).is_dir():
            raise FileNotFoundError("无法访问用户桌面")
        return Path(value.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(value)


@contextmanager
def _shell_link():
    from ctypes import HRESULT, WINFUNCTYPE, byref, c_ulong, c_void_p
    link, file = c_void_p(), c_void_p()
    clsid = _guid("00021401-0000-0000-C000-000000000046")  # ShellLink
    iid = _guid("000214F9-0000-0000-C000-000000000046")  # IShellLinkW
    persist = _guid("0000010B-0000-0000-C000-000000000046")  # IPersistFile
    query = WINFUNCTYPE(HRESULT, c_void_p, c_void_p)(0, "QueryInterface")
    release = WINFUNCTYPE(c_ulong)(2, "Release")
    ctypes.oledll.ole32.CoCreateInstance(clsid, None, 1, iid, byref(link))
    try:
        query(link, persist, byref(file))
        yield link, file
    finally:
        if file:
            release(file)
        release(link)


def _read_link(path):
    from ctypes import HRESULT, WINFUNCTYPE, c_int, c_void_p, c_wchar_p
    with _shell_link() as (link, file):
        WINFUNCTYPE(HRESULT, c_wchar_p, c_int)(5, "Load")(file, str(path), 0)
        buf = ctypes.create_unicode_buffer(32768)
        WINFUNCTYPE(HRESULT, c_wchar_p, c_int, c_void_p, c_int)(3, "GetPath")(link, buf, len(buf), None, 4)
        target = buf.value
        getter = WINFUNCTYPE(HRESULT, c_wchar_p, c_int)
        getter(6, "GetDescription")(link, buf, len(buf))
        description = buf.value
        getter(10, "GetArguments")(link, buf, len(buf))
        return target, description, buf.value


_DESCRIPTION = "IvyeaOps desktop launcher"


def _write_link(path, target):
    from ctypes import HRESULT, WINFUNCTYPE, c_int, c_wchar_p
    with _shell_link() as (link, file):
        setter = WINFUNCTYPE(HRESULT, c_wchar_p)
        setter(20, "SetPath")(link, str(target))
        setter(9, "SetWorkingDirectory")(link, str(target.parent))
        setter(7, "SetDescription")(link, _DESCRIPTION)
        WINFUNCTYPE(HRESULT, c_wchar_p, c_int)(17, "SetIconLocation")(link, str(target), 0)
        WINFUNCTYPE(HRESULT, c_wchar_p, c_int)(6, "Save")(file, str(path), 1)


def _ensure_shortcut(home, target):
    # Startup runs on a dedicated thread. Avoid the shared desktop and respect folder redirection.
    ctypes.oledll.ole32.CoInitializeEx(None, 2)
    try:
        desktop = _desktop()
        for name in ("IvyeaOps.lnk", "IvyeaOps (Local).lnk"):
            path = desktop / name
            exists = os.path.lexists(path)
            if exists:
                if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or not path.is_file():
                    continue
                try:
                    old, description, arguments = _read_link(path)
                except OSError:
                    continue
                if arguments or not old:
                    continue
                previous = Path(old)
                if previous == target:
                    return
                same_home = (previous.parent.parent == home / ".ivyea-programs"
                             and previous.name == "IvyeaOpsServer.exe")
                if description != _DESCRIPTION or (not same_home and previous.exists()):
                    continue
            tmp = desktop / f".IvyeaOps-{uuid4().hex}.lnk"
            try:
                _write_link(tmp, target)
                actual, description, args = _read_link(tmp)
                if Path(actual) != target or description != _DESCRIPTION or args:
                    raise RuntimeError("快捷方式目标校验失败")
                if exists:
                    tmp.replace(path)
                else:
                    tmp.rename(path)  # Windows refuses to overwrite a new conflicting link
                return
            finally:
                tmp.unlink(missing_ok=True)
        raise FileExistsError("桌面快捷方式名称已占用")
    finally:
        ctypes.windll.ole32.CoUninitialize()


def shortcut_target(home: Path, program: Path) -> Path:
    # Older bridged installations no longer have an exe at the original root.
    for directory in (home, program):
        path = directory / "IvyeaOpsServer.exe"
        if path.is_file() and not path.is_symlink():
            return path
    raise FileNotFoundError("找不到启动程序")


def create_shortcut(home: Path, program: Path, trial=False):
    def save():
        try:
            if trial:
                from app.core.windows_update import active
                for _ in range(100):
                    if active(home) == program:
                        break
                    time.sleep(1)
                else:
                    return  # uncommitted trial
            _ensure_shortcut(home, shortcut_target(home, program))
        except (OSError, RuntimeError, ValueError) as exc:
            log.warning("桌面快捷方式未创建 (%s, %s)", type(exc).__name__, getattr(exc, "winerror", "-"))
            ctypes.windll.user32.MessageBoxW(None, "无法创建桌面快捷方式。请检查桌面写入权限或同名文件。"
                                          "仍可从安装目录双击 IvyeaOpsServer.exe 启动。", "IvyeaOps", 0x30)
    threading.Thread(target=save, name="desktop-shortcut", daemon=True).start()
