"""Registration of the built-in deferred-job strategy cohort."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .registry import DeferredJobAdapterRegistry

from .autofill import AutofillAdapter
from .document_ai import DocumentAIAdapter
from .email import EmailIngestAdapter
from .files import FileExtractAdapter, FileSummarizeAdapter
from .form_change import FormChangeAdapter
from .reports import (
    AIReportAdapter,
    ReportExecutionAdapter,
)


def register_adapters(registry: DeferredJobAdapterRegistry) -> None:
    """Register the clean-cutover deferred workflow cohort."""
    for adapter in (
        EmailIngestAdapter(),
        AIReportAdapter(),
        ReportExecutionAdapter(),
        AutofillAdapter(),
        DocumentAIAdapter(),
        FileExtractAdapter(),
        FileSummarizeAdapter(),
        FormChangeAdapter(),
    ):
        registry.register(adapter)
