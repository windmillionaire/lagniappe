from collections.abc import Container, Iterable, Mapping
from typing import TYPE_CHECKING, TypedDict, cast
from urllib.parse import urlencode, urlparse

from ..definitions import Fetch, FieldType, FilterOptions, Ordering
from ..entities import Entities
from ..exceptions import ValidationError
from ..mixins import AIMixin, ColumnMixin, FilterMixin
from ..tools.database import get as database_get
from ..tools.files.downloads import download_image, downloaded_image_file
from ..tools.files.find_page import find_page
from ..tools.links import metadata as external
from ..tools.services import places as location
from .base_schema import SchemaProperty, SchemaSource

if TYPE_CHECKING:
    from google.cloud.datastore import Key

    from ..entities.condition import Condition
    from ..entities.entity import Entity
    from ..entities.page import Page
    from ..entities.task import Task

MAPS_SEARCH_URL = "https://www.google.com/maps/search/"


class LinkValue(TypedDict, total=False):
    """Display and identity fields shared by external URLs and entity links."""

    url: str
    title: str
    id: str
    name: str
    hash: str
    kind: str
    requires: list[str]


class Link(FilterMixin, ColumnMixin, AIMixin, SchemaProperty[LinkValue]):
    """Link field. Supports internal entity links (location="in") and
    external URLs (location="out").

    For internal links, value is an entity details dict. For external
    links, value is {url, title}. Titles are auto-fetched for external
    URLs if not provided.

    Set:
        value (dict | str): {url, title} for external, or entity
            urlsafe_key for internal links.

    Get:
        value (dict): {url, title} or entity details dict.
        sort_value (str): Lowercase title or entity name.
        filter_value (str): Title for external, entity hash for internal.
        ai_value (str): URL for external, entity name for internal.
    """

    def __init__(
        self, *args: SchemaSource, entity: Entity | None = None, **kwargs: object
    ) -> None:
        super().__init__(*args, entity=entity, **kwargs)
        self._fuzzy_match: bool | None = None

    @property
    def fuzzy_match(self) -> bool | None:
        return self._fuzzy_match

    @fuzzy_match.setter
    def fuzzy_match(self, value: bool | None) -> None:
        self._fuzzy_match = value

    # Property Attributes
    @property
    def icon(self) -> str:
        return getattr(self, "_icon", None) or cast(str, self["location"])

    @icon.setter
    def icon(self, value: str) -> None:
        self._icon = value

    @staticmethod
    def normalize_internal_snapshot(
        details: Mapping[str, object] | None,
    ) -> LinkValue | None:
        """Normalize an internal entity details snapshot without mutating the source."""
        if not details:
            return None
        link = dict(details)
        link.pop("parent", None)
        if link.get("kind") == "user":
            link["kind"] = "page"
        cleaned = {k: v for k, v in link.items() if v}
        return cast("LinkValue", cleaned) if cleaned else None

    @staticmethod
    def reconcile_fields(
        fields: Iterable[object],
        *,
        target_keys: Container[Key],
        resolved_by_key: Mapping[Key, Entity],
    ) -> bool:
        """Refresh surviving internal-link snapshots and clear deleted targets."""
        changed = False
        for field in fields:
            if not isinstance(field, Link) or not field.is_entity_valued:
                continue
            current = field.value
            if not isinstance(current, dict):
                continue
            key = database_get.datastore_key(current.get("id"))
            if key is None or key not in target_keys:
                continue
            target = resolved_by_key.get(key)
            refreshed = (
                Link.normalize_internal_snapshot(target.details)
                if target is not None
                else None
            )
            if refreshed is None:
                field.unset()
                changed = True
            elif refreshed != current:
                field.db_value = refreshed
                changed = True
        return changed

    @property
    def value(self) -> LinkValue | None:
        return super().value

    @value.setter
    def value(self, value: object) -> None:
        if not value:
            self._value = None
            return

        link: dict[str, object] | None = {}
        existing_value = cast(dict[str, dict[str, str]], self.entity.submission).get(self.id) or {}
        if self["location"] == "out":
            value = cast(dict[str, str], value)
            if not value.get("url"):
                self._value = None
                return
            link["url"] = value["url"]
            if value.get("url") != existing_value.get("url"):
                url_data = external.get_link_attributes(value["url"])
                link["title"] = value.get("title") or url_data.get("name", value["url"])
            elif value.get("title"):
                link["title"] = value["title"]
        elif self["location"] == "in":
            id = value if isinstance(value, str) else cast(dict[str, str], value).get("id")
            if not id:
                self._value = None
                return
            if id != existing_value.get("id", False):
                entity = Entities.fetch_one(id, request=Fetch.direct())
                link = dict(entity.details) if entity else None
            else:
                link = dict(existing_value)

        if not link:
            self._value = None
            return

        self._value = self.normalize_internal_snapshot(link)

    # Ingress Attributes
    def validate_import(self, value: object) -> None:
        try:
            if self["location"] == "in":
                self._validate_internal_import(value)
                return

            if value is None or (isinstance(value, str) and not value.strip()):
                self.value = None
                return

            raw_url = value.strip() if isinstance(value, str) else None
            result = urlparse(raw_url) if raw_url else None
            if result and result.scheme and result.netloc:
                self.value = {"url": raw_url}
            else:
                self.errors.append(
                    f"Invalid URL value '{value}' in column '({self.label})'"
                )
        except ValidationError as e:
            self.errors.append(e)
        except ValueError:
            self.errors.append(
                f"Invalid URL value '{value}' in column '({self.label})'"
            )

    def _validate_internal_import(self, value: object) -> bool:
        if not value or (isinstance(value, str) and not value.strip()):
            self.value = None
            return False

        match = find_page(value, fuzzy=self.fuzzy_match, error_label=self.label)
        self.warnings.extend(match["warnings"])
        if match["id"]:
            self.value = match["id"]
            return True

        self.errors.extend(match["errors"])
        return False

    # AI Attributes
    def validate_ai(self, value: object) -> None:
        try:
            if self["location"] == "in":
                if isinstance(value, dict) and value.get("id"):
                    self.value = value["id"]
                else:
                    lookup = value
                    if isinstance(value, dict):
                        lookup = value.get("name") or value.get("title")
                    error_count = len(self.errors)
                    if not self._validate_internal_import(lookup):
                        self.value = lookup
                        if self.value:
                            del self.errors[error_count:]
                if value and not self.value and not self.errors:
                    self.errors.append(f"Could not resolve internal link in {self.label}.")
                return

            if isinstance(value, str):
                value = {"url": value}
            self.value = value
        except ValidationError as e:
            self.errors.append(e)

    # Column Attributes
    _ordering = Ordering.LEXICAL

    @property
    def sort_value(self) -> str | None:
        if not isinstance(self.value, Mapping):
            return None
        label = self.value.get("title") or self.value.get("name")
        return label.lower() if label else None

    # AI Attributes
    @property
    def ai_value(self) -> LinkValue | None:
        return self.value

    # Filter Attributes
    _field_type = FieldType.STRING
    _field_options = FilterOptions.STRING.value

    @property
    def filter_value(self) -> str | None:
        if not isinstance(self.value, Mapping):
            return None
        elif self.is_entity_valued:
            return self.value.get("hash")
        else:
            return self.value.get("title")

    @property
    def is_entity_valued(self) -> bool:
        return self["location"] == "in"

    @property
    def index(self) -> str | None:
        return "internal" if self["location"] == "in" else None

    @property
    def placeholder(self) -> str | None:
        return "search..." if self["location"] == "in" else None

    def filter_details(self, condition: Condition) -> dict[str, object]:
        details = super().filter_details(condition)
        if not self.is_entity_valued:
            return details
        hashes = [h for h in condition.value_list if isinstance(h, str)]
        resolved = [
            condition.entity_map[h].reference_details
            for h in hashes
            if h in condition.entity_map
        ]
        if len(resolved) > 1:
            details["or"] = resolved
        elif len(resolved) == 1:
            details["entity"] = resolved[0]
        return details


class Bookmark(Link):
    """External bookmark with metadata extraction.

    On submission, fetches page metadata (title, image, description)
    from the URL. Can optionally replace the entity's image, name,
    or description using replace-* flags in the submission.

    Set:
        value (dict): {url, title, replace-image, replace-name,
            replace-description}. Replace flags trigger side effects.

    Get:
        value (dict): {url, title}.
    """

    _icon = "bookmark"

    @property
    def is_entity_valued(self) -> bool:
        return False

    # Property Attributes
    @property
    def value(self) -> LinkValue:
        return super().value or {}

    @value.setter
    def value(self, value: object) -> None:
        self._value = value if isinstance(value, dict) else None

    # Form Attributes
    def validate_ai(self, value: object) -> None:
        self._value = value

    def validate_import(self, value: object) -> None:
        if value is None or (isinstance(value, str) and not value.strip()):
            self._value = None
            return
        if isinstance(value, dict):
            raw_url = str(value.get("url") or "").strip()
            title = str(value.get("title") or "").strip()
        elif isinstance(value, str):
            raw_url = value.strip()
            title = ""
        else:
            self.errors.append(
                f"Invalid URL value '{value}' in column '({self.label})'"
            )
            return

        result = urlparse(raw_url)
        if result.scheme in {"http", "https"} and result.netloc:
            self._value = {"url": raw_url, "title": title or raw_url}
        else:
            self.errors.append(
                f"Invalid URL value '{value}' in column '({self.label})'"
            )

    # Submission Attributes
    def validate_submission(self, value: object = None) -> None:
        if value is None:
            self._value = value
            return

        value = value if isinstance(value, dict) else {}
        if not any(v for k, v in value.items() if k in ["url", "title"]):
            return

        new_values = set(value.values()).difference(set(self.value.values()))
        replace = any(k.startswith("replace-") and v for k, v in value.items())
        if not new_values and not replace:
            return

        metadata = external.get_bookmark_metadata(value)
        if value.get("replace-image") and metadata.get("image"):
            result = download_image(cast(str, metadata["image"]))
            image = downloaded_image_file(result)
            if image is not None:
                cast("Page | Task", self.entity).save_asset(image, self.id, "image")

        if value.get("replace-name"):
            self.entity.name = metadata.get("name")

        if value.get("replace-description"):
            self.entity.description = metadata.get("description")

        self.value = {
            "url": value["url"],
            "title": metadata.get("name") or value.get("title"),
        }


class Location(FilterMixin, ColumnMixin, AIMixin, SchemaProperty[dict[str, str]]):
    """Google Places location field.

    Stores a resolved place (``id``, ``address``, optional ``name`` and
    ``address2``) or free text (``address`` / ``name`` only). AI and import
    inputs use Places search with a simplified-address retry before falling
    back to stored text.

    Set:
        value (dict): Resolved place id/details or ``{address, name}`` without
            ``id``.

    Get:
        value (dict): Stored location fields.
        column_value (dict): {url, title} with place or Maps search link.
        sort_value (str): Lowercase display text with "The " stripped.
        filter_value (str): Location name or address.
    """

    _icon = "location"

    @staticmethod
    def _clean_text(value: object) -> str | None:
        if value is None:
            return None
        text = value.strip() if isinstance(value, str) else str(value).strip()
        return text or None

    @classmethod
    def _same_text(cls, left: object, right: object) -> bool:
        left = cls._clean_text(left)
        right = cls._clean_text(right)
        if not left or not right:
            return False
        return left.casefold() == right.casefold()

    @classmethod
    def _location_id(cls, value: object) -> str | None:
        if not isinstance(value, dict):
            return None
        return cls._clean_text(value.get("id") or value.get("place_id"))

    @classmethod
    def _address_text(cls, value: Mapping[str, object] | None) -> str | None:
        if not value:
            return None

        address = cls._clean_text(value.get("address"))
        address2 = cls._clean_text(value.get("address2"))
        if not address:
            return address2

        if not address2 or address2.casefold() in address.casefold():
            return address

        first, separator, rest = address.partition(",")
        if not separator:
            return f"{address}, {address2}"
        return f"{first}, {address2},{rest}"

    @classmethod
    def _display_text(cls, value: Mapping[str, object] | None) -> str | None:
        if not value:
            return None

        address = cls._address_text(value)
        raw_address = cls._clean_text(value.get("address"))
        name = cls._clean_text(value.get("name"))
        if name and raw_address and cls._same_text(name, raw_address):
            name = None

        if name and address:
            return f"{name}, {address}"
        return name or address

    @classmethod
    def _normalize_place(
        cls, place: Mapping[str, object] | None
    ) -> dict[str, str] | None:
        if not place:
            return None

        google_id = cls._location_id(place)
        address = cls._clean_text(place.get("address"))
        name = cls._clean_text(place.get("name"))
        address2 = cls._clean_text(place.get("address2"))

        normalized = {}
        if google_id:
            normalized["id"] = google_id
        if address:
            normalized["address"] = address
        if name and not cls._same_text(name, address):
            normalized["name"] = name
        if address2:
            normalized["address2"] = address2

        return normalized or None

    # Property Attributes
    @property
    def value(self) -> dict[str, str] | None:
        return super().value

    @value.setter
    def value(self, value: object) -> None:
        if not value or not isinstance(value, dict):
            self._value = None
            return

        existing_value = cast(dict[str, dict[str, str]], self.entity.submission).get(self.id) or {}
        address2 = self._clean_text(value.get("address2"))
        google_id = self._location_id(value)
        if not google_id:
            text = self._clean_text(value.get("address") or value.get("name"))
            if text:
                location_value = {"address": text, "name": text}
                if address2:
                    location_value["address2"] = address2
                self._value = location_value
            else:
                self._value = None
            return

        if self._location_id(existing_value) == google_id:
            place = self._normalize_place(existing_value) or {"id": google_id}
            place.pop("address2", None)
        else:
            place = self._normalize_place(location.get_place_details(google_id))

        if not place:
            fallback = self._clean_text(value.get("address") or value.get("name"))
            if fallback:
                place = {"address": fallback, "name": fallback}
                self.warnings.append(
                    "Place details were unavailable; stored the submitted location "
                    "as text."
                )
            else:
                self.warnings.append(
                    "Place details were unavailable and no location text was supplied."
                )

        if place and address2:
            place["address2"] = address2

        self._value = place

    # Form Attributes
    def validate_submission(self, value: object) -> None:
        if isinstance(value, str):
            value = {"address": value, "name": value} if value.strip() else None
        self.value = value

    # Ingress Attributes
    def validate_ai(self, value: object) -> None:
        """Validate AI-submitted location (string or dict)."""
        place = (
            value
            if isinstance(value, str)
            else value.get("address")
            if isinstance(value, dict)
            else None
        )
        if not place:
            self.value = None
            return

        place = place.strip() if isinstance(place, str) else str(place).strip()
        resolved = location.resolve_location_query(place)
        if resolved:
            self.value = resolved
        else:
            self.value = {"address": place, "name": place}
            self.warnings.append(
                f"No place found for '{place}'; stored as address text."
            )

    def validate_import(self, value: object) -> None:
        try:
            if value is None or (isinstance(value, str) and not value.strip()):
                self.value = None
                return
            query = value.strip() if isinstance(value, str) else str(value).strip()
            resolved = location.resolve_location_query(query)
            if resolved:
                self.value = resolved
            else:
                self.value = {"address": query, "name": query}
        except ValidationError as e:
            self.errors.append(e)
        except (ValueError, TypeError):
            self.errors.append(
                f"Invalid location value '{value}' in column '({self.label})'"
            )

    # Column Attributes
    _ordering = Ordering.LEXICAL

    @property
    def column_value(self) -> dict[str, str | None]:
        if not self.value:
            return {"url": None, "title": None}
        column = self.value.copy()
        title = self._display_text(column)
        params = {"api": "1", "query": title}
        google_id = self._location_id(column)
        if google_id:
            params["query_place_id"] = google_id
        url = f"{MAPS_SEARCH_URL}?{urlencode(params)}" if title else None
        return {"url": url, "title": title}

    @property
    def sort_value(self) -> str | None:
        return (
            self.filter_value.replace("The ", "").lower() if self.filter_value else None
        )

    # Filter Attributes
    _field_type = FieldType.STRING
    _field_options = FilterOptions.STRING.value

    @property
    def filter_value(self) -> str | None:
        if not self.value:
            return None
        return self._display_text(self.value)

    # AI Attributes
    @property
    def ai_value(self) -> str | None:
        if not self.value:
            return None
        return self._display_text(self.value)
