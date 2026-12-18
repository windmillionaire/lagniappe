import type { FacetControl } from "../elements/sectionToggle.ts";
import { STYLES } from "../generated/styles.mjs";
import { createIcon } from "../shared/icons.ts";
import { request } from "../shared/index.ts";
import type EntityIndex from "../views/base/index.ts";
import {
	startEntityDescriptionEdit,
	syncEntityHeaderMetadata,
} from "./entityHeader.ts";
import { startInlineRename } from "./inlineRename.ts";

interface PreloadedForm {
	id?: string;
	name?: string;
	hash?: string;
	kind?: string;
	[key: string]: unknown;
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
		existing.querySelector<HTMLInputElement>("input")?.focus();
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

	const container = document.createElement("div");
	container.dataset.role = "default-form-editor";
	container.dataset.kind = "form";
	container.className = STYLES.category.defaultForm.editor;

	const heading = document.createElement("h3");
	heading.className = STYLES.select.heading;
	heading.appendChild(createIcon("form", STYLES.icon.default));
	const headingText = document.createElement("span");
	headingText.textContent = "Default Form";
	heading.appendChild(headingText);
	container.appendChild(heading);

	const selectBtn = document.createElement("button");
	selectBtn.type = "button";
	selectBtn.setAttribute("lp-select", "");
	selectBtn.dataset.action = "select-form";
	selectBtn.dataset.placeholder = "Select a default page form...";
	selectBtn.dataset.index = "form";
	selectBtn.dataset.creatable = "true";
	selectBtn.dataset.formType = "page";
	selectBtn.dataset.title = "Default Form";
	selectBtn.dataset.kind = "form";
	selectBtn.className = STYLES.select.button;
	if (preloaded?.id) {
		selectBtn.dataset.preload = JSON.stringify(preloaded);
	}
	container.appendChild(selectBtn);

	const footer = document.createElement("div");
	footer.className = "flex items-center justify-between gap-2";

	const statusEl = document.createElement("span");
	statusEl.dataset.role = "default-form-status";
	statusEl.className = "text-xs font-medium text-base-medium";
	statusEl.setAttribute("aria-live", "polite");

	const closeBtn = document.createElement("button");
	closeBtn.type = "button";
	closeBtn.dataset.role = "default-form-cancel";
	closeBtn.className =
		"ml-auto cursor-pointer text-xs font-medium text-base-medium hover:text-base-dark";
	closeBtn.textContent = "Done";

	footer.append(statusEl, closeBtn);
	container.appendChild(footer);

	const errorEl = document.createElement("p");
	errorEl.dataset.role = "default-form-error";
	errorEl.setAttribute("role", "alert");
	errorEl.className = "hidden text-sm font-medium text-delete-default";
	container.appendChild(errorEl);

	let control: FacetControl | null = null;
	let closed = false;
	let busy = false;
	const close = () => {
		closed = true;
		control?.destroy();
		control = null;
		container.remove();
		displayEl.hidden = false;
	};
	const setBusy = (next: boolean) => {
		busy = next;
		statusEl.textContent = next ? "Saving…" : "";
		container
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
		if (busy || closed) return;
		if (nextFormId === originalId) return;
		showError(null);
		setBusy(true);
		const response = await request.patch<CategoryPatchResponse>(
			`/categories/${view.key}/patch`,
			{
				schema_id: "form",
				value: nextFormId || null,
			},
			{ replaceErrorPage: false },
		);
		if (closed) return;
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
		// Restore previous selection so the control reflects persisted state.
		if (control) {
			control.select?.clear();
			if (preloaded?.id) {
				control.addOption(preloaded);
			} else {
				control.details = {};
				control._syncHeadingActions();
			}
		}
	};

	closeBtn.addEventListener("click", (e) => {
		e.preventDefault();
		close();
	});
	container.addEventListener("keydown", (e) => {
		if (e.key === "Escape") {
			e.preventDefault();
			close();
		}
	});
	displayEl.after(container);

	void import("../elements/sectionToggle.ts")
		.then(({ SectionToggle }) => {
			if (closed || !container.isConnected) return;
			const facet = SectionToggle.facet({ readonly: false }, selectBtn);
			control = facet;
			facet.init();
			const originalClear = facet.clear.bind(facet);
			facet.clear = () => {
				originalClear();
				void save("");
			};
			facet.select?.element?.addEventListener("updated", () => {
				if (busy || closed) return;
				const selectedValue = Array.from(facet.select?.values ?? [])[0] || "";
				void save(selectedValue);
			});
			facet.element?.focus({ preventScroll: true });
		})
		.catch(() => {
			if (closed || !container.isConnected) return;
			showError("You are offline. Reconnect to change the default form.");
		});
}
