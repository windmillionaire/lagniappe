import type { FormSubmitOptions } from "../forms/controller.ts";
import type { FormRevisionResponse } from "../types/forms";
import { FormWidget, type FormWidgetSettings } from "./base/formWidget.ts";

export class PublicPermissions extends FormWidget {
	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Update Public Permissions",
			submitting: "Updating Public Permissions",
			submitted: "Public Permissions Updated",
		};
	}

	_syncPublicBadge() {
		const badge = this.component?.elt?.querySelector<HTMLElement>(
			"[data-role='public-status-badge']",
		);
		if (!badge) return;
		const active = this.target.dataset.active === "true";
		badge.dataset.active = String(active);
		badge.textContent = active ? "Enabled" : "Off";
		badge.className = active
			? "inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-semibold leading-4 border-project-light bg-project-bg text-project-dark"
			: "inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-semibold leading-4 border-base-light/70 bg-base-bg text-base-medium";
	}

	onAfterMountCommit() {
		this._syncPublicBadge();
	}

	postreconcile() {
		super.postreconcile();
		this._syncPublicBadge();
	}
}

export class GroupPermissions extends FormWidget {
	declare _submittedName: FormDataEntryValue | null;

	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Update User Group",
			submitting: "Updating User Group",
			submitted: "User Group Updated",
		};
		this._submittedName = null;
	}

	async prepareSubmit(options?: FormSubmitOptions) {
		if (!(await super.prepareSubmit(options))) return false;
		this._submittedName = this.formData.get("name");
		return true;
	}

	async reset() {
		this._submittedName = null;
		await super.reset();
	}

	async prepareRevision(response: FormRevisionResponse) {
		this._submittedName = null;
		return super.prepareRevision(response);
	}

	_syncGroupLabel() {
		const selector = Array.from(
			this.component?.elt?.querySelectorAll<HTMLButtonElement>(
				"[data-role='group-selectors'] button[data-key]",
			) ?? [],
		).find((button) => button.dataset.key === this.key);
		const label = selector?.querySelector("[data-role='group-name']");
		if (label) label.textContent = this.target.dataset.name ?? "";
	}

	onAfterMountCommit() {
		this._syncGroupLabel();
	}

	postreconcile() {
		const updated = this._updated;
		const localName =
			this.target.querySelector<HTMLInputElement>("[name='name']")?.value;
		const newerDraft =
			updated &&
			this._submittedName !== null &&
			localName !== this._submittedName;
		super.postreconcile();
		if (!updated || this._updated) return;
		this._submittedName = null;
		this._syncGroupLabel();
		if (newerDraft && localName !== undefined) {
			const input =
				this.target.querySelector<HTMLInputElement>("[name='name']");
			if (input) input.value = localName;
			this.markUnsavedState();
		}
	}
}
