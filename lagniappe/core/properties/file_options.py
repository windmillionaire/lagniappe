from typing import TYPE_CHECKING, TypedDict, cast

from ..mixins import CacheMixin, ColumnMixin
from ..tools.ai.summarize import summarize_file
from ..tools.files.extract import get_file_text
from .base_process import ProcessProperty
from .base_property import Property

if TYPE_CHECKING:
    from collections.abc import Mapping
    from ..entities.file import File
    from ..entities.user import User


type _File = File


class ProcessingRequest(TypedDict):
    summarize: bool
    extract: bool


def _has_any(form_data: Mapping[str, object], *field_names: str) -> bool:
    return any(form_data.get(name) is not None for name in field_names)


class Extract(ProcessProperty[_File]):
    """Text extraction options (OCR via Document AI).

    When complete, stores the extracted text on the entity. Attributes:
    enabled, search (include in search cache), status.
    """

    if TYPE_CHECKING:
        enabled: bool | None
        search: bool | None
        status: str | None

    process_id = "options"
    section_id = "extract"
    attributes = ("status", "enabled", "search")

    def update(self, data: Mapping[str, object]) -> bool:  # ty: ignore[lost-keyword-for-regular-parameter] -- File forms use the existing data keyword.
        if not _has_any(data, "enable-extract", "extract", "search-text", "retry-extract"):
            return False

        retry = data.get("retry-extract") is not None
        if retry:
            self.error = None
            self.enabled = True
            if self.search is None:
                self.search = True
        else:
            self.enabled = (
                data.get("enable-extract") is not None or data.get("extract") is not None
            )
            self.search = (
                data.get("search-text") is not None
                or (
                    data.get("enable-extract") is not None
                    and data.get("extract") is None
                )
            )

        if self.enabled and not self.complete and not self.error:
            process = get_file_text(self.entity, dispatch=False)
            return bool(
                not process.complete
                and not process.error
                and process.status == "Extracting text..."
            )
        return False


class Summarize(CacheMixin, ProcessProperty[_File]):
    """AI summarization options.

    When complete, stores the generated summary on the entity.
    Attributes: enabled, search (include in search cache), status, and the two
    broad retrieval terms selected with an AI-generated summary.
    """

    if TYPE_CHECKING:
        retrieval_terms: list[str] | None
        enabled: bool | None
        search: bool | None
        status: str | None

    process_id = "options"
    section_id = "summarize"
    attributes = ("status", "enabled", "search", "retrieval_terms")

    @property
    def cache_key(self) -> str:
        return "keywords"

    @property
    def cache_value(self) -> str | None:
        if not self.search:
            return None
        terms = self.retrieval_terms
        if not isinstance(terms, list):
            return None
        cleaned = [term.strip() for term in terms if isinstance(term, str) and term.strip()]
        return " ".join(cleaned) if cleaned else None

    def update(self, data: Mapping[str, object]) -> bool:  # ty: ignore[lost-keyword-for-regular-parameter] -- File forms use the existing data keyword.
        if not _has_any(data, "enable-summarize", "summarize", "search-summary", "retry-summarize"):
            return False

        retry = data.get("retry-summarize") is not None
        if retry:
            self.error = None
            self.enabled = True
            if self.search is None:
                self.search = True
        else:
            self.enabled = (
                data.get("enable-summarize") is not None
                or data.get("summarize") is not None
            )
            self.search = (
                data.get("search-summary") is not None
                or (
                    data.get("enable-summarize") is not None
                    and data.get("summarize") is None
                )
            )

        if self.enabled and not self.complete and not self.error:
            process = summarize_file(self.entity, dispatch=False)
            return bool(
                not process.complete
                and not process.error
                and process.status == "Summarizing file..."
            )
        return False


def dispatch_file_processing(
    file: File, request: ProcessingRequest, *, actor: User
) -> Extract | Summarize | None:
    """Start persisted file work, chaining extraction behind summarization."""
    if request.get("summarize"):
        return summarize_file(
            file,
            actor=actor,
            parameters=(
                {"extract_after_summary": True}
                if request.get("extract")
                else {}
            ),
        )
    if request.get("extract"):
        return get_file_text(file, actor=actor)
    return None


class Options(ColumnMixin, Property[dict[str, object], _File]):
    """Aggregated file processing options (extract, summarize).

    Get:
        value (dict): The process options dict from entity storage.
    """

    _id = "options"

    @property
    def value(self) -> dict[str, object]:  # ty: ignore[incompatible-property-override] -- This projection is computed and read-only.
        if self.is_set:
            return cast("dict[str, object]", self._value)

        self._value = self.entity.get_process(self.id)

        return self._value

    @property
    def preload(self) -> dict[str, object]:
        return self.value
