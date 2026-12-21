"""Unit tests for on-site AI planner URL image staging (`stage_image_from_url`)."""

from __future__ import annotations

from io import BytesIO
import json
from types import SimpleNamespace

from PIL import Image
import pytest

from lagniappe.core import exceptions
from lagniappe.core.definitions import AI
from lagniappe.core.entities import Entities
from lagniappe.core.tools.ai import core as ai_core
from lagniappe.core.tools.ai import functions as ai_functions
from lagniappe.core.tools.ai import observability
from lagniappe.core.tools.ai import planner
from lagniappe.core.tools.ai import references as ai_references
from lagniappe.core.tools.ai.reporting import url_images
from lagniappe.core.tools.database import agent_api as agent_api_store
from lagniappe.core.tools.deferred_jobs.adapters import reports as report_adapters
from lagniappe.core.tools.deferred_jobs.context import DeferredJobContext
from lagniappe.core.tools.deferred_jobs.errors import DeferredJobDriftError
from lagniappe.core.tools.http import OutboundResult, OutboundStatus
from testing.utility.ai_report_fakes import _test_user
from testing.utility.test_entities import TestEntities

pytestmark = pytest.mark.unit


def _make_image_bytes(
    fmt: str = "PNG",
    size: tuple[int, int] = (64, 48),
    color: tuple[int, ...] = (40, 120, 200),
    mode: str = "RGB",
) -> bytes:
    buf = BytesIO()
    image = Image.new(mode, size, color=color)
    image.save(buf, format=fmt)
    return buf.getvalue()


def _report(user, **values):
    return TestEntities.get(
        "REPORT",
        {
            "name": "Identify & Log Artwork",
            "hash": "reporturl001",
            "parent": user,
            "user": user,
            "instructions": "Identify this artwork and set a high-res Page Image.",
            "status": "pending",
            **values,
        },
    )


def _allow_rate_limit(scope, identifier, limit, window):
    return {"allowed": True, "count": 1, "remaining": limit - 1, "retry_after": window}


def _mock_fetch_ok(
    image_bytes: bytes,
    media_type: str = "image/png",
    final_url: str = "https://upload.wikimedia.org/commons/boit.png",
) -> OutboundResult:
    return OutboundResult(
        status=OutboundStatus.OK,
        body=image_bytes,
        media_type=media_type,
        http_status=200,
        final_url=final_url,
        size=len(image_bytes),
    )


def test_stage_image_from_url_is_planner_only_and_excluded_from_external_catalog(monkeypatch):
    assert "stage_image_from_url" in ai_functions.PLANNER_ONLY_DECLARATIONS
    assert "stage_image_from_url" in observability.KNOWN_TOOL_NAMES
    assert "stage_image_from_url" not in ai_functions.DECLARATIONS
    assert "stage_image_from_url" not in ai_functions.HANDLERS
    assert "stage_image_from_url" not in {tool["name"] for tool in ai_functions.tool_catalog()}
    assert "stage_image_from_url" not in {
        decl.name for decl in (ai_functions.FUNCTION_TOOL.function_declarations or ())
    }

    built = ai_functions.build_function_tool("search_entities", "stage_image_from_url")
    assert built is not None
    assert [decl.name for decl in (built.function_declarations or ())] == [
        "search_entities",
        "stage_image_from_url",
    ]

    user = _test_user("catalog-user")
    error_result, parts = ai_functions.execute_registered_tool(
        "stage_image_from_url", {"url": "https://example.com/a.png"}, user, external=True
    )
    assert "Unknown function" in str(error_result["error"])
    assert parts == []


def test_report_prompt_gates_stage_image_from_url_by_permissions_and_mode(monkeypatch):
    user = _test_user("gate-owner")
    monkeypatch.setattr(type(user), "access", lambda self, level: True)

    # Signed-in non-public AI.CREATE user with page capabilities gets the tool.
    enabled = planner.report_prompt(_report(user), user)
    assert "stage_image_from_url" in enabled.tools
    assert enabled.staged_url_images is not None
    assert "stage_image_from_url" in enabled.build()

    # answer_only automation omits the tool even for AI.CREATE users.
    answer_only_report = _report(user)
    answer_only_report.automation_manifest = {"execution_mode": "answer_only"}
    answer_only_prompt = planner.report_prompt(answer_only_report, user)
    assert "stage_image_from_url" not in answer_only_prompt.tools
    assert answer_only_prompt.staged_url_images is None

    # Public user omits the tool.
    public_user = _test_user("gate-public")
    public_user.is_public = True
    monkeypatch.setattr(type(public_user), "access", lambda self, level: True)
    public_prompt = planner.report_prompt(_report(public_user), public_user)
    assert "stage_image_from_url" not in public_prompt.tools
    assert public_prompt.staged_url_images is None

    # Answer-only AI.ASK user omits the tool.
    monkeypatch.setattr(type(user), "access", lambda self, level: level == AI.ASK)
    ask_only = planner.report_prompt(_report(user), user)
    assert "stage_image_from_url" not in ask_only.tools
    assert ask_only.staged_url_images is None

    # User with AI.CREATE but no page create/update capabilities omits the tool.
    monkeypatch.setattr(type(user), "access", lambda self, level: True)
    monkeypatch.setattr(
        planner,
        "allowed_report_actions",
        lambda _u: ("create_task", "complete_task", "create_note"),
    )
    no_page_caps = planner.report_prompt(_report(user), user)
    assert "stage_image_from_url" not in no_page_caps.tools
    assert no_page_caps.staged_url_images is None


def test_staged_url_images_validation_errors_rate_limits_and_bounds(monkeypatch):
    user = _test_user("bounds-owner")
    monkeypatch.setattr(type(user), "access", lambda self, level: True)
    report = _report(user)

    # Validation errors never hit the network.
    fetch_calls: list[str] = []
    monkeypatch.setattr(
        url_images,
        "fetch_user_content",
        lambda url, policy, headers=None: (
            fetch_calls.append(url),
            _mock_fetch_ok(_make_image_bytes(), final_url=url),
        )[1],
    )
    staged = url_images.StagedUrlImages(
        report, user, rate_limiter=_allow_rate_limit
    )

    for bad_args, expected_reason in (
        ({}, "invalid_url"),
        ({"url": ""}, "invalid_url"),
        ({"url": "http://example.com/a.png"}, "invalid_url"),
        ({"url": "https://" + "a" * 2050 + ".com/x.png"}, "invalid_url"),
        ({"url": "https://example.com/a.png", "filename": ""}, "invalid_file"),
        ({"url": "https://example.com/a.png", "filename": "x" * 256}, "invalid_file"),
    ):
        result, parts = staged.stage(bad_args)
        assert result["reason"] == expected_reason
        assert parts == []
    assert fetch_calls == []

    # Outbound policy failures return structured errors and count against attempt limit.
    for status, expected_reason in (
        (OutboundStatus.TOO_LARGE, "file_too_large"),
        (OutboundStatus.WRONG_TYPE, "invalid_content_type"),
        (OutboundStatus.REJECTED, "invalid_url"),
        (OutboundStatus.TIMEOUT, "fetch_failed"),
    ):
        monkeypatch.setattr(
            url_images,
            "fetch_user_content",
            lambda url, policy, headers=None, _s=status: OutboundResult(
                status=_s, body=b"", media_type=None, http_status=None, final_url=url, size=0
            ),
        )
        res, parts = staged.stage({"url": f"https://example.com/{expected_reason}.png"})
        assert res["reason"] == expected_reason
        assert parts == []

    # 5th attempt hits the cap after 1 more call (4 failed above + 1 success = 5).
    png_bytes = _make_image_bytes("PNG", (320, 240))
    monkeypatch.setattr(
        url_images,
        "fetch_user_content",
        lambda url, policy, headers=None: _mock_fetch_ok(png_bytes, "image/png", final_url=url),
    )
    ok_res, ok_parts = staged.stage({"url": "https://example.com/fifth.png"})
    assert ok_res["width"] == 320 and ok_res["height"] == 240
    assert ok_res["preview_attached"] is True
    assert len(ok_parts) == 1
    assert ok_parts[0]["bytes"] == png_bytes

    # Deduplicating the exact same URL succeeds even at attempt cap without re-fetching.
    dup_res, dup_parts = staged.stage({"url": "https://example.com/fifth.png"})
    assert dup_res["report_file_ref"] == ok_res["report_file_ref"]
    assert dup_res["already_staged"] is True
    assert dup_parts == []

    # A new URL after 5 attempts is rejected.
    capped_res, capped_parts = staged.stage({"url": "https://example.com/sixth.png"})
    assert capped_res["reason"] == "attempt_limit_reached"
    assert capped_parts == []

    # Staged image limit (max_images=3).
    staged_cap = url_images.StagedUrlImages(
        report, user, max_attempts=10, max_images=2, rate_limiter=_allow_rate_limit
    )
    r1, _ = staged_cap.stage({"url": "https://example.com/1.png"})
    r2, _ = staged_cap.stage({"url": "https://example.com/2.png"})
    r3, _ = staged_cap.stage({"url": "https://example.com/3.png"})
    assert "report_file_ref" in r1 and "report_file_ref" in r2
    assert r3["reason"] == "staged_limit_reached"

    # Rate limit exceeded & fail-closed on Redis error.
    rate_scopes: list[tuple[str, object]] = []

    def deny_host(scope, identifier, limit, window):
        rate_scopes.append((scope, identifier))
        return {
            "allowed": scope != "agent-api-url-image-host",
            "count": limit + 1,
            "remaining": 0,
            "retry_after": 30,
        }

    limited = url_images.StagedUrlImages(report, user, rate_limiter=deny_host)
    lim_res, _ = limited.stage({"url": "https://Upload.Wikimedia.ORG/a.png"})
    assert lim_res["reason"] == "rate_limited"
    assert ("agent-api-url-image-host", "upload.wikimedia.org") in rate_scopes

    def broken_limiter(*_args):
        raise RuntimeError("redis offline")

    broken = url_images.StagedUrlImages(report, user, rate_limiter=broken_limiter)
    err_res, _ = broken.stage({"url": "https://example.com/a.png"})
    assert err_res["reason"] == "service_unavailable"


def test_staged_url_images_builds_bounded_previews_while_preserving_full_res(monkeypatch):
    user = _test_user("preview-owner")
    monkeypatch.setattr(type(user), "access", lambda self, level: True)
    report = _report(user)

    large_jpeg = _make_image_bytes("JPEG", (2200, 1600), color=(180, 90, 40))
    gif_bytes = _make_image_bytes("GIF", (120, 90), color=(20, 200, 80), mode="RGB")

    responses = {
        "https://example.com/large.jpg": _mock_fetch_ok(
            large_jpeg, "image/jpeg", "https://example.com/large.jpg"
        ),
        "https://example.com/anim.gif": _mock_fetch_ok(
            gif_bytes, "image/gif", "https://example.com/anim.gif"
        ),
    }
    monkeypatch.setattr(
        url_images,
        "fetch_user_content",
        lambda url, policy, headers=None: responses[url],
    )

    staged = url_images.StagedUrlImages(report, user, rate_limiter=_allow_rate_limit)

    large_res, large_parts = staged.stage({"url": "https://example.com/large.jpg"})
    assert large_res["width"] == 2200 and large_res["height"] == 1600
    assert large_res["preview_attached"] is True
    assert len(large_parts) == 1
    with Image.open(BytesIO(large_parts[0]["bytes"])) as preview_img:
        assert max(preview_img.size) <= url_images.URL_IMAGE_PREVIEW_MAX_EDGE
    # Original full-resolution bytes stay untouched for commit.
    stored_large = staged.get(str(large_res["report_file_ref"]))
    assert stored_large is not None
    assert stored_large.image_bytes == large_jpeg

    gif_res, gif_parts = staged.stage({"url": "https://example.com/anim.gif"})
    assert gif_res["content_type"] == "image/gif"
    assert len(gif_parts) == 1
    assert gif_parts[0]["mime_type"] in {"image/jpeg", "image/png"}
    stored_gif = staged.get(str(gif_res["report_file_ref"]))
    assert stored_gif is not None
    assert stored_gif.image_bytes == gif_bytes


def test_execute_function_calls_omitted_preview_marks_stage_image_result(monkeypatch):
    user = _test_user("omit-owner")
    monkeypatch.setattr(type(user), "access", lambda self, level: True)
    report = _report(user)
    png_bytes = _make_image_bytes("PNG", (64, 64))
    monkeypatch.setattr(
        url_images,
        "fetch_user_content",
        lambda url, policy, headers=None: _mock_fetch_ok(png_bytes, "image/png", url),
    )
    staged = url_images.StagedUrlImages(report, user, rate_limiter=_allow_rate_limit)
    calls = [
        SimpleNamespace(name="stage_image_from_url", args={"url": "https://example.com/1.png"}),
        SimpleNamespace(name="stage_image_from_url", args={"url": "https://example.com/2.png"}),
    ]
    responses, media_parts = ai_functions.execute_function_calls(
        calls, user, max_file_parts=1, staged_url_images=staged
    )
    assert len(media_parts) == 1
    first = json.loads(responses[0].function_response.response["result"])
    second = json.loads(responses[1].function_response.response["result"])
    assert first["preview_attached"] is True
    assert second["preview_attached"] is False
    assert "preview_omitted_reason" in second
    assert "original_file" not in second


@pytest.mark.parametrize("discard_mode", ["omit", "evidence"])
def test_onsite_planner_tool_loop_stages_verifies_commits_only_used_image_and_rewrites(
    monkeypatch, discard_mode
):
    user = _test_user("artwork-owner")
    monkeypatch.setattr(type(user), "access", lambda self, level: True)

    category = TestEntities.get("CATEGORY", {"name": "Art", "hash": "catart000001"})
    uploaded_photo = TestEntities.get(
        "FILE",
        {
            "name": "phone-photo.jpg",
            "filename": "phone-photo.jpg",
            "mimetype": "image/jpeg",
            "hash": "phonephoto01",
            "assets": {"file": {"type": "file", "path": "files/phone-photo.jpg", "size": 512}},
        },
    )
    uploaded_photo.report_user = user
    report = _report(user, input_files=[uploaded_photo])

    bad_thumb = _make_image_bytes("JPEG", (100, 100), color=(200, 50, 50))
    good_art = _make_image_bytes("JPEG", (1800, 1800), color=(40, 80, 160))

    monkeypatch.setattr(
        url_images,
        "fetch_user_content",
        lambda url, policy, headers=None: _mock_fetch_ok(
            bad_thumb if "thumb" in url else good_art, "image/jpeg", url
        ),
    )
    monkeypatch.setattr(
        url_images,
        "_default_rate_limit_check",
        _allow_rate_limit,
    )
    monkeypatch.setattr(observability, "_write_summary", lambda *_a, **_kw: None)
    monkeypatch.setattr(observability, "prune_old_records", lambda *_a, **_kw: 0)
    monkeypatch.setattr(
        ai_references.cache,
        "get_details_by_hash",
        lambda hashes: {
            h: item
            for h, item in {
                category.hash: {"id": category.urlsafe_key, "kind": "category", "name": "Art"},
                uploaded_photo.hash: {
                    "id": uploaded_photo.urlsafe_key,
                    "kind": "file",
                    "name": "phone-photo.jpg",
                },
            }.items()
            if h in hashes
        },
    )

    created_records: list[object] = []
    saved_batches: list[tuple[object, ...]] = []

    def fake_file_create(*, upload, data, key=None, report_user=None):
        file_entity = TestEntities.get(
            "FILE",
            {
                "name": data["name"],
                "filename": data["filename"],
                "mimetype": data["mimetype"],
                "hash": f"savedimg{len(created_records):04d}",
                "assets": {
                    "file": {
                        "type": "file",
                        "path": f"files/{data['filename']}",
                        "size": len(upload.stream.getvalue()),
                    }
                },
            },
        )
        file_entity.filename = data["filename"]
        file_entity.mimetype = data["mimetype"]
        file_entity.report_user = report_user
        file_entity._captured_bytes = upload.stream.getvalue()
        created_records.append(file_entity)
        return file_entity

    monkeypatch.setattr(Entities.FILE, "create", fake_file_create)
    monkeypatch.setattr(Entities, "save", lambda *entities: saved_batches.append(entities))

    prompt = planner.report_prompt(report, user)
    assert prompt.staged_url_images is not None

    turn_contents: list[list[object]] = []

    def fake_request_content(**kwargs):
        contents = kwargs["contents"]
        turn_contents.append(list(contents))
        turn = len(turn_contents)
        if turn == 1:
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        finish_reason="STOP",
                        content=SimpleNamespace(parts=[]),
                    )
                ],
                function_calls=[
                    SimpleNamespace(
                        name="stage_image_from_url",
                        args={
                            "url": "https://upload.wikimedia.org/commons/thumb.jpg",
                            "filename": "thumb.jpg",
                        },
                    ),
                    SimpleNamespace(
                        name="stage_image_from_url",
                        args={
                            "url": "https://upload.wikimedia.org/commons/boit_full.jpg",
                            "filename": "The_Daughters_of_Edward_Darley_Boit.jpg",
                        },
                    ),
                ],
                usage_metadata=None,
            )

        # Turn 2: Inspect the tool responses and nested multimodal previews sent to Gemini.
        user_turn = contents[-1]
        assert user_turn.role == "user"
        assert len(user_turn.parts) == 2
        assert all(
            getattr(p, "function_response", None) is not None
            and getattr(p, "text", None) is None
            and getattr(p, "inline_data", None) is None
            for p in user_turn.parts
        )
        tool_payloads = [
            json.loads(p.function_response.response["result"])
            for p in user_turn.parts
        ]
        bad_ref = tool_payloads[0]["report_file_ref"]
        good_ref = tool_payloads[1]["report_file_ref"]

        # Both labeled inline previews were attached inside each call's FunctionResponse.parts.
        preview_blobs = [
            part.inline_data
            for p in user_turn.parts
            for part in (p.function_response.parts or ())
            if getattr(part, "inline_data", None) is not None
        ]
        assert len(preview_blobs) == 2
        assert preview_blobs[0].display_name == f"Fetched image preview for {bad_ref}"
        assert preview_blobs[1].display_name == f"Fetched image preview for {good_ref}"

        file_usage = [
            {"file": f"hash:{uploaded_photo.hash}", "usage": "evidence"},
            {"file": good_ref, "usage": "page_image"},
        ]
        if discard_mode == "evidence":
            file_usage.append({"file": bad_ref, "usage": "evidence"})

        proposal_json = {
            "summary": "Create artwork page with high-resolution Wikimedia reproduction.",
            "confidence": 0.98,
            "issues": [],
            "file_usage": file_usage,
            "actions": [
                {
                    "id": "create_art",
                    "type": "create_page",
                    "data": {
                        "name": "The Daughters of Edward Darley Boit",
                        "category": f"hash:{category.hash}",
                        "document_markdown": (
                            f"## Reproduction\n\n![Boit Daughters](doc-image:{good_ref})"
                        ),
                    },
                },
                {
                    "id": "set_img",
                    "type": "set_page_image",
                    "depends_on": ["create_art"],
                    "data": {
                        "page_action": "create_art",
                        "file": good_ref,
                    },
                },
            ],
        }
        return SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    finish_reason="STOP",
                    content=SimpleNamespace(
                        parts=[SimpleNamespace(text=json.dumps(proposal_json))]
                    ),
                )
            ],
            function_calls=[],
            usage_metadata=None,
        )

    monkeypatch.setattr(ai_core.ai_model, "_request_content", fake_request_content)
    generated = planner.generate_report(prompt)

    # ONLY the 1 used image was created and persisted — the discarded thumb never touched GCS/Datastore.
    assert len(created_records) == 1
    persisted_file = created_records[0]
    assert persisted_file._captured_bytes == good_art
    assert persisted_file.filename == "The_Daughters_of_Edward_Darley_Boit.jpg"
    assert persisted_file in report.input_files
    assert len(saved_batches) == 1

    # Temporary ref was rewritten to real urlsafe_key in actions and real hash in file_usage.
    actions = generated["proposal"]["actions"]
    assert actions[1]["data"]["file"] == persisted_file.urlsafe_key
    assert actions[1]["_page_image"] == {
        "replaces_existing": False,
        "content_type": "image/jpeg",
    }
    assert f"doc-image:{persisted_file.urlsafe_key}" in actions[0]["data"]["document_markdown"]
    assert generated["file_usage"] == [
        {"file": f"hash:{uploaded_photo.hash}", "usage": "evidence"},
        {"file": f"hash:{persisted_file.hash}", "usage": "page_image"},
    ]


def test_staged_url_image_validation_rejects_misuse_without_writing_files(monkeypatch):
    user = _test_user("misuse-owner")
    monkeypatch.setattr(type(user), "access", lambda self, level: True)
    page = TestEntities.get("PAGE", {"name": "Existing Page", "hash": "pageexist001"})
    monkeypatch.setattr(type(page), "allowed", lambda self, action, user=None: True)
    report = _report(user)

    png_bytes = _make_image_bytes("PNG", (80, 80))
    monkeypatch.setattr(
        url_images,
        "fetch_user_content",
        lambda url, policy, headers=None: _mock_fetch_ok(png_bytes, "image/png", url),
    )
    monkeypatch.setattr(url_images, "_default_rate_limit_check", _allow_rate_limit)
    monkeypatch.setattr(
        ai_references.cache,
        "get_details_by_hash",
        lambda hashes: (
            {page.hash: {"id": page.urlsafe_key, "kind": "page", "name": "Existing Page"}}
            if page.hash in hashes
            else {}
        ),
    )
    monkeypatch.setattr(
        Entities, "fetch_one", lambda ref, request=None: page if ref == page.urlsafe_key else None
    )

    create_calls: list[object] = []
    monkeypatch.setattr(
        Entities.FILE,
        "create",
        lambda **kwargs: (create_calls.append(kwargs), pytest.fail("Should not create File on invalid proposal")),
    )

    prompt = planner.report_prompt(report, user)
    assert prompt.staged_url_images is not None
    staged_res, _ = prompt.staged_url_images.stage({"url": "https://example.com/art.png"})
    staged_ref = str(staged_res["report_file_ref"])

    def run_validator(candidate):
        def fake_gen(_prompt, *, validator, validation_retries=0):
            return validator(candidate)

        monkeypatch.setattr(planner.ai_model, "generate_content", fake_gen)
        return planner.generate_report(prompt)

    # 1. Staged URL image classified as organize is rejected.
    with pytest.raises(exceptions.AIException, match="page_image.*document_image"):
        run_validator(
            {
                "summary": "File web image.",
                "confidence": 1.0,
                "issues": [],
                "file_usage": [{"file": staged_ref, "usage": "organize"}],
                "actions": [
                    {
                        "id": "att",
                        "type": "attach_file",
                        "data": {"entity": f"hash:{page.hash}", "file": staged_ref},
                    }
                ],
            }
        )

    # 2. Staged URL image used in set_page_image without file_usage entry is rejected.
    with pytest.raises(exceptions.AIException, match="must appear in file_usage"):
        run_validator(
            {
                "summary": "Set image without file_usage.",
                "confidence": 1.0,
                "issues": [],
                "file_usage": [],
                "actions": [
                    {
                        "id": "img",
                        "type": "set_page_image",
                        "data": {"page": f"hash:{page.hash}", "file": staged_ref},
                    }
                ],
            }
        )

    # 3. Staged URL image used in attach_file is rejected.
    with pytest.raises(exceptions.AIException, match="can only be used in set_page_image"):
        run_validator(
            {
                "summary": "Attach staged image.",
                "confidence": 1.0,
                "issues": [],
                "file_usage": [{"file": staged_ref, "usage": "page_image"}],
                "actions": [
                    {
                        "id": "att",
                        "type": "attach_file",
                        "data": {"entity": f"hash:{page.hash}", "file": staged_ref},
                    }
                ],
            }
        )

    # 4. Staged URL image placed in data.page is rejected.
    with pytest.raises(exceptions.AIException, match="can only be used in set_page_image"):
        run_validator(
            {
                "summary": "Wrong field.",
                "confidence": 1.0,
                "issues": [],
                "file_usage": [{"file": staged_ref, "usage": "page_image"}],
                "actions": [
                    {
                        "id": "img",
                        "type": "set_page_image",
                        "data": {"page": staged_ref, "file": staged_ref},
                    }
                ],
            }
        )

    assert create_calls == []


def test_staged_url_images_commit_cleans_up_blobs_on_active_job_drift(monkeypatch):
    user = _test_user("drift-owner")
    monkeypatch.setattr(type(user), "access", lambda self, level: True)
    report = _report(user)

    png_bytes = _make_image_bytes("PNG", (64, 64))
    monkeypatch.setattr(
        url_images,
        "fetch_user_content",
        lambda url, policy, headers=None: _mock_fetch_ok(png_bytes, "image/png", url),
    )

    staged = url_images.StagedUrlImages(report, user, rate_limiter=_allow_rate_limit)
    res, _ = staged.stage({"url": "https://example.com/drift.png"})
    staged_ref = str(res["report_file_ref"])

    deleted_blobs: list[tuple[str, str, object]] = []
    monkeypatch.setattr(
        url_images.storage_assets,
        "delete_file_generation",
        lambda path, vis, gen: deleted_blobs.append((path, vis, gen)),
    )
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda ref, request=None: report if ref == report.urlsafe_key else None,
    )
    monkeypatch.setattr(
        agent_api_store,
        "upload_file_key",
        lambda report_key, batch_id, idx: f"file-key-{idx}",
    )

    def fake_create(*, upload, data, key=None, report_user=None):
        file_entity = TestEntities.get(
            "FILE",
            {
                "name": data["name"],
                "filename": data["filename"],
                "mimetype": data["mimetype"],
                "hash": "driftfile001",
            },
        )
        file_entity.test_spec["assets"] = {
            "file": SimpleNamespace(
                path="private/drift.png",
                generation="42",
                visibility="private",
            )
        }
        return file_entity

    monkeypatch.setattr(Entities.FILE, "create", fake_create)
    from lagniappe.core.tools.ai import external_operations

    monkeypatch.setattr(
        external_operations,
        "save_plan_if_idle",
        lambda *args, **kwargs: agent_api_store.PLAN_OPERATION_LOST,
    )

    with pytest.raises(DeferredJobDriftError):
        staged.commit([staged_ref], active_job=("job-key", "lease-token"))

    assert report.input_files == []
    assert deleted_blobs == [("private/drift.png", "private", "42")]


def test_ai_report_adapter_wires_active_job_onto_staged_url_images(monkeypatch):
    actor = _test_user("adapter-owner")
    monkeypatch.setattr(type(actor), "access", lambda self, level: True)
    report = _report(actor)
    job = SimpleNamespace(attempt=1, key="job-key-123", lease_token="lease-abc")
    context = DeferredJobContext(
        job=job,
        actor=actor,
        notification=None,
        inputs={"report": report},
        parameters={},
        checkpoint={},
        checkpoint_callback=lambda *_a, **_kw: None,
    )

    captured_active_jobs: list[object] = []

    def fake_generate(prompt):
        assert prompt.staged_url_images is not None
        captured_active_jobs.append(prompt.staged_url_images.active_job)
        return {
            "proposal": {"summary": "Done.", "confidence": 1.0, "issues": [], "actions": []},
            "file_usage": [],
        }

    monkeypatch.setattr(report_adapters.report_planner, "generate_report", fake_generate)
    report_adapters.AIReportAdapter().prepare(context)
    assert captured_active_jobs == [("job-key-123", "lease-abc")]
