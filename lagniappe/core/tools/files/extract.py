"""Text extraction from files via Document AI OCR and direct reading."""

lazy from google.cloud import documentai
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from lagniappe.core.definitions.asset import FileAsset
    from lagniappe.core.entities.deferred_job import DeferredJob
    from lagniappe.core.entities.notification import Notification
    from lagniappe.core.entities.file import File
    from lagniappe.core.entities.user import User
    from lagniappe.core.properties.file_options import Extract

from lagniappe import CONFIG

from ... import exceptions
from ...definitions import FileConsumer, FileConsumerLimitError, enforce_file_consumer
from .constants import DOCUMENT_AI_MIMETYPES
from .ooxml import OOXMLExtractionError, extract_ooxml, is_supported_ooxml


def get_file_text(file: File, *, actor: User | None = None, dispatch: bool = True) -> Extract:
    """Initiate text extraction for a file, dispatching to OCR or a background task.

    Args:
        file: File entity with mimetype and URI accessors.

    Returns:
        Dict with extraction status, and 'text' or 'error' when complete.
    """
    if dispatch and not getattr(actor, "is_authenticated", False):
        raise exceptions.ValidationError("File processing requires an authenticated actor.")
    extract = file.properties.extract

    text = file.properties.text

    if text.value:
        extract.status = "Text extraction complete."
        extract.complete = True
    elif text.extractable:
        extract.status = "Extracting text..."
        if dispatch:
            start_file_extraction(file, actor=actor)
    else:
        extract.error = "Unsupported file type."

    return extract


def start_file_extraction(
    file: File,
    *,
    actor: User | None,
    idempotency_key: str | None = None,
    delay_seconds: int = 5,
) -> tuple[DeferredJob, Notification | None]:
    """Dispatch extraction for a persisted file with an optional stable identity."""
    from ...definitions import DeferredJobSpec, DeferredJobType
    from ..deferred_jobs.service import DeferredJobs

    if actor is None or not getattr(actor, "is_authenticated", False):
        raise exceptions.ValidationError("File processing requires an authenticated actor.")
    return DeferredJobs.start(
        DeferredJobSpec(
            job_type=DeferredJobType.FILE_EXTRACT,
            actor=actor,
            inputs={"file": file},
            notification_body=None,
            client={},
            idempotency_key=idempotency_key,
            delay_seconds=delay_seconds,
        )
    )


# Document AI docs: https://cloud.google.com/document-ai/docs/ocr
def ocr_file(file: File, raise_errors: bool = False) -> Extract:
    """Run Document AI OCR or bounded OOXML extraction and store extracted text.

    Args:
        file: File entity with mimetype and URI accessors.

    Returns:
        Extract process property.
    """
    file_asset = cast("FileAsset", file.get_asset("file"))
    mime_type = file.mimetype
    filename = getattr(file, "filename", None)
    extract = file.properties.extract

    if is_supported_ooxml(filename=filename, mimetype=mime_type):
        try:
            enforce_file_consumer(
                getattr(file_asset, "size", None),
                FileConsumer.OOXML_EXTRACTION,
                filename=filename,
            )
            result = extract_ooxml(
                file_asset.get(),
                filename=filename,
                mimetype=mime_type,
            )
            if result and str(result.text or "").strip():
                extract.status = "Text extracted successfully."
                extract.complete = True
                file.text = result.text
            else:
                extract.error = "No text found in document."
        except (OOXMLExtractionError, ValueError, FileConsumerLimitError) as e:
            extract.error = str(e)
            if raise_errors:
                raise
        except Exception as e:
            exceptions.capture(e)
            extract.error = str(e)
            if raise_errors:
                raise
        return extract

    file_uri = file_asset.uri
    if file.mimetype not in DOCUMENT_AI_MIMETYPES:
        extract.error = "Unsupported file type."
        return extract

    try:
        client = documentai.DocumentProcessorServiceClient(
            credentials=CONFIG.google_credentials
        )

        name = CONFIG.OCR_PROCESSOR_ID

        mime_type = mime_type if mime_type else "application/octet-stream"
        request = documentai.ProcessRequest(
            name=name,
            gcs_document=documentai.GcsDocument(gcs_uri=file_uri, mime_type=mime_type),
        )

        result = client.process_document(request=request)
        document = result.document

        if document and document.text:
            extract.status = "Text extracted successfully."
            extract.complete = True
            file.text = document.text
        else:
            extract.error = "No text found in document."
    except Exception as e:
        exceptions.capture(e)
        extract.error = str(e)
        if raise_errors:
            raise

    return extract
