"""The 574 × 340 window. Drawing units are 1/2.5 point. No raster art or OS chrome."""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .lifecycle import ERROR, RUNNING, STARTING, STOPPING

WIDTH, HEIGHT = 574, 340
W, H = 1435, 850
S = 2
ASSETS = Path(__file__).with_name("assets")
AA = Image.Resampling.LANCZOS
PHASES = {
    RUNNING: ("#e5fced", "#04a01f", "#00990e"),
    STARTING: ("#e8f3ff", "#1685e8", "#1468ac"),
    STOPPING: ("#fff4db", "#d9891c", "#a9690c"),
    ERROR: ("#ffeded", "#ed4545", "#c12e31"),
}


def px(*values):
    return tuple(round(n * S) for n in values)


def truncated(text, maximum):
    if len(text) <= maximum:
        return text
    tail = min(7, maximum // 2)
    return text[:maximum - tail - 1] + "…" + text[-tail:]


def regions(mac, url):
    copy_x = 109 + 25.8 * min(25, len(url)) + 26
    rects = {
        "open": (50, 556, 936, 688), "stop": (962, 556, 1386, 688),
        "address": (107, 364, copy_x - 9, 434), "copy": (copy_x, 366, copy_x + 65, 428),
    }
    if not mac:
        rects.update(minimize=(1172, 29, 1290, 147), close=(1290, 29, 1410, 147))
    return rects


def hit(mac, state, x, y, width, height):
    x, y = x * W / width, y * H / height
    for name, (left, top, right, bottom) in regions(mac, state.url).items():
        if left <= x <= right and top <= y <= bottom:
            if name in ("address", "open") and state.phase != RUNNING:
                return ""
            if name == "stop" and state.phase == STOPPING:
                return ""
            return name
    return "drag" if 0 <= y < 212 else ""


@lru_cache(maxsize=16)
def font(name, size):
    return ImageFont.truetype(str(ASSETS / (name + (".otf" if name == "Mono" else ".ttf"))),
                              size, layout_engine=ImageFont.Layout.BASIC)


def mask_text(text, kind, size):
    f = font(kind, size * S)
    left, top, right, bottom = f.getbbox(text)
    mask = Image.new("L", (max(1, right - left), max(1, bottom - top)))
    ImageDraw.Draw(mask).text((-left, -top), text, fill=255, font=f)
    return mask


class Paint:
    def __init__(self, image):
        self.im = image
        self.d = ImageDraw.Draw(image)

    def rect(self, box, r, fill, edge=None, width=1):
        self.d.rounded_rectangle(px(*box), round(r * S), fill, edge, max(1, round(width * S)))

    def oval(self, x, y, rx, color, width=0, ry=None):
        self.d.ellipse(px(x - rx, y - (ry or rx), x + rx, y + (ry or rx)),
                       None if width else color, color if width else None, round(width * S) or 1)

    def line(self, points, color, width):
        self.d.line(px(*points), color, round(width * S), joint="curve")
        for pair in [points[:2], points[-2:]]:
            self.oval(*pair, width / 2 - 0.25, color)

    def text(self, text, kind, size, box, color, light=False):
        # Keep the ink bounds fixed across font hinting engines, not the em-square.
        mask = mask_text(text, kind, size)
        bounds = mask.getbbox()
        if not bounds:
            return
        x, y, w, h = box
        mask = mask.crop(bounds).resize(px(w, h), AA)
        if light:
            self.im.paste("#ffffff", px(x, y + 1.2), mask)
        self.im.paste(color, px(x, y), mask)

    def mono(self, text, x, cy, advance, ink_height, color, max_width, align_right=False):
        # Each glyph has a fixed advance; the clock never shifts with digit shape.
        f = font("Mono", 54 * S)
        advance = min(advance, max_width / len(text))
        scale = ink_height / (f.getbbox("0")[3] - f.getbbox("0")[1])
        if align_right:
            x -= advance * len(text)
        _, top, _, bottom = f.getbbox("0")
        for i, letter in enumerate(text):
            m = mask_text(letter, "Mono", 54)
            if letter == "0":
                m = m.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            m = Image.blend(m, m.filter(ImageFilter.MaxFilter(3)), .56)
            w = max(1, round(advance * S))
            h = max(1, round(m.height * scale * S))
            origin = cy + (f.getbbox(letter)[1] - (top + bottom) / 2) * scale
            if letter in "htp/:":
                delta = {"/": 5, "p": 2, ":": 2}.get(letter, 1)
                h -= delta * S
                origin += 1.5
            self.im.paste(color, px(x + i * advance, origin), m.resize((w, h), AA))

    def shadow(self, box, radius, dy, sigma, strength, inner=False):
        x1, y1, x2, y2 = box
        pad = math.ceil(sigma * 3 + abs(dy)) + 2
        w, h = x2 - x1, y2 - y1
        target = Image.new("L", px(w + 2 * pad, h + 2 * pad))
        local = px(pad, pad, w + pad, h + pad)
        ImageDraw.Draw(target).rounded_rectangle(local, round(radius * S), 255)
        mask = Image.new("L", target.size, strength if inner else 0)
        mask.paste(0 if inner else strength, (0, round(dy * S), mask.width, mask.height + round(dy * S)), target)
        mask = mask.filter(ImageFilter.GaussianBlur(sigma * S))
        if inner:
            clipped = Image.new("L", target.size)
            clipped.paste(mask, mask=target)
            mask = clipped
        self.im.paste("#283b53" if inner else "#111522", px(x1 - pad, y1 - pad), mask)


def _button_gradient(primary, width, height):
    """Interpolate the horizontal green and the short bevel independently."""
    tile = Image.new("RGB", (192, 128))
    pixels = tile.load()
    for y in range(tile.height):
        t = y / (tile.height - 1)
        for x in range(tile.width):
            s = x / (tile.width - 1)
            if primary:
                d = 3 - 14 * t**3 - 2 * (1 - t)**6
                pixels[x, y] = (round(14 - 13 * s + d * .25), round(184 - 25 * s + d),
                                round(84 + 12 * s - 5 * t**2 + 5 * math.sin(s * math.pi)))
            else:
                v = round(254 - 3 * t**2)
                pixels[x, y] = (v, v, min(255, v + 1))
    return tile.resize(px(width, height), Image.Resampling.BILINEAR)


def _base(mac):
    im = Image.new("RGB", px(W, H), "#fefefe")
    p = Paint(im)
    p.text("IvyeaOps", "Title", 68, (466 if mac else 70, 90, 287, 60), "#0a1316")
    if not mac:
        p.line([1215, 91, 1245, 91], "#444957", 4.5)
        p.line([1337, 78, 1363, 103], "#404653", 4)
        p.line([1337, 103, 1363, 78], "#404653", 4)

    panel = (52, 225, 1385, 505)
    p.shadow(panel, 27, 6, 6, 23)
    p.rect((52, 226, 1385, 506), 27, "#ffffff")
    p.rect(panel, 27, "#eaf0f6", "#cdd8e2", 1.25)
    p.shadow(panel, 27, 12, 18, 31, inner=True)
    p.shadow(panel, 27, 3, 6, 12, inner=True)
    p.d.line(px(79, 504.5, 1358, 504.5), "#fcfdff", 5)
    p.d.line(px(897.5, 277, 897.5, 454), "#aab6c4", 4)
    p.d.line(px(899, 277, 899, 454), "#fcfdff", 2)

    blue, purple = "#0684fc", "#5c39fb"
    p.rect((101.5, 274, 177, 349), 19, "#d4eafb", "#cbe6fc")
    p.rect((949, 274, 1024, 349), 19, "#e0e2fb", "#dcddfb")
    p.oval(139, 311, 26, blue, 4.5)
    p.oval(139, 311, 12, blue, 4, 25)
    for y in (303, 319):
        p.line([117, y, 161, y], blue, 4)
    p.oval(986.5, 311.5, 26, purple, 4.5)
    p.line([986.5, 301, 986.5, 314, 995, 318], purple, 4.5)
    p.text("控制台地址", "Labels", 39, (198, 293, 190, 37), "#3c4b59", True)
    p.text("运行时长", "Labels", 39, (1044, 293, 152, 37), "#3c4b59", True)

    for primary, box in ((True, (50, 557, 936, 688)), (False, (962, 557, 1385, 688))):
        x, y, r, b = box
        p.shadow(box, 25, 11, 9, 49)
        p.shadow(box, 25, 4, 4, 34)
        p.rect(box, 25, "#048341" if primary else "#a7afba")
        p.rect((x, y, r, b - 2), 25, "#08c862" if primary else "#f7f9fa",
               "#10ce62" if primary else "#bdc8d4", 1.6)
        p.rect((x + 2, y + 2, r - 2, b - 7), 23, "#ffffff")
        w, h = r - x - 3, b - y - 7
        m = Image.new("L", px(w, h))
        ImageDraw.Draw(m).rounded_rectangle((0, 0, m.width, m.height), 23 * S, 255)
        im.paste(_button_gradient(primary, w, h), px(x + 2, y + 4), m)
    p.text("打开控制台", "Labels", 45, (379, 599.5, 213, 41), "#ffffff")
    p.line([624, 631, 646, 609], "#ffffff", 5.5)
    p.d.line(px(627, 607, 647, 607, 647, 627), "#ffffff", 11)
    p.text("停止并退出", "Labels", 42, (1119, 600.5, 200, 40), "#222c34")
    p.d.arc(px(1040, 599, 1083, 642), 300, 600, "#ff5052", 9)
    p.line([1061.5, 600, 1061.5, 620], "#ff4a4e", 4.8)
    for x in (1052, 1071):
        p.oval(x, 604, 2.1, "#ff5052")

    gray = "#505b67"
    p.oval(76, 772, 21.5, gray, 4)
    p.oval(76, 765, 2.4, gray)
    p.d.rectangle(px(74, 769, 78, 782), gray)
    if mac:
        p.text("关闭窗口后服务继续运行，", "Footer", 34, (126, 755, 386, 34), "#424f5b")
        p.text("按", "Footer", 34, (532, 755, 31, 33), "#424f5b")
        # The Command symbol is a vector, including on systems without a symbol font.
        for x in (582, 600):
            for y in (762, 780):
                p.oval(x, y, 5.5, "#424f5b", 2.5)
        for x in (586.5, 595.5):
            p.line([x, 762, x, 780], "#424f5b", 2.5)
        for y in (766.5, 775.5):
            p.line([582, y, 600, y], "#424f5b", 2.5)
        p.oval(619, 772, 10.5, "#424f5b", 3.2, 12.5)
        p.line([621, 778, 629, 787], "#424f5b", 3)
        p.text("退出", "Footer", 35, (644, 756, 64, 32), "#424f5b")
    else:
        p.text("关闭窗口将停止后台服务", "Footer", 35, (126, 755, 377, 34), gray)
    return im


class Renderer:
    def __init__(self, mac=False):
        self.mac = mac
        self._static = _base(mac)
        self._cache_key = self._cache = None

    def _panel(self, state, hover, down):
        im = self._static.copy()
        p = Paint(im)
        fill, dot, ink = PHASES[state.phase]
        x = 791.5 if self.mac else 395.5
        p.rect((x, 83, x + 196, 149.5), 23, fill)
        p.oval(x + 37.5, 115, 10.8, dot)
        p.text(state.phase, "Labels", 35, (x + 69, 100, (102 if len(state.phase) == 3 else 69), 32), ink)
        address = truncated(state.url, 25)
        url_color = "#0875c6" if hover == "address" else "#0a1014"
        p.mono(address, 113.6, 397.5, 25.8, 31, url_color, 645)
        a, b, c, e = regions(self.mac, state.url)["copy"]
        p.shadow((a, b, c, e), 15, 5, 5, 40)
        p.rect((a, b + 2, c, e), 15, "#bbc4cc")
        p.rect((a, b, c, e - 2), 15, "#fefefe", "#d5dee6", 1.1)
        if state.copy:
            ok = state.copy == "已复制"
            color = "#078f50" if ok else "#c43838"
            p.text(state.copy, "Labels", 22, (a + 4, 386, 57, 20), color)
        else:
            for dx, dy in ((12, 10), (23, 19)):
                p.rect((a + dx, b + dy, a + dx + 32, b + dy + 32), 6, "#fefefe", "#405361", 4)
        p.mono(truncated(state.version, 26), 1389, 772, 19.55, 24, "#4e5965", 508, True)
        for name, box in regions(self.mac, state.url).items():
            disabled = ((name == "open" and state.phase != RUNNING)
                        or (name == "stop" and state.phase == STOPPING))
            if name == "address" or (not disabled and name != hover and name != down):
                continue
            x1, y1, x2, y2 = box
            if name in ("minimize", "close"):
                x1, x2 = x1 + 15, x2 - 15
                y1, y2 = y1 + 18, y2 - 12
            alpha = 118 if disabled else (35 if name == down else 15)
            color = "#ffffff" if disabled or (name == "open" and not down) else (
                "#ed4545" if name in ("close", "stop") else "#102338")
            ImageDraw.Draw(im, "RGBA").rounded_rectangle(px(x1, y1, x2, y2), S * (15 if name == "copy" else 24),
                                                         fill=(*bytes.fromhex(color[1:]), alpha))
        return im

    def draw(self, state, size, hover="", down=""):
        key = state.url, state.version, state.phase, state.copy, hover, down, size
        if key != self._cache_key:
            self._cache = self._panel(state, hover, down).resize(size, AA)
            self._cache_key = key
        dest = self._cache.copy()
        # Only redraw the timer strip, including its padding, on a clock tick.
        x, y, w, h = 947, 367, 390, 65
        strip = self._static.crop(px(x, y, x + w, y + h))
        Paint(strip).mono(state.uptime, 15.6, 31.4, 26.7, 31.4, "#06090c", 347)
        left, top = round(size[0] * x / W), round(size[1] * y / H)
        right, bottom = round(size[0] * (x + w) / W), round(size[1] * (y + h) / H)
        dest.paste(strip.resize((right - left, bottom - top), AA), (left, top))
        return dest
