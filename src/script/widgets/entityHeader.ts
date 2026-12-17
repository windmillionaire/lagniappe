import { STYLES } from "../generated/styles.mjs";
import { request } from "../shared/index.ts";
import type Core from "../views/base/core.ts";

export type EntityHeaderView = Pick<Core, "elt" | "key" | "successfulResponse">;

export interface EntityHeaderMetadataUpdates {
	name?: string;
	description?: string;
	fingerprint?: string;
}

interface EntityDescriptionPatchResponse {
	description?: string;
	fingerprint?: string;
}

export interface InlineEditorActionsOptions {
	hasValue: boolean;
	removeRole: string;
	cancelRole: string;
	saveKind: string;
	onRemove: () => void;
	onCancel: () => void;
}

export interface EntityDescriptionEditOptions {
	kind: string;
	routePrefix: string;
	placeholder: string;
	ariaLabel: string;
}

export function syncEntityHeaderMetadata(
	view: EntityHeaderView,
	updates: EntityHeaderMetadataUpdates,
) {
	if (updates.fingerprint) {
		view.elt.dataset.fingerprint = updates.fingerprint;
	}

	if (updates.name !== undefined) {
		const titleSpan = view.elt.querySelector<HTMLElement>(
			"[data-nav='view'] [data-role='title']",
		);
		if (titleSpan) titleSpan.textContent = updates.name;
		document.title = updates.name;
	}

	if (updates.description !== undefined) {
		const descEl = view.elt.querySelector<HTMLElement>(
			"[data-role='description']",
		);
		if (descEl) {
			descEl.dataset.description = updates.description;
		}
		const actionLabel = view.elt.querySelector<HTMLElement>(
			"[data-role='description-action-label']",
		);
		if (actionLabel) {
			actionLabel.textContent = updates.description
				? "Edit description"
				: "Add description";
		}
	}
}

export function buildInlineEditorActions({
	hasValue,
	removeRole,
	cancelRole,
	saveKind,
	onRemove,
	onCancel,
}: InlineEditorActionsOptions) {
	const actions = document.createElement("div");
	actions.className = STYLES.page.description.actions;

	if (hasValue) {
		const removeBtn = document.createElement("button");
		removeBtn.type = "button";
		removeBtn.dataset.role = removeRole;
		removeBtn.dataset.kind = "delete";
		removeBtn.className = STYLES.page.description.remove;
		removeBtn.textContent = "Remove";
		removeBtn.addEventListener("click", onRemove);
		actions.appendChild(removeBtn);
	}

	const buttonGroup = document.createElement("div");
	buttonGroup.className = STYLES.page.description.buttons;

	const cancelBtn = document.createElement("button");
	cancelBtn.type = "button";
	cancelBtn.dataset.role = cancelRole;
	cancelBtn.className = STYLES.page.description.cancel;
	cancelBtn.textContent = "Cancel";
	cancelBtn.addEventListener("click", onCancel);
	buttonGroup.appendChild(cancelBtn);

	const saveBtn = document.createElement("button");
	saveBtn.type = "submit";
	saveBtn.dataset.kind = saveKind;
	saveBtn.className = STYLES.page.description.save;
	saveBtn.textContent = "Save";
	buttonGroup.appendChild(saveBtn);

	actions.appendChild(buttonGroup);
	return actions;
}

export function startEntityDescriptionEdit(
	view: EntityHeaderView,
	{ kind, routePrefix, placeholder, ariaLabel }: EntityDescriptionEditOptions,
) {
	if (view.elt.dataset.canEdit !== "true" || !view.key) return;
	const descEl = view.elt.querySelector<HTMLElement>(
		"[data-role='description']",
	);
	if (!descEl) return;
	const existing = view.elt.querySelector<HTMLElement>(
		"[data-role='description-editor']",
	);
	if (existing) {
		existing.querySelector<HTMLTextAreaElement>("textarea")?.focus();
		return;
	}

	const original = descEl.dataset.description || "";
	descEl.hidden = true;

	const form = document.createElement("form");
	form.dataset.role = "description-editor";
	form.dataset.kind = kind;
	form.className = STYLES.page.description.editor;

	const textarea = document.createElement("textarea");
	textarea.name = "description";
	textarea.rows = 2;
	textarea.value = original;
	textarea.placeholder = placeholder;
	textarea.setAttribute("aria-label", ariaLabel);
	textarea.className = STYLES.page.description.input;
	form.appendChild(textarea);

	const errorEl = document.createElement("p");
	errorEl.dataset.role = "description-error";
	errorEl.setAttribute("role", "alert");
	errorEl.className = "hidden text-sm font-medium text-delete-default";
	form.appendChild(errorEl);

	let busy = false;
	const close = () => {
		form.remove();
	};
	const setBusy = (next: boolean) => {
		busy = next;
		textarea.disabled = next;
		form.querySelectorAll("button").forEach((btn) => {
			btn.disabled = next;
		});
	};
	const showError = (message: string | null) => {
		errorEl.textContent = message || "";
		errorEl.classList.toggle("hidden", !message);
	};

	const save = async (nextValue: string) => {
		if (busy) return;
		const trimmed = nextValue.trim();
		if (trimmed === original) {
			close();
			return;
		}
		showError(null);
		setBusy(true);
		const response = await request.patch<EntityDescriptionPatchResponse>(
			`${routePrefix}/${view.key}/patch`,
			{
				schema_id: "description",
				value: trimmed,
			},
		);
		if (response?.ok && view.successfulResponse(response)) {
			syncEntityHeaderMetadata(view, {
				description: response?.description ?? trimmed,
				fingerprint: response?.fingerprint,
			});
			close();
			return;
		}
		setBusy(false);
		showError(
			response?.error || "Could not save description. Please try again.",
		);
		textarea.focus({ preventScroll: true });
	};

	form.appendChild(
		buildInlineEditorActions({
			hasValue: Boolean(original),
			removeRole: "description-remove",
			cancelRole: "description-cancel",
			saveKind: kind,
			onRemove: () => {
				void save("");
			},
			onCancel: close,
		}),
	);
	descEl.after(form);
	textarea.focus({ preventScroll: true });
	textarea.setSelectionRange(textarea.value.length, textarea.value.length);

	form.addEventListener("submit", (e) => {
		e.preventDefault();
		void save(textarea.value);
	});
	textarea.addEventListener("keydown", (e) => {
		if (e.key === "Escape") {
			e.preventDefault();
			close();
		} else if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
			e.preventDefault();
			void save(textarea.value);
		}
	});
}
