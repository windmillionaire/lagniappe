import type { CanCommands } from "@tiptap/core";
import { STYLES } from "../../../generated/styles.mjs";
import { setIcon } from "../../../shared/icons.ts";
import type { ComboboxOptionElement } from "../../combobox/combobox.ts";
import {
	formatShortcut,
	isToolActive,
	type ToolActiveCheck,
	type ToolArgument,
	type ToolbarFormCommand,
	type ToolCommandRunner,
	type ToolSettings,
} from "../config.ts";
import type { Toolbar } from "../toolbar.ts";
import { runToolCommand } from "./toolbarButtons.ts";

export class ToolbarMenuItem {
	declare onClick: ToolbarMenuItem["_onClick"];
	declare toolbar: Toolbar;
	declare active: boolean;
	declare button: HTMLElement;
	declare command: ToolSettings["command"];
	declare args: ToolArgument;
	declare title: string;
	declare icon: string;
	declare name?: string;
	declare form?: boolean;
	declare shortcut?: string;
	declare kind?: ToolSettings["kind"];
	declare collapseEmpty?: boolean;
	declare isActive?: ToolActiveCheck;
	declare run?: ToolCommandRunner;
	declare deactivate?: ToolCommandRunner;

	constructor(toolbar: Toolbar) {
		this.toolbar = toolbar;
		this.active = false;
		this.button = document.createElement("button");
		this.onClick = this._onClick.bind(this);
	}

	get html() {
		return this.button.outerHTML;
	}

	_buttonIcon(icon: string) {
		const iconElement = document.createElement("span");
		setIcon(iconElement, icon, STYLES.dropdown.icon);
		return iconElement.outerHTML;
	}

	_buttonText(text: string) {
		const textElement = document.createElement("span");
		textElement.textContent = text;
		return textElement.outerHTML;
	}

	_buttonShortcut() {
		if (!this.shortcut) return "";
		const kbd = document.createElement("kbd");
		kbd.setAttribute("aria-hidden", "true");
		kbd.className =
			"ml-auto pl-4 font-sans text-xs font-normal text-base-medium opacity-70";
		kbd.textContent = formatShortcut(this.shortcut);
		return kbd.outerHTML;
	}

	init(settings: ToolSettings) {
		Object.assign(this, settings);
		this.button.role = "option";
		(this.button as HTMLButtonElement).type = "button";
		this.button.dataset.active = "false";
		this.button.className = STYLES.dropdown.option.action;

		this.button.innerHTML = [
			this._buttonIcon(this.icon),
			this._buttonText(this.title),
			this._buttonShortcut(),
		].join("");
	}

	syncActive() {
		if (!this.name && !this.isActive) return;
		const active = isToolActive(this.toolbar?.editor, this);
		if (this.active !== active) {
			active ? this.enable() : this.disable();
		}
	}

	_onClick(option: ComboboxOptionElement) {
		this.button = option;
		const editor = this.toolbar.editor;
		const chain = editor.chain().focus();
		if (editor.isEmpty && this.collapseEmpty) {
			chain.setTextSelection(1);
		}

		const hasLiveState = typeof editor.isActive === "function";
		const currentlyActive = hasLiveState
			? isToolActive(editor, this)
			: this.active;

		if (currentlyActive && this.deactivate) {
			this.deactivate(chain).run();
		} else if (this.run) {
			this.run(chain).run();
		} else {
			runToolCommand(chain, this.command, this.args);
		}

		if (hasLiveState) {
			this.syncActive();
		} else if (this.name || this.isActive) {
			currentlyActive ? this.disable() : this.enable();
		}
	}

	enable() {
		this.active = true;
		this.button.dataset.active = "true";
	}

	disable() {
		this.active = false;
		this.button.dataset.active = "false";
	}
}

export class TableMenuItem extends ToolbarMenuItem {
	isAvailable() {
		const editor = this.toolbar.editor;
		if (editor.isDestroyed || !editor.isEditable) return false;
		const inTable = editor.isActive("table");
		if (this.command === "insertTable" ? inTable : !inTable) return false;
		const command = editor.can()[this.command as keyof CanCommands] as (
			arg: ToolArgument,
		) => boolean;
		return command(this.args);
	}

	_onClick(option: ComboboxOptionElement) {
		if (!this.isAvailable()) return;
		super._onClick(option);
	}
}

export class FormMenuItem extends ToolbarMenuItem {
	_onClick(option: ComboboxOptionElement) {
		this.button = option;
		this.toolbar.toggleForm(this.command as ToolbarFormCommand);
	}
}

export const createMenuItem = (
	toolbar: Toolbar,
	settings: ToolSettings,
): ToolbarMenuItem => {
	if (settings.form) return new FormMenuItem(toolbar);
	if (settings.kind === "table") return new TableMenuItem(toolbar);
	return new ToolbarMenuItem(toolbar);
};

// Compatibility aliases used by existing editor menu-item unit tests.
export {
	ToolbarMenuItem as toggleCode,
	ToolbarMenuItem as toggleCodeBlock,
	ToolbarMenuItem as toggleUnderline,
};
