"""Exercise the launcher without starting the service or opening a browser."""
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from launcher.lifecycle import RUNNING, State, elapsed
from launcher.paint import H, W, Renderer, hit, regions


def test_launcher_layout_and_clock():
    url = "http://[2001:db8:1234:5678::1]:8001"
    assert elapsed(360001) == "100:00:01"
    starting = State(url, "dev")
    ready = State(url, "dev", RUNNING, elapsed(1))
    for mac in (False, True):
        rects = regions(mac, url)
        assert ("close" in rects) is not mac
        left, top, right, _ = rects["copy"]
        assert right < 897
        assert hit(mac, ready, left + 5, top + 5, W, H) == "copy"
        assert hit(mac, starting, 200, 250, 574, 340) == ""
        assert hit(mac, ready, 200, 250, 574, 340) == "open"
        assert hit(mac, ready, 980, 500, 1148, 680) == "stop"
        image = Renderer(mac).draw(ready, (574, 340))
        assert image.size == (574, 340)
        assert image.getpixel((40, 249))[1] > 120


if sys.platform in ("win32", "darwin"):
    def test_native_window_close_and_reopen():
        from launcher.window import Window

        server = SimpleNamespace(started=True, should_exit=False)
        icon = Path(__file__).resolve().parents[2] / "client/public/favicon.ico"
        window = Window(server, threading.current_thread(), "http://127.0.0.1:8001", "dev", icon)
        try:
            root = window.root
            window.healthy = True
            window.since = time.monotonic() - 60
            root.update()
            window.draw()
            assert window.photo.width() == window.canvas.winfo_width()
            if sys.platform == "win32":
                _check_windows_frame(window)
            window.close()
            root.update()
            if sys.platform == "darwin":
                assert not root.winfo_viewable() and not server.should_exit
                root.tk.call("::tk::mac::ReopenApplication")
                root.update()
                assert root.winfo_viewable() and window.state().uptime.startswith("00:01:")
                root.tk.call("::tk::mac::Quit")
            assert server.should_exit
        finally:
            window.root.destroy()


def test_windows_frame_scaled_and_shortcut(tmp_path, monkeypatch):
    import ctypes
    from unittest.mock import Mock
    from launcher import windows
    mock = Mock()
    monkeypatch.setattr(ctypes, "windll", mock, raising=False)
    gdi, user = mock.gdi32, mock.user32
    gdi.CreateRoundRectRgn.return_value = 2**34
    user.LoadImageW.return_value = 2**35
    icons = {}
    windows.round_window(9, 718, 425, 1.25)
    gdi.CreateRoundRectRgn.assert_called_once_with(0, 0, 719, 426, 40, 40)
    assert user.SetWindowRgn.call_args.args[1].value == 2**34
    gdi.DeleteObject.assert_not_called()
    user.SetWindowRgn.return_value = 0
    windows.round_window(9, 574, 340, 1)
    gdi.DeleteObject.assert_called_once()
    for scale in (1.25, 1.5):
        windows.install_icons(9, "icon.ico", scale, icons)
    assert [c.args[3] for c in user.LoadImageW.call_args_list] == [20, 40, 24, 48]
    assert user.DestroyIcon.call_count == 2
    base, slot = tmp_path, tmp_path / "中文 path"
    slot.mkdir()
    exe = "IvyeaOpsServer.exe"
    (slot / exe).touch()
    assert windows.shortcut_target(base, slot) == slot / exe
    (base / exe).touch()
    assert windows.shortcut_target(base, slot) == base / exe


def test_first_run_cancel_does_not_create_configuration(tmp_path, monkeypatch):
    import pytest
    from app.core import desktop_bootstrap
    monkeypatch.setattr(desktop_bootstrap, "_show", lambda password: False)
    with pytest.raises(RuntimeError, match="取消"):
        desktop_bootstrap.initialize(tmp_path / ".env")
    assert not list(tmp_path.iterdir())


if sys.platform == "win32":
    def _check_windows_frame(window):
        import ctypes as ct
        user, gdi = ct.windll.user32, ct.windll.gdi32
        gdi.CreateRectRgn.restype = ct.c_void_p
        region = ct.c_void_p(gdi.CreateRectRgn(0, 0, 0, 0))
        assert region
        try:
            assert user.GetWindowRgn(window.hwnd, region) == 3  # COMPLEXREGION
            assert not gdi.PtInRegion(region, 0, 0)
            assert gdi.PtInRegion(region, window.root.winfo_width() // 2, 1)
        finally:
            gdi.DeleteObject(region)
        assert set(window.icons) == {0, 1}
        for kind, handle in window.icons.items():
            assert user.SendMessageW(window.hwnd, 0x7F, kind, 0) == handle  # WM_GETICON

    def test_windows_shortcut_in_redirected_folder(tmp_path, monkeypatch):
        from launcher import windows
        desktop = tmp_path / "我的桌面"
        desktop.mkdir()
        monkeypatch.setattr(windows, "_desktop", lambda: desktop)
        home = tmp_path / "试用 folder"
        home.mkdir()

        def install(directory):
            target = directory / "IvyeaOpsServer.exe"
            target.touch()
            windows._ensure_shortcut(home, target)

        install(home)
        first = desktop / "IvyeaOps.lnk"
        original = first.read_bytes()
        install(home)
        assert first.read_bytes() == original and len(list(desktop.iterdir())) == 1
        install(tmp_path)
        assert first.read_bytes() == original and (desktop / "IvyeaOps (Local).lnk").is_file()
        (home / "IvyeaOpsServer.exe").unlink()
        slot = home / ".ivyea-programs" / "update"
        slot.mkdir(parents=True)
        install(slot)
        assert first.read_bytes() != original


if sys.platform in ("win32", "darwin") or (sys.platform.startswith("linux") and os.environ.get("DISPLAY")):
    def test_windows_first_login_copy(monkeypatch):
        import tkinter as tk
        from tkinter import ttk
        from app.core import desktop_bootstrap
        sample = "fixture-1234567890AB"

        def interact(root):
            try:
                root.update()
                panel = root.winfo_children()[0]
                assert panel.children["brand"].cget("image")
                items = panel.winfo_children()
                buttons = {w.cget("text"): w for w in items if isinstance(w, ttk.Button)}
                note = next(w for w in items if isinstance(w, tk.Label) and "账号安全" in w.cget("text"))
                password = next(w for w in items if isinstance(w, ttk.Entry) and w.get() == sample)
                assert password.cget("show") and password.instate(["readonly"])
                # Use the system clipboard only on a disposable Windows runner.
                if sys.platform != "win32" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
                    copied = []
                    root.clipboard_clear = copied.clear
                    root.clipboard_append = copied.append
                    root.clipboard_get = lambda: copied[-1]
                for name, expected in (("账号", "admin"), ("密码", sample)):
                    buttons["复制" + name].invoke()
                    root.update()
                    assert root.clipboard_get() == expected
                    assert name + "已复制" in note.cget("text")
                    assert password.cget("show") and sample not in note.cget("text")
                root.clipboard_clear()
                eye = buttons["显示密码"]
                eye.invoke()
                assert not password.cget("show") and eye.cget("text") == "隐藏密码"
                password.selection_range(0, "end")
                assert password.selection_present()
                eye.invoke()
                assert password.cget("show") and eye.cget("text") == "显示密码"

                def denied():
                    raise tk.TclError("clipboard busy")

                root.clipboard_clear = denied
                buttons["复制密码"].invoke()
                assert "手动复制" in note.cget("text") and sample not in note.cget("text")
                assert password.cget("show")
                buttons["已保存，继续启动"].invoke()
            except Exception:
                root.destroy()
                raise

        monkeypatch.setattr(tk.Tk, "mainloop", interact)
        assert desktop_bootstrap._show(sample)

    def test_first_login_title_icon_and_cancel(monkeypatch):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import Mock
        from launcher import first_login
        from app.core import desktop_bootstrap

        public = Path(__file__).resolve().parents[2] / "client/public"
        # Exercise Windows icon selection and the fallback on any virtual desktop.
        monkeypatch.setattr(first_login, "sys", SimpleNamespace(platform="win32"))
        bitmap, photo = Mock(), Mock()
        monkeypatch.setattr(tk.Tk, "iconbitmap", bitmap)
        monkeypatch.setattr(tk.Tk, "iconphoto", photo)

        def cancel(root):
            root.update()
            panel = root.winfo_children()[0]
            assert panel.children["brand"].cget("image")
            next(w for w in panel.winfo_children() if isinstance(w, ttk.Button) and w.cget("text") == "取消").invoke()

        monkeypatch.setattr(tk.Tk, "mainloop", cancel)
        assert not desktop_bootstrap._show("fixture")
        bitmap.assert_called_once_with(str(public / "favicon.ico"))
        photo.assert_not_called()
        bitmap.side_effect = tk.TclError("unavailable")
        assert not desktop_bootstrap._show("fixture")
        photo.assert_called_once()
