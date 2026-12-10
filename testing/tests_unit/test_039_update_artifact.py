"""Unit tests for in-place interactive HTML artifact updates."""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest

from lagniappe.core import exceptions
from lagniappe.core.definitions import Action, MutationIntentType
from lagniappe.core.definitions.asset import FileAsset
from lagniappe.core.entities import Entities
from lagniappe.core.mixins.assets import AssetMixin
from lagniappe.core.tools.ai import auto_execute, external_api
from lagniappe.core.tools.ai.external import validation as external_validation
from lagniappe.core.tools.ai.function_definitions.get_file import execute_get_file
from lagniappe.core.tools.ai.reporting.artifact_updates import (
    live_public_artifact_update_reason,
)
from lagniappe.core.tools.ai.reporting.display import proposal_display_actions
from lagniappe.core.tools.ai.reporting.execution import runner as report_runner
from lagniappe.core.tools.database import assets as database_assets
from lagniappe.core.tools.files.artifacts import (
    MAX_ARTIFACT_EDITS,
    apply_artifact_edits,
    artifact_etag,
)
from lagniappe.core.tools.files.constants import ARTIFACT_MIMETYPE, MAX_ARTIFACT_BYTES
from testing.utility.ai_report_fakes import (
    FakeKey,
    _fetch_one_from,
    _patch_fake_keys,
    _test_user,
)
from testing.utility.test_entities import TestEntities


pytestmark = pytest.mark.unit


def _make_artifact_file(
    monkeypatch: pytest.MonkeyPatch,
    *,
    page,
    html: str,
    name: str = "Sandwich timeline",
    file_hash: str = "artifact0001",
    public: bool = False,
    public_id: str | None = None,
    public_slug: str | None = None,
):
    content = html.encode("utf-8")
    digest = hashlib.md5(content).hexdigest()
    asset_def = {
        "type": "file",
        "path": f"files/{file_hash}/initial.html",
        "size": len(content),
        "visibility": "public" if public else "private",
        "fingerprint": digest,
    }
    artifact = TestEntities.get(
        "FILE",
        {
            "name": name,
            "hash": file_hash,
            "assets": {"file": asset_def},
        },
    )
    artifact.mimetype = ARTIFACT_MIMETYPE
    artifact.filename = "Sandwich_timeline.html"
    artifact.db["size"] = len(content)
    artifact.db["page"] = page.key
    artifact.properties.page._value = page
    artifact.db["assets"] = json.dumps({"file": asset_def})
    monkeypatch.setattr(type(artifact), "get_asset", AssetMixin.get_asset)
    artifact.properties.file._value = FileAsset(asset_def, name="file", entity=artifact)
    if public:
        artifact.db["public"] = True
        artifact.db["public_id"] = public_id or "pubart01"
        artifact.db["public_settings"] = {
            "index": True,
            "show_in_directory": True,
            **({"slug": public_slug} if public_slug else {}),
        }

    stored: dict[str, bytes] = {f"files/{file_hash}/initial.html": content}

    def fake_get_bytes(path: str) -> bytes:
        return stored[path]

    monkeypatch.setattr(FileAsset, "get", lambda self: fake_get_bytes(self.path))
    return artifact, stored


def test_apply_artifact_edits_covers_sequential_replace_all_and_errors():
    source = "<h1>Draft</h1><p class='tag'>v1</p><p class='tag'>v1</p>"

    updated_html, updated_bytes = apply_artifact_edits(
        source,
        [
            {"old_text": "<h1>Draft</h1>", "new_text": "<h1>Final</h1>"},
            {"old_text": "v1", "new_text": "v2", "replace_all": True},
            {"old_text": "<h1>Final</h1>", "new_text": ""},
        ],
    )
    assert updated_html == "<p class='tag'>v2</p><p class='tag'>v2</p>"
    assert updated_bytes == b"<p class='tag'>v2</p><p class='tag'>v2</p>"

    with pytest.raises(exceptions.ValidationError, match="not found"):
        apply_artifact_edits(source, [{"old_text": "missing", "new_text": "x"}])

    with pytest.raises(exceptions.ValidationError, match="matched 2 times"):
        apply_artifact_edits(source, [{"old_text": "v1", "new_text": "v2"}])

    with pytest.raises(exceptions.ValidationError, match="non-empty list"):
        apply_artifact_edits(source, [])

    with pytest.raises(exceptions.ValidationError, match=f"at most {MAX_ARTIFACT_EDITS}"):
        apply_artifact_edits(
            source,
            [{"old_text": "Draft", "new_text": "Draft"} for _ in range(MAX_ARTIFACT_EDITS + 1)],
        )

    with pytest.raises(exceptions.ValidationError, match="without NUL"):
        apply_artifact_edits(source, [{"old_text": "Draft", "new_text": "bad\x00text"}])

    with pytest.raises(exceptions.ValidationError, match="at most 512 KiB"):
        apply_artifact_edits(
            source,
            [{"old_text": "Draft", "new_text": "x" * (MAX_ARTIFACT_BYTES + 1)}],
        )


def test_file_replace_artifact_html_preserves_identity_visibility_and_cleans_old_blob(
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_fake_keys(monkeypatch)
    page = TestEntities.get("PAGE", {"name": "Food History", "hash": "foodhistory1"})
    artifact, stored = _make_artifact_file(
        monkeypatch,
        page=page,
        html="<h1>Original</h1><script>void 0</script>",
        public=True,
        public_id="pubart42",
        public_slug="sandwich-map",
    )
    original_key = artifact.key
    original_hash = artifact.hash
    old_path = artifact.file.path
    old_etag = artifact_etag(artifact)
    uploads: list[tuple[str, bytes, str, str]] = []

    def fake_save_file(upload, path, mimetype, visibility):
        payload = upload.read()
        stored[path] = payload
        uploads.append((path, payload, mimetype, visibility))
        return SimpleNamespace(size=len(payload), generation="202")

    monkeypatch.setattr(database_assets, "save_file", fake_save_file)
    monkeypatch.setattr(
        "lagniappe.core.tools.database.utility.create_named_key",
        lambda kind, name: FakeKey(name),
    )

    new_html = b"<h1>Updated</h1><script>console.log(2)</script>"
    artifact.replace_artifact_html(new_html, name="Sandwich Map v2")

    assert artifact.key == original_key
    assert artifact.hash == original_hash
    assert artifact.is_public is True
    assert artifact.public_id == "pubart42"
    assert artifact.db["public_settings"]["slug"] == "sandwich-map"
    assert artifact.name == "Sandwich Map v2"
    assert artifact.filename == "Sandwich_Map_v2.html"
    assert artifact.file.path != old_path
    assert artifact.file.visibility.value == "public"
    assert artifact.file.fingerprint == hashlib.md5(new_html).hexdigest()
    assert artifact.size == len(new_html)
    assert artifact.large is False
    assert artifact_etag(artifact) != old_etag
    assert uploads == [(artifact.file.path, new_html, ARTIFACT_MIMETYPE, "public")]

    delete_blobs = [
        (intent.path, intent.visibility)
        for intent in artifact.mutation_intents
        if intent.intent == MutationIntentType.BLOB_DELETE
    ]
    touches = [
        intent.entity
        for intent in artifact.mutation_intents
        if intent.intent == MutationIntentType.TOUCH
    ]
    assert delete_blobs == [(old_path, "public")]
    assert page in touches


def test_get_file_returns_html_source_in_content_for_artifacts(
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_fake_keys(monkeypatch)
    actor = _test_user("artifact-reader")
    page = TestEntities.get("PAGE", {"name": "Notes", "hash": "notespage001"})
    html = "<!doctype html><h1>Hello Artifact</h1><script>void 0</script>"
    artifact, _stored = _make_artifact_file(monkeypatch, page=page, html=html)
    monkeypatch.setattr(Entities, "fetch_one", _fetch_one_from({artifact.urlsafe_key: artifact}))
    monkeypatch.setattr(
        "lagniappe.core.tools.database.assets.get_signed_url",
        lambda path, expires_in=300: f"https://storage.test/{path}",
    )

    result = execute_get_file({"id": artifact.urlsafe_key}, actor, external=True)
    assert isinstance(result, dict)
    assert result["content"] == html
    assert result["mimetype"] == ARTIFACT_MIMETYPE


def test_update_artifact_plan_validates_executes_in_place_and_enforces_public_review(
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_fake_keys(monkeypatch)
    actor = _test_user("artifact-updater")
    page = TestEntities.get("PAGE", {"name": "Food History", "hash": "foodhistory1"})
    initial_html = (
        "<h1>Sandwich Timeline</h1>"
        "<p data-ref='hash:notanentity1'>Version 1 [1]</p>"
        "<script>void 0</script>"
    )
    artifact, stored = _make_artifact_file(
        monkeypatch,
        page=page,
        html=initial_html,
        public=False,
    )
    regular_file = TestEntities.get(
        "FILE",
        {
            "name": "Notes PDF",
            "hash": "regularpdf01",
        },
    )
    regular_file.mimetype = "application/pdf"
    regular_file.filename = "notes.pdf"
    regular_file.db["page"] = page.key
    regular_file.properties.page._value = page

    by_id = {
        page.urlsafe_key: page,
        artifact.urlsafe_key: artifact,
        regular_file.urlsafe_key: regular_file,
    }
    details = {
        page.hash: {"id": page.urlsafe_key, "name": page.name, "kind": "page"},
        artifact.hash: {"id": artifact.urlsafe_key, "name": artifact.name, "kind": "file"},
        regular_file.hash: {
            "id": regular_file.urlsafe_key,
            "name": regular_file.name,
            "kind": "file",
        },
    }
    saved: list[object] = []

    def fake_save_file(upload, path, mimetype, visibility):
        payload = upload.read()
        stored[path] = payload
        return SimpleNamespace(size=len(payload), generation="303")

    monkeypatch.setattr(database_assets, "save_file", fake_save_file)
    monkeypatch.setattr(
        "lagniappe.core.tools.database.utility.create_named_key",
        lambda kind, name: FakeKey(name),
    )
    monkeypatch.setattr(external_validation.Entities, "save", lambda *items: saved.extend(items))
    monkeypatch.setattr(
        external_validation.Entities,
        "fetch",
        lambda *ids, request=None: [by_id[item] for item in ids if item in by_id],
    )
    monkeypatch.setattr(external_validation.Entities, "fetch_one", _fetch_one_from(by_id))
    monkeypatch.setattr(
        external_validation.cache,
        "get_details_by_hash",
        lambda hashes: {key: details[key] for key in hashes if key in details},
    )

    report = external_api.create_plan(actor, instructions="Update the sandwich timeline.")

    # Reject non-artifact File.
    with pytest.raises(exceptions.AIException, match="interactive HTML artifact"):
        external_validation.validate_external_proposal(
            {
                "summary": "Update PDF.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "bad-kind",
                        "type": "update_artifact",
                        "data": {"file": f"hash:{regular_file.hash}", "artifact_html": "<p>x</p>"},
                    }
                ],
            },
            report,
            actor,
            file_usage=[],
        )

    # Reject missing EDIT permission.
    with monkeypatch.context() as denied:
        denied.setattr(
            type(artifact),
            "allowed",
            lambda self, action, user=None: action is Action.VIEW,
        )
        with pytest.raises(exceptions.AIException, match="interactive HTML artifact"):
            external_validation.validate_external_proposal(
                {
                    "summary": "Read-only artifact.",
                    "confidence": 1,
                    "actions": [
                        {
                            "id": "ro-edit",
                            "type": "update_artifact",
                            "data": {"file": f"hash:{artifact.hash}", "artifact_html": "<p>x</p>"},
                        }
                    ],
                },
                report,
                actor,
                file_usage=[],
            )

    # Reject duplicate update_artifact actions targeting the same File.
    with pytest.raises(exceptions.AIException, match="duplicate update_artifact"):
        external_validation.validate_external_proposal(
            {
                "summary": "Duplicate updates.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "u1",
                        "type": "update_artifact",
                        "data": {"file": f"hash:{artifact.hash}", "artifact_html": "<p>1</p>"},
                    },
                    {
                        "id": "u2",
                        "type": "update_artifact",
                        "data": {"file": f"hash:{artifact.hash}", "artifact_html": "<p>2</p>"},
                    },
                ],
            },
            report,
            actor,
            file_usage=[],
        )

    # Reject non-matching edit dry-run at submission time.
    with pytest.raises(exceptions.AIException, match="not found"):
        external_validation.validate_external_proposal(
            {
                "summary": "Missing match.",
                "confidence": 1,
                "actions": [
                    {
                        "id": "bad-edit",
                        "type": "update_artifact",
                        "data": {
                            "file": f"hash:{artifact.hash}",
                            "edits": [{"old_text": "does not exist", "new_text": "nope"}],
                        },
                    }
                ],
            },
            report,
            actor,
            file_usage=[],
        )

    # Valid targeted edits with opaque hash-like text and [1] citation inside edits.
    edits_proposal = {
        "summary": "Update timeline version text.",
        "confidence": 1,
        "actions": [
            {
                "id": "patch-timeline",
                "type": "update_artifact",
                "data": {
                    "file": f"hash:{artifact.hash}",
                    "edits": [
                        {
                            "old_text": "<p data-ref='hash:notanentity1'>Version 1 [1]</p>",
                            "new_text": "<p data-ref='hash:opaquevalue9'>Version 2 [2]</p>",
                        }
                    ],
                },
            }
        ],
    }
    assert (
        external_api.submission_validation_errors(
            {
                "contract_version": external_api.CONTRACT_VERSION,
                "proposal": edits_proposal,
                "file_usage": [],
            },
            report,
            actor,
        )
        == []
    )
    external_api.submit_plan(
        report,
        actor,
        edits_proposal,
        contract_version=external_api.CONTRACT_VERSION,
        file_usage=[],
    )

    # Private artifact does not pause auto-execution.
    assert auto_execute.review_required_reason(report.proposal) is None
    assert live_public_artifact_update_reason(report.proposal) is None

    # Public projection strips private _artifact_update metadata and keeps hash reference + edits.
    projected = external_api.public_plan_proposal(report)
    assert projected is not None
    projected_action = projected["actions"][0]
    assert "_artifact_update" not in projected_action
    assert projected_action["data"]["file"] == f"hash:{artifact.hash}"
    assert projected_action["data"]["edits"][0]["new_text"] == "<p data-ref='hash:opaquevalue9'>Version 2 [2]</p>"

    # Display card surfaces targeted edits mode cleanly.
    cards = proposal_display_actions(report.properties.proposal)
    assert cards[0]["type"] == "update_artifact"
    assert any(
        entry.get("value") == "Targeted HTML edits (1 edit)"
        for entry in cards[0]["details"]
    )

    # Execute in place: preserves key/hash/owner and updates blob content.
    original_key = artifact.key
    original_hash = artifact.hash
    result = report_runner.run_report(report, actor)
    assert result["status"] == "complete"
    assert result["actions"][0]["entity"]["id"] == artifact.urlsafe_key
    assert artifact.key == original_key
    assert artifact.hash == original_hash
    assert stored[artifact.file.path].decode("utf-8") == (
        "<h1>Sandwich Timeline</h1>"
        "<p data-ref='hash:opaquevalue9'>Version 2 [2]</p>"
        "<script>void 0</script>"
    )

    # Publishing the artifact triggers both submission-time and live safety pauses.
    artifact.db["public"] = True
    artifact.db["public_id"] = "pubart99"
    artifact.db["public_settings"] = {"slug": "sandwiches"}
    assert live_public_artifact_update_reason(report.proposal) is not None

    public_report = external_api.create_plan(actor, instructions="Update published artifact.")
    full_replace_proposal = {
        "summary": "Replace published timeline HTML.",
        "confidence": 1,
        "actions": [
            {
                "id": "replace-pub",
                "type": "update_artifact",
                "data": {
                    "file": f"hash:{artifact.hash}",
                    "name": "Sandwich Timeline 2026",
                    "artifact_html": "<h1>2026</h1><script>void 0</script>",
                },
            }
        ],
    }
    external_api.submit_plan(
        public_report,
        actor,
        full_replace_proposal,
        contract_version=external_api.CONTRACT_VERSION,
        file_usage=[],
    )
    assert auto_execute.review_required_reason(public_report.proposal) is not None
    assert auto_execute.plan_requires_review(public_report, enforce_safety_pause=True) is not None
    assert auto_execute.plan_requires_review(public_report, enforce_safety_pause=False) is None

    pub_cards = proposal_display_actions(public_report.properties.proposal)
    assert pub_cards[0]["display_label"] == "Update Interactive Artifact: Sandwich Timeline 2026"
    assert any(
        "Published public artifact" in str(entry.get("value") or "")
        for entry in pub_cards[0]["details"]
    )

    pub_result = report_runner.run_report(public_report, actor)
    assert pub_result["status"] == "complete"
    assert pub_result["actions"][0]["updated_in_place"] is True
    assert pub_result["actions"][0]["is_public"] is True
    assert artifact.key == original_key
    assert artifact.hash == original_hash
    assert artifact.is_public is True
    assert artifact.public_id == "pubart99"
    assert artifact.db["public_settings"]["slug"] == "sandwiches"
    assert artifact.name == "Sandwich Timeline 2026"
    assert stored[artifact.file.path] == b"<h1>2026</h1><script>void 0</script>"


def test_update_artifact_edits_never_resolve_cached_hash_tokens(monkeypatch):
    from lagniappe.core.tools.ai import references as ai_references

    cached = {
        "artif1234567": {"id": "ahRzfmFydGlmYWN0LWtleQ", "kind": "file", "name": "Board"},
        "secret123456": {"id": "ahRzfnNlY3JldC1rZXk", "kind": "page", "name": "Private"},
    }
    monkeypatch.setattr(
        ai_references.cache,
        "get_details_by_hash",
        lambda hashes: {h: cached[h] for h in hashes if h in cached},
    )

    prefixed_secret = "hash:ahRzfnNlY3JldC1rZXl1234567890abcdef"
    proposal = {
        "summary": "Update board while referencing hash:secret123456 in summary.",
        "actions": [
            {
                "id": "edit-1",
                "type": "update_artifact",
                "data": {
                    "file": "hash:artif1234567",
                    "edits": [
                        {
                            "old_text": "const ref = 'hash:secret123456';",
                            "new_text": f"const ref = 'hash:secret123456'; // {prefixed_secret}",
                        }
                    ],
                },
            }
        ],
    }

    # Collection must skip edits even when they contain valid hash tokens.
    edits_only_proposal = {
        "summary": "Update board.",
        "actions": proposal["actions"],
    }
    assert ai_references._collect_hash_references(edits_only_proposal) == ["artif1234567"]

    # Replacement must resolve data.file and summary without touching data.edits,
    # even when the same hash token is in the active replacement table.
    normalized = ai_references.normalize_hash_references(proposal)
    assert normalized["summary"] == "Update board while referencing ahRzfnNlY3JldC1rZXk in summary."
    edit_action = normalized["actions"][0]["data"]
    assert edit_action["file"] == "ahRzfmFydGlmYWN0LWtleQ"
    assert edit_action["edits"] == [
        {
            "old_text": "const ref = 'hash:secret123456';",
            "new_text": f"const ref = 'hash:secret123456'; // {prefixed_secret}",
        }
    ]


def test_update_artifact_display_label_preserves_data_name_and_strips_stale_review_meta(
    monkeypatch: pytest.MonkeyPatch,
):
    from lagniappe.core.tools.ai.reporting.artifact_updates import (
        prepare_artifact_update_actions,
    )

    _patch_fake_keys(monkeypatch)
    actor = _test_user("artifact-display")
    page = TestEntities.get("PAGE", {"name": "History", "hash": "historypage1"})
    artifact, _stored = _make_artifact_file(
        monkeypatch,
        page=page,
        html="<h1>Old</h1><script>void 0</script>",
    )

    proposal = {
        "summary": "Rename artifact and strip stale metadata.",
        "confidence": 1.0,
        "actions": [
            {
                "id": "replace-1",
                "type": "update_artifact",
                "data": {
                    "file": artifact.urlsafe_key,
                    "name": "Sandwich Timeline 2026",
                    "artifact_html": "<h1>New</h1><script>void 0</script>",
                },
            },
            {
                "id": "skipped-artifact",
                "type": "update_artifact",
                "skip": True,
                "_artifact_update": {"is_public": True},
                "data": {"file": artifact.urlsafe_key, "artifact_html": "<p>ignored</p>"},
            },
            {
                "id": "other-action",
                "type": "needs_review",
                "_artifact_update": {"is_public": True},
                "data": {"note": "Check", "questions": ["Confirm?"]},
            },
        ],
    }

    prepare_artifact_update_actions(
        proposal,
        actor,
        loaded_by_id={artifact.urlsafe_key: artifact},
    )
    assert "_artifact_update" not in proposal["actions"][1]
    assert "_artifact_update" not in proposal["actions"][2]
    assert proposal["actions"][0]["_artifact_update"]["is_public"] is False

    report = TestEntities.get(
        "REPORT",
        {
            "name": "Display test",
            "hash": "displaytest1",
            "parent": actor,
            "user": actor,
            "proposal": proposal,
        },
    )
    monkeypatch.setattr(
        Entities,
        "fetch",
        lambda *ids, request=None: [artifact] if artifact.urlsafe_key in ids else [],
    )
    cards = proposal_display_actions(report.properties.proposal)
    replace_card = next(card for card in cards if card.get("id") == "replace-1")
    assert replace_card["display_label"] == "Update Interactive Artifact: Sandwich Timeline 2026"
