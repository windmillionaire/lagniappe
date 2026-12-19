"""Page lookup helpers for CSV import workflows."""

import re
from typing import TypedDict

from thefuzz import process

from ...definitions import Restriction
from .. import cache


class PageMatch(TypedDict):
    id: str | None
    warnings: list[str]
    errors: list[str]


FUZZY_MATCH_THRESHOLD = 80
WEAK_MATCH_THRESHOLD = 90


def find_page(
    value: object,
    match_field_label: str = "Name",
    fuzzy: bool | None = False,
    error_label: str | None = None,
) -> PageMatch:
    """Find a page by name or cached text form-field value for CSV imports."""
    result: PageMatch = {"id": None, "warnings": [], "errors": []}
    lookup_value = _lookup_value(value)
    label = error_label or match_field_label

    if not lookup_value:
        result["errors"].append(f"No page found for {label}: '{lookup_value}'")
        return result

    if match_field_label.lower() == "name":
        search_results = cache.kind_search(
            lookup_value, "page", Restriction.UNRESTRICTED, Restriction.BELONGS_TO_ALL
        )
    else:
        search_results = cache.page_field_search(
            lookup_value,
            match_field_label,
            Restriction.UNRESTRICTED,
            Restriction.BELONGS_TO_ALL,
        )
    candidates = _page_candidates(search_results, match_field_label)

    if not candidates:
        result["errors"].append(f"No page found for {label}: '{lookup_value}'")
        return result

    if fuzzy:
        match = process.extractOne(lookup_value, candidates.keys())
        if not match or match[1] < FUZZY_MATCH_THRESHOLD:
            closest = match[0] if match else lookup_value
            result["errors"].append(
                f"No page found for {label}: '{lookup_value}' "
                f"(Closest match: '{closest}')"
            )
            return result
        if match[1] < WEAK_MATCH_THRESHOLD:
            result["warnings"].append(f"Weak match for {label}: '{match[0]}'")
        result["id"] = candidates.get(match[0])
        return result

    page_id = candidates.get(lookup_value)
    if not page_id:
        result["errors"].append(f"No page found for {label}: '{lookup_value}'")
        return result

    result["id"] = page_id
    return result


def _lookup_value(value: object) -> str | None:
    if isinstance(value, list):
        value = " ".join(
            str(item).strip()
            for item in value
            if item is not None and str(item).strip()
        )
    elif value is not None:
        value = str(value).strip()
    return value or None


def _page_candidates(search_results, match_field_label) -> dict[str, str]:
    if match_field_label.lower() == "name":
        return {r["name"]: r["id"] for r in search_results if r.get("name")}

    return {
        re.sub(r"</?b>", "", str(r["form_value"])): r["id"]
        for r in search_results
        if r.get("form_value") and r.get("form_field") == match_field_label
    }
