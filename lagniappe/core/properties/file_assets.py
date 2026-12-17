import json
from typing import TYPE_CHECKING, Any, NotRequired, Protocol, TypedDict, cast

if TYPE_CHECKING:
    from werkzeug.datastructures import FileStorage
    from ..definitions.asset import FileAsset as StoredFile, JSONAsset, JSONValue, TextAsset as StoredText
    from .file_options import Extract
    from ..entities.file import File
    from ..entities.ingress import Ingress
    from ..tools.database.assets import DirectUploadFile
    from ..tools.ingress import CsvRow
    from ..tools.files.html import SafeHTML

from ..mixins import CacheMixin
from ..definitions import (
    FileConsumer,
    FileConsumerLimitError,
    INGRESS_BATCH_SIZE,
    MutationIntent,
    enforce_file_consumer,
)
from ..tools.files import constants as file_constants
from ..tools.files import html as file_html
from ..tools.files.ooxml import is_supported_ooxml
from ..tools.files import utility as file_utility
from .base_asset import AssetProperty
from .base_property import UNSET


type _FileOwner = File | Ingress


class FilePart(TypedDict):
    uri: str
    mime_type: str
    report_file_ref: NotRequired[str]
    file_label: NotRequired[str]


class _PreparedUpload(Protocol):
    lagniappe_content_type: str | None


class FileAsset(AssetProperty[_FileOwner, "StoredFile", "FileStorage | DirectUploadFile"]):
    """The uploaded file for a File entity.

    The setter determines the mimetype and encoding from the upload.

    Set:
        value (file): File upload object.

    Get:
        value (str): Asset path.
        url (str | None): Signed URL for the file.
        preview (str | None): URL if the mimetype supports preview.
        image (str | None): URL if the mimetype is an image type.
        uri (str): Cloud storage URI (gs://...).
    """

    _id = "file"
    _asset_type = "file"
    _label = "File"
    _icon = "file"

    @property
    def value(self) -> StoredFile | None:
        return super().value

    @value.setter
    def value(self, value: FileStorage | DirectUploadFile) -> None:
        upload = value
        mimetype = upload.content_type or self.entity.mimetype
        self.entity.mimetype = file_utility.determine_mimetype(
            upload, self.entity.filename, mimetype, self.entity.encoding
        )

        if self.entity.mimetype in file_constants.TEXT_MIMETYPES.values():
            self.entity.encoding = file_utility.determine_encoding(upload)

        cast(_PreparedUpload, upload).lagniappe_content_type = self.entity.mimetype
        self._store_asset_value(upload)

    @property
    def url(self) -> str | None:
        return self.value.url if self.value else None

    @property
    def preview(self) -> str | None:
        mimetype = self.entity.mimetype
        if mimetype and mimetype in file_constants.PREVIEW_MIMETYPES:
            return self.url
        return None

    @property
    def image(self) -> str | None:
        mimetype = self.entity.mimetype
        if mimetype and mimetype in file_constants.IMAGE_MIMETYPES:
            return self.url
        return None

    @property
    def uri(self) -> str | None:
        return self.value.uri if self.value else None

    @property
    def uri_to_ai(self) -> FilePart | None:
        from ..tools.ai.constants import gemini_mimetype

        mime_type = gemini_mimetype(self.entity.mimetype)
        if not mime_type:
            return None

        uri = self.uri
        if not uri:
            return None
        return {"uri": uri, "mime_type": mime_type}


class TextAsset(CacheMixin, AssetProperty[_FileOwner, bool, "str | None"]):
    """Extracted text content for a File entity.

    If no text asset is stored, falls back to reading the file directly
    when it has a text mimetype and known encoding.

    Set:
        value (str): Text content to store.

    Get:
        value (bool | None): True if text exists, None otherwise.
        asset (str | None): The text content.

    Overrides:
        cache_value: Returns text only if extract.search is enabled.
        cache_key: Returns "doc".
    """

    _id = "text"
    _asset_type = "text"
    _label = "Text"
    _icon = "text"

    @property
    def is_text_file(self) -> bool:
        mimetype = self.entity.mimetype
        return bool(
            mimetype and mimetype in file_constants.TEXT_MIMETYPES.values()
        )

    @property
    def is_ooxml_file(self) -> bool:
        return is_supported_ooxml(
            filename=getattr(self.entity, "filename", None),
            mimetype=getattr(self.entity, "mimetype", None),
        )

    @property
    def extractable(self) -> bool:
        mimetype = self.entity.mimetype
        return bool(
            not self.is_text_file
            and (
                (mimetype and mimetype in file_constants.DOCUMENT_AI_MIMETYPES)
                or self.is_ooxml_file
            )
        )

    @property
    def value(self) -> bool | None:
        if self.is_set:
            return cast("bool | None", self._value)

        stored_asset = cast("StoredText | None", self.entity.get_asset(self.id))
        if stored_asset or self.is_text_file and self.entity.get_asset("file") and self.entity.encoding:
            self._value = True
        else:
            self._value = None

        return self._value

    @value.setter
    def value(self, value: str | None) -> None:
        self._markup = UNSET
        self._store_asset_value(value)
        self._value = True if value else None

    @property
    def asset(self) -> str | None:
        if getattr(self, "_asset", UNSET) is not UNSET:
            return cast("str | None", self._asset)

        stored_asset = cast("StoredText | None", self.entity.get_asset(self.id))
        if stored_asset:
            self._asset = stored_asset.get()
            return self._asset

        file_asset = cast("StoredFile | None", self.entity.get_asset("file"))
        encoding = self.entity.encoding

        if file_asset and encoding and self.is_text_file:
            try:
                enforce_file_consumer(
                    getattr(file_asset, "size", None),
                    FileConsumer.TEXT_PREVIEW,
                    filename=getattr(self.entity, "filename", None),
                )
            except FileConsumerLimitError:
                self._asset = None
                return self._asset
            self._asset = file_asset.text()
            return self._asset
        else:
            self._asset = None

        return self._asset

    @property
    def markup(self) -> SafeHTML | None:
        if getattr(self, "_markup", UNSET) is not UNSET:
            return cast("SafeHTML | None", self._markup)

        text = self.asset
        self._markup = (
            file_html.htmlize(text, self.entity.mimetype) if text else None
        )
        return self._markup

    @property
    def cache_value(self) -> str | None:
        extract = cast("Extract | None", self.entity.properties.get("extract"))
        if extract and extract.search:
            return self.asset

    @property
    def cache_key(self) -> str:
        return "doc"


class Rows(AssetProperty["Ingress"]):
    """Parsed CSV rows for an ingress file. Stored as a JSON asset.

    Set:
        value: Row data from the ProcessCSV stage.

    Get:
        asset (list[dict]): Row dicts keyed by column ID.
    """

    if TYPE_CHECKING:
        @property
        def asset(self) -> list[CsvRow] | None: ...

    _id = "rows"
    _asset_type = "json"


type ResultSlots = list[dict[str, Any] | None]


class Results(AssetProperty["Ingress", ResultSlots, ResultSlots | None]):
    """Committed results in order: legacy prefix, sealed blocks, pending rows."""

    _id = "results"
    _asset_type = "json"
    _asset: ResultSlots
    _TAIL_BYTES = 64 * 1024
    # Allow for keys, timestamps and other properties below Datastore's 1 MiB limit.
    _JSON_BUDGET = 1024 * 1024 - 32 * 1024
    _PART = "results_part_"
    _GROUP = "results_group_"

    @property
    def value(self) -> ResultSlots:
        slots = self.slots
        if self.entity.db.get("ingress_format") != 1:
            return slots
        execution = self.entity.get_process("execution")
        cursor = max(0, int(cast(int, execution.get("cursor") or 0)))
        if cursor >= len(slots):
            return slots
        return [result for result in slots[:cursor] if result is not None]

    @value.setter
    def value(self, value: ResultSlots | None) -> None:
        self.save_slots(value or [])

    @property
    def slots(self) -> ResultSlots:
        """Materialize the full list only for presentation or explicit edits."""
        if getattr(self, "_asset", UNSET) is not UNSET:
            return self._asset

        stored_asset = self._stored_asset()
        slots = cast(ResultSlots, stored_asset.get() or []) if stored_asset else []
        prefix = self.entity.get_process("execution").get("result_prefix")
        if isinstance(prefix, int):
            slots = slots[:prefix]
        for kind in (self._GROUP, self._PART):
            slots.extend(self._read_blocks(self._names(kind)))
        slots.extend(self._tail())
        self._asset = slots
        return slots

    def _tail(self) -> ResultSlots:
        return json.loads(cast(str, self.entity.db.get("result_tail", "[]")))

    def _names(self, prefix: str) -> list[str]:
        return sorted(name for name in self.entity.assets if name.startswith(prefix))

    def _read_blocks(self, names: list[str]) -> ResultSlots:
        rows: ResultSlots = []
        for name in names:
            asset = self.entity.get_asset(name)
            block = asset.get() if asset else None
            if not isinstance(block, list):
                raise ValueError(f"Missing or invalid import result block {name}")
            rows.extend(cast(ResultSlots, block))
        return rows

    def _retire(self, names: list[str]) -> None:
        """Remove descriptors now, and isolated blobs only after a successful save."""
        if not names:
            return
        self.entity.add_mutation_intents(*(
            MutationIntent.delete_blob(
                self.entity.assets.pop(name)["path"], "private", reason="retire-ingress-results",
            )
            for name in names
        ))
        self.entity.db["assets"] = json.dumps(self.entity.assets)

    def _tail_budget(self) -> int:
        # These persisted JSON fields and the tail all use ASCII escaping.
        used = sum(
            len(cast(str, self.entity.db.get(key, "")))
            for key in ("workflow", "execution", "assets")
        )
        return min(self._TAIL_BYTES, self._JSON_BUDGET - used)

    def stage(self, result: dict[str, Any], cursor: int, *, complete: bool) -> JSONAsset | None:
        """Prepare a single row for the same guarded commit as its domain writes."""
        entity = self.entity
        if self.id in entity.assets:
            # Older workers could write ahead of the cursor in the single asset.
            entity.get_process("execution").setdefault("result_prefix", cursor)
        rows = self._tail()
        rows.append(result)
        block = None
        if (
            not complete
            and len(rows) < INGRESS_BATCH_SIZE
            and len(encoded := json.dumps(rows)) < self._tail_budget()
        ):
            entity.db["result_tail"] = encoded
        else:
            # Fold every 25th block into a group so progress views need fewer
            # downloads. Each sealed part is merged at most once.
            parts = self._names(self._PART)
            merge = len(parts) >= INGRESS_BATCH_SIZE - 1
            prefix = self._GROUP if merge else self._PART
            if merge:
                rows = self._read_blocks(parts) + rows
            block = entity.save_asset(
                cast("JSONValue", rows), f"{prefix}{cursor + 1:012d}", "json", isolated=True,
            )
            if block is None:
                raise RuntimeError("Could not save import results")
            if merge:
                self._retire(parts)
            entity.db.pop("result_tail", None)

        if cursor == 0:
            self._asset = []
        if getattr(self, "_asset", UNSET) is not UNSET:
            self._asset[cursor:] = [result]
        return block

    def save_slots(self, value: ResultSlots) -> None:
        """Replace the list on reset or pruning, including any pending results."""
        self._store_asset_value(value)
        self._retire(self._names(self._GROUP) + self._names(self._PART))
        self.entity.db.pop("result_tail", None)
        self.entity.get_process("execution").pop("result_prefix", None)
        self._asset = value or []

    def save(self) -> None:
        self.save_slots(getattr(self, "_asset", None) or [])
