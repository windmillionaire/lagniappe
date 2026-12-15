"""Bounded raster image previews shared by on-site AI and external API tools."""

from __future__ import annotations

from io import BytesIO
from typing import NotRequired, TypedDict

from PIL import Image, ImageOps


IMAGE_PREVIEW_MAX_EDGE = 1024
IMAGE_PREVIEW_MAX_BYTES = 512 * 1024
IMAGE_PREVIEW_MIME_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
_FALLBACK_EDGES = (IMAGE_PREVIEW_MAX_EDGE, 768, 512, 384)
_JPEG_QUALITIES = (82, 70, 58)
_WEBP_QUALITIES = (82, 70, 58)


class ImagePreviewPart(TypedDict):
    """Inline bounded preview image returned to the on-site model for visual review."""

    bytes: bytes
    mime_type: str
    report_file_ref: NotRequired[str]
    file_label: NotRequired[str]


def _has_alpha(image: Image.Image) -> bool:
    return image.mode in {"RGBA", "LA"} or "transparency" in image.info


def _encode_png(image: Image.Image) -> bytes:
    target = image if image.mode == "RGBA" else image.convert("RGBA")
    buffer = BytesIO()
    target.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _encode_webp(image: Image.Image, *, quality: int, alpha: bool) -> bytes:
    target = (
        (image if image.mode == "RGBA" else image.convert("RGBA"))
        if alpha
        else (image if image.mode == "RGB" else image.convert("RGB"))
    )
    buffer = BytesIO()
    target.save(buffer, format="WEBP", quality=quality, method=4)
    return buffer.getvalue()


def _encode_jpeg(image: Image.Image, *, quality: int) -> bytes:
    target = image if image.mode == "RGB" else image.convert("RGB")
    buffer = BytesIO()
    target.save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def build_image_preview(
    image_bytes: bytes,
    media_type: str | None = None,
    *,
    max_edge: int = IMAGE_PREVIEW_MAX_EDGE,
    max_bytes: int = IMAGE_PREVIEW_MAX_BYTES,
) -> tuple[int, int, bytes, str] | None:
    """Return ``(orig_width, orig_height, preview_bytes, preview_mime)`` within bounds.

    Preserves small JPEG/PNG/WebP images directly without re-encoding. Larger
    images and GIFs are converted to bounded JPEG/PNG/WebP previews guaranteed
    not to exceed ``max_bytes`` when Pillow can decode the image.
    """
    if not image_bytes:
        return None
    normalized_mime = (
        media_type.partition(";")[0].strip().casefold()
        if isinstance(media_type, str)
        else ""
    )
    try:
        with Image.open(BytesIO(image_bytes)) as opened:
            transposed = ImageOps.exif_transpose(opened)
            width, height = transposed.size
            if width <= 0 or height <= 0:
                return None
            if (
                normalized_mime in IMAGE_PREVIEW_MIME_TYPES
                and len(image_bytes) <= max_bytes
                and max(width, height) <= max_edge
            ):
                return width, height, image_bytes, normalized_mime

            alpha = _has_alpha(transposed)
            edges = tuple(
                dict.fromkeys(
                    min(edge, max_edge)
                    for edge in (max_edge, *_FALLBACK_EDGES)
                    if min(edge, max_edge) > 0
                )
            )
            for index, edge in enumerate(edges):
                candidate = transposed.copy()
                candidate.thumbnail((edge, edge), Image.Resampling.LANCZOS)
                if alpha:
                    if index == 0:
                        png_bytes = _encode_png(candidate)
                        if png_bytes and len(png_bytes) <= max_bytes:
                            return width, height, png_bytes, "image/png"
                    for quality in _WEBP_QUALITIES:
                        webp_bytes = _encode_webp(
                            candidate, quality=quality, alpha=True
                        )
                        if webp_bytes and len(webp_bytes) <= max_bytes:
                            return width, height, webp_bytes, "image/webp"
                else:
                    for quality in _JPEG_QUALITIES:
                        jpeg_bytes = _encode_jpeg(candidate, quality=quality)
                        if jpeg_bytes and len(jpeg_bytes) <= max_bytes:
                            return width, height, jpeg_bytes, "image/jpeg"
            return None
    except Exception:
        return None
