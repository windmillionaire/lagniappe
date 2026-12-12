"""Resolve public file previews, prepare uploads and generate social metadata."""

from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.definitions.asset import FileAsset
    from lagniappe.core.entities.file import File
    from lagniappe.core.entities.page import Page

from PIL import Image, ImageOps

from lagniappe import CONFIG
from lagniappe.core.definitions import Fetch, FetchReason
from lagniappe.core.definitions.asset import ImageAsset
from lagniappe.core.entities import Entities
from lagniappe.core.exceptions import ValidationError
from lagniappe.core.properties.page_public import normalize_public_settings
from lagniappe.core.tools.files.utility import verify_raster_image

from . import public_documents


FILE_PREVIEW_ASSET_NAME = "public_preview"
FILE_PREVIEW_ASSET_REF = "file:public_preview"
FILE_PREVIEW_DOC_PREFIX = "page_doc:"
FILE_PREVIEW_SIBLING_PREFIX = "page_file:"
MAX_FILE_PREVIEW_BYTES = 10 * 1024 * 1024
MAX_FILE_PREVIEW_DIMENSION = 1600
MAX_FILE_PREVIEW_CHOICES = 24


class _PreparedImageUpload(BytesIO):
    """In-memory processed raster image ready for AssetMixin.save_asset()."""

    content_type: str
    filename: str

    def __init__(self, data: bytes, *, content_type: str, filename: str) -> None:
        super().__init__(data)
        self.content_type = content_type
        self.filename = filename


@dataclass(frozen=True)
class ResolvedFilePreview:
    """Resolved public preview image asset for a non-image File."""

    asset: FileAsset
    content_type: str
    alt: str
    fingerprint: str | None


def prepare_file_preview_upload(upload: object) -> _PreparedImageUpload:
    """Validate, EXIF-strip, and resize a custom File preview image for social cards."""
    stream = getattr(upload, "stream", upload)
    read_fn = getattr(stream, "read", None)
    if not callable(read_fn):
        raise ValidationError("Preview image upload could not be read.")
    seek_fn = getattr(stream, "seek", None)
    if callable(seek_fn):
        seek_fn(0)
    raw = read_fn(MAX_FILE_PREVIEW_BYTES + 1)
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        raise ValidationError("Preview image file is empty.")
    if len(raw) > MAX_FILE_PREVIEW_BYTES:
        raise ValidationError("Preview image must be 10 MB or smaller.")
    if verify_raster_image(raw) is None:
        raise ValidationError(
            "Preview image must be a PNG, JPEG, GIF, or WebP image."
        )
    try:
        with Image.open(BytesIO(raw)) as opened:
            image = ImageOps.exif_transpose(opened)
            has_alpha = image.mode in {"RGBA", "LA"} or (
                image.mode == "P" and "transparency" in image.info
            )
            converted = image.convert("RGBA" if has_alpha else "RGB")
            converted.thumbnail(
                (MAX_FILE_PREVIEW_DIMENSION, MAX_FILE_PREVIEW_DIMENSION),
                Image.Resampling.LANCZOS,
            )
            out = BytesIO()
            if has_alpha:
                converted.save(out, format="PNG", optimize=True)
                content_type = "image/png"
                filename = "preview.png"
            else:
                converted.save(
                    out, format="JPEG", quality=88, optimize=True, progressive=True
                )
                content_type = "image/jpeg"
                filename = "preview.jpg"
    except Exception as error:
        raise ValidationError(
            "Preview image could not be processed. Please upload a PNG, JPEG, GIF, or WebP image."
        ) from error
    return _PreparedImageUpload(
        out.getvalue(),
        content_type=content_type,
        filename=filename,
    )


def _loaded_owner_page(file: File) -> Page | None:
    owner_page = file.owner_page
    if owner_page is None:
        return None
    if not getattr(owner_page, "active", True):
        return None
    if getattr(owner_page, "db", None) is None and getattr(owner_page, "key", None) is not None:
        loaded = Entities.fetch_one(owner_page.key, request=Fetch.direct())
        if isinstance(loaded, Entities.PAGE) and loaded.active:
            return loaded
        return None
    return owner_page


def file_preview_images(file: File) -> list[dict[str, str]]:
    """Return selectable preview image options for a non-image publishable File."""
    if bool(file.properties.file.image):
        return []

    choices: list[dict[str, str]] = []
    seen: set[str] = set()

    def add_choice(name: str, url: str | None, alt: str) -> None:
        if not url or name in seen or len(choices) >= MAX_FILE_PREVIEW_CHOICES:
            return
        seen.add(name)
        choices.append({"name": name, "url": url, "alt": public_documents.bounded_image_alt(alt)})

    uploaded = file.get_asset(FILE_PREVIEW_ASSET_NAME)
    if isinstance(uploaded, ImageAsset) and uploaded.url:
        add_choice(FILE_PREVIEW_ASSET_REF, uploaded.url, "Uploaded preview")

    owner_page = _loaded_owner_page(file)
    if owner_page is not None:
        for doc_image in public_documents.document_images(owner_page):
            add_choice(
                f"{FILE_PREVIEW_DOC_PREFIX}{doc_image.name}",
                doc_image.url,
                doc_image.alt or "Page document image",
            )
        siblings = sorted(
            (
                sibling
                for sibling in owner_page.files
                if isinstance(sibling, Entities.FILE)
                and sibling.key != file.key
                and getattr(sibling, "active", True)
                and bool(sibling.properties.file.image)
                and not getattr(sibling, "restricted_to", None)
            ),
            key=lambda sibling: (sibling.name or sibling.filename or "").casefold(),
        )
        for sibling in siblings:
            add_choice(
                f"{FILE_PREVIEW_SIBLING_PREFIX}{sibling.urlsafe_key}",
                sibling.preview,
                sibling.name or sibling.filename or "Page image",
            )

    return choices


def resolve_file_preview_image(file: File) -> ResolvedFilePreview | None:
    """Resolve the active public preview image asset for a non-image File, failing closed."""
    if bool(file.properties.file.image):
        return None
    settings = normalize_public_settings(file.public_settings)
    ref = settings["preview_image_asset"]
    if not ref:
        return None

    title = settings["title"] or file.name or file.filename or "Public File"
    if ref == FILE_PREVIEW_ASSET_REF:
        asset = file.get_asset(FILE_PREVIEW_ASSET_NAME)
        if not isinstance(asset, ImageAsset):
            return None
        return ResolvedFilePreview(
            asset=asset,
            content_type=asset.content_type,
            alt=f"Preview for {title}",
            fingerprint=asset.fingerprint or asset.generation,
        )

    owner_page = _loaded_owner_page(file)
    if owner_page is None or bool(getattr(owner_page, "restricted_to", None)):
        return None

    if ref.startswith(FILE_PREVIEW_DOC_PREFIX):
        asset_name = ref[len(FILE_PREVIEW_DOC_PREFIX) :]
        if not asset_name or asset_name not in public_documents.document_image_names(owner_page):
            return None
        asset = owner_page.get_asset(asset_name)
        if not isinstance(asset, ImageAsset):
            return None
        alt = next(
            (
                candidate.alt
                for candidate in public_documents.document_images(owner_page)
                if candidate.name == asset_name and candidate.alt
            ),
            f"Preview for {title}",
        )
        return ResolvedFilePreview(
            asset=asset,
            content_type=asset.content_type,
            alt=alt,
            fingerprint=asset.fingerprint or asset.generation,
        )

    if ref.startswith(FILE_PREVIEW_SIBLING_PREFIX):
        sibling_key = ref[len(FILE_PREVIEW_SIBLING_PREFIX) :]
        if not sibling_key:
            return None
        sibling = Entities.fetch_one(
            sibling_key,
            request=Fetch.nested(
                because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
            ),
        )
        if (
            not isinstance(sibling, Entities.FILE)
            or not getattr(sibling, "active", False)
            or not bool(sibling.properties.file.image)
            or bool(getattr(sibling, "restricted_to", None))
        ):
            return None
        sibling_owner = sibling.owner_page
        if sibling_owner is None or sibling_owner.key != owner_page.key:
            return None
        sibling_asset = sibling.file
        if sibling_asset is None:
            return None
        return ResolvedFilePreview(
            asset=sibling_asset,
            content_type=sibling.mimetype or sibling_asset.content_type or "image/jpeg",
            alt=public_documents.bounded_image_alt(sibling.name or sibling.filename)
            or f"Preview for {title}",
            fingerprint=sibling_asset.fingerprint
            or sibling_asset.generation
            or getattr(sibling, "fingerprint", None),
        )

    return None


def file_metadata(
    file: File,
    *,
    canonical_url: str,
    site_image_url: str,
    public_content_url: str,
    indexing: bool,
    public_preview_url: str | None = None,
    resolved_preview: ResolvedFilePreview | None = None,
) -> dict[str, object]:
    """Build privacy-safe canonical, robots, Open Graph, and Twitter metadata for a public File."""
    settings = normalize_public_settings(file.public_settings)
    title = settings["title"] or file.name or file.filename or "Public File"
    summary = (file.summary or "").strip()[:300].strip()
    description = settings["description"] or summary or f"Public file: {title}"
    is_image = bool(file.properties.file.image)
    if is_image:
        image = public_content_url
        image_alt = f"Preview for {title}"
        image_type = file.mimetype
        image_width: int | None = None
        image_height: int | None = None
        twitter_card = "summary_large_image"
    elif resolved_preview is not None and public_preview_url:
        image = public_preview_url
        image_alt = resolved_preview.alt or f"Preview for {title}"
        image_type = resolved_preview.content_type
        image_width = None
        image_height = None
        twitter_card = "summary_large_image"
    else:
        image = site_image_url
        image_alt = f"{CONFIG.APP_NAME} site image"
        image_type = "image/png"
        image_width = 512
        image_height = 512
        twitter_card = "summary"
    return {
        "canonical_url": canonical_url,
        "title": title,
        "description": description,
        "robots": (
            "index, follow"
            if indexing and settings["allow_indexing"]
            else "noindex, follow"
        ),
        "site_name": CONFIG.APP_NAME,
        "image": image,
        "image_alt": image_alt,
        "image_type": image_type,
        "image_width": image_width,
        "image_height": image_height,
        "twitter_card": twitter_card,
    }
