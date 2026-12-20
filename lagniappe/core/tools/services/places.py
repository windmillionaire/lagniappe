"""Google Places API integration (autocomplete and place details)."""

from datetime import UTC
from typing import TypedDict
import json
import math
import re
import time
from urllib.parse import quote

from google.auth.exceptions import GoogleAuthError
from flask import session
from google.auth.transport.requests import Request

from lagniappe import CONFIG

from ... import exceptions
from ..http import (
    PLACES_AUTOCOMPLETE_POLICY,
    PLACES_DETAILS_POLICY,
    PLACES_NEARBY_POLICY,
    request_trusted_content,
)

class TokenCache(TypedDict):
    token: str | None
    expires_at: float


_token_cache: TokenCache = {"token": None, "expires_at": 0}

# Trailing secondary unit (suite, apt, etc.) without a preceding comma.
_TRAILING_UNIT = re.compile(
    r"(?i)\s+(?:suite|ste|apt|apartment|unit|floor|fl)\s*[\.#:]?\s*[\w\-/#]+(?:\s*$)"
)
# Trailing "# 12" or "#12" (common in pasted addresses).
_TRAILING_HASH_UNIT = re.compile(r"(?i)\s+#\s*[\w\-]+\s*$")
# From a comma before suite/apt through end of string (e.g. ", Suite 400, City, ST").
_COMMA_THEN_UNIT = re.compile(
    r"(?i)[,;]\s*(?:suite|ste|apt|apartment|unit|floor|fl|bldg|building|#)\s.*$"
)
_UNIT_LABEL = re.compile(
    r"(?i)^(?:suite|ste|apt|apartment|unit|floor|fl|room|rm|#)\b|^#"
)


def normalize_location_coordinates(value: object) -> dict[str, float] | None:
    """Return normalized finite latitude/longitude coordinates, or ``None``."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return None
    if not isinstance(value, dict):
        return None

    latitude = value.get("latitude")
    longitude = value.get("longitude")
    if (
        isinstance(latitude, bool)
        or isinstance(longitude, bool)
        or not isinstance(latitude, (int, float))
        or not isinstance(longitude, (int, float))
    ):
        return None

    latitude = float(latitude)
    longitude = float(longitude)
    if (
        not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        return None
    return {"latitude": latitude, "longitude": longitude}


def _request_places_json(
    method,
    path,
    *,
    operation,
    policy,
    params=None,
    data=None,
    field_mask: str | None = None,
):
    status = None
    try:
        access_token = get_places_access_token()
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }
        if field_mask:
            headers["X-Goog-FieldMask"] = field_mask
        result = request_trusted_content(
            method,
            path,
            policy,
            headers=headers,
            params=params,
            json_body=data,
        )
        status = result.http_status
        if not result.ok:
            raise exceptions.NetworkError("Places request failed.")
        payload = json.loads(result.body)
        if not isinstance(payload, dict):
            raise exceptions.NetworkError("Places response did not match its contract.")
        return payload
    except (
        GoogleAuthError,
        RuntimeError,
        UnicodeError,
        ValueError,
        json.JSONDecodeError,
        exceptions.NetworkError,
    ):
        exceptions.capture(
            exceptions.NetworkError("Places provider operation failed."),
            {
                "context": operation,
                "method": method,
                **({"status": status} if status is not None else {}),
            },
        )
        return None


def _capture_contract_failure(operation, method):
    exceptions.capture(
        exceptions.NetworkError("Places response did not match its contract."),
        {"context": operation, "method": method},
    )


def simplify_address_for_search(query: str | None) -> str | None:
    """Strip one secondary-address clause for a follow-up Places search.

    Returns a shorter string or None if nothing was removed or the result is too short.
    """
    if not query or not isinstance(query, str):
        return None
    s = query.strip()
    if len(s) < 3:
        return None

    t = _COMMA_THEN_UNIT.sub("", s).strip()
    if t != s and len(t) >= 3:
        return t

    t = _TRAILING_UNIT.sub("", s).strip()
    if t != s and len(t) >= 3:
        return t

    t = _TRAILING_HASH_UNIT.sub("", s).strip()
    if t != s and len(t) >= 3:
        return t

    return None


def resolve_location_query(query: str | None) -> dict[str, str] | None:
    """Autocomplete a query; if empty, retry once with simplified address text.

    Returns the first ``{id, name}`` suggestion or None if no match.
    """
    if not query or not isinstance(query, str):
        return None
    q = query.strip()
    if len(q) < 3:
        return None

    places = search_places(q)
    if places:
        return places[0]

    simplified = simplify_address_for_search(q)
    if simplified:
        places = search_places(simplified)
        if places:
            return places[0]

    return None


def _address_component(address_components, component_type, text_key="longText"):
    for component in address_components or []:
        if component_type in component.get("types", []):
            return component.get(text_key) or component.get("longText")
    return None


def _format_address2(value):
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if _UNIT_LABEL.search(text):
        return text
    return f"Unit {text}"


def _meaningful_place_name(name, formatted_address, address_components):
    if not name:
        return None

    text = str(name).strip()
    if not text:
        return None

    street_number = _address_component(address_components, "street_number")
    route = _address_component(address_components, "route")
    street_address = " ".join(v for v in [street_number, route] if v)
    address_line = (formatted_address or "").split(",", 1)[0].strip()
    candidates = [formatted_address, address_line, street_address]

    normalized = re.sub(r"[^a-z0-9]+", "", text.casefold())
    for candidate in candidates:
        candidate = re.sub(r"[^a-z0-9]+", "", str(candidate or "").casefold())
        if candidate and normalized == candidate:
            return None

    return text


def _formatted_address_without_unit(formatted_address, address2):
    if not formatted_address:
        return None

    address = str(formatted_address).strip()
    if not address or not address2:
        return address or None

    unit = str(address2).casefold()
    parts = [part.strip() for part in address.split(",")]
    filtered = [part for part in parts if unit not in part.casefold()]
    return ", ".join(filtered) or address


def get_places_access_token() -> str:
    """Get a cached OAuth2 access token for the Places API."""
    now = time.time()

    if _token_cache["token"] and _token_cache["expires_at"] > (now + 60):
        return _token_cache["token"]

    credentials = CONFIG.google_credentials
    credentials.before_request(
        Request(),
        "POST",
        "https://places.googleapis.com/",
        {},
    )
    if not credentials.token:
        raise RuntimeError(
            "Application Default Credentials did not provide a Places access token."
        )

    _token_cache["token"] = credentials.token
    expiry = getattr(credentials, "expiry", None)
    _token_cache["expires_at"] = (
        (expiry.replace(tzinfo=UTC) if expiry.tzinfo is None else expiry).timestamp()
        if expiry is not None
        else time.time() + 300
    )

    return credentials.token


def get_place_details(place_id: str | None) -> dict[str, str] | None:
    """Fetch place details (name, address) from Google Places API."""
    if not place_id:
        return None

    data = _request_places_json(
        "GET",
        f"v1/places/{quote(str(place_id), safe='')}",
        operation="get_place_details",
        policy=PLACES_DETAILS_POLICY,
        params={
            "fields": (
                "id,displayName,formattedAddress,addressComponents,location,"
                "nationalPhoneNumber,websiteUri,regularOpeningHours"
            )
        },
    )
    if data is None:
        return None

    address_components = data.get("addressComponents", [])
    display_name = data.get("displayName", {})
    formatted_address = data.get("formattedAddress")
    if (
        not isinstance(data.get("id"), str)
        or not data["id"].strip()
        or not isinstance(address_components, list)
        or not all(isinstance(component, dict) for component in address_components)
        or not all(
            isinstance(component.get("types", []), list)
            and all(
                isinstance(component_type, str)
                for component_type in component.get("types", [])
            )
            and isinstance(component.get("longText"), (str, type(None)))
            and isinstance(component.get("shortText"), (str, type(None)))
            for component in address_components
        )
        or not isinstance(display_name, dict)
        or not isinstance(display_name.get("text", ""), str)
        or not isinstance(formatted_address, (str, type(None)))
    ):
        _capture_contract_failure("get_place_details", "GET")
        return None

    address2 = _format_address2(
        _address_component(address_components, "subpremise")
    )
    address = _formatted_address_without_unit(formatted_address, address2)
    name = _meaningful_place_name(
        display_name.get("text"),
        formatted_address,
        address_components,
    )

    place = {
        "id": data.get("id"),
        "name": name,
        "address": address,
        "address2": address2,
    }
    place = {key: value for key, value in place.items() if value}
    if not place.get("name") and not place.get("address"):
        _capture_contract_failure("get_place_details", "GET")
        return None
    return place


def search_places(query: str | None) -> list[dict[str, str]]:
    """Autocomplete a place query, biased to the user's session location."""
    if not query or len(query) < 3:
        return []

    data: dict[str, object] = {"input": query}
    location = normalize_location_coordinates(session.get("location"))
    if location:
        data["locationBias"] = {
            "circle": {
                "center": location,
                "radius": 25000.0,
            }
        }

    payload = _request_places_json(
        "POST",
        "v1/places:autocomplete",
        operation="search_places",
        policy=PLACES_AUTOCOMPLETE_POLICY,
        data=data,
    )
    if payload is None:
        return []

    suggestions = payload.get("suggestions", [])
    if not isinstance(suggestions, list):
        _capture_contract_failure("search_places", "POST")
        return []

    results = []
    for suggestion in suggestions:
        if not isinstance(suggestion, dict):
            continue
        place_prediction = suggestion.get("placePrediction")
        if not isinstance(place_prediction, dict):
            continue
        prediction_text = place_prediction.get("text", {})
        if not isinstance(prediction_text, dict):
            continue
        place_id = place_prediction.get("placeId")
        full_text = prediction_text.get("text")
        if place_id and full_text:
            results.append({"id": place_id, "name": full_text})

    return results


def _haversine_meters(
    lat1: float, lon1: float, lat2: float, lon2: float
) -> int:
    earth_radius_m = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return int(round(2.0 * earth_radius_m * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))))


PUBLIC_NEARBY_PLACE_TYPES: tuple[str, ...] = (
    # Food & drink
    "restaurant",
    "cafe",
    "coffee_shop",
    "bakery",
    "bar",
    "ice_cream_shop",
    # Parks, outdoors & landmarks
    "park",
    "national_park",
    "garden",
    "plaza",
    "hiking_area",
    "playground",
    "dog_park",
    "botanical_garden",
    "historical_landmark",
    "cultural_landmark",
    "tourist_attraction",
    # Culture & entertainment
    "museum",
    "art_gallery",
    "library",
    "movie_theater",
    "performing_arts_theater",
    "zoo",
    "aquarium",
    # Shopping & retail
    "shopping_mall",
    "book_store",
    "grocery_store",
    "supermarket",
    "convenience_store",
    "market",
    "liquor_store",
    "gift_shop",
    "clothing_store",
    "hardware_store",
    "home_goods_store",
    "pet_store",
    "sporting_goods_store",
    "department_store",
    "pharmacy",
    # Sports, lodging, community & transit (Table A only — Table B types like
    # ``place_of_worship`` are rejected with 400 by Places API New searchNearby).
    "gym",
    "stadium",
    "hotel",
    "church",
    "mosque",
    "synagogue",
    "hindu_temple",
    "buddhist_temple",
    "transit_station",
)


_NEARBY_FIELD_MASK = (
    "places.id,places.displayName,places.formattedAddress,"
    "places.primaryTypeDisplayName,places.types,places.location,"
    "places.websiteUri"
)


def _fetch_nearby_places_raw(
    coords: dict[str, float],
    *,
    radius_meters: float,
    max_results: int,
    included_types: tuple[str, ...] | None = None,
) -> list[dict[str, object]]:
    body: dict[str, object] = {
        "maxResultCount": max_results,
        "rankPreference": "DISTANCE",
        "locationRestriction": {
            "circle": {
                "center": coords,
                "radius": radius_meters,
            }
        },
    }
    if included_types:
        body["includedTypes"] = list(included_types)
    payload = _request_places_json(
        "POST",
        "v1/places:searchNearby",
        operation="search_nearby_places",
        policy=PLACES_NEARBY_POLICY,
        field_mask=_NEARBY_FIELD_MASK,
        data=body,
    )
    if payload is None:
        return []
    raw_places = payload.get("places", [])
    if not isinstance(raw_places, list):
        _capture_contract_failure("search_nearby_places", "POST")
        return []
    return [item for item in raw_places if isinstance(item, dict)]


def _fetch_nearby_places_by_text(
    coords: dict[str, float],
    *,
    query: str,
    radius_meters: float,
    max_results: int,
) -> list[dict[str, object]]:
    body: dict[str, object] = {
        "textQuery": query,
        "maxResultCount": max_results,
        "rankPreference": "DISTANCE",
        "locationBias": {
            "circle": {
                "center": coords,
                "radius": max(250.0, radius_meters),
            }
        },
    }
    payload = _request_places_json(
        "POST",
        "v1/places:searchText",
        operation="search_nearby_places_text",
        policy=PLACES_NEARBY_POLICY,
        field_mask=_NEARBY_FIELD_MASK,
        data=body,
    )
    if payload is None:
        return []
    raw_places = payload.get("places", [])
    if not isinstance(raw_places, list):
        _capture_contract_failure("search_nearby_places_text", "POST")
        return []
    return [item for item in raw_places if isinstance(item, dict)]


def search_nearby_places(
    latitude: float,
    longitude: float,
    *,
    radius_meters: float = 150.0,
    max_results: int = 5,
    query: str | None = None,
) -> list[dict[str, object]]:
    """Find the closest places around GPS coordinates using Places API (New)."""
    coords = normalize_location_coordinates(
        {"latitude": latitude, "longitude": longitude}
    )
    if not coords:
        return []

    clamped_radius = max(25.0, min(1500.0, float(radius_meters)))
    clamped_max = max(1, min(10, int(max_results)))
    cleaned_query = str(query or "").strip()[:120]
    if cleaned_query:
        raw_places = _fetch_nearby_places_by_text(
            coords,
            query=cleaned_query,
            radius_meters=clamped_radius,
            max_results=clamped_max,
        )
    else:
        raw_places = _fetch_nearby_places_raw(
            coords,
            radius_meters=clamped_radius,
            max_results=clamped_max,
            included_types=PUBLIC_NEARBY_PLACE_TYPES,
        )
        if not raw_places:
            raw_places = _fetch_nearby_places_raw(
                coords,
                radius_meters=clamped_radius,
                max_results=clamped_max,
            )

    results: list[dict[str, object]] = []
    for item in raw_places:
        display_name = item.get("displayName")
        name = (
            str(display_name.get("text") or "").strip()
            if isinstance(display_name, dict)
            else ""
        )
        address = str(item.get("formattedAddress") or "").strip()
        if not name and not address:
            continue
        primary_type_obj = item.get("primaryTypeDisplayName")
        primary_type = (
            str(primary_type_obj.get("text") or "").strip()
            if isinstance(primary_type_obj, dict)
            else ""
        )
        place_loc = normalize_location_coordinates(item.get("location"))
        distance_m = (
            _haversine_meters(
                coords["latitude"],
                coords["longitude"],
                place_loc["latitude"],
                place_loc["longitude"],
            )
            if place_loc
            else None
        )
        entry: dict[str, object] = {
            "id": str(item.get("id") or ""),
            "name": name or address,
            "address": address,
            "primary_type": primary_type,
            "distance_m": distance_m,
            "website": str(item.get("websiteUri") or "").strip(),
            "latitude": place_loc["latitude"] if place_loc else coords["latitude"],
            "longitude": place_loc["longitude"] if place_loc else coords["longitude"],
        }
        results.append(entry)

    return results
