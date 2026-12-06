"""File encoding and MIME detection."""

from codecs import getincrementaldecoder
from collections.abc import Mapping
from contextlib import suppress
from io import BytesIO
import re
from typing import TYPE_CHECKING, BinaryIO, Protocol

if TYPE_CHECKING:
    from werkzeug.datastructures import FileStorage
import filetype
from PIL import Image

from .constants import ENCODINGS, TEXT_MIMETYPES


RASTER_IMAGE_MEDIA_TYPES: dict[str, str] = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "GIF": "image/gif",
    "WEBP": "image/webp",
}
ALL_RASTER_IMAGE_MEDIA_TYPES: dict[str, str] = {
    **RASTER_IMAGE_MEDIA_TYPES,
    "BMP": "image/bmp",
}


class SampleReader(Protocol):
    def read_sample(self, size: int, /) -> bytes: ...


MIME_SAMPLE_BYTES = 8192
GENERIC_MIMETYPES = {None, "", "application/octet-stream", "text/plain"}
_TEXT_DOCUMENT_EXTENSIONS = {"txt", "md", "json", "vcf"}
_BINARY_CONTROLS = re.compile(rb"[\x00-\x08\x0b\x0e-\x1f\x7f]")


def _upload_sample(upload, size=MIME_SAMPLE_BYTES):
    if hasattr(upload, "read_sample"):
        return upload.read_sample(size)
    position = None
    with suppress(Exception):
        position = upload.tell()
    upload.seek(0)
    sample = upload.read(size)
    with suppress(Exception):
        upload.seek(position or 0)
    return sample or b""


def determine_encoding(upload: BinaryIO | SampleReader | FileStorage) -> str | None:
    """Detect the character encoding of an uploaded file by trial decoding."""
    sample = _upload_sample(upload, 1024)
    for encoding in ENCODINGS:
        try:
            sample.decode(encoding)
            return encoding
        except UnicodeDecodeError:
            continue
    return None


def determine_mimetype(upload: BinaryIO | SampleReader | FileStorage, filename: str | None, mimetype: str | None, encoding: str | None) -> str:
    """Resolve an upload MIME type from magic bytes and its extension."""
    mimetype = str(mimetype or "").partition(";")[0].strip().casefold()
    if mimetype in GENERIC_MIMETYPES:
        sample = _upload_sample(upload)
        kind = filetype.guess(sample)
        if kind:
            return kind.mime
        extension = (filename or "").rpartition(".")[2].casefold()
        if encoding:
            return TEXT_MIMETYPES.get(extension, "text/plain")
        # Some browsers supply no media type or encoding for ordinary documents.
        # The prefix can end in the middle of a valid UTF-8 character.
        if extension in _TEXT_DOCUMENT_EXTENSIONS and sample and not _BINARY_CONTROLS.search(sample):
            try:
                getincrementaldecoder("utf-8")().decode(sample, final=len(sample) < MIME_SAMPLE_BYTES)
            except UnicodeDecodeError:
                return mimetype
            return TEXT_MIMETYPES[extension]
    return mimetype


def verify_raster_image(
    data: bytes | bytearray | memoryview | BinaryIO,
    *,
    allowed_media_types: Mapping[str, str] = RASTER_IMAGE_MEDIA_TYPES,
) -> str | None:
    """Verify raster image bytes via Pillow and return the canonical MIME type, or None."""
    stream: BinaryIO
    restore_pos: int | None = None
    if isinstance(data, (bytes, bytearray, memoryview)):
        stream = BytesIO(data)
    else:
        stream = data
        with suppress(Exception):
            restore_pos = stream.tell()
            stream.seek(0)
    try:
        with Image.open(stream) as image:
            detected_format = str(image.format or "").upper()
            image.verify()
    except Exception:
        return None
    finally:
        if restore_pos is not None:
            with suppress(Exception):
                stream.seek(restore_pos)
    return allowed_media_types.get(detected_format)
