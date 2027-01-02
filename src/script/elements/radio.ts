import { STYLES } from "../generated/styles.mjs";
import { BaseElement } from "./base/baseElement.ts";
import { SelectBox } from "./combobox/index.ts";
import { primitives } from "./primitives.ts";
import { configureCellSelect } from "./select.ts";

export class RadioElement extends BaseElement {
	declare combobox?: SelectBox;

	get value() {
		if (this.combobox) {
			return this.combobox.values.size
				? Array.from(this.combobox.values)[0]
				: null;
		}
		return Array.from(
			this.elt?.querySelectorAll<HTMLInputElement>("input[type='radio']") ?? [],
		).find((radio) => radio.checked)?.value;
	}

	changed(value: unknown) {
		if (this.value === value) return false;
		return true;
	}

	active(value: unknown) {
		if (this.combobox) {
			return typeof value === "string" && this.combobox.values.has(value);
		}
		return (
			this.elt?.querySelector<HTMLInputElement>(
				`input[type="radio"][value="${String(value)}"]`,
			)?.checked ?? this.submission === value
		);
	}

	get read() {
		if (this._read) return this._read;

		const option = this.schema.options?.find(
			(opt) => opt.value === this.submission,
		);

		this._read = document.createElement("div");
		this._read.className = STYLES.form.submission.default;

		if (option) {
			this._read.textContent = option.label;
		}

		this._read.classList.add("group-data-[mode=edit]/element:hidden");

		return this._read;
	}

	get edit() {
		if (this._edit) return this._edit;

		if (this.cellEditing) {
			const preloaded =
				typeof this.submission === "string" && this.submission
					? JSON.stringify([{ id: this.submission }])
					: "[]";
			this._edit = primitives.select({
				options: this.schema.options || [],
				label: null,
				name: this.schema.id || this.schema.name,
				kind: this.renderer.kind,
				data: {
					placeholder: "",
					multiple: false,
					preload: preloaded,
				},
			});
			this.combobox = new SelectBox(this._edit);
			configureCellSelect(this.combobox, this.schema.required);
			this.destroyables.push(this.combobox);
			return this._edit;
		}

		this._edit = document.createElement("fieldset");

		if (this.label) {
			const legend = primitives.label({
				label: this.label,
				tag: "legend",
			});
			legend.classList.add("mb-1");
			this._edit.appendChild(legend);
		}

		const container = this._edit.appendChild(document.createElement("div"));
		const layout = this.schema.layout ?? "column";
		container.className = `${STYLES.radio.fieldset[layout]}`;

		this.schema.options?.forEach((option) => {
			container.appendChild(
				primitives.radio({
					label: option.label,
					value: option.value,
					name: this.schema.id || this.schema.name,
					checked: this.submission === option.value,
				}),
			);
		});

		container.classList.add("group-data-[mode=read]/element:hidden");

		return this._edit;
	}

	clear() {
		if (this.combobox) {
			this.combobox.clear();
		}
		this.submission = null;
		const radios = Array.from(
			this.edit?.querySelectorAll<HTMLInputElement>('input[type="radio"]') ??
				[],
		);
		const checked = radios.find((radio) => radio.checked) ?? null;
		for (const radio of radios) {
			radio.checked = false;
		}
		checked?.dispatchEvent(new Event("change", { bubbles: true }));
	}
}
