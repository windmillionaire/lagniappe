import { InputElement } from "../elements/input.ts";
import { sections } from "../elements/sections.ts";
import { SectionToggle } from "../elements/sectionToggle.ts";
import { TextareaElement } from "../elements/textarea.ts";
import { extractPreloadIds } from "../forms/stateSnapshot.ts";
import { FormWidget, type FormWidgetSettings } from "./base/formWidget.ts";

class CategoryForm extends FormWidget {
	get nameElement() {
		return new InputElement(
			{ kind: "category", readonly: this.readonly },
			{
				id: "name",
				title: "Category Name",
				placeholder: "name this category...",
				input: "text",
			},
			this.target.dataset.name || "",
		).elt;
	}

	get descriptionElement() {
		return new TextareaElement(
			{
				kind: "category",
				readonly: this.readonly,
			},
			{
				id: "description",
				label: "Category Description",
				input: "textarea",
				placeholder: "describe this category...",
			},
			this.target.dataset.description || "",
		).elt;
	}

	get formSelectElement() {
		const target = this.target.querySelector<HTMLElement>(
			'[data-action="select-form"]',
		);
		if (!target) return null;

		const control = SectionToggle.facet(this, target);
		control.init();
		this.destroyables.push(control);
		return control.elt;
	}
}

type OfflineContext = Parameters<NonNullable<FormWidget["offline"]>>[0];
type QueueContext = Parameters<
	NonNullable<FormWidget["handleOfflineQueue"]>
>[0];

export class CategoryInfo extends CategoryForm {
	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Update Category",
			submitting: "Updating Category",
			submitted: "Category Updated",
			queued: "Queued Sync",
		};
	}

	offline({ data, method, route }: OfflineContext) {
		return {
			id: `update:category:${this.key}`,
			action: "update",
			kind: "category",
			method,
			route,
			target_key: this.key,
			data,
		};
	}

	handleOfflineQueue({ phase, record }: QueueContext) {
		if (record?.kind !== "category" || record.target_key !== this.key) return;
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
		}
	}

	get html() {
		return [this.nameElement, this.descriptionElement, this.formSelectElement];
	}

	extractRemoteFields(target: HTMLElement): Record<string, string[]> {
		const fields: Record<string, string[]> = {
			name: [target.dataset.name || ""],
			description: [target.dataset.description || ""],
		};
		const formEl = target.querySelector<HTMLElement>(
			'[data-action="select-form"]',
		);
		if (
			formEl &&
			(this.readonly ||
				(!(formEl as HTMLButtonElement).disabled &&
					formEl.dataset.readonly !== "true"))
		) {
			const formIds = extractPreloadIds(formEl);
			if (formIds.length) fields.form = formIds;
		}
		return fields;
	}

	onAfterMountCommit() {
		this.setEntityMetadata();
	}

	postreconcile() {
		super.postreconcile();
		this.setEntityMetadata();
	}
}

export class CreateCategory extends CategoryForm {
	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Create Category",
			submitting: "Creating Category",
			submitted: "Category Created",
		};
	}

	async init() {
		this.target.dataset.mode = "manual";
		this.target.dataset.role = "generate";

		await super.init();
	}

	get html() {
		const name = this.nameElement;
		const description = this.descriptionElement;
		if (name) name.dataset.role = "manual";
		if (description) description.dataset.role = "manual";

		return [
			sections.generateEntityForm(this),
			name,
			description,
			this.formSelectElement,
		];
	}
}
