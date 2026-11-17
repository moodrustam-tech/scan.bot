from io import BytesIO

import pytest
from PIL import Image

from bot.services.image import ImageError, check_mime, check_size, prepare_image
from tests.fakes import jpeg_bytes


def test_resizes_to_1568_long_side():
    out = Image.open(BytesIO(prepare_image(jpeg_bytes(3000, 2000))))
    assert out.format == "JPEG"
    assert max(out.size) == 1568


def test_small_image_not_upscaled():
    out = Image.open(BytesIO(prepare_image(jpeg_bytes(800, 600))))
    assert out.size == (800, 600)


def test_exif_and_gps_removed_and_orientation_applied():
    src = jpeg_bytes(400, 200, exif_gps=True)
    assert Image.open(BytesIO(src)).getexif().get(0x010F) == "PhoneMaker"
    out = Image.open(BytesIO(prepare_image(src)))
    assert len(out.getexif()) == 0
    assert out.size == (200, 400)  # rotated per orientation tag before stripping


def test_png_and_webp_accepted():
    for fmt in ("PNG", "WEBP"):
        assert prepare_image(jpeg_bytes(100, 100, fmt=fmt))[:2] == b"\xff\xd8"


def test_gif_and_garbage_rejected():
    with pytest.raises(ImageError) as e:
        prepare_image(jpeg_bytes(50, 50, fmt="GIF"))
    assert e.value.code == "bad_type"
    with pytest.raises(ImageError):
        prepare_image(b"not an image at all")


def test_size_limits():
    with pytest.raises(ImageError) as e:
        prepare_image(b"x" * (2 * 1024 * 1024), max_mb=1)
    assert e.value.code == "too_large"
    check_size(None, 10)
    check_size(10 * 1024 * 1024, 10)
    with pytest.raises(ImageError):
        check_size(10 * 1024 * 1024 + 1, 10)


def test_mime_check():
    check_mime("image/JPEG")
    for bad in ("application/pdf", None, "image/gif"):
        with pytest.raises(ImageError):
            check_mime(bad)
