import type { ToolbarFormCommand } from "../config.ts";
import type { Toolbar } from "../toolbar.ts";

export interface TogglePickerConfig {
	name: ToolbarFormCommand;
	openClass: string;
	datasetKey: string;
}

export abstract class TogglePicker {
	declare toggles: Map<string, { active: boolean; button: HTMLButtonElement }>;
	declare toolbar: Toolbar;
	declare name: ToolbarFormCommand;
	declare usedWithEditor: boolean;
	declare active: boolean;
	declare _openClass: string;
	declare _datasetKey: string;

	constructor(toolbar: Toolbar, config: TogglePickerConfig) {
		this.toolbar = toolbar;
		this.name = config.name;
		this._openClass = config.openClass;
		this._datasetKey = config.datasetKey;
		this.usedWithEditor = true;
		this.active = false;
		this.toggles = new Map();
	}

	protected abstract _buildButtons(): Array<[string, HTMLButtonElement]>;
	protected abstract _apply(value: string): void;
	protected abstract _unset(): void;

	setActive(activeValue: string | null | undefined) {
		this.toggles.forEach((toggle, value) => {
			const isActive = value === activeValue;
			if (isActive !== toggle.active) {
				toggle.button.dataset.active = isActive ? "true" : "false";
				toggle.active = isActive;
			}
		});
	}

	init() {
		const options = this.toolbar.element.appendChild(
			document.createElement("div"),
		);
		options.dataset.option = this.name;
		options.className = `group mt-4 hidden flex-row flex-wrap items-center gap-2 ${this._openClass}`;

		for (const [value, button] of this._buildButtons()) {
			this.toggles.set(value, { active: false, button });
		}

		options.append(
			...Array.from(this.toggles.values()).map((toggle) => toggle.button),
		);
		this.active = true;

		options.addEventListener("click", (e) => {
			const button = (e.target as Element | null)?.closest("button");
			if (!button) return;

			const value = button.dataset[this._datasetKey];
			if (!value) return;
			const toggle = this.toggles.get(value);
			if (!toggle) return;

			const currentActive = Array.from(this.toggles.values()).find(
				(t) => t.active && t !== toggle,
			);
			if (currentActive) {
				currentActive.active = false;
				currentActive.button.dataset.active = "false";
			}

			toggle.active = !toggle.active;
			button.dataset.active = toggle.active ? "true" : "false";

			if (toggle.active) {
				this._apply(value);
			} else {
				this._unset();
			}
		});
	}
}
