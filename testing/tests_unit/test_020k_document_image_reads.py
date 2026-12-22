"""Unit tests for document/page image discovery, bounded previews, and get_document_images."""

from __future__ import annotations

from io import BytesIO
import json
from types import SimpleNamespace
from typing import Any

from PIL import Image
import pytest

from lagniappe.core.definitions import Action
from lagniappe.core.definitions.asset import ImageAsset
from lagniappe.core.entities import Entities
from lagniappe.core.tools.ai import core as ai_core
from lagniappe.core.tools.ai import functions as ai_functions
from lagniappe.core.tools.ai import planner
from lagniappe.core.tools.ai.function_definitions.get_document_images import (
    MAX_DOCUMENT_IMAGES_PER_CALL,
    execute_get_document_images,
    load_document_image_preview,
)
from lagniappe.core.tools.ai.image_previews import (
    IMAGE_PREVIEW_MAX_BYTES,
    IMAGE_PREVIEW_MAX_EDGE,
    build_image_preview,
)
from lagniappe.core.tools.ai.page_document import (
    document_image_summaries,
    embedded_document_images,
)
from lagniappe.core.tools.ai.prompt import Prompt
from testing.utility.test_entities import TestEntities


pytestmark = pytest.mark.unit


def _make_image_bytes(
    fmt: str,
    size: tuple[int, int],
    *,
    mode: str = "RGB",
    color: tuple[int, ...] | int = (40, 120, 200),
) -> bytes:
    buffer = BytesIO()
    img = Image.new(mode, size, color=color)
    img.save(buffer, format=fmt)
    return buffer.getvalue()


def _make_noisy_image_bytes(size: tuple[int, int], *, alpha: bool = False) -> bytes:
    """Create a dense uncompressible image that exceeds 512 KiB as raw PNG."""
    mode = "RGBA" if alpha else "RGB"
    channels = 4 if alpha else 3
    width, height = size
    # Deterministic high-entropy pattern so PNG compression stays large.
    raw = bytearray(width * height * channels)
    state = 0x12345678
    for idx in range(0, len(raw), 4):
        state = (1103515245 * state + 12345) & 0x7FFFFFFF
        raw[idx] = state & 0xFF
        if idx + 1 < len(raw):
            raw[idx + 1] = (state >> 8) & 0xFF
        if idx + 2 < len(raw):
            raw[idx + 2] = (state >> 16) & 0xFF
        if idx + 3 < len(raw):
            raw[idx + 3] = 200 if alpha else ((state >> 24) & 0xFF)
    img = Image.frombytes(mode, size, bytes(raw))
    buffer = BytesIO()
    img.save(buffer, format="PNG")
    return buffer.getvalue()


def _make_page_with_images(
    monkeypatch: pytest.MonkeyPatch,
    *,
    entity_type: str = "PAGE",
    name: str = "Cedar Street House",
    entity_hash: str = "cedar0000001",
    page_image_bytes: bytes | None = None,
    doc_images: dict[str, tuple[str, bytes]] | None = None,
    orphan_images: dict[str, tuple[str, bytes]] | None = None,
    document_html: str = "",
):
    assets_meta: dict[str, dict[str, object]] = {}
    blobs: dict[str, bytes] = {}
    if page_image_bytes is not None:
        path = f"{entity_hash}_image.jpg"
        assets_meta["image"] = {
            "type": "image",
            "path": path,
            "size": len(page_image_bytes),
        }
        blobs[path] = page_image_bytes
    for asset_name, (ext, raw) in {**(doc_images or {}), **(orphan_images or {})}.items():
        path = f"{entity_hash}_{asset_name}.{ext}"
        assets_meta[asset_name] = {
            "type": "image",
            "path": path,
            "size": len(raw),
        }
        blobs[path] = raw

    entity = TestEntities.get(
        entity_type,
        {"name": name, "hash": entity_hash, "assets": assets_meta},
    )
    real_assets = {
        asset_name: ImageAsset(defn, name=asset_name, entity=entity)
        for asset_name, defn in assets_meta.items()
    }
    monkeypatch.setattr(
        entity,
        "get_asset",
        lambda asset_name: real_assets.get(str(asset_name).split(".")[0]),
    )
    monkeypatch.setattr(entity.properties.document, "_source_html", document_html)
    monkeypatch.setattr(
        "lagniappe.core.entities.page.url_for",
        lambda endpoint, **kwargs: f"/pages/{kwargs.get('key', entity_hash)}",
    )
    monkeypatch.setattr(
        "lagniappe.core.entities.project.url_for",
        lambda endpoint, **kwargs: f"/projects/{kwargs.get('key', entity_hash)}",
    )
    monkeypatch.setattr(
        "lagniappe.core.tools.database.assets.download_file",
        lambda path, visibility, **kwargs: blobs.get(path),
    )
    return entity


def test_build_image_preview_bounds_large_and_gif_images_and_preserves_small():
    small_png = _make_image_bytes("PNG", (120, 80), mode="RGBA", color=(10, 20, 30, 128))
    built_small = build_image_preview(small_png, "image/png")
    assert built_small == (120, 80, small_png, "image/png")

    gif_bytes = _make_image_bytes("GIF", (64, 48), mode="RGB", color=(180, 60, 30))
    built_gif = build_image_preview(gif_bytes, "image/gif")
    assert built_gif is not None
    w, h, preview_bytes, preview_mime = built_gif
    assert (w, h) == (64, 48)
    assert preview_mime in {"image/jpeg", "image/png"}
    assert len(preview_bytes) <= IMAGE_PREVIEW_MAX_BYTES

    large_jpg = _make_image_bytes("JPEG", (2400, 1600))
    built_large = build_image_preview(large_jpg, "image/jpeg")
    assert built_large is not None
    lw, lh, large_preview, large_mime = built_large
    assert (lw, lh) == (2400, 1600)
    assert large_mime == "image/jpeg"
    assert len(large_preview) <= IMAGE_PREVIEW_MAX_BYTES
    with Image.open(BytesIO(large_preview)) as opened:
        assert max(opened.size) <= IMAGE_PREVIEW_MAX_EDGE

    dense_alpha = _make_noisy_image_bytes((1100, 1100), alpha=True)
    assert len(dense_alpha) > IMAGE_PREVIEW_MAX_BYTES
    built_alpha = build_image_preview(dense_alpha, "image/png")
    assert built_alpha is not None
    _aw, _ah, alpha_preview, alpha_mime = built_alpha
    assert alpha_mime in {"image/png", "image/webp"}
    assert len(alpha_preview) <= IMAGE_PREVIEW_MAX_BYTES

    assert build_image_preview(b"not-an-image", "image/jpeg") is None
    assert build_image_preview(b"", "image/jpeg") is None


def test_page_and_project_to_ai_expose_live_images_for_view_only_users(monkeypatch):
    viewer = TestEntities.get("USER", {"name": "Reader", "hash": "reader000001"})
    page_photo = _make_image_bytes("JPEG", (400, 300))
    img_one = _make_image_bytes("PNG", (300, 200))
    img_two = _make_image_bytes("WEBP", (250, 250))
    orphan = _make_image_bytes("JPEG", (100, 100))

    page = _make_page_with_images(
        monkeypatch,
        entity_type="PAGE",
        page_image_bytes=page_photo,
        doc_images={"image_first": ("png", img_one), "image_second": ("webp", img_two)},
        orphan_images={"image_deleted": ("jpg", orphan)},
        document_html="",
    )
    url_one = page.get_asset("image_first").url
    url_two = page.get_asset("image_second").url
    html = (
        f'<figure data-type="image"><img src="{url_one}" alt="Wiring diagram">'
        "<figcaption>Main panel</figcaption></figure>"
        f'<p>Details</p><img src="{url_two}" alt="Kitchen">'
        f'<img src="{url_one}" alt="Duplicate ignored">'
    )
    monkeypatch.setattr(page.properties.document, "_source_html", html)
    monkeypatch.setattr(page, "allowed", lambda action, user=None: action == Action.VIEW)

    ai_page = page.to_ai(viewer)
    assert ai_page["has_image"] is True
    assert ai_page["document_images"] == [
        {
            "ref": "doc-image:image_first",
            "mimetype": "image/png",
            "alt": "Wiring diagram",
            "caption": "Main panel",
            "size": len(img_one),
        },
        {
            "ref": "doc-image:image_second",
            "mimetype": "image/webp",
            "alt": "Kitchen",
            "size": len(img_two),
        },
    ]
    assert [item.name for item in embedded_document_images(page)] == [
        "image_first",
        "image_second",
    ]
    assert "image_deleted" not in json.dumps(ai_page)

    plain_page = _make_page_with_images(
        monkeypatch,
        entity_type="PAGE",
        name="Plain Page",
        entity_hash="plain0000001",
        document_html="<p>Text only</p>",
    )
    monkeypatch.setattr(plain_page, "allowed", lambda *_a, **_k: True)
    plain_ai = plain_page.to_ai(viewer)
    assert "has_image" not in plain_ai
    assert "document_images" not in plain_ai
    assert document_image_summaries(plain_page) == []

    project = _make_page_with_images(
        monkeypatch,
        entity_type="PROJECT",
        name="Remodel",
        entity_hash="proj00000001",
        doc_images={"image_plan": ("png", img_one)},
        document_html="",
    )
    plan_url = project.get_asset("image_plan").url
    monkeypatch.setattr(
        project.properties.document,
        "_source_html",
        f'<img src="{plan_url}" alt="Floor plan">',
    )
    monkeypatch.setattr(project, "allowed", lambda action, user=None: action == Action.VIEW)
    ai_project = project.to_ai(viewer)
    assert "has_image" not in ai_project
    assert ai_project["document_images"] == [
        {
            "ref": "doc-image:image_plan",
            "mimetype": "image/png",
            "alt": "Floor plan",
            "size": len(img_one),
        }
    ]


def test_get_document_images_fetches_all_specific_and_project_images_with_permissions(
    monkeypatch,
):
    viewer = TestEntities.get("USER", {"name": "Reader", "hash": "reader000002"})
    page_photo = _make_image_bytes("JPEG", (600, 400))
    doc_gif = _make_image_bytes("GIF", (180, 120))
    orphan = _make_image_bytes("PNG", (80, 80))

    page = _make_page_with_images(
        monkeypatch,
        entity_type="PAGE",
        page_image_bytes=page_photo,
        doc_images={"image_anim": ("gif", doc_gif)},
        orphan_images={"image_removed": ("png", orphan)},
    )
    gif_url = page.get_asset("image_anim").url
    monkeypatch.setattr(
        page.properties.document,
        "_source_html",
        f'<figure><img src="{gif_url}" alt="Loop"><figcaption>Demo</figcaption></figure>',
    )
    monkeypatch.setattr(page, "allowed", lambda action, user=None: action == Action.VIEW)
    monkeypatch.setattr(Entities, "fetch_one", lambda identifier, **_k: page)

    # Default (omitted images) fetches page_image + live document images in one call.
    res_all, parts_all = execute_get_document_images({"id": page.urlsafe_key}, viewer)
    assert res_all["total_count"] == 2
    assert res_all["returned_count"] == 2
    assert res_all["truncated"] is False
    assert [img["ref"] for img in res_all["images"]] == [
        "page_image",
        "doc-image:image_anim",
    ]
    assert res_all["images"][0]["role"] == "page_image"
    assert res_all["images"][0]["attached"] is True
    assert res_all["images"][1]["role"] == "document_image"
    assert res_all["images"][1]["preview_mimetype"] in {"image/jpeg", "image/png"}
    assert len(parts_all) == 2
    assert "page_image" in parts_all[0]["file_label"]
    assert "doc-image:image_anim" in parts_all[1]["file_label"]

    # include_page_image=False skips the Page Photo.
    res_doc_only, parts_doc_only = execute_get_document_images(
        {"id": page.urlsafe_key, "all": True, "include_page_image": False}, viewer
    )
    assert [img["ref"] for img in res_doc_only["images"]] == ["doc-image:image_anim"]
    assert len(parts_doc_only) == 1

    # Explicit images accepts doc-image:..., bare image_..., page_image, and reports missing/orphaned.
    res_sel, parts_sel = execute_get_document_images(
        {
            "id": page.urlsafe_key,
            "images": [
                "image_anim",
                "doc-image:image_anim",
                "image_removed",
                "doc-image:hash:abcdef123456",
            ],
        },
        viewer,
    )
    assert len(parts_sel) == 1
    assert [img["ref"] for img in res_sel["images"]] == [
        "doc-image:image_anim",
        "doc-image:image_removed",
        "doc-image:hash:abcdef123456",
    ]
    assert res_sel["images"][0]["attached"] is True
    assert res_sel["images"][1]["attached"] is False
    assert "not found" in res_sel["images"][1]["error"].casefold()
    assert "get_file" in res_sel["images"][2]["error"]

    # load_document_image_preview refuses orphaned assets and non-image names.
    assert load_document_image_preview(page, "page_image", viewer) is not None
    assert load_document_image_preview(page, "image_anim", viewer) is not None
    assert load_document_image_preview(page, "image_removed", viewer) is None
    assert load_document_image_preview(page, "document", viewer) is None

    # External mode returns relative preview_url paths without attaching provider parts.
    ext_res = execute_get_document_images(
        {"id": page.urlsafe_key, "all": True}, viewer, external=True
    )
    assert isinstance(ext_res, dict)
    assert [img["preview_url"] for img in ext_res["images"]] == [
        f"/api/v1/document-images/{page.hash}/page_image",
        f"/api/v1/document-images/{page.hash}/image_anim",
    ]
    assert all(img["attached"] is False for img in ext_res["images"])

    # Unauthorized viewer is rejected.
    monkeypatch.setattr(page, "allowed", lambda *_a, **_k: False)
    denied = execute_get_document_images({"id": page.urlsafe_key}, viewer)
    assert denied == {"error": "Access denied"}
    assert load_document_image_preview(page, "page_image", viewer) is None

    # Conflicting arguments fail cleanly.
    assert "error" in execute_get_document_images(
        {"id": page.urlsafe_key, "all": True, "images": ["page_image"]}, viewer
    )
    assert "error" in execute_get_document_images(
        {"id": page.urlsafe_key, "all": False}, viewer
    )


def test_get_document_images_truncates_beyond_batch_cap_and_exposes_omitted_tokens(
    monkeypatch,
):
    viewer = TestEntities.get("USER", {"name": "Reader", "hash": "reader000003"})
    sample = _make_image_bytes("PNG", (64, 64))
    doc_images = {f"image_n{i}": ("png", sample) for i in range(8)}
    page = _make_page_with_images(
        monkeypatch,
        entity_type="PAGE",
        doc_images=doc_images,
    )
    html = "".join(
        f'<img src="{page.get_asset(name).url}" alt="Photo {i}">'
        for i, name in enumerate(doc_images)
    )
    monkeypatch.setattr(page.properties.document, "_source_html", html)
    monkeypatch.setattr(page, "allowed", lambda *_a, **_k: True)
    monkeypatch.setattr(Entities, "fetch_one", lambda identifier, **_k: page)

    res, parts = execute_get_document_images({"id": page.urlsafe_key, "all": True}, viewer)
    assert res["total_count"] == 8
    assert res["returned_count"] == MAX_DOCUMENT_IMAGES_PER_CALL == 6
    assert res["truncated"] is True
    assert len(parts) == 6
    assert res["omitted_images"] == ["doc-image:image_n6", "doc-image:image_n7"]

    # Follow-up fetches the remaining tokens directly.
    follow_res, follow_parts = execute_get_document_images(
        {"id": page.urlsafe_key, "images": res["omitted_images"]}, viewer
    )
    assert follow_res["returned_count"] == 2
    assert follow_res["truncated"] is False
    assert len(follow_parts) == 2


def test_execute_function_calls_uses_separate_image_preview_budget_and_labels_parts(
    monkeypatch,
):
    viewer = TestEntities.get("USER", {"name": "Reader", "hash": "reader000004"})
    sample = _make_image_bytes("JPEG", (100, 100))
    doc_images = {f"image_p{i}": ("jpg", sample) for i in range(4)}
    page = _make_page_with_images(
        monkeypatch,
        entity_type="PAGE",
        doc_images=doc_images,
    )
    html = "".join(
        f'<img src="{page.get_asset(name).url}" alt="Shot {i}">'
        for i, name in enumerate(doc_images)
    )
    monkeypatch.setattr(page.properties.document, "_source_html", html)
    monkeypatch.setattr(page, "allowed", lambda *_a, **_k: True)
    monkeypatch.setattr(Entities, "fetch_one", lambda identifier, **_k: page)

    # Even with max_file_parts=2 (planner's cap for full File originals),
    # max_image_previews=6 lets all 4 document images attach in a single call.
    calls = [
        SimpleNamespace(
            name="get_document_images",
            args={"id": page.urlsafe_key, "all": True},
        )
    ]
    responses, parts = ai_functions.execute_function_calls(
        calls,
        viewer,
        max_file_parts=2,
        max_image_previews=6,
    )
    assert len(parts) == 4
    payload = json.loads(responses[0].function_response.response["result"])
    assert payload["returned_count"] == 4
    assert payload["truncated"] is False
    assert all(item["attached"] is True for item in payload["images"])

    # When max_image_previews IS exceeded, only excess entries are marked omitted.
    responses_capped, parts_capped = ai_functions.execute_function_calls(
        calls,
        viewer,
        max_file_parts=2,
        max_image_previews=2,
    )
    assert len(parts_capped) == 2
    capped_payload = json.loads(responses_capped[0].function_response.response["result"])
    assert capped_payload["returned_count"] == 2
    assert capped_payload["truncated"] is True
    assert [item["attached"] for item in capped_payload["images"]] == [
        True,
        True,
        False,
        False,
    ]
    assert capped_payload["omitted_images"] == [
        "doc-image:image_p2",
        "doc-image:image_p3",
    ]
    assert "reason" in capped_payload["images"][2]

    # Verify tool_loop nests labeled image bytes inside FunctionResponse.parts.
    captured_contents: list[Any] = []
    call_count = 0

    def fake_request(_self, _stage, **kwargs):
        nonlocal call_count
        call_count += 1
        captured_contents.append(list(kwargs["contents"]))
        if call_count == 1:
            fc = SimpleNamespace(
                id="call-doc-img-1",
                name="get_document_images",
                args={"id": page.urlsafe_key, "images": ["doc-image:image_p0"]},
            )
            return SimpleNamespace(
                function_calls=[fc],
                candidates=[
                    SimpleNamespace(
                        content=ai_core.types.Content(
                            role="model",
                            parts=[
                                ai_core.types.Part.from_function_call(
                                    name=fc.name, args=fc.args
                                )
                            ],
                        )
                    )
                ],
            )
        return SimpleNamespace(
            function_calls=[],
            candidates=[
                SimpleNamespace(
                    finish_reason="STOP",
                    content=ai_core.types.Content(
                        role="model",
                        parts=[ai_core.types.Part.from_text(text="Looks great.")],
                    ),
                )
            ],
        )

    monkeypatch.setattr(ai_core.GenAI, "_request_text", fake_request)
    prompt = Prompt("Inspect images", user=viewer, type="test")
    prompt.enable_tools("get_document_images")
    prompt.set_max_tool_image_previews_per_turn(6)
    prompt.set_output_format("TEXT")
    output = ai_core.ai_model._generate_content_once(prompt, model="gemini-2.5-flash")
    assert output == "Looks great."
    assert len(captured_contents) == 2
    media_turn = captured_contents[1][-1]
    assert media_turn.role == "user"
    assert len(media_turn.parts) == 1
    function_response = media_turn.parts[0].function_response
    assert function_response is not None
    assert function_response.name == "get_document_images"
    assert function_response.id == "call-doc-img-1"
    assert function_response.parts is not None
    assert len(function_response.parts) == 1
    inline = function_response.parts[0].inline_data
    assert inline is not None
    assert inline.mime_type == "image/jpeg"
    assert "doc-image:image_p0" in (inline.display_name or "")

    # Verify planner enables get_document_images and sets preview budget.
    assert "get_document_images" in planner.REPORT_READ_TOOLS
    rest_tool = next(
        tool
        for tool in ai_functions.tool_catalog(transport="rest")
        if tool["name"] == "get_document_images"
    )
    assert "preview_url" in rest_tool["description"]
