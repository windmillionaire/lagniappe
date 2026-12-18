import type {
	ComboboxOption,
	ComboboxOptionElement,
} from "../elements/combobox/combobox.ts";
import { InputElement } from "../elements/input.ts";
import { sections } from "../elements/sections.ts";
import { SectionToggle } from "../elements/sectionToggle.ts";
import { TextareaElement } from "../elements/textarea.ts";
import type { FormSubmitOptions } from "../forms/controller.ts";
import {
	extractPreloadIds,
	overlayDraftFields,
} from "../forms/stateSnapshot.ts";
import { captureError, request } from "../shared/index.ts";
import { withTransition } from "../shared/transitions.ts";
import type { FormRevisionFields, FormRevisionResponse } from "../types/forms";
import type ViewComponent from "../views/base/component.ts";
import type Core from "../views/base/core.ts";
import type Page from "../views/page.ts";
import {
	FormWidget,
	type FormWidgetSettings,
	type MountedFormState,
	type RevisionDraft,
} from "./base/formWidget.ts";

type PageFacet = ReturnType<typeof SectionToggle.facet>;

type OfflineContext = Parameters<NonNullable<FormWidget["offline"]>>[0];
type QueueContext = Parameters<
	NonNullable<FormWidget["handleOfflineQueue"]>
>[0];
type FormSelection = CustomEvent<{
	name?: string;
	options?: Record<string, ComboboxOption>;
}>;

export class PageForm extends FormWidget {
	declare private _fallbackFormSelect?: PageFacet | null;
	declare private _fallbackCategorySelect?: PageFacet | null;
	declare view:
		| (FormWidget["view"] & Partial<Pick<Page, "_syncPhotoControls">>)
		| undefined;

	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.formSelect = null;
		this.categorySelect = null;
	}

	get formSelect(): PageFacet | null {
		if (this._mount) {
			return (this._mount.handles.formSelect as PageFacet | null) ?? null;
		}
		return this._fallbackFormSelect ?? null;
	}

	set formSelect(value: PageFacet | null) {
		if (this._mount) {
			this._mount.handles.formSelect = value;
		} else {
			this._fallbackFormSelect = value;
		}
	}

	get categorySelect(): PageFacet | null {
		if (this._mount) {
			return (this._mount.handles.categorySelect as PageFacet | null) ?? null;
		}
		return this._fallbackCategorySelect ?? null;
	}

	set categorySelect(value: PageFacet | null) {
		if (this._mount) {
			this._mount.handles.categorySelect = value;
		} else {
			this._fallbackCategorySelect = value;
		}
	}

	_buildNameElement(mount: MountedFormState) {
		if (mount.schema?.find((elt) => elt.id === "name")) return null;

		return new InputElement(
			{ kind: "page", readonly: this._isMountReadonly(mount) },
			{
				input: "text",
				id: "name",
				title: "Name",
				placeholder: "name this page...",
			},
			mount.target.dataset.name || "",
		).elt;
	}

	_buildDescriptionElement(mount: MountedFormState) {
		if (mount.schema?.find((elt) => elt.id === "description")) return null;

		return new TextareaElement(
			{ kind: "page", readonly: this._isMountReadonly(mount) },
			{
				input: "textarea",
				id: "description",
				title: "Description",
				placeholder: "describe this page...",
			},
			mount.target.dataset.description || "",
		).elt;
	}

	_buildFormSelectElement(mount: MountedFormState) {
		return this._facetElement(mount, '[data-action="select-form"]');
	}

	_buildRelatedFormsElement(mount: MountedFormState) {
		const section = mount.target.querySelector('[data-role="related-forms"]');
		if (!section || this._isMountReadonly(mount)) return section;

		const getFormSelect = () =>
			(mount.handles.formSelect as PageFacet | null) ?? this.formSelect;

		const setSelected = (formId: string | null = null) => {
			section
				.querySelectorAll<HTMLElement>("[data-role='related-form']")
				.forEach((badge) => {
					badge.dataset.selected = Boolean(
						formId && badge.dataset.formId === formId,
					).toString();
				});
		};

		section
			.querySelectorAll<HTMLElement>("[data-role='related-form']")
			.forEach((badge) => {
				mount.disposables.listen(badge, "click", (e) => {
					e.preventDefault();
					e.stopPropagation();

					const details = this._relatedFormDetails(badge);
					const formSelect = getFormSelect();
					if (!details?.id || !formSelect) return;

					formSelect.select?.values?.clear();
					formSelect.addOption(details);
					setSelected(details.id);
				});
			});

		mount.disposables.listen(mount.target, "updated", (e) => {
			const detail = (e as FormSelection).detail;
			if (detail?.name !== "form") return;

			const details = Object.values(detail.options || {})[0];
			setSelected(details?.id || null);
		});
		mount.disposables.listen(mount.target, "change", (e) => {
			const target = e.target as HTMLInputElement | null;
			if (target?.name !== "form") return;

			setSelected(target.value || null);
		});

		setSelected(getFormSelect()?.details?.id || null);

		return section;
	}

	_buildCategoriesElement(mount: MountedFormState) {
		return this._facetElement(mount, '[data-role="categories"]');
	}

	_buildAccessSummaryElement(mount: MountedFormState) {
		return mount.target.querySelector<HTMLElement>(
			'[data-role="access-summary"]',
		);
	}

	_buildReferencedByElement(mount: MountedFormState) {
		return mount.target.querySelector<HTMLElement>(
			'[data-role="referenced-by"]',
		);
	}

	_buildAutofillElement(mount: MountedFormState) {
		return sections.autofill(this, mount);
	}

	_hasSchemaDescription(schema: unknown = this.schema): boolean {
		return (
			Array.isArray(schema) &&
			schema.some(
				(elt) =>
					Boolean(elt) &&
					typeof elt === "object" &&
					"id" in elt &&
					(elt as { id?: unknown }).id === "description",
			)
		);
	}

	buildPrepend(mount: MountedFormState = this._ensureMount()) {
		const imageControls = mount.target.querySelector<HTMLElement>(
			"[data-role='photo-prompt']",
		);
		if (imageControls) {
			this.view?._syncPhotoControls?.(undefined, imageControls);
		}
		return [imageControls, this._buildDescriptionElement(mount)];
	}

	buildAppend(mount: MountedFormState = this._ensureMount()) {
		return [
			this._buildFormSelectElement(mount),
			this._buildCategoriesElement(mount),
			this._buildAccessSummaryElement(mount),
			this._buildReferencedByElement(mount),
			this._buildAutofillElement(mount),
		];
	}

	_facetElement(mount: MountedFormState, selector: string) {
		const target = mount.target.querySelector<HTMLElement>(selector);
		if (!target) return null;

		const control = SectionToggle.facet(this, target);
		control.init();
		mount.destroyables.push(control);
		if (target.matches('[data-action="select-form"]')) {
			mount.handles.formSelect = control;
		} else if (target.matches('[data-role="categories"]')) {
			mount.handles.categorySelect = control;
		}
		return control.elt;
	}

	_relatedFormDetails(badge: HTMLElement): ComboboxOption {
		try {
			return JSON.parse(badge.dataset.details || "{}");
		} catch {
			return {};
		}
	}
}

export class PageInfo extends PageForm {
	declare view: PageForm["view"] & Pick<Core, "successfulResponse">;
	declare component: ViewComponent | null | undefined;

	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: `Update Page`,
			submitting: `Updating Page`,
			submitted: `Page Updated`,
			queued: "Queued Sync",
		};
		this._changeForm = this._changeForm.bind(this);
	}

	afterMount(mount: MountedFormState) {
		mount.disposables.listen(mount.target, "updated", this._changeForm);
	}

	extractCurrentNonSchemaFields(): Record<string, string[]> {
		const data = this.formData;
		const hasSchemaDescription = this._hasSchemaDescription();
		const description = !hasSchemaDescription
			? data.getAll("description").map(String)
			: [];
		const category = data.getAll("category").map(String).filter(Boolean);
		const form = data.getAll("form").map(String).filter(Boolean);
		const formGeneration = data.getAll("form-generation").map(String);
		const generation =
			formGeneration.length > 0
				? formGeneration
				: this.target?.dataset?.formGeneration !== undefined
					? [this.target.dataset.formGeneration]
					: [];
		return {
			...(!hasSchemaDescription
				? { description: description.length ? description : [""] }
				: {}),
			...(category.length ? { category } : {}),
			...(form.length ? { form } : {}),
			...(generation.length ? { "form-generation": generation } : {}),
		};
	}

	extractRemoteFields(
		responseTarget: HTMLElement,
		response?: FormRevisionResponse,
	): Record<string, string[]> {
		const fields: Record<string, string[]> = {};
		let remoteSchema: unknown = null;
		if (response && Object.hasOwn(response, "schema")) {
			remoteSchema = response.schema;
		} else if (responseTarget.dataset?.schema) {
			try {
				remoteSchema = JSON.parse(responseTarget.dataset.schema);
			} catch {
				remoteSchema = null;
			}
		}
		if (!this._hasSchemaDescription(remoteSchema)) {
			const description =
				response?.meta && Object.hasOwn(response.meta, "description")
					? String(response.meta.description ?? "")
					: (responseTarget.dataset?.description ?? "");
			fields.description = [description];
		}
		const categoriesEl = responseTarget.querySelector<HTMLElement>(
			'[data-role="categories"]',
		);
		if (
			categoriesEl &&
			(this.readonly || categoriesEl.dataset.readonly !== "true")
		) {
			const categoryIds = Array.isArray(response?.meta?.categories)
				? response.meta.categories.filter(Boolean).map(String).sort()
				: extractPreloadIds(categoriesEl);
			if (categoryIds.length) fields.category = categoryIds;
		}
		const formEl = responseTarget.querySelector<HTMLElement>(
			'[data-action="select-form"]',
		);
		if (
			formEl &&
			(this.readonly ||
				(!(formEl as HTMLButtonElement).disabled &&
					formEl.dataset.readonly !== "true"))
		) {
			const formIds =
				response?.meta && Object.hasOwn(response.meta, "form")
					? response.meta.form
						? [String(response.meta.form)]
						: []
					: extractPreloadIds(formEl);
			if (formIds.length) fields.form = formIds;
		}
		const generation =
			response &&
			Object.hasOwn(response, "generation") &&
			response.generation !== null &&
			response.generation !== undefined
				? String(response.generation)
				: responseTarget.dataset?.formGeneration;
		if (generation !== undefined) {
			fields["form-generation"] = [generation];
		}
		return fields;
	}

	projectLocalFields(
		remoteFields: Record<string, string[]>,
		draft: RevisionDraft,
	): Record<string, string[]> {
		const allowKeys = this._hasSchemaDescription()
			? new Set(["category", "form"])
			: new Set(["description", "category", "form"]);
		return overlayDraftFields(remoteFields, draft, {
			allowKeys,
			replaceKeys: new Set(["category", "form"]),
		});
	}

	offline({ data, method, route }: OfflineContext) {
		return {
			id: `update:page:${this.key}`,
			action: "update",
			kind: "page",
			method,
			route,
			target_key: this.key,
			data,
		};
	}

	handleOfflineQueue({ phase, record }: QueueContext) {
		if (record?.kind !== "page" || record.target_key !== this.key) return;
		if (phase === "queued") {
			this.form?.queued();
			this.setEntityMetadata();
		} else if (phase === "conflict") {
			this._offlineConflict = {
				record,
				response: record.conflictResponse,
			};
			return this.stageOfflineConflict();
		} else if (phase === "replayed") {
			this.form?.success();
			this.setEntityMetadata();
		} else if (phase === "cancelled") {
			this.form?.clearQueued();
		}
	}

	async _changeForm(e: Event) {
		const target = e.target;
		if (
			!(target instanceof Element) ||
			!target.closest("[data-role='form-select']")
		)
			return;

		e.stopPropagation();

		const initialTarget = this.initialTarget;
		if (!initialTarget) return;
		const formSelect = initialTarget.querySelector<HTMLElement>(
			"[data-action='select-form']",
		);
		const preloadedForm: ComboboxOption = JSON.parse(
			formSelect?.dataset.preload || "{}",
		);

		const selectedForm = Object.values(
			(e as FormSelection).detail?.options || {},
		)[0];

		if (!selectedForm?.id) return;
		if (selectedForm.id === preloadedForm?.id) return;

		const route = this.target.dataset.route;
		if (!route) return;
		this.target.classList.add("opacity-50", "pointer-events-none");
		const params = new URLSearchParams();
		params.set("form", selectedForm.id);

		const response = await request.get<FormRevisionFields>(route, params);
		if (
			!this.view.successfulResponse(response, this.component ?? null) ||
			!response
		) {
			this.target.classList.remove("opacity-50", "pointer-events-none");
			captureError(new Error("Failed to replace form"), this.target, {
				requestedForm: selectedForm,
			});
			return;
		}
		this.schema = response.schema ?? null;
		this.submission = response.submission ?? null;
		initialTarget.dataset.formGeneration = String(response.generation || 0);

		const nextFormSelect = initialTarget.querySelector<HTMLElement>(
			'[data-action="select-form"]',
		);
		if (nextFormSelect)
			nextFormSelect.dataset.preload = JSON.stringify(selectedForm);
		await this.prepareReset();
		await withTransition(
			() => {
				this.commitReset();
				this.target.dataset.visible = "true";
			},
			{ label: "page-info:change-form" },
		);
	}

	_syncEntityPresentation() {
		this.setEntityMetadata();
		this.target
			.querySelectorAll<HTMLElement>("[data-role='empty-info']")
			.forEach((node) => {
				node.remove();
			});
		if (this.readonly) {
			const hasVisibleContent = Array.from(this.target.children).some(
				(child) => {
					if (!(child instanceof HTMLElement)) return false;
					if (child.hidden || child.dataset.visible === "false") return false;
					if (child.matches("input[type='hidden']")) return false;
					if (
						child.hasAttribute("lp-edited-marker") ||
						child.matches(
							"[data-role='form-footer'], [data-role='error'], [data-role='submit-group'], [data-role='autofill'], [data-role='empty-info']",
						)
					) {
						return false;
					}
					return true;
				},
			);
			if (!hasVisibleContent) {
				const empty = document.createElement("p");
				empty.dataset.role = "empty-info";
				empty.className = "text-sm italic text-base-medium";
				empty.textContent = "No details to display.";
				this.target.append(empty);
			}
		}
	}

	onAfterMountCommit() {
		this._syncEntityPresentation();
	}

	postreconcile() {
		super.postreconcile();
		this._syncEntityPresentation();
	}
}

export class CreatePage extends PageForm {
	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Create Page",
			submitting: "Creating Page",
			submitted: "Page Created",
		};
	}

	async init() {
		await super.init();
		const name =
			this.target.querySelector<HTMLInputElement>("input[name='name']");
		if (name) name.required = true;
	}

	async prepareSubmit(options?: FormSubmitOptions) {
		if (!(await super.prepareSubmit(options))) return false;

		const select = this.categorySelect?.select;
		if (!select || select.multiple) return true;

		const typed = select.element?.value?.trim() || "";
		if (!typed) {
			this.form?.hideError();
			return true;
		}

		const normalized = typed.toLowerCase();
		const findExactMatch = () =>
			Array.from(
				select.panel?.querySelectorAll<ComboboxOptionElement>(
					"[role='option'][data-id]",
				) ?? [],
			).find(
				(option) =>
					(option.dataset.name || option.textContent || "")
						.trim()
						.toLowerCase() === normalized,
			) ?? null;

		let exactMatch = findExactMatch();
		if (!exactMatch) {
			await select._search(typed);
			exactMatch = findExactMatch();
		}

		if (exactMatch) {
			select.selectOption(exactMatch);
			this.form?.hideError();
			return true;
		}

		const message =
			select.creatable === "true"
				? `Select a matching category, choose "Create ${typed}" from the list, or clear the Category field to save under Uncategorized Pages.`
				: "Select a category from the list, or clear the Category field to save under Uncategorized Pages.";
		this.form?.showError(message);
		select.element?.focus();
		select.showPanel();
		return false;
	}

	buildHtml(mount: MountedFormState = this._ensureMount()) {
		return [
			this._buildNameElement(mount),
			this._buildDescriptionElement(mount),
			this._buildFormSelectElement(mount),
			this._buildRelatedFormsElement(mount),
			this._buildCategoriesElement(mount),
		];
	}

	buildPrepend() {
		return [];
	}

	buildAppend() {
		return [];
	}

	async prereconcile() {
		await super.prereconcile();
		if (this._created) await this.prepareReset();
	}

	postreconcile() {
		const created = this._created;
		if (created) this.commitReset();
		super.postreconcile();

		if (created) {
			this.form?.resetSubmitButton();
		}
		const nameElement =
			this.target.querySelector<HTMLInputElement>("input[name='name']");
		if (this.visible && nameElement) nameElement.focus();
	}
}
