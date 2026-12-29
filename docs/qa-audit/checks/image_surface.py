"""Probe installed image paths in isolation. No vulnerability waiver or crafted input."""
from io import BytesIO
from pathlib import Path
import sys
import tempfile


def probe():
    forbidden = {"PIL.ImageMath", "PIL._imagingmath"}
    assert not forbidden.intersection(sys.modules)
    attempts = []

    class Guard:
        def find_spec(self, fullname, path=None, target=None):
            if fullname in forbidden:
                frame = sys._getframe(1)
                while frame and frame.f_globals.get("__name__", "").startswith(("importlib.", "_frozen_importlib")):
                    frame = frame.f_back
                origin = frame.f_globals.get("__name__", "") if frame else ""
                attempts.append((origin if origin.startswith("PIL.") else "external", fullname))
                raise ImportError(fullname)

    sys.meta_path.insert(0, Guard())
    source = Path(__file__).resolve()
    if source.is_file():
        sys.path.insert(0, str(source.parents[3] / "server"))
    from PIL import Image, __version__
    from app.services.listing_image_compositor import normalise_canvas
    from ivyea_agent.local_vision import _load_rgb

    with tempfile.TemporaryDirectory() as tmp:
        for fmt, mode in (("JPEG", "RGB"), ("PNG", "RGBA"), ("WEBP", "RGB")):
            sample = Path(tmp) / ("fixture." + fmt)
            Image.new(mode, (45, 65), "white").save(sample, fmt)
            rgb, alpha = _load_rgb(str(sample))
            assert rgb.shape == (65, 45, 3) and (alpha is not None) == (mode == "RGBA")
            for fit in ("cover", "contain"):
                data = normalise_canvas(sample.read_bytes(), "320x480", mode=fit)
                with Image.open(BytesIO(data)) as image:
                    image.load()
                    assert image.size == (320, 480) and image.format == "PNG"
    assert not attempts and not forbidden.intersection(sys.modules), (
        "Pillow", __version__, "blocked imports", sorted(set(attempts)), "loaded", sorted(forbidden.intersection(sys.modules))
    )
    print("Pillow", __version__, "3 Agent loaders + 6 Ops canvas paths without ImageMath")


if __name__ == "__main__":
    probe()
