import type { FacetsBox } from "../elements/combobox/facets.ts";
import { STYLES } from "../generated/styles.mjs";
import { request } from "../shared/index.ts";
import type EntityIndex from "../views/base/index.ts";
import {
	buildInlineEditorActions,
	startEntityDescriptionEdit,
	syncEntityHeaderMetadata,
} from "./entityHeader.ts";
import { startInlineRename } from "./inlineRename.ts";

interface PreloadedForm {
	id?: string;
	name?: string;
	hash?: string;
	kind?: string;
}

interface CategoryPatchResponse {
	name?: string;
	description?: string;
	form?: PreloadedForm | null;
	fingerprint?: string;
}

export function startCategoryRename(view: EntityIndex) {
	if (view.elt.dataset.canEdit !== "true" || !view.key) return;
	const key = view.key;
	startInlineRename({
		anchor: view.elt.querySelector<HTMLElement>(
			"[data-nav='view'] [data-menu-anchor]",
		),
		ariaLabel: "Category name",
		onSave: async (nextName, { showError }) => {
			const response = await request.patch<CategoryPatchResponse>(
				`/categories/${key}/patch`,
				{
					schema_id: "name",
					value: nextName,
				},
			);
			if (response?.ok && view.successfulResponse(response)) {
				syncEntityHeaderMetadata(view, {
					name: response?.name || nextName,
					fingerprint: response?.fingerprint,
				});
				return "restore";
			}
			showError(
				response?.error || "Could not rename category. Please try again.",
			);
			return "keep-open";
		},
	});
}

export function startCategoryDescriptionEdit(view: EntityIndex) {
	startEntityDescriptionEdit(view, {
		kind: "category",
		routePrefix: "/categories",
		placeholder: "Describe this category...",
		ariaLabel: "Category description",
	});
}

export function startCategoryDefaultFormEdit(view: EntityIndex) {
	if (
		view.elt.dataset.canEdit !== "true" ||
		view.elt.dataset.canViewForms !== "true" ||
		!view.key
	) {
		return;
	}
	const displayEl = view.elt.querySelector<HTMLElement>(
		"[data-role='default-form']",
	);
	if (!displayEl) return;
	const existing = view.elt.querySelector<HTMLElement>(
		"[data-role='default-form-editor']",
	);
	if (existing) {
		existing.querySelector<HTMLInputElement>("input[type='text']")?.focus();
		return;
	}

	let preloaded: PreloadedForm | null = null;
	if (displayEl.dataset.preload) {
		try {
			preloaded = JSON.parse(displayEl.dataset.preload) as PreloadedForm;
		} catch {
			preloaded = null;
		}
	}
	const originalId = preloaded?.id || "";
	displayEl.hidden = true;

	const form = document.createElement("form");
	form.dataset.role = "default-form-editor";
	form.dataset.kind = "form";
	form.className = STYLES.category.defaultForm.editor;

	const label = document.createElement("span");
	label.className = STYLES.category.defaultForm.label;
	label.textContent = "Default form";
	form.appendChild(label);

	const selectWrap = document.createElement("div");
	selectWrap.className = "grid grid-cols-1";
	selectWrap.dataset.type = "select";
	selectWrap.setAttribute("lp-select", "");

	const input = document.createElement("input");
	input.type = "text";
	input.name = "form";
	input.dataset.index = "form";
	input.dataset.kind = "form";
	input.dataset.multiple = "false";
	input.dataset.creatable = "true";
	input.dataset.formType = "page";
	input.dataset.placeholder = "Select a default page form...";
	input.setAttribute("aria-label", "Default page form");
	input.className = STYLES.select.default;
	if (preloaded?.id) {
		input.dataset.preload = JSON.stringify(preloaded);
	}
	selectWrap.appendChild(input);
	form.appendChild(selectWrap);

	const errorEl = document.createElement("p");
	errorEl.dataset.role = "default-form-error";
	errorEl.setAttribute("role", "alert");
	errorEl.className = "hidden text-sm font-medium text-delete-default";
	form.appendChild(errorEl);

	let combobox: FacetsBox | null = null;
	let closed = false;
	let busy = false;
	const close = () => {
		closed = true;
		combobox?.destroy();
		form.remove();
	};
	const setBusy = (next: boolean) => {
		busy = next;
		form
			.querySelectorAll<HTMLButtonElement | HTMLInputElement>("button, input")
			.forEach((el) => {
				el.disabled = next;
			});
	};
	const showError = (message: string | null) => {
		errorEl.textContent = message || "";
		errorEl.classList.toggle("hidden", !message);
	};

	const save = async (nextFormId: string) => {
		if (busy) return;
		if (nextFormId === originalId) {
			close();
			return;
		}
		showError(null);
		setBusy(true);
		const response = await request.patch<CategoryPatchResponse>(
			`/categories/${view.key}/patch`,
			{
				schema_id: "form",
				value: nextFormId || null,
			},
		);
		if (response?.ok && view.successfulResponse(response)) {
			close();
			// Reload so table columns, CreatePage default form, and filter fields stay in sync.
			window.location.reload();
			return;
		}
		setBusy(false);
		showError(
			response?.error || "Could not update default form. Please try again.",
		);
	};

	form.appendChild(
		buildInlineEditorActions({
			hasValue: Boolean(originalId),
			removeRole: "default-form-remove",
			cancelRole: "default-form-cancel",
			saveKind: "form",
			onRemove: () => {
				void save("");
			},
			onCancel: close,
		}),
	);
	displayEl.after(form);

	void import("../elements/combobox/facets.ts")
		.then(({ FacetsBox: FacetsBoxCtor }) => {
			if (closed || !form.isConnected) return;
			combobox = new FacetsBoxCtor(selectWrap);
			combobox.init();
			input.focus({ preventScroll: true });
		})
		.catch(() => {
			if (closed || !form.isConnected) return;
			showError("You are offline. Reconnect to change the default form.");
		});

	form.addEventListener("submit", (e) => {
		e.preventDefault();
		if (!combobox) {
			showError("You are offline. Reconnect to change the default form.");
			return;
		}
		const selectedValue = Array.from(combobox.values ?? [])[0] || "";
		void save(selectedValue);
	});
	form.addEventListener("keydown", (e) => {
		if (e.key === "Escape") {
			e.preventDefault();
			close();
		}
	});
}
