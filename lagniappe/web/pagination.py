"""Parse the browser controls accepted by collection indexes."""

from flask import request

from lagniappe.core.entities.index import CollectionOptions

DEFAULT_LIMIT = 25
MAX_LIMIT = 250


def pagination_options(*, default_limit: int | None = DEFAULT_LIMIT) -> CollectionOptions:
    options: CollectionOptions = {
        "cursor": request.values.get("cursor"),
    }
    raw_limit = request.values.get("limit", type=int)
    if raw_limit is not None and raw_limit > 0:
        options["limit"] = min(raw_limit, MAX_LIMIT)
    elif default_limit is not None:
        options["limit"] = default_limit
    return options
