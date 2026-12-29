"""Terminal uploads must preserve returned files during rapid submissions."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from io import BytesIO
from pathlib import Path
from threading import Barrier

import pytest
from PIL import Image

from app.services import terminal_service as service


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 5, 8, 9, 10, tzinfo=tz)


@pytest.fixture
def images(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "_UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(service, "datetime", Clock)
    return tmp_path


def sample(n):
    data = BytesIO()
    Image.new("RGB", (1, 1), (n, 0, 0)).save(data, "PNG")
    return data.getvalue()


def test_upload_preserves_earlier_path_and_extension(images):
    first = images / "upload_20261205_080910.png"
    first.write_bytes(sample(0))
    files = set()
    for n, name in enumerate(("灯.png", "灯.png", "", "unnamed"), 1):
        content = sample(n)
        result = service.save_upload_image(name, content)
        path = Path(result["path"])
        assert result["ok"] and result["size"] == len(content)
        assert path.parent == images and path.suffix == ".png"
        assert path.read_bytes() == content
        assert first.read_bytes() == sample(0)
        files.add(path)
    assert len(files) == 4


def test_concurrent_same_second_uploads_return_distinct_paths(images):
    ready = Barrier(8, timeout=5)
    inputs = [sample(i) for i in range(8)]

    def upload(content):
        ready.wait()
        return Path(service.save_upload_image("picture.png", content)["path"])

    with ThreadPoolExecutor(max_workers=8) as pool:
        paths = list(pool.map(upload, inputs))
    assert len(set(paths)) == 8
    assert [p.read_bytes() for p in paths] == inputs
