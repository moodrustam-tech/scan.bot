"""In-memory photo preparation: validate, fix orientation, downscale, re-encode as JPEG.

Re-encoding without passing `exif=` drops all EXIF metadata (GPS, device, time).
Nothing is ever written to disk.
"""

from io import BytesIO

from PIL import Image, ImageOps

MAX_SIDE = 1568
JPEG_QUALITY = 85
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "MPO"}  # MPO = multi-picture JPEG from some phones
ALLOWED_MIME = {"image/jpeg", "image/png", "image/webp"}
MAX_PIXELS = 60_000_000  # decompression-bomb guard

Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class ImageError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code  # "too_large" | "bad_type"


def check_size(size_bytes: int | None, max_mb: int) -> None:
    if size_bytes is not None and size_bytes > max_mb * 1024 * 1024:
        raise ImageError("too_large")


def check_mime(mime: str | None) -> None:
    if (mime or "").lower() not in ALLOWED_MIME:
        raise ImageError("bad_type")


def prepare_image(data: bytes, max_mb: int = 10, max_side: int = MAX_SIDE) -> bytes:
    check_size(len(data), max_mb)
    try:
        with Image.open(BytesIO(data)) as probe:
            fmt = probe.format
            probe.verify()
        if fmt not in ALLOWED_FORMATS:
            raise ImageError("bad_type")
        with Image.open(BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img)  # apply rotation before EXIF is dropped
            img = img.convert("RGB")
            img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            out = BytesIO()
            img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    except ImageError:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as e:
        raise ImageError("bad_type") from e
    return out.getvalue()
