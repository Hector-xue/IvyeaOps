"""Probe installed image paths in isolation. No vulnerability waiver or crafted input."""
from io import BytesIO
from pathlib import Path
import sys
import tempfile


def check_imports(version, python, attempts, loaded):
    # Pillow 11.3 eagerly probes its GIF plugin at preinit. The import guard
    # must have rejected the attempt, and neither arithmetic module may load.
    if loaded:
        raise AssertionError(("ImageMath loaded", version, sorted(loaded)))
    if attempts:
        if ((python, version) != ((3, 9), "11.3.0")
                or set(attempts) != {("PIL.GifImagePlugin", "PIL.ImageMath")}):
            raise AssertionError(("Unexpected ImageMath access", version, sorted(set(attempts))))
        print("::warning::Pillow 11.3.0 GifImagePlugin attempted ImageMath import. "
              "Probe blocked it. Native installs do not inherit this test guard.")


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
    check_imports(__version__, sys.version_info[:2], attempts, forbidden.intersection(sys.modules))
    print("Pillow", __version__, "3 Agent loaders + 6 Ops canvas paths with no ImageMath loaded during probe")


if __name__ == "__main__":
    probe()
