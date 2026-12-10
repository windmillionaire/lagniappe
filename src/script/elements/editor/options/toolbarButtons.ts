import type { ChainedCommands } from "@tiptap/core";
import { STYLES } from "../../../generated/styles.mjs";
import { setIcon } from "../../../shared/icons.ts";
import {
	isToolActive,
	type ToolActiveCheck,
	type ToolArgument,
	type ToolCommandRunner,
	type ToolSettings,
} from "../config.ts";
import type { Toolbar } from "../toolbar.ts";

// ToolSettings pairs each argument with the command that accepts it.
export const runToolCommand = (
	chain: ChainedCommands,
	command: ToolSettings["command"],
	args: ToolArgument,
	passUndefined = false,
) => {
	const invoke = chain[command as keyof ChainedCommands] as (
		args?: ToolArgument,
	) => ChainedCommands;
	const result =
		passUndefined || args !== undefined
			? invoke.call(chain, args)
			: invoke.call(chain);
	return result.run();
};

class ToolbarButton {
	declare button: HTMLButtonElement;
	declare toolbar: Toolbar;
	declare active: boolean;
	declare command: ToolSettings["command"];
	declare args: ToolArgument;
	declare title: string;
	declare icon: string;
	declare name?: string;
	declare collapseEmpty?: boolean;
	declare isActive?: ToolActiveCheck;
	declare run?: ToolCommandRunner;
	declare deactivate?: ToolCommandRunner;

	constructor(toolbar: Toolbar) {
		this.toolbar = toolbar;
		this.active = false;
		this.button = document.createElement("button");
	}

	_addButtonIcon(icon: string) {
		const iconElement = document.createElement("span");
		setIcon(iconElement, icon);
		this.button.replaceChildren(iconElement);
	}

	init(settings: ToolSettings) {
		Object.assign(this, settings);
		this.button.title = this.title;
		this.button.setAttribute("aria-label", this.title);
		this.button.type = "button";
		this.button.dataset.active = "false";
		if (this.name) {
			this.button.setAttribute("aria-pressed", "false");
			this.button.className = `${STYLES.editor.toolbar.tool} data-[active=true]:bg-page-bg data-[active=true]:text-page-dark data-[active=true]:outline-page-default`;
		} else {
			this.button.className = `${STYLES.editor.toolbar.tool} aria-disabled:opacity-40 aria-disabled:cursor-default`;
		}
		this._addButtonIcon(this.icon);
		this.button.addEventListener("click", () => this.onClick());
	}

	onClick() {
		if (this.button.getAttribute("aria-disabled") === "true") return;
		const editor = this.toolbar.editor;
		const chain = editor.chain().focus();
		if (editor.isEmpty && this.collapseEmpty) chain.setTextSelection(1);
		if (this.run) {
			this.run(chain).run();
		} else {
			runToolCommand(chain, this.command, this.args, true);
		}
		if (typeof editor.isActive === "function") {
			this.syncActive();
		} else {
			this.active ? this.disable() : this.enable();
		}
	}

	syncActive() {
		if (!this.name && !this.isActive) return;
		const active = isToolActive(this.toolbar?.editor, this);
		if (this.active !== active) {
			active ? this.enable() : this.disable();
		}
	}

	setDisabled(disabled: boolean) {
		this.button.setAttribute("aria-disabled", disabled ? "true" : "false");
	}

	enable() {
		if (!this.name) return;
		this.active = true;
		this.button.dataset.active = "true";
		this.button.setAttribute("aria-pressed", "true");
	}

	disable() {
		if (!this.name) return;
		this.active = false;
		this.button.dataset.active = "false";
		this.button.setAttribute("aria-pressed", "false");
	}
}

class ToggleFocusButton extends ToolbarButton {
	declare _onKeydown: (event: KeyboardEvent) => void;

	constructor(toolbar: Toolbar) {
		super(toolbar);
		this._onKeydown = this._handleKeydown.bind(this);
	}

	init(settings: ToolSettings) {
		super.init(settings);
		this.button.setAttribute("aria-pressed", "false");
		this.button.className = `${STYLES.editor.toolbar.tool} data-[active=true]:bg-page-bg data-[active=true]:text-page-dark data-[active=true]:outline-page-default`;
	}

	_setFullscreen(active: boolean) {
		const editorContainer = this.button.closest<HTMLElement>("[data-widget]");
		this.active = active;
		this.button.dataset.active = active ? "true" : "false";
		this.button.setAttribute("aria-pressed", active ? "true" : "false");
		if (editorContainer) {
			editorContainer.dataset.fullscreen = active ? "true" : "false";
		}
		document.body.classList.toggle("editor-focus-mode", active);
		this._addButtonIcon(active ? "minimize" : "maximize");
		this.toolbar.element.dispatchEvent(
			new CustomEvent("editor-fullscreen-change", { detail: { active } }),
		);
		if (active) {
			document.addEventListener("keydown", this._onKeydown);
		} else {
			document.removeEventListener("keydown", this._onKeydown);
		}
	}

	_handleKeydown(event: KeyboardEvent) {
		if (!this.active || event.key !== "Escape" || event.defaultPrevented) {
			return;
		}
		if (
			this.toolbar.element.dataset.openForm !== "false" ||
			document.querySelector(
				"[role='listbox'][data-visible='true'], [data-role='editor-link-popover']:popover-open, [data-role='editor-bubble-menu']:popover-open, [data-role='editor-image-popover']:popover-open, [data-role='editor-table-popover']:popover-open, [data-role='editor-outline-popover']:not([data-docked='true']):popover-open, dialog[open]",
			)
		) {
			return;
		}
		event.preventDefault();
		event.stopPropagation();
		this._setFullscreen(false);
		if (!this.toolbar.editor.isDestroyed) {
			this.toolbar.editor.commands.focus();
		}
	}

	onClick() {
		this._setFullscreen(!this.active);
	}

	destroy() {
		document.removeEventListener("keydown", this._onKeydown);
		if (this.active) {
			document.body.classList.remove("editor-focus-mode");
			const editorContainer = this.button.closest<HTMLElement>("[data-widget]");
			if (editorContainer) editorContainer.dataset.fullscreen = "false";
			this.active = false;
		}
	}
}

export { ToggleFocusButton, ToggleFocusButton as toggleFocus, ToolbarButton };
