import { FormController } from "../../../forms/controller.ts";
import { request } from "../../../shared/request.ts";
import { buttons } from "../../buttons.ts";
import { primitives } from "../../primitives.ts";

import type { Toolbar } from "../toolbar.ts";

class PinVersion {
	declare _active: boolean;
	declare toolbar: Toolbar;
	declare name: "pinVersion";
	declare messages: Record<string, string>;
	declare target: HTMLFormElement;
	declare input: HTMLInputElement;
	declare html: HTMLElement[];
	declare form: FormController;

	constructor(toolbar: Toolbar) {
		this.toolbar = toolbar;
		this.name = "pinVersion" as const;
		this.messages = {
			submit: "Pin Version",
			submitting: "Pinning Version...",
			name: "Please name this version",
		};
		this._active = false;
		this.submit = this.submit.bind(this);
	}

	get active() {
		return this._active;
	}

	set active(value: boolean) {
		this._active = value;
		if (value) this.focus();
	}

	init() {
		this.target = this.toolbar.element.appendChild(
			document.createElement("form"),
		);
		this.target.className = `mt-4 hidden flex-col gap-4 rounded-md border border-base-light/50 bg-surface p-4 group-data-[open-form="pinVersion"]/toolbar:flex`;
		this.target.dataset.option = this.name;

		this.input = primitives.input({
			name: "name",
			placeholder: "Name this version",
			type: "text",
		});
		this.input.maxLength = 100;
		this.html = [this.input, buttons.submit({ kind: "editor" })];

		this.form = new FormController(this);
		this.form.init();
	}

	focus() {
		this.input?.focus();
		this.input?.select();
	}

	reset() {
		this.input.value = "";
		this.form?.resetSubmitButton();
	}

	async submit() {
		const name = this.input.value.trim();
		if (!name) {
			this.form.showError(this.messages.name);
			this.form.resetSubmitButton();
			return;
		}

		const endpoint = this.toolbar.endpoints?.history;
		const html = this.toolbar.editor.getHTML();
		const response = await request.post(`${endpoint}/pin`, { name, html });
		if (!response?.ok) {
			this.form.showError(response?.error || "Unable to pin this version");
			this.form.resetSubmitButton();
			return;
		}

		this.reset();
		await this.toolbar.closeForm(this.name);
		await this.toolbar.toggles.documentHistory?.refresh?.();
	}

	destroy() {
		this.form?.destroy();
	}
}

export { PinVersion as pinVersion };
