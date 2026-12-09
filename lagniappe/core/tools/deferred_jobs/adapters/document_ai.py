"""Deferred-job adapter for editor AI text and image generation."""

from __future__ import annotations

from contextlib import suppress
from html import escape
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping
    from lagniappe.core.definitions import DeferredJobSpec
    from lagniappe.core.entities import types as models
    from lagniappe.core.entities.deferred_job import DeferredJob
    from lagniappe.core.entities.deferred_job_lock import DeferredJobLock
    from lagniappe.core.entities.entity import Entity
    from lagniappe.core.entities.user import User
    from lagniappe.core.tools.deferred_jobs.context import DeferredJobContext

from lagniappe.core import exceptions
from lagniappe.core.definitions import (
    AI,
    Action,
    DeferredJobInspection,
    DeferredJobPhase,
    DeferredJobType,
    Fetch,
    FetchReason,
    MutationIntent,
)
from lagniappe.core.entities import Entities
from lagniappe.core.properties.form_special import HTML
from lagniappe.core.tools.ai import images as ai_images
from lagniappe.core.tools.ai import references as ai_references
from lagniappe.core.tools.ai import text as ai_text
from lagniappe.core.tools.ai.core import GeneratedImage
from lagniappe.core.tools.ai.page_document import (
    document_edit_projection,
    owned_document_image_sources,
    owned_document_images,
)
from lagniappe.core.tools.cache.documents import (
    current_document_state,
    document_write_lock,
)
from lagniappe.core.tools.database import assets as storage_assets
from lagniappe.core.tools.database import deferred_jobs as database_deferred_jobs
from lagniappe.core.tools.document_crdt import (
    append_fragment,
    load_document,
    merge_documents,
    replace_fragment,
    report_receipts,
)
from lagniappe.core.tools.document_updates import (
    document_seed,
    save_checkpoint,
)
from lagniappe.core.tools.files.html import sanitize_form_content_html

from .base import DeferredJobAdapter
from ..context import required_input
from ..locks import (
    DOCUMENT_AI_LOCK_SCOPE,
    deferred_job_lock_key,
)

DEFAULT_IMAGE_STYLE = (
    "width: 100%; display: block; float: none; margin-left: auto; margin-right: auto"
)
TEMP_IMAGE_PREFIX = "tmp/document_ai"


def _image_html(url: str) -> str:
    return f'<img src="{escape(url, quote=True)}" style="{DEFAULT_IMAGE_STYLE}">'


def _merged_collaborative_ydoc(entity: models.Page | models.Project) -> str | None:
    """Merge durable ydoc with any uncheckpointed Redis deltas before editing."""
    document = entity.properties.document
    seed = document_seed(entity)
    state = current_document_state(document.sync_id, seed=seed, reconcile=False)
    snapshots = [
        snapshot
        for snapshot in (
            seed.get("ydoc"),
            state.get("ydoc"),
            *(item["update"] for item in state.get("updates", [])),
        )
        if snapshot
    ]
    if not snapshots:
        return None
    return merge_documents(*snapshots)


class DocumentAIAdapter(DeferredJobAdapter):
    job_type = DeferredJobType.DOCUMENT_AI
    required_ai_access = AI.CREATE
    queued_message = "Generating document content..."
    retry_message = "AI is temporarily busy; retrying shortly..."
    success_message = "Document AI update is ready."
    failure_prefix = "Document AI failed."
    max_lifetime_seconds = 4 * 60
    cancellable_provider = True

    def start_lock(
        self, spec: DeferredJobSpec, job: DeferredJob
    ) -> DeferredJobLock | None:
        target = spec.inputs.get("target")
        if target is None:
            return None
        key = deferred_job_lock_key(target, scope=DOCUMENT_AI_LOCK_SCOPE)
        if key is None:
            raise exceptions.ValidationError("Document AI target is invalid.")
        return Entities.DEFERRED_JOB_LOCK.create(
            {
                "key": key,
                "scope": DOCUMENT_AI_LOCK_SCOPE,
                "target": target.urlsafe_key,
                "operation": job.urlsafe_key,
                "idempotency_key": job.idempotency_key,
            }
        )

    def can_view_status(self, job: DeferredJob, actor: User) -> bool:
        try:
            target = (job.inputs or {}).get("target")
            if not isinstance(target, dict):
                return False
            entity = Entities.fetch_one(
                target.get("id"),
                request=Fetch.nested(
                    because=FetchReason.PERMISSION_REQUIREMENTS_MATERIALIZATION
                ),
            )
        except (AttributeError, exceptions.ValidationError):
            return False
        return bool(
            isinstance(
                entity,
                (Entities.PAGE, Entities.PROJECT, Entities.FORM, Entities.TASK),
            )
            and entity.allowed(Action.EDIT, user=actor)
        )

    def authorize(self, context: DeferredJobContext) -> None:
        super().authorize(context)
        target = context.input("target")
        if not isinstance(context.actor, Entities.USER):
            raise exceptions.ValidationError("Document AI actor is missing.")
        if not isinstance(
            target,
            (Entities.PAGE, Entities.PROJECT, Entities.FORM, Entities.TASK),
        ):
            raise exceptions.ValidationError("Document AI target is unavailable.")
        if not target.allowed(Action.EDIT, user=context.actor):
            raise exceptions.ValidationError(
                "Document is unavailable or no longer editable."
            )

    def checkpoint_ready(self, context: DeferredJobContext) -> bool:
        if not super().checkpoint_ready(context):
            return False
        kind = context.parameters.get("kind") or "text"
        if kind == "image":
            return isinstance(context.checkpoint.get("image_path"), str)
        return isinstance(context.checkpoint.get("markup"), str)

    def prepare(self, context: DeferredJobContext) -> Mapping[str, object]:
        target = required_input(context, "target")
        actor = context.actor
        kind = str(context.parameters.get("kind") or "text")
        field = context.parameters.get("field")
        field_id = str(field) if isinstance(field, str) and field else None
        user_prompt = str(context.parameters.get("prompt") or "").strip()

        context.set_phase(DeferredJobPhase.GENERATING)

        if kind == "image":
            content = str(context.parameters.get("existing_content") or "").strip()
            if isinstance(target, Entities.PAGE):
                page_details: dict[str, object] = target.to_ai(user=actor)
            elif isinstance(target, Entities.PROJECT):
                page_details = target.to_ai(user=actor)
            else:
                page_details = {"document": content}
                if isinstance(target, Entities.FORM):
                    page_details["form_name"] = getattr(target, "name", "")
                    if getattr(target, "description", None):
                        page_details["form_description"] = target.description
            prompt = ai_images.page_image_generation_prompt(
                user_prompt=user_prompt,
                page_details=page_details,
            )
            image_file = ai_images.generate_ai_image(prompt)
            content_type = getattr(image_file, "content_type", None) or "image/png"
            image_path = f"{TEMP_IMAGE_PREFIX}/{context.job.urlsafe_key}"
            storage_assets.save_file(image_file, image_path, content_type, "private")
            return {
                "kind": "image",
                "image_path": image_path,
                "content_type": content_type,
                "field": field_id,
            }

        raw_mode = str(context.parameters.get("mode") or "append")
        mode: Literal["append", "replace"] = (
            "replace" if raw_mode == "replace" or isinstance(target, Entities.FORM) else "append"
        )
        raw_existing = context.parameters.get("existing_content")
        existing_html = str(raw_existing) if isinstance(raw_existing, str) else None
        owned_images: dict[str, str] = {}
        original_html: str | None = None
        context_existing = existing_html
        if isinstance(target, (Entities.PAGE, Entities.PROJECT)):
            owned_images = owned_document_images(target)
            original_html = (
                existing_html
                if existing_html and existing_html.strip()
                else (
                    getattr(target.properties.document, "source_html", None)
                    or target.properties.document.html
                    or ""
                )
            )
            if original_html:
                projection = document_edit_projection(
                    original_html,
                    has_snapshot=bool(target.get_asset("snapshot")),
                    owned_images=owned_images,
                )
                projected_markdown = projection.get("page_document_markdown")
                context_existing = (
                    str(projected_markdown) if projected_markdown else None
                )
            else:
                context_existing = None
        elif isinstance(target, Entities.FORM) and field_id:
            owned_images = owned_document_images(target, field_id=field_id)
            original_html = existing_html or ""
            if original_html and owned_images:
                projection = document_edit_projection(
                    original_html,
                    has_snapshot=False,
                    owned_images=owned_images,
                )
                projected_markdown = projection.get("page_document_markdown")
                if projected_markdown:
                    context_existing = str(projected_markdown)

        context_data = ai_text.document_generation_context(
            target,
            user=actor,
            field=field_id,
            existing_content=context_existing,
        )
        selected_text = context.parameters.get("selected_text")
        if isinstance(selected_text, str) and selected_text.strip():
            context_data["selected_text"] = selected_text.strip()

        prompt = ai_text.text_generation_prompt(user_prompt, context_data, mode=mode)
        markdown = ai_text.generate_ai_text(prompt)
        image_sources = owned_document_image_sources(owned_images)
        rendered = ai_references.render_ai_markdown(
            markdown,
            image_sources=image_sources,
            original_html=original_html if mode == "replace" else None,
            caption_from_title=True,
        )
        if isinstance(target, Entities.FORM) and field_id:
            rendered = sanitize_form_content_html(rendered, target, field_id)
        return {
            "kind": "text",
            "mode": mode,
            "markup": rendered,
            "field": field_id,
        }

    def inspect(self, context: DeferredJobContext) -> DeferredJobInspection:
        target = context.input("target")
        field = context.parameters.get("field")
        if isinstance(target, (Entities.PAGE, Entities.PROJECT)) and not field:
            receipt = report_receipts(
                load_document(target.properties.document.ydoc)
            ).get(context.job.idempotency_key)
            if receipt:
                return DeferredJobInspection.APPLIED
        return DeferredJobInspection.NOT_APPLIED

    def apply(self, context: DeferredJobContext) -> Mapping[str, object]:
        target = required_input(context, "target")
        kind = str(context.checkpoint.get("kind") or context.parameters.get("kind") or "text")
        field = context.checkpoint.get("field") or context.parameters.get("field")
        field_id = str(field) if isinstance(field, str) and field else None
        operation_id = context.job.idempotency_key

        if kind == "image":
            return self._apply_image(context, target, field_id, operation_id)
        return self._apply_text(context, target, field_id, operation_id)

    def _apply_text(
        self,
        context: DeferredJobContext,
        target: Entity,
        field_id: str | None,
        operation_id: str,
    ) -> Mapping[str, object]:
        markup = str(context.checkpoint.get("markup") or "")
        mode = str(context.checkpoint.get("mode") or "append")

        if isinstance(target, Entities.FORM):
            # Form Builder owns the live draft until Save; return sanitized HTML
            # via the authenticated result route without clobbering Builder state.
            return {
                "kind": "text",
                "mode": "replace",
                "field": field_id,
                "markup": markup,
                "applied": False,
            }

        if not isinstance(target, (Entities.PAGE, Entities.PROJECT)):
            raise exceptions.ValidationError("Document target cannot accept generated text.")

        with document_write_lock(target.properties.document.sync_id):
            fresh = Entities.fetch_one(target.key, request=Fetch.direct())
            if not isinstance(fresh, (Entities.PAGE, Entities.PROJECT)):
                raise exceptions.ValidationError("Document is unavailable.")
            document = fresh.properties.document
            existing_ydoc = _merged_collaborative_ydoc(fresh)
            receipt = report_receipts(load_document(existing_ydoc)).get(operation_id)
            if receipt:
                return {"kind": "text", "mode": mode, "applied": True}

            replacing = mode == "replace"
            if replacing:
                history = (
                    Entities.DOCUMENT_HISTORY.create(fresh)
                    if fresh.get_asset("document")
                    else Entities.DOCUMENT_HISTORY.create(
                        fresh,
                        name="Before AI edit",
                        html="",
                        allow_empty=True,
                    )
                )
                if history is None or history.get_asset("document") is None:
                    raise exceptions.ValidationError(
                        "Could not preserve the previous document version; edit stopped."
                    )
                history.name = "Before AI edit"
                fresh.add_mutation_intents(
                    MutationIntent.standard(history, reason="document-ai-version")
                )
                html = markup
                snapshot, _ = replace_fragment(
                    existing_ydoc,
                    html,
                    operation_id,
                    previous_version=history.urlsafe_key,
                    name="Before AI edit",
                )
            else:
                html = (document.html or "") + markup
                snapshot, _ = append_fragment(
                    existing_ydoc,
                    markup,
                    operation_id,
                    html_after=html,
                )
            assert snapshot is not None
            save_checkpoint(
                fresh,
                html=html,
                ydoc=snapshot,
                advance_parent=True,
                publish=True,
            )
            return {"kind": "text", "mode": mode, "applied": True}

    def _apply_image(
        self,
        context: DeferredJobContext,
        target: Entity,
        field_id: str | None,
        operation_id: str,
    ) -> Mapping[str, object]:
        image_path = context.checkpoint.get("image_path")
        if not isinstance(image_path, str) or not image_path:
            raise exceptions.ValidationError("Generated image payload is missing.")
        raw_bytes = storage_assets.download_file(image_path, "private")
        if not raw_bytes:
            raise exceptions.ValidationError("Generated image payload could not be loaded.")
        content_type = str(context.checkpoint.get("content_type") or "image/png")
        image_file = GeneratedImage(raw_bytes)
        image_file.content_type = content_type
        visibility = str(context.parameters.get("visibility") or "private")

        if field_id and isinstance(target, Entities.FORM):
            fresh = Entities.fetch_one(target.key, request=Fetch.direct())
            if not isinstance(fresh, Entities.FORM):
                raise exceptions.ValidationError("Form is unavailable.")
            url = fresh.add_html_field_image(field_id, image_file, visibility)
            if not url:
                raise exceptions.ValidationError("Unable to store generated image.")
            Entities.save_root(fresh, property_mask=("assets",))
            return {
                "kind": "image",
                "field": field_id,
                "src": url,
                "applied": False,
            }

        if field_id and isinstance(target, (Entities.PAGE, Entities.TASK)):
            fresh = Entities.fetch_one(target.key, request=Fetch.direct())
            if not isinstance(fresh, (Entities.PAGE, Entities.TASK)):
                raise exceptions.ValidationError("Target is unavailable.")
            image_field = fresh.properties.submission.fields.get(field_id)
            if not isinstance(image_field, HTML):
                raise exceptions.ValidationError("Field is unavailable.")
            url = image_field.add_image(image_file, visibility)
            if not url:
                raise exceptions.ValidationError("Unable to store generated image.")
            Entities.save_root(fresh, property_mask=("assets",))
            return {
                "kind": "image",
                "field": field_id,
                "src": url,
                "applied": False,
            }

        if not isinstance(target, (Entities.PAGE, Entities.PROJECT)):
            raise exceptions.ValidationError("field is required")

        with document_write_lock(target.properties.document.sync_id):
            fresh = Entities.fetch_one(target.key, request=Fetch.direct())
            if not isinstance(fresh, (Entities.PAGE, Entities.PROJECT)):
                raise exceptions.ValidationError("Document is unavailable.")
            document = fresh.properties.document
            existing_ydoc = _merged_collaborative_ydoc(fresh)
            receipt = report_receipts(load_document(existing_ydoc)).get(operation_id)
            if receipt:
                return {"kind": "image", "applied": True}

            url = document.add_image(image_file, visibility)
            if not url:
                raise exceptions.ValidationError("Unable to store generated image.")
            fragment = _image_html(url)
            html = (document.html or "") + fragment
            snapshot, _ = append_fragment(
                existing_ydoc,
                fragment,
                operation_id,
                html_after=html,
            )
            assert snapshot is not None
            save_checkpoint(
                fresh,
                html=html,
                ydoc=snapshot,
                advance_parent=True,
                publish=True,
            )
            return {"kind": "image", "src": url, "applied": True}

    def cleanup(self, context: DeferredJobContext, *, terminal: bool) -> None:
        if not terminal:
            return
        target = context.input("target")
        target_reference = (getattr(context.job, "inputs", None) or {}).get("target", {})
        if not isinstance(target_reference, dict):
            target_reference = {}
        target_key = getattr(target, "urlsafe_key", None) or target_reference.get("id")
        operation = getattr(context.job, "urlsafe_key", None)
        if target_key and operation:
            lock_key = deferred_job_lock_key(target_key, scope=DOCUMENT_AI_LOCK_SCOPE)
            database_deferred_jobs.release_deferred_job_lock(lock_key, operation)
        image_path = (context.checkpoint or {}).get("image_path")
        if isinstance(image_path, str) and image_path.startswith(f"{TEMP_IMAGE_PREFIX}/"):
            with suppress(Exception):
                storage_assets.delete_file(image_path, "private")

    def notification_target(self, context: DeferredJobContext) -> Entity | None:
        target = context.input("target")
        return target if isinstance(target, (Entities.PAGE, Entities.PROJECT, Entities.FORM, Entities.TASK)) else None

    def terminal_message(
        self,
        context: DeferredJobContext,
        *,
        succeeded: bool,
        error: BaseException | str | None = None,
    ) -> str:
        kind = str(context.parameters.get("kind") or "text")
        noun = "image" if kind == "image" else "text"
        if getattr(context.job, "status", None) in {"cancelled", "superseded"}:
            return f"AI {noun} generation cancelled."
        if succeeded:
            return f"AI {noun} added to document."
        return f"AI {noun} generation failed. {str(error or '').strip()}".strip()
