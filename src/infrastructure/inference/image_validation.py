"""Validate and normalize image bytes before inference.

The content is checked, not the filename: the format is identified from the
file signature and only Pillow's JPEG and PNG decoders are ever run on the data
(no other image plugin parses untrusted input). ``PIL.Image.open`` is not used on
purpose: Ultralytics replaces it process-wide with a wrapper that tries to load
an extra HEIF plugin when a file cannot be opened. Size limits are enforced on the byte length and
on the header dimensions *before* the pixels are decoded (decompression-bomb
protection). The decoded image is normalized to RGB with EXIF orientation
applied; the input bytes are never modified.

Nothing here reads URLs or arbitrary paths: callers pass bytes. ``read_image_file``
exists for trusted local tooling (validation script) only.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageFile, ImageOps, JpegImagePlugin, PngImagePlugin

from configs.settings import Settings
from src.infrastructure.inference.exceptions import (
    ImageTooLargeError,
    InvalidImageError,
    UnsupportedImageFormatError,
)
from src.infrastructure.inference.schemas import ImageFormat, ImageInfo

_DECODERS: dict[ImageFormat, type[ImageFile.ImageFile]] = {
    "JPEG": JpegImagePlugin.JpegImageFile,
    "PNG": PngImagePlugin.PngImageFile,
}
_SIGNATURES: tuple[tuple[bytes, ImageFormat], ...] = (
    (b"\xff\xd8\xff", "JPEG"),
    (b"\x89PNG\r\n\x1a\n", "PNG"),
)
# Recognized image formats that are deliberately not supported (415, not 422).
_OTHER_IMAGE_SIGNATURES = (b"GIF87a", b"GIF89a", b"BM", b"II*\x00", b"MM\x00*", b"\x00\x00\x01\x00")


@dataclass(frozen=True, slots=True)
class ImageLimits:
    max_bytes: int
    max_width: int
    max_height: int
    max_pixels: int

    @classmethod
    def from_settings(cls, settings: Settings) -> ImageLimits:
        return cls(
            max_bytes=settings.max_upload_size_bytes,
            max_width=settings.MAX_IMAGE_WIDTH,
            max_height=settings.MAX_IMAGE_HEIGHT,
            max_pixels=settings.MAX_IMAGE_WIDTH * settings.MAX_IMAGE_HEIGHT,
        )


@dataclass(frozen=True, slots=True)
class ValidatedImage:
    """Decoded RGB image (orientation applied) plus facts about the original bytes."""

    image: Image.Image
    info: ImageInfo

    @property
    def width(self) -> int:
        return self.image.width

    @property
    def height(self) -> int:
        return self.image.height


def validate_image(data: bytes, limits: ImageLimits) -> ValidatedImage:
    """Return a normalized RGB image or raise an ``ImageError`` subclass."""
    if not data:
        raise InvalidImageError(message="Ảnh rỗng.")
    if len(data) > limits.max_bytes:
        raise ImageTooLargeError(message="Ảnh vượt quá dung lượng cho phép.")

    image_format = _identify(data)
    try:
        with _DECODERS[image_format](io.BytesIO(data)) as opened:
            width, height = opened.size  # header only, nothing decoded yet
            _check_dimensions(width, height, limits)
            opened.load()  # full decode: truncated/corrupted data fails here
            oriented = ImageOps.exif_transpose(opened)
            rgb = oriented.convert("RGB")
    except (OSError, ValueError, SyntaxError, EOFError) as exc:
        raise InvalidImageError(message="Ảnh bị hỏng hoặc không đọc được.") from exc

    # EXIF rotation may swap width/height: re-check the normalized size.
    _check_dimensions(rgb.width, rgb.height, limits)
    info = ImageInfo(
        width=rgb.width,
        height=rgb.height,
        format=image_format,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )
    return ValidatedImage(image=rgb, info=info)


def read_image_file(path: Path, limits: ImageLimits) -> ValidatedImage:
    """Validate a local file chosen by trusted tooling (never by an HTTP user)."""
    if not path.is_file():
        raise InvalidImageError(message="Không tìm thấy tệp ảnh.")
    if path.stat().st_size > limits.max_bytes:
        raise ImageTooLargeError(message="Ảnh vượt quá dung lượng cho phép.")
    return validate_image(path.read_bytes(), limits)


def _identify(data: bytes) -> ImageFormat:
    for signature, image_format in _SIGNATURES:
        if data.startswith(signature):
            return image_format
    if data.startswith(_OTHER_IMAGE_SIGNATURES) or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        raise UnsupportedImageFormatError()
    raise InvalidImageError(message="Nội dung không phải ảnh JPEG hoặc PNG hợp lệ.")


def _check_dimensions(width: int, height: int, limits: ImageLimits) -> None:
    if width <= 0 or height <= 0:
        raise InvalidImageError(message="Ảnh có kích thước không hợp lệ.")
    if width > limits.max_width or height > limits.max_height:
        raise ImageTooLargeError(message="Ảnh vượt quá kích thước cho phép.")
    # Decompression-bomb guard: our limit and Pillow's own limit (checked here
    # because the decoders are used directly, without Image.open).
    pillow_limit = Image.MAX_IMAGE_PIXELS
    if width * height > limits.max_pixels or (pillow_limit and width * height > pillow_limit):
        raise ImageTooLargeError(message="Ảnh vượt quá số điểm ảnh cho phép.")
