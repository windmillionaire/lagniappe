"""External file download helpers."""

from io import BytesIO

from config.constants import DEFAULT_SOURCE_URL

from ..http import BOOKMARK_IMAGE_POLICY, OutboundResult, UserFetchPolicy, fetch_user_content


IMAGE_FETCH_HEADERS = {
    "User-Agent": f"Lagniappe/1.0 ({DEFAULT_SOURCE_URL})",
    "Accept": "image/webp,image/png,image/jpeg,image/gif,*/*;q=0.8",
}


class DownloadedImage(BytesIO):
    content_type: str | None


def download_image(url: str, *, policy: UserFetchPolicy = BOOKMARK_IMAGE_POLICY) -> OutboundResult:
    """Download and verify a bounded raster image through the shared boundary."""
    return fetch_user_content(url, policy, headers=IMAGE_FETCH_HEADERS)


def downloaded_image_file(result: OutboundResult) -> DownloadedImage | None:
    """Wrap a successful typed image result for existing asset APIs."""
    if not result.ok:
        return None
    file = DownloadedImage(result.body)
    file.content_type = result.media_type
    return file
