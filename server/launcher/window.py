"""Tk shell shared by the two frozen IvyeaOps server launchers."""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import messagebox

from .lifecycle import ERROR, RUNNING, STARTING, STOPPING, State, elapsed
from .paint import HEIGHT, WIDTH, Renderer, hit

log = logging.getLogger("ivyeaops_server")


def _windows_frame(root):
    # Keep the real Tk top-level in the taskbar and Alt+Tab without a second caption.
    user = ctypes.windll.user32
    user.GetParent.restype = ctypes.c_void_p
    hwnd = ctypes.c_void_p(user.GetParent(ctypes.c_void_p(root.winfo_id())))
    if not hwnd.value:
        raise RuntimeError("无法取得启动器窗口")
    user.ShowWindow(hwnd, 0)
    style = user.GetWindowLongW(hwnd, -20)
    user.SetWindowLongW(hwnd, -20, (style & ~0x80) | 0x40000)  # TOOLWINDOW → APPWINDOW
    style = user.GetWindowLongW(hwnd, -16)
    user.SetWindowLongW(hwnd, -16, style | 0x20000)  # WS_MINIMIZEBOX
    user.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x37)  # FRAMECHANGED, leave position intact
    try:
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(2)), 4)
        dwm.DwmExtendFrameIntoClientArea(hwnd, (ctypes.c_int * 4)(1, 1, 1, 1))
    except (AttributeError, OSError):
        log.debug("系统未提供窗口圆角", exc_info=True)
    user.ShowWindow(hwnd, 5)
    return hwnd


class Window:
    def __init__(self, server, worker, url, version, icon):
        self.server, self.worker = server, worker
        self.url, self.version = url, version
        self.mac = sys.platform == "darwin"
        self.since = self.stopping = None
        self.healthy = False
        self.copy_feedback, self.copy_until = "", 0
        self.hover = self.pressed = ""
        self.last = self.hwnd = None
        self.caption = 0
        self.scale = 1.0
        self.renderer = Renderer(self.mac)
        if sys.platform == "win32":
            from .windows import enable_dpi
            enable_dpi()
            self.icon, self.icons, self.shape = icon, {}, None

        root = self.root = tk.Tk()
        root.withdraw()
        root.title("" if self.mac else "IvyeaOps")
        root.configure(bg="white")
        self.canvas = tk.Canvas(root, bg="white", highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.image_id = self.canvas.create_image(0, 0, anchor="nw")
        root.protocol("WM_DELETE_WINDOW", self.close)
        if self.mac:
            # Keep Aqua's own buttons, shortcuts and menu. Withdrawing leaves the
            # same Tk event loop alive for the Dock reopen event.
            root.createcommand("::tk::mac::ReopenApplication", self.show)
            root.createcommand("::tk::mac::Quit", self.stop)
            root.bind("<Command-w>", self.close)
            root.bind("<Command-m>", lambda _e: root.iconify())
            root.bind("<Command-q>", self.stop)
            try:
                root.tk.call("::tk::unsupported::MacWindowStyle", "appearance", ".", "aqua")
            except tk.TclError:
                log.debug("当前 Tk 使用系统外观")
        else:
            root.overrideredirect(True)
            root.resizable(False, False)
            root.bind("<Alt-F4>", self.close)
            if sys.platform == "win32":
                try:
                    root.iconbitmap(str(icon))
                except tk.TclError:
                    log.debug("未能设置任务栏图标", exc_info=True)
                self.scale = max(1, root.winfo_fpixels("1i") / 96)

        w, h = round(WIDTH * self.scale), round(HEIGHT * self.scale)
        root.geometry(f"{w}x{h}+{(root.winfo_screenwidth()-w)//2}+{(root.winfo_screenheight()-h)//3}")
        root.deiconify()
        root.update_idletasks()
        if sys.platform == "win32":
            self.hwnd = _windows_frame(root)
            root.bind("<Destroy>", self._free_icons, add="+")
            self._shape(root.winfo_width(), root.winfo_height())
        if self.mac:
            # The layout includes the native title bar. Omit that blank top strip.
            self.caption = min(32, max(0, root.winfo_rooty() - root.winfo_y()))
            h -= self.caption
            root.geometry(f"{w}x{h}")
            root.minsize(w, h)
            root.maxsize(2*w, 2*h)
            root.aspect(w, h, w, h)
        self.canvas.bind("<Configure>", self.draw)
        self.canvas.bind("<Motion>", self.motion)
        self.canvas.bind("<Leave>", self.leave)
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<ButtonRelease-1>", self.release)

    def _shape(self, w, h):
        if not self.hwnd or self.shape == (w, h, self.scale):
            return
        from .windows import install_icons, round_window
        round_window(self.hwnd, w, h, self.scale)
        if not self.shape or self.shape[2] != self.scale:
            install_icons(self.hwnd, self.icon, self.scale, self.icons)
        self.shape = (w, h, self.scale)

    def _free_icons(self, event):
        if event.widget is self.root:
            for handle in self.icons.values():
                ctypes.windll.user32.DestroyIcon(ctypes.c_void_p(handle))
            self.icons.clear()

    def _dpi(self):
        try:
            return max(1, ctypes.windll.user32.GetDpiForWindow(self.hwnd) / 96)
        except AttributeError:
            return max(1, self.root.winfo_fpixels("1i") / 96)

    def state(self):
        now = time.monotonic()
        phase = STARTING
        if self.stopping is not None or self.server.should_exit:
            phase = STOPPING
        elif not self.worker.is_alive():
            phase = ERROR
        elif self.since is not None:
            phase = RUNNING if self.healthy else ERROR
        return State(self.url, self.version, phase, elapsed(now - self.since if self.since is not None else 0),
                     self.copy_feedback if now < self.copy_until else "")

    def draw(self, event=None):
        if not self.root.winfo_viewable():
            return
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height() + self.caption
        if w < 100 or h < 100:
            return
        self._shape(w, h)
        key = self.state(), (w, h), self.hover, self.pressed
        if key == self.last:
            return
        frame = self.renderer.draw(*key)
        if self.caption:
            frame = frame.crop((0, self.caption, w, h))
        # PPM is supported in every bundled Tk without the optional _imagingtk module.
        data = f"P6\n{frame.width} {frame.height}\n255\n".encode() + frame.tobytes()
        self.photo = tk.PhotoImage(master=self.root, data=data, format="PPM")
        self.canvas.itemconfigure(self.image_id, image=self.photo)
        self.last = key

    def target(self, event):
        return hit(self.mac, self.state(), event.x, event.y + self.caption,
                   self.canvas.winfo_width(), self.canvas.winfo_height() + self.caption)

    def motion(self, event):
        if self.pressed == "drag":
            x = self.origin[0] + event.x_root - self.origin[2]
            y = self.origin[1] + event.y_root - self.origin[3]
            self.root.geometry(f"+{x}+{y}")
            return
        target = self.target(event)
        if target != self.hover:
            self.hover = target
            self.canvas.configure(cursor="hand2" if target and target != "drag" else "")
            self.draw()

    def leave(self, event):
        self.hover = ""
        self.draw()

    def press(self, event):
        self.pressed = self.target(event)
        self.origin = self.root.winfo_x(), self.root.winfo_y(), event.x_root, event.y_root
        self.draw()

    def release(self, event):
        action, self.pressed = self.pressed, ""
        if action == self.target(event):
            if action in ("address", "open"):
                self.open_browser()
            elif action == "copy":
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(self.url)
                    self.copy_feedback = "已复制"
                except tk.TclError:
                    self.copy_feedback = "复制失败"
                    log.exception("地址复制失败")
                self.copy_until = time.monotonic() + 1.6
            elif action == "minimize" and self.hwnd:
                ctypes.windll.user32.ShowWindow(self.hwnd, 6)
            elif action == "close":
                self.close()
            elif action == "stop":
                self.stop()
        self.draw()

    def show(self, *_):
        self.root.deiconify()
        self.root.lift()
        self.root.after_idle(self.draw)

    def close(self, event=None):
        if self.mac:
            self.root.withdraw()
        else:
            self.stop()
        return "break"

    def stop(self, event=None):
        if self.stopping is None:
            self.stopping = time.monotonic()
            self.server.should_exit = True
            self.draw()
        return "break"

    def poll(self):
        if not self.worker.is_alive():
            if not self.server.should_exit:
                self.show()
                self.draw()
                messagebox.showwarning("IvyeaOps", "服务已停止，请查看 logs/ivyeaops.err.log。", parent=self.root)
            self.root.destroy()
            return
        if self.stopping is not None and time.monotonic() - self.stopping >= 8:
            self.root.destroy()
            return
        if self.hwnd and self.root.winfo_viewable():
            scale = self._dpi()
            if self.scale != scale:
                self.scale = scale
                self.root.geometry(f"{round(WIDTH*scale)}x{round(HEIGHT*scale)}")
        self.draw()
        self.root.after(200, self.poll)

    def watch(self, health_check, auto_open):
        # The old window checked the service every second. Keep that work off Tk's thread.
        while self.worker.is_alive() and not self.server.should_exit:
            self.healthy = self.server.started and health_check()
            if self.healthy and self.since is None and not self.server.should_exit:
                self.since = time.monotonic()
                if auto_open:
                    self.open_browser()
            time.sleep(1 if self.since is not None else 0.5)

    def open_browser(self):
        threading.Thread(target=webbrowser.open, args=(self.url,), daemon=True).start()

    def run(self, health_check, auto_open):
        threading.Thread(target=self.watch, args=(health_check, auto_open), daemon=True).start()
        self.poll()
        self.root.mainloop()
