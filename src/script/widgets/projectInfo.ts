import { InputElement } from "../elements/input.ts";
import { sections } from "../elements/sections.ts";
import { TextareaElement } from "../elements/textarea.ts";
import {
	FormWidget,
	type FormWidgetSettings,
	type MountedFormState,
} from "./base/formWidget.ts";

class ProjectForm extends FormWidget {
	_buildNameElement(mount: MountedFormState) {
		return new InputElement(
			{
				kind: "project",
				readonly: this._isMountReadonly(mount),
			},
			{
				id: "name",
				label: "Project Name",
				input: "text",
				placeholder: "name this project...",
			},
			mount.target.dataset.name || "",
		).elt;
	}

	_buildDescriptionElement(mount: MountedFormState) {
		return new TextareaElement(
			{
				kind: "project",
				readonly: this._isMountReadonly(mount),
			},
			{
				id: "description",
				label: "Project Description",
				input: "textarea",
				placeholder: "describe this project...",
			},
			mount.target.dataset.description || "",
		).elt;
	}
}

export class ProjectInfo extends ProjectForm {
	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Update Project",
			submitting: "Updating Project",
			submitted: "Project Updated",
		};
	}

	buildHtml(mount: MountedFormState = this._ensureMount()) {
		return [
			this._buildNameElement(mount),
			this._buildDescriptionElement(mount),
		];
	}

	extractRemoteFields(target: HTMLElement): Record<string, string[]> {
		return {
			name: [target.dataset.name || ""],
			description: [target.dataset.description || ""],
		};
	}

	onAfterMountCommit() {
		this.setEntityMetadata();
	}

	postreconcile() {
		super.postreconcile();
		this.setEntityMetadata();
	}
}

export class CreateProject extends ProjectForm {
	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Create Project",
			submitting: "Creating Project",
			submitted: "Project Created",
		};
		this.target.dataset.mode = "manual";
		this.target.dataset.role = "generate";
	}

	buildHtml(mount: MountedFormState = this._ensureMount()) {
		const name = this._buildNameElement(mount);
		const description = this._buildDescriptionElement(mount);
		if (name) name.dataset.role = "manual";
		if (description) description.dataset.role = "manual";

		return [sections.generateEntityForm(this, mount), name, description];
	}

	postreconcile() {
		this.target
			.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(
				"input, textarea",
			)
			.forEach((element) => {
				if (element.type !== "checkbox") {
					element.value = "";
				}
			});
		this.target.dataset.mode = "manual";
		this.form?.resetSubmitButton();
	}
}
