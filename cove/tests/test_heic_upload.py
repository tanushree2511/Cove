"""iPhone photos (HEIC) are stored as JPEG. The sample is built like an iPhone's: 512 px tiles, lying on its side."""
import io
import os

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

SAMPLE = os.path.join(os.path.dirname(__file__), "data", "iphone_style.heic")


@pytest.fixture
def upload(tmp_path, monkeypatch):
    monkeypatch.setenv("COVE_SKIP_MODEL_LOAD", "1")
    from api import server
    monkeypatch.setattr(server, "TEST_IMAGES_DIR", str(tmp_path))
    monkeypatch.setattr(server, "run_indexing_job", lambda *a, **k: server.indexing_job.update(status="idle"))
    client = TestClient(server.app)
    return lambda name, data: client.post("/upload", files=[("files", (name, io.BytesIO(data), "image/heic"))]).json()


def test_iphone_photo_is_stored_whole_and_upright(upload, tmp_path):
    with open(SAMPLE, "rb") as f:
        data = f.read()
    assert upload("IMG_0001.HEIC", data)["saved"] == ["IMG_0001.jpg"]
    image = cv2.imread(str(tmp_path / "IMG_0001.jpg"))
    assert image.shape == (1360, 1000, 3)
    for (y, x), colour in {(300, 250): (0, 0, 220), (300, 750): (0, 200, 0), (1000, 250): (220, 0, 0), (1000, 750): (0, 220, 220)}.items():
        assert np.abs(image[y, x].astype(int) - colour).max() < 40      # the sample carries no colour matrix label
    assert upload("IMG_0001.HEIC", data)["saved"] == ["IMG_0001.jpg"]          # importing it again adds no copy
    assert os.listdir(tmp_path) == ["IMG_0001.jpg"]


@pytest.mark.parametrize("data", [b"", b"not a photo", b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 500])
def test_damaged_heic_is_refused(upload, tmp_path, data):
    result = upload("broken.heic", data)
    assert result["saved"] == [] and result["rejected"][0]["name"] == "broken.heic"
    assert os.listdir(tmp_path) == []


@pytest.mark.parametrize("kind", ["WEBP", "BMP", "GIF", "TIFF"])
def test_other_photo_formats_are_stored_as_jpeg(upload, tmp_path, kind):
    from PIL import Image
    photo = Image.new("RGB", (80, 40), (200, 30, 30))
    photo.paste((30, 30, 200), (40, 0, 80, 40))
    data = io.BytesIO()
    photo.save(data, kind)
    name = f"pic.{kind.lower()}"
    assert upload(name, data.getvalue())["saved"] == ["pic.jpg"]
    image = cv2.imread(str(tmp_path / "pic.jpg"))
    assert image.shape == (40, 80, 3) and image[20, 20, 2] > 150 and image[20, 60, 0] > 150
    assert upload(name, b"not a photo")["rejected"]


def test_transparent_and_16_bit_photos(upload, tmp_path):
    from PIL import Image
    data = io.BytesIO()
    Image.new("RGBA", (20, 20), (0, 0, 0, 0)).save(data, "WEBP", lossless=True)
    upload("clear.webp", data.getvalue())
    assert cv2.imread(str(tmp_path / "clear.jpg")).min() > 250
    for name, photo in {"grey": np.full((20, 20), 32768, "uint16"), "colour": np.full((20, 20, 3), 32768, "uint16")}.items():
        assert upload(f"{name}.tif", cv2.imencode(".tif", photo)[1].tobytes())["saved"] == [f"{name}.jpg"]
        assert abs(int(cv2.imread(str(tmp_path / f"{name}.jpg"))[10, 10, 0]) - 128) < 4
