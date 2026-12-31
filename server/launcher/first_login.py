"""One-time administrator credentials in the desktop launcher."""

from __future__ import annotations

import io
import logging
import sys
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw

LOG = logging.getLogger("ivyeaops_server")
WIDTH, HEIGHT = 524, 382
INK, MUTED, GREEN = "#172923", "#586b64", "#08794f"
CARD, RULE = "#f5f8f7", "#dfe8e4"


def _mark(name, color):
    """Small line icons. Text and credentials stay in native, selectable widgets."""
    image = Image.new("RGBA", (96, 96))
    pen = ImageDraw.Draw(image)

    def line(*xy):
        pen.line(tuple(v * 4 for v in xy), color, 7, joint="curve")

    if name == "user":
        pen.ellipse((32, 12, 64, 44), outline=color, width=7)
        pen.arc((16, 53, 80, 107), 180, 360, fill=color, width=7)
    elif name == "lock":
        pen.arc((29, 9, 67, 52), 180, 360, fill=color, width=7)
        line(8, 7, 8, 10)
        line(16, 7, 16, 10)
        pen.rounded_rectangle((15, 38, 81, 85), 10, outline=color, width=7)
        line(12, 14, 12, 17)
    elif name == "copy":
        pen.rounded_rectangle((33, 33, 84, 84), 9, outline=color, width=7)
        line(6, 15, 4, 15, 3, 14, 3, 5, 5, 3, 14, 3, 15, 4, 15, 6)
    elif name in ("show", "hide"):
        line(2, 12, 5, 8, 9, 6, 15, 6, 19, 8, 22, 12, 19, 16, 15, 18, 9, 18, 5, 16, 2, 12)
        pen.ellipse((37, 37, 59, 59), outline=color, width=7)
        if name == "hide":
            line(3, 3, 21, 21)
    elif name == "shield":
        line(12, 2, 20, 5, 20, 12, 18, 17, 12, 22, 6, 17, 4, 12, 4, 5, 12, 2)
        line(8, 11, 11, 14, 16, 9)
    elif name == "check":
        line(3, 12, 9, 18, 21, 6)
    elif name == "arrow":
        line(3, 12, 20, 12)
        line(13, 5, 20, 12, 13, 19)
    return image


class FirstLogin:
    def __init__(self, root, public):
        self.root = root
        self.accepted = False
        self.images = []
        self.scale = 1 if sys.platform == "darwin" else max(1, root.winfo_fpixels("1i") / 96)
        self.scale = min(self.scale, (root.winfo_screenwidth() - 24) / WIDTH,
                         (root.winfo_screenheight() - 96) / HEIGHT)
        self.family, self.mono = {
            "win32": ("Microsoft YaHei UI", "Consolas"),
            "darwin": ("PingFang SC", "Menlo"),
        }.get(sys.platform, ("Noto Sans CJK SC", "DejaVu Sans Mono"))
        root.withdraw()
        root.title("IvyeaOps · 首次登录")
        root.resizable(False, False)
        w, h = self.px(WIDTH), self.px(HEIGHT)
        root.geometry(f"{w}x{h}+{(root.winfo_screenwidth()-w)//2}+{(root.winfo_screenheight()-h)//3}")
        self.panel = tk.Frame(root, bg="white")
        self.panel.pack(fill="both", expand=True)
        self._brand(public)
        self._styles()
        root.protocol("WM_DELETE_WINDOW", root.destroy)
        root.bind("<Escape>", lambda _: root.destroy())

    def px(self, size):
        return round(size * self.scale)

    def _photo(self, image, width, height=None):
        # Use native PNG support, including frozen builds without PIL._imagingtk.
        target = (self.px(width), self.px(height or width))
        with io.BytesIO() as data:
            image.resize(target, Image.Resampling.LANCZOS).save(data, format="PNG")
            photo = tk.PhotoImage(master=self.root, data=data.getvalue(), format="png")
        self.images.append(photo)
        return photo

    def _brand(self, public):
        # Windows chooses the title-bar and taskbar sizes from the same multi-size ICO as the EXE.
        has_icon = False
        if sys.platform == "win32":
            try:
                self.root.iconbitmap(str(public / "favicon.ico"))
                has_icon = True
            except tk.TclError:
                LOG.warning("首次登录窗口未能读取 ICO，改用品牌 PNG")
        for filename in ("ivyea-logo.png", "favicon.png"):
            try:
                with Image.open(public / filename) as logo:
                    badge = self._photo(logo, 54)
                    if not has_icon and sys.platform != "darwin":
                        try:
                            self.root.iconphoto(False, self._photo(logo, 32), self._photo(logo, 16))
                        except tk.TclError:
                            LOG.warning("系统未能设置首次登录窗口图标")
            except (OSError, tk.TclError):
                LOG.warning("首次登录窗口无法加载 %s", filename)
                continue
            self._place(tk.Label(self.panel, name="brand", image=badge, bg="white", bd=0), 28, 28, 54, 54)
            return
        self._label("Ivyea", 28, 55, 54, 16, GREEN, bold=True)

    def _place(self, widget, x, y, width, height):
        widget.place(x=self.px(x), y=self.px(y), width=self.px(width), height=self.px(height))
        return widget

    def _label(self, text, x, cy, width, size, fg, bg="white", bold=False):
        widget = tk.Label(self.panel, text=text, anchor="w", fg=fg, bg=bg, padx=0, pady=0, bd=0,
                          font=(self.family, -self.px(size), "bold" if bold else "normal"))
        return self._place(widget, x, cy - size, width, size * 2)

    def _box(self, width, height, radius, fill, edge, stroke=1, surface="white"):
        image = Image.new("RGB", (width * 4, height * 4), surface)
        ImageDraw.Draw(image).rounded_rectangle((0, 0, image.width - 1, image.height - 1), radius * 4,
                                               fill=fill, outline=edge, width=stroke * 4)
        return self._photo(image, width, height)

    def _styles(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.element_create("Credential.field", "image", self._box(12, 12, 0, CARD, CARD),
                             ("focus", self._box(12, 12, 4, "#e5f2ec", "#a9cdba", surface=CARD)),
                             border=self.px(4), padding=(self.px(4), self.px(1)))
        style.layout("Credential.TEntry", [
            ("Credential.field", {"sticky": "nswe", "children": [("Entry.textarea", {"sticky": "nswe"})]})
        ])
        style.configure("Credential.TEntry", foreground=INK, selectbackground="#b9e5d3", selectforeground=INK)
        for name, bg, fill, edge, hover, pressed, fg, size in (
            ("Copy", CARD, "white", "#d8e1dd", "#edf7f2", "#deeee6", "#28463a", 13),
            ("Eye", CARD, CARD, CARD, "#e5eee9", "#d7e9de", MUTED, 13),
            ("Cancel", "white", "white", "#d3ded9", CARD, RULE, "#344b42", 15),
            ("Continue", "white", GREEN, GREEN, "#076b47", "#055738", "white", 15),
        ):
            element = name + ".surface"
            style.element_create(element, "image", self._box(28, 28, 9, fill, edge, surface=bg),
                                 ("pressed", self._box(28, 28, 9, pressed, pressed, surface=bg)),
                                 ("focus", self._box(28, 28, 9, fill, "#47b68d", 2, bg)),
                                 ("active", self._box(28, 28, 9, hover, hover, surface=bg)),
                                 border=self.px(10), padding=self.px(3))
            key = name + ".TButton"
            style.layout(key, [(element, {"sticky": "nswe", "children": [("Button.label", {"sticky": ""})]})])
            style.configure(key, background=bg, foreground=fg, anchor="center", padding=0,
                            font=(self.family, -self.px(size), "bold" if name == "Continue" else "normal"))

    def _button(self, style, text, command, *rect, **options):
        button = ttk.Button(self.panel, text=text, style=style + ".TButton", cursor="hand2",
                            command=command, takefocus=True, **options)

        def activate(event):
            event.widget.invoke()
            return "break"

        button.bind("<Return>", activate)
        return self._place(button, *rect)

    def _field(self, name, label, value, top, icon, *, secret=False):
        glyph = self._photo(_mark(icon, MUTED), 21)
        self._place(tk.Label(self.panel, image=glyph, bg=CARD, bd=0), 47, top + 25, 22, 22)
        self._label(label, 81, top + 22, 215, 13, MUTED, CARD)
        entry = ttk.Entry(self.panel, style="Credential.TEntry", font=(self.mono, -self.px(17)),
                          exportselection=False, show="•" if secret else "")
        entry.insert(0, value)
        entry.configure(state="readonly")
        self._place(entry, 77, top + 33, 240, 28)
        if secret:
            show = self._photo(_mark("show", MUTED), 20)
            hide = self._photo(_mark("hide", GREEN), 20)

            def toggle():
                reveal = bool(entry.cget("show"))
                entry.configure(show="" if reveal else "•")
                eye.configure(image=hide if reveal else show, text="隐藏密码" if reveal else "显示密码")

            eye = self._button("Eye", "显示密码", toggle, 324, top + 19, 34, 34, image=show, compound="image")
        self._button("Copy", "复制" + name, lambda: self._copy(name, entry),
                     369, top + 18, 108, 36, image=self.copy_icon, compound="left")

    def _copy(self, name, entry):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(entry.get())
        except tk.TclError:
            hint = "请显示密码后选中并手动复制。" if name == "密码" else "请选中账号并手动复制。"
            self.note.configure(text="复制失败，" + hint, fg="#a34124", image="")
        else:
            self.note.configure(text=name + "已复制，粘贴后请清空剪贴板。", fg=GREEN, image=self.done_icon)

    def _confirm(self):
        self.accepted = True
        self.root.destroy()

    def run(self, password):
        self._label("保存管理员登录信息", 98, 39, 398, 22, INK, bold=True)
        self._label("初始密码仅显示一次，请保存到密码管理器。", 98, 71, 398, 14, MUTED)
        card = self._box(468, 146, 14, CARD, RULE)
        self._place(tk.Label(self.panel, bg="white", image=card, bd=0), 28, 107, 468, 146)
        self._place(tk.Frame(self.panel, bg=RULE), 47, 179, 430, 1)
        self.copy_icon = self._photo(_mark("copy", "#3b5d50"), 17)
        self.done_icon = self._photo(_mark("check", GREEN), 18)
        self._field("账号", "管理员账号", "admin", 108, "user")
        self._field("密码", "初始密码", password, 180, "lock", secret=True)
        shield = self._photo(_mark("shield", GREEN), 18)
        self.note = self._label("首次登录后，请在「账号安全」中修改密码。", 30, 278, 462, 13, MUTED)
        self.note.configure(image=shield, compound="left", padx=self.px(4))
        self._button("Cancel", "取消", self.root.destroy, 28, 308, 128, 46)
        self._button("Continue", "已保存，继续启动", self._confirm, 168, 308, 328, 46,
                     image=self._photo(_mark("arrow", "white"), 18), compound="right")
        self.root.deiconify()
        self.root.mainloop()
        return self.accepted
