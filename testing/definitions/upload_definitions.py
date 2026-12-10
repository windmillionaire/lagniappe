from dataclasses import dataclass
from enum import Enum

from ..utility.test_file import TestFile


class UploadMethod(Enum):
    """How to trigger the file upload."""

    FILE_INPUT = "file_input"  # Set via hidden file input
    DRAG_DROP = "drag_drop"  # Drag and drop onto dropzone


class UploadType(Enum):
    """Type of upload - affects processing behavior."""

    FILE = "file"  # Standard file upload
    IMAGE = "image"  # Image upload with resize/processing


@dataclass
class UploadDefinition:
    """Definition for a file upload in tests.

    Attributes:
        file: TestFile object
        display_name: Optional custom display name (defaults to filename)
        upload_type: Type of upload (file or image)
        method: How to trigger the upload (file_input, drag_drop)
    """

    file: TestFile
    upload_type: UploadType
    display_name: str | None = None
    method: UploadMethod | None = None
    filename: str | None = None
    rows: int | None = None
    columns: int | None = None
