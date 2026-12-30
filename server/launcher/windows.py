"""Window and shell integration for the Windows desktop bundle."""
from __future__ import annotations

import ctypes
import logging
import os
from pathlib import Path
import subprocess
import threading
import time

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


# Use the logged-in user's redirected desktop. Never write Public Desktop, guess
# which OneDrive account to use, or repoint a shortcut to another installation.
_LINK = r"""
$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
if (!$desktop -or !(Test-Path -LiteralPath $desktop -PathType Container)) { throw 'Desktop unavailable' }
$target = $env:IVYEA_SHORTCUT_TARGET
$dir = Split-Path -LiteralPath $target
$shell = New-Object -ComObject WScript.Shell
foreach ($name in @('IvyeaOps.lnk', 'IvyeaOps (Local).lnk')) {
    $file = Join-Path $desktop $name
    $exists = Test-Path -LiteralPath $file
    if ($exists -and ((Get-Item -Force -LiteralPath $file).Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
    $link = $shell.CreateShortcut($file)
    if ($exists) {
        if ($link.TargetPath -eq $target -and !$link.Arguments) { exit 0 }
        $ours = $link.Description -eq 'IvyeaOps desktop launcher' -and !$link.Arguments
        $oldSlot = [IO.Path]::GetDirectoryName($link.TargetPath)
        $slots = Join-Path $env:IVYEA_SHORTCUT_HOME '.ivyea-programs'
        $sameHome = $oldSlot -and ([IO.Path]::GetDirectoryName($oldSlot) -eq $slots) -and
            ([IO.Path]::GetFileName($link.TargetPath) -eq 'IvyeaOpsServer.exe')
        if (!$ours -or (!$sameHome -and (Test-Path -LiteralPath $link.TargetPath))) { continue }
    }
    $link.TargetPath = $target
    $link.WorkingDirectory = $dir
    $link.Description = 'IvyeaOps desktop launcher'
    $link.IconLocation = "$target,0"
    $link.Save()
    if ((Test-Path -LiteralPath $file -PathType Leaf) -and ($shell.CreateShortcut($file).TargetPath -eq $target)) { exit 0 }
    throw 'Shortcut verification failed'
}
throw 'Shortcut names already in use'
"""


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
            target = shortcut_target(home, program)
            ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", _LINK],
                           env=dict(os.environ, IVYEA_SHORTCUT_TARGET=str(target), IVYEA_SHORTCUT_HOME=str(home)),
                           cwd=ps.parent,
                           creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, timeout=15, check=True)
        except (KeyError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            log.warning("桌面快捷方式未创建 (%s, %s)", type(exc).__name__, getattr(exc, "returncode", "-"))
            ctypes.windll.user32.MessageBoxW(None, "无法创建桌面快捷方式。请检查桌面写入权限或同名文件。"
                                          "仍可从安装目录双击 IvyeaOpsServer.exe 启动。", "IvyeaOps", 0x30)
    threading.Thread(target=save, name="desktop-shortcut", daemon=True).start()
