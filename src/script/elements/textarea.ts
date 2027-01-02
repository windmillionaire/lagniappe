import { STYLES } from "../generated/styles.mjs";
import { BaseElement, dispatchFieldChange } from "./base/baseElement.ts";
import { primitives } from "./primitives.ts";

export class TextareaElement extends BaseElement {
	get value() {
		const textarea = findTextarea(this.elt);
		if (textarea) return textarea.value;
		if (this.submission === null || this.submission === undefined) return null;
		return String(this.submission);
	}

	changed(value: unknown) {
		if (this.value === String(value ?? "")) return false;
		return true;
	}

	clear() {
		this.submission = null;
		const textarea = findTextarea(this._edit);
		if (textarea && textarea.value !== "") {
			textarea.value = "";
			dispatchFieldChange(textarea);
		}
	}

	get read() {
		if (this._read) return this._read;

		this._read = document.createElement("p");
		this._read.textContent = this.hasSubmission ? String(this.submission) : "";
		this._read.className = STYLES.form.submission.grows;
		this._read.classList.add(
			"whitespace-pre-wrap",
			"group-data-[mode=edit]/element:hidden",
		);

		return this._read;
	}

	get edit() {
		if (this._edit) return this._edit;

		this._edit = primitives.textarea({
			label: this.label,
			name: this.schema.id,
			placeholder: this.schema.placeholder,
			rows: 3,
			value: this.submission,
			disabled: this.renderer.readonly,
		});

		const textarea = this._edit.matches?.("textarea")
			? this._edit
			: this._edit.querySelector("textarea");
		textarea?.classList.add("group-data-[mode=read]/element:hidden");

		return this._edit;
	}
}

const findTextarea = (root: HTMLElement | null) =>
	root?.matches("textarea")
		? (root as HTMLTextAreaElement)
		: root?.querySelector("textarea");
