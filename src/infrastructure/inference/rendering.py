"""Draw an inference result on a copy of the image.

Only the detections of the given result are drawn, at their exact pixel
coordinates; the output keeps the dimensions of the normalized input image and
the input image object is not modified. Pillow's bundled font is used, so
nothing is downloaded (Ultralytics' own plotting may fetch fonts online).
"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont

from src.infrastructure.inference.schemas import AnnotatedImage, ImageFormat, InferenceResult

_BOX_COLOR = (255, 0, 0)
_OTHER_COLOR = (0, 128, 255)
_TEXT_COLOR = (255, 255, 255)
_MEDIA_TYPES: dict[ImageFormat, str] = {"JPEG": "image/jpeg", "PNG": "image/png"}


def render_annotations(
    image: Image.Image,
    result: InferenceResult,
    *,
    image_format: ImageFormat = "JPEG",
    jpeg_quality: int = 90,
) -> AnnotatedImage:
    """Return the annotated image as encoded bytes (JPEG or PNG)."""
    if (image.width, image.height) != (result.image_width, result.image_height):
        raise ValueError("result dimensions do not match the image")

    canvas = image.convert("RGB")  # always a new image: the input is untouched
    draw = ImageDraw.Draw(canvas)
    short_side = min(canvas.width, canvas.height)
    line_width = max(2, round(short_side / 400))
    font = ImageFont.load_default(size=max(12, short_side // 60))

    for detection in result.detections:
        box = detection.bounding_box
        is_target = detection.class_id == result.target_class_id
        color = _BOX_COLOR if is_target else _OTHER_COLOR
        draw.rectangle((box.x1, box.y1, box.x2, box.y2), outline=color, width=line_width)
        label = f"{detection.class_name} {detection.confidence:.2f}"
        _draw_label(draw, (box.x1, box.y1), label, font, color)

    summary = f"{result.target_class_name}: {result.pest_count}"
    _draw_label(draw, (0, 0), summary, font, (0, 0, 0), below=True)

    buffer = io.BytesIO()
    if image_format == "JPEG":
        canvas.save(buffer, format="JPEG", quality=jpeg_quality)
    else:
        canvas.save(buffer, format="PNG")
    return AnnotatedImage(
        content=buffer.getvalue(),
        media_type=_MEDIA_TYPES[image_format],
        format=image_format,
        width=canvas.width,
        height=canvas.height,
    )


def _draw_label(
    draw: ImageDraw.ImageDraw,
    anchor: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    background: tuple[int, int, int],
    *,
    below: bool = False,
) -> None:
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    text_w, text_h = right - left, bottom - top
    pad = max(2, text_h // 4)
    x = anchor[0]
    # Above the box when there is room, otherwise just inside it.
    y = anchor[1] if below or anchor[1] - text_h - 2 * pad < 0 else anchor[1] - text_h - 2 * pad
    draw.rectangle((x, y, x + text_w + 2 * pad, y + text_h + 2 * pad), fill=background)
    draw.text((x + pad - left, y + pad - top), text, fill=_TEXT_COLOR, font=font)
