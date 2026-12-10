import { InputElement } from "../elements/input.ts";
import { sections } from "../elements/sections.ts";
import { SectionToggle } from "../elements/sectionToggle.ts";
import { TextareaElement } from "../elements/textarea.ts";
import { extractPreloadIds } from "../forms/stateSnapshot.ts";
import {
	FormWidget,
	type FormWidgetSettings,
	type MountedFormState,
} from "./base/formWidget.ts";

class CategoryForm extends FormWidget {
	_buildNameElement(mount: MountedFormState) {
		return new InputElement(
			{ kind: "category", readonly: this._isMountReadonly(mount) },
			{
				id: "name",
				title: "Category Name",
				placeholder: "name this category...",
				input: "text",
			},
			mount.target.dataset.name || "",
		).elt;
	}

	_buildDescriptionElement(mount: MountedFormState) {
		return new TextareaElement(
			{
				kind: "category",
				readonly: this._isMountReadonly(mount),
			},
			{
				id: "description",
				label: "Category Description",
				input: "textarea",
				placeholder: "describe this category...",
			},
			mount.target.dataset.description || "",
		).elt;
	}

	_buildFormSelectElement(mount: MountedFormState) {
		const target = mount.target.querySelector<HTMLElement>(
			'[data-action="select-form"]',
		);
		if (!target) return null;

		const control = SectionToggle.facet(this, target);
		control.init();
		mount.destroyables.push(control);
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

	buildHtml(mount: MountedFormState = this._ensureMount()) {
		return [
			this._buildNameElement(mount),
			this._buildDescriptionElement(mount),
			this._buildFormSelectElement(mount),
		];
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

	buildHtml(mount: MountedFormState = this._ensureMount()) {
		const name = this._buildNameElement(mount);
		const description = this._buildDescriptionElement(mount);
		if (name) name.dataset.role = "manual";
		if (description) description.dataset.role = "manual";

		return [
			sections.generateEntityForm(this, mount),
			name,
			description,
			this._buildFormSelectElement(mount),
		];
	}
}
