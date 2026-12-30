"""Exercise the launcher without starting the service or opening a browser."""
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
