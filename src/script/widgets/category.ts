import { InputElement } from "../elements/input.ts";
import { sections } from "../elements/sections.ts";
import { SectionToggle } from "../elements/sectionToggle.ts";
import { TextareaElement } from "../elements/textarea.ts";
import {
	FormWidget,
	type FormWidgetSettings,
	type MountedFormState,
} from "./base/formWidget.ts";

export class CreateCategory extends FormWidget {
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
