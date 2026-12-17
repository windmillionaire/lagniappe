from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue
    from lagniappe.core.entities.entity import Entity
    from lagniappe.web.auth import EntityContext
    from typing import Unpack

from io import BytesIO
from flask import g, redirect, request
from PIL import Image, ImageOps

from lagniappe.core.definitions.asset import FileAsset, ImageAsset
from lagniappe.core.definitions import Action, Fetch
from lagniappe.core.definitions.asset import LARGE_ASSET_BYTES
from lagniappe.core.mixins.assets import AssetMixin
from lagniappe.core.entities import Entities
from lagniappe.core.tools.files import ranges as file_ranges
from lagniappe.core.tools.database import assets as database_assets
from lagniappe.web.auth import load_route_entity, permission
from lagniappe.web import responses

from . import assets


def _asset_size(asset: FileAsset) -> int | None:
    if asset.size is not None:
        return asset.size
    return database_assets.file_size(asset.path, asset.visibility.value, generation=asset.generation)


def _large_asset(asset):
    if asset.large is not None:
        return asset.large
    size = _asset_size(asset)
    return bool(size is not None and size > LARGE_ASSET_BYTES)


def _asset_metadata_response(asset, mimetype):
    response, status = responses.file_response(
        b"",
        mimetype or asset.content_type or "application/octet-stream",
        accept_ranges=True,
    )
    size = _asset_size(asset)
    if size is not None:
        response.headers["Content-Length"] = str(size)
    return response, status


def _asset_redirect(asset, mimetype):
    g.NO_CACHE = True
    response_type = mimetype or asset.content_type or "application/octet-stream"
    filename = f"{asset.name}.{asset.extension}" if asset.extension else asset.name
    filename = (filename or asset.path.rsplit("/", 1)[-1]).replace('"', "")
    disposition = f'inline; filename="{filename}"'

    if asset.visibility.value == "private":
        url = database_assets.get_signed_url(
            asset.path,
            response_disposition=disposition,
            response_type=response_type,
            generation=asset.generation,
        )
    else:
        url = asset.url
        if asset.generation:
            url = f"{url}?generation={int(asset.generation)}"

    return redirect(url), 302


def _file_response(asset, mimetype):
    size = None
    byte_range = None
    range_header = request.headers.get("Range")

    if range_header:
        size = _asset_size(asset)
        try:
            byte_range = file_ranges.parse_byte_range(range_header, size or 0)
        except file_ranges.UnsatisfiableByteRange:
            return responses.file_range_not_satisfiable(size or 0, mimetype)

    if byte_range:
        # A media player can request the entire object with "bytes=0-".
        # Use the clipped length so small reads from a large file stay local.
        if byte_range.length > LARGE_ASSET_BYTES:
            return _asset_redirect(asset, mimetype)
        content = database_assets.download_file(
            asset.path,
            asset.visibility.value,
            start=byte_range.start,
            end=byte_range.end,
            generation=asset.generation,
        )
        if content is None:
            return responses.not_found("Content not found")
        return responses.file_response(
            content,
            mimetype,
            status=206,
            byte_range=byte_range,
            accept_ranges=True,
        )

    if _large_asset(asset):
        return _asset_redirect(asset, mimetype)

    content = asset.get()
    if content is None:
        return responses.not_found("Content not found")
    return responses.file_response(content, mimetype, accept_ranges=True)


def serve_file_asset(
    asset: FileAsset, mimetype: str | None
) -> ResponseReturnValue:
    """Serve a FileAsset with HEAD metadata, Range 206, and large-asset redirect support."""
    resolved_type = mimetype or asset.content_type or "application/octet-stream"
    if request.method == "HEAD":
        return _asset_metadata_response(asset, resolved_type)
    return _file_response(asset, resolved_type)


_THUMBNAIL_MAX_SIDE = 240
_THUMBNAIL_QUALITY = 78
_SIGNATURE_THUMBNAIL_MAX_SIZE = (240, 80)


def _thumbnail_mode() -> str | None:
    thumb = request.args.get("thumb")
    if thumb in {"1", "signature"}:
        return thumb
    return None


def _is_thumbnail_request() -> bool:
    return _thumbnail_mode() is not None


def _render_thumbnail(content: bytes, fallback_mimetype: str) -> tuple[bytes, str]:
    """Resize an image in memory into a compact WebP thumbnail, falling back on error."""
    try:
        with Image.open(BytesIO(content)) as opened:
            image = ImageOps.exif_transpose(opened)
            has_alpha = image.mode in {"RGBA", "LA"} or (
                image.mode == "P" and "transparency" in image.info
            )
            converted = image.convert("RGBA" if has_alpha else "RGB")
            converted.thumbnail(
                (_THUMBNAIL_MAX_SIDE, _THUMBNAIL_MAX_SIDE),
                Image.Resampling.LANCZOS,
            )
            out = BytesIO()
            converted.save(out, format="WEBP", quality=_THUMBNAIL_QUALITY, method=4)
            return out.getvalue(), "image/webp"
    except Exception:
        return content, fallback_mimetype


def _render_signature_thumbnail(
    content: bytes, fallback_mimetype: str
) -> tuple[bytes, str]:
    """Trim empty margins around a drawn signature and return a crisp transparent WebP thumbnail."""
    try:
        with Image.open(BytesIO(content)) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGBA")
            alpha = image.getchannel("A")
            alpha_min, _alpha_max = alpha.getextrema()
            if isinstance(alpha_min, (int, float)) and alpha_min < 255:
                bbox = alpha.getbbox()
            else:
                bbox = ImageOps.invert(image.convert("L")).getbbox()
            if bbox:
                cropped = image.crop(bbox)
                pad = max(6, int(max(cropped.width, cropped.height) * 0.12))
                framed = Image.new(
                    "RGBA",
                    (cropped.width + pad * 2, cropped.height + pad * 2),
                    (0, 0, 0, 0),
                )
                framed.paste(cropped, (pad, pad))
                image = framed
            image.thumbnail(
                _SIGNATURE_THUMBNAIL_MAX_SIZE,
                Image.Resampling.LANCZOS,
            )
            out = BytesIO()
            image.save(out, format="WEBP", lossless=True, method=4)
            return out.getvalue(), "image/webp"
    except Exception:
        return content, fallback_mimetype


def _image_asset_fingerprint(entity: Entity, _user: object) -> str | None:
    """Bind private ImageAsset ETags to stored blob content instead of Page edits/deploys."""
    name = (request.view_args or {}).get("name")
    if not isinstance(entity, AssetMixin) or not isinstance(name, str):
        return None
    asset = entity.get_asset(name)
    if not isinstance(asset, ImageAsset):
        return None
    if asset.large is True or (
        asset.size is not None and asset.size > LARGE_ASSET_BYTES
    ):
        return None
    thumb_mode = _thumbnail_mode()
    variant = (
        ":thumb:signature"
        if thumb_mode == "signature"
        else (":thumb" if thumb_mode == "1" else "")
    )
    content_identity = asset.generation or asset.fingerprint
    if not content_identity:
        fallback = entity.fingerprint
        if not fallback:
            return None
        return (
            f"{entity.hash}:{asset.name}:{asset.visibility.value}:{asset.path}:"
            f"{fallback}{variant}"
        )
    return (
        f"{entity.hash}:{asset.name}:{asset.visibility.value}:{asset.path}:"
        f"{asset.generation or ''}:{asset.fingerprint or ''}{variant}"
    )


@assets.route("<key>/<name>", methods=["GET", "HEAD"])
@permission(requested=Action.VIEW, fingerprint=_image_asset_fingerprint, stable_etag=True)
def get_image(
    key: str, name: str, **kwargs: Unpack[EntityContext[Entity]]
) -> ResponseReturnValue:
    entity = load_route_entity(
        kwargs["entity"],
        request=Fetch.direct(),
    )

    if not isinstance(entity, AssetMixin):
        return responses.not_found("Content not found")
    asset = entity.get_asset(name)
    if not asset:
        return responses.not_found("Content not found")

    if isinstance(asset, ImageAsset):
        if request.method == "HEAD":
            return _asset_metadata_response(asset, asset.content_type)
        if _large_asset(asset):
            return _asset_redirect(asset, asset.content_type)
        content = asset.get()
        if not content:
            return responses.not_found("Content not found")
        mimetype = asset.content_type
        thumb_mode = _thumbnail_mode()
        if thumb_mode == "signature":
            content, mimetype = _render_signature_thumbnail(content, mimetype)
        elif thumb_mode == "1":
            content, mimetype = _render_thumbnail(content, mimetype)
        return responses.image_response(content, mimetype)
    elif isinstance(asset, FileAsset):
        if isinstance(entity, Entities.FILE) and entity.is_artifact:
            return responses.not_found("Content not found")
        raw_mimetype = getattr(entity, "mimetype", None)
        mimetype = raw_mimetype if isinstance(raw_mimetype, str) else None
        return serve_file_asset(asset, mimetype)

    return responses.error("Unsupported asset type")
