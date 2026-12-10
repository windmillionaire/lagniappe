import type { Editor } from "@tiptap/core";
import { TextSelection } from "@tiptap/pm/state";
import { STYLES } from "../../../generated/styles.mjs";
import { setIcon } from "../../../shared/icons.ts";
import { formatShortcut } from "../config.ts";
import {
	createPopoverSeparator,
	FloatingPopoverHost,
	scheduleHideIfFocusOutside,
} from "./floatingPopover.ts";
import {
	attachEditorUIEvents,
	createFrameCoalesced,
	type EditorUIContext,
	type FrameCoalesced,
	getEditorUIController,
	isCoarsePointer,
} from "./ui.ts";

interface BubbleAction {
	id: string;
	icon: string;
	label: string;
	shortcut?: string;
	toggle?: boolean;
	isActive?: (editor: Editor) => boolean;
	run: (
		editor: Editor,
		toolbar: EditorUIContext,
		menu: SelectionBubbleMenu,
	) => void;
}

const BUBBLE_FORMAT_ACTIONS: BubbleAction[] = [
	{
		id: "bold",
		icon: "bold",
		label: "Bold",
		shortcut: "Mod+B",
		toggle: true,
		isActive: (editor) => editor.isActive("bold"),
		run: (editor) => {
			editor.chain().focus().toggleBold().run();
		},
	},
	{
		id: "italic",
		icon: "italic",
		label: "Italic",
		shortcut: "Mod+I",
		toggle: true,
		isActive: (editor) => editor.isActive("italic"),
		run: (editor) => {
			editor.chain().focus().toggleItalic().run();
		},
	},
	{
		id: "underline",
		icon: "underline",
		label: "Underline",
		shortcut: "Mod+U",
		toggle: true,
		isActive: (editor) => editor.isActive("underline"),
		run: (editor) => {
			editor.chain().focus().toggleUnderline().run();
		},
	},
	{
		id: "strike",
		icon: "strikethrough",
		label: "Strikethrough",
		shortcut: "Mod+Shift+S",
		toggle: true,
		isActive: (editor) => editor.isActive("strike"),
		run: (editor) => {
			editor.chain().focus().toggleStrike().run();
		},
	},
	{
		id: "code",
		icon: "code",
		label: "Inline Code",
		shortcut: "Mod+E",
		toggle: true,
		isActive: (editor) => editor.isActive("code"),
		run: (editor) => {
			editor.chain().focus().toggleCode().run();
		},
	},
];

const BUBBLE_UTILITY_ACTIONS: BubbleAction[] = [
	{
		id: "link",
		icon: "link",
		label: "Link",
		shortcut: "Mod+K",
		toggle: true,
		isActive: (editor) => editor.isActive("link"),
		run: (_editor, toolbar, menu) => {
			menu.hide();
			void toolbar.openForm("addLink");
		},
	},
	{
		id: "clearFormat",
		icon: "clearFormat",
		label: "Clear Format",
		run: (editor) => {
			editor.chain().focus().unsetAllMarks().run();
		},
	},
];

const BUBBLE_AI_ACTION: BubbleAction = {
	id: "generateText",
	icon: "generate",
	label: "Edit with AI",
	run: (_editor, toolbar, menu) => {
		menu.hide();
		void toolbar.openForm("generateText");
	},
};

const makeRect = (
	left: number,
	top: number,
	width: number,
	height: number,
) => ({
	x: left,
	y: top,
	left,
	top,
	right: left + width,
	bottom: top + height,
	width,
	height,
});

const selectionRect = (editor: Editor) => {
	const { from, to } = editor.state.selection;
	if (from === to) return null;

	const nativeSelection = globalThis.window?.getSelection?.();
	if (nativeSelection && nativeSelection.rangeCount > 0) {
		const range = nativeSelection.getRangeAt(0);
		if (
			typeof range.getBoundingClientRect === "function" &&
			editor.view.dom.contains(range.commonAncestorContainer)
		) {
			const rect = range.getBoundingClientRect();
			if (rect && (rect.width > 0 || rect.height > 0)) {
				return rect;
			}
		}
	}

	try {
		const start = editor.view.coordsAtPos(from);
		const end = editor.view.coordsAtPos(to);
		const left = Math.min(start.left, end.left);
		const right = Math.max(start.right, end.right);
		const top = Math.min(start.top, end.top);
		const bottom = Math.max(start.bottom, end.bottom);
		return makeRect(
			left,
			top,
			Math.max(1, right - left),
			Math.max(1, bottom - top),
		);
	} catch {
		return null;
	}
};

export class SelectionBubbleMenu {
	declare toolbar: EditorUIContext;
	declare editor: Editor;
	declare panel: HTMLDivElement | null;
	declare buttons: Map<
		string,
		{ action: BubbleAction; button: HTMLButtonElement }
	>;
	declare visible: boolean;
	declare _destroyed: boolean;
	declare _pointerDown: boolean;
	declare _dismissedSelection: string | null;
	declare _popoverHost: FloatingPopoverHost;
	declare _scheduleFrame: FrameCoalesced;
	declare _scheduleUpdate: () => void;
	declare _detachEditorEvents: (() => void) | null;
	declare _onPointerUp: () => void;
	declare _onKeydown: (event: KeyboardEvent) => void;
	declare _onBlur: () => void;
	declare _onPanelPointerDown: (event: PointerEvent) => void;

	constructor(toolbar: EditorUIContext) {
		this.toolbar = toolbar;
		this.editor = toolbar.editor;
		this.panel = null;
		this.buttons = new Map();
		this.visible = false;
		this._destroyed = false;
		this._pointerDown = false;
		this._dismissedSelection = null;
		this._detachEditorEvents = null;
		this._popoverHost = new FloatingPopoverHost({
			getPanel: () => this.panel,
			getStickyTopElement: () => this.toolbar.element,
			placement: "top",
			isActive: () => !this._destroyed && this.visible,
			onHide: () => this.hide(),
		});
		this._scheduleFrame = createFrameCoalesced(() => {
			if (!this._destroyed) this.update();
		});

		this._scheduleUpdate = this._schedule.bind(this);
		this._onPointerUp = this._handlePointerUp.bind(this);
		this._onKeydown = this._handleKeydown.bind(this);
		this._onBlur = this._handleBlur.bind(this);
		this._onPanelPointerDown = (event: PointerEvent) => {
			event.preventDefault();
		};
	}

	init() {
		if (this._destroyed || !this.editor.view?.dom) return this;
		this.panel = this._createPanel();
		this.panel.addEventListener("pointerdown", this._onPanelPointerDown);
		this.editor.on("selectionUpdate", this._scheduleUpdate);
		this.editor.on("transaction", this._scheduleUpdate);
		this.editor.on("blur", this._onBlur);
		this._detachEditorEvents = attachEditorUIEvents(this.editor, {
			pointerdown: (_view, event) => {
				this._handlePointerDown(event);
				return false;
			},
		});
		document.addEventListener("pointerup", this._onPointerUp, {
			passive: true,
		});
		document.addEventListener("pointercancel", this._onPointerUp, {
			passive: true,
		});
		document.addEventListener("keydown", this._onKeydown, { capture: true });
		return this;
	}

	_tablePopover() {
		return (
			getEditorUIController<{
				hide(): void;
				_schedule?: () => void;
				destroy(): void;
			}>(this.editor, "tablePopover") ??
			this.toolbar.tablePopover ??
			null
		);
	}

	_createPanel() {
		const panel = document.createElement("div");
		panel.popover = "manual";
		panel.dataset.role = "editor-bubble-menu";
		panel.setAttribute("role", "toolbar");
		panel.setAttribute("aria-label", "Text formatting");
		panel.className = `${STYLES.editor.toolbar.iconContext} items-center gap-0.5 rounded-md bg-surface p-1 shadow-lg outline outline-base-light/60`;

		const groups: BubbleAction[][] = [
			BUBBLE_FORMAT_ACTIONS,
			BUBBLE_UTILITY_ACTIONS,
			...(this.toolbar.aiCreate ? [[BUBBLE_AI_ACTION]] : []),
		];

		groups.forEach((group, groupIndex) => {
			if (groupIndex > 0) {
				panel.appendChild(createPopoverSeparator());
			}
			for (const action of group) {
				const button = this._createButton(action);
				this.buttons.set(action.id, { action, button });
				panel.appendChild(button);
			}
		});

		return panel;
	}

	_createButton(action: BubbleAction) {
		const button = document.createElement("button");
		button.type = "button";
		button.dataset.action = action.id;
		button.dataset.active = "false";
		button.setAttribute("aria-label", action.label);
		button.title = action.shortcut
			? `${action.label} (${formatShortcut(action.shortcut)})`
			: action.label;
		if (action.toggle) {
			button.setAttribute("aria-pressed", "false");
		}
		button.className =
			"grid min-h-7 min-w-7 cursor-pointer place-items-center rounded-sm text-base-dark hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-kind-default data-[active=true]:bg-page-bg data-[active=true]:text-page-dark";
		const icon = button.appendChild(document.createElement("span"));
		setIcon(icon, action.icon);
		button.addEventListener("click", (event) => {
			event.preventDefault();
			event.stopPropagation();
			action.run(this.editor, this.toolbar, this);
			this._syncButtonStates();
		});
		return button;
	}

	_selectionKey() {
		const { from, to } = this.editor.state.selection;
		return `${from}:${to}`;
	}

	_shouldShow() {
		if (this._destroyed || this.editor.isDestroyed || !this.editor.isEditable) {
			return false;
		}
		if (this._pointerDown || this.toolbar.document.view?.isDragging) {
			return false;
		}
		if (isCoarsePointer()) return false;
		if (this.toolbar.element?.dataset.openForm !== "false") return false;
		if (
			document.querySelector(
				"[role='listbox'][data-visible='true'], [data-role='editor-link-popover']:popover-open, [data-role='editor-image-popover']:popover-open, dialog[open]",
			)
		) {
			return false;
		}

		const { selection } = this.editor.state;
		if (!(selection instanceof TextSelection) || selection.empty) return false;
		if (selection.$from.parent?.type?.spec?.code) return false;

		const selectedText = this.editor.state.doc.textBetween(
			selection.from,
			selection.to,
			" ",
		);
		if (!selectedText.trim()) return false;

		const key = this._selectionKey();
		if (this._dismissedSelection === key) return false;
		this._dismissedSelection = null;

		const hasFocus =
			this.editor.view.hasFocus() ||
			Boolean(this.panel?.contains(document.activeElement));
		if (!hasFocus) return false;

		return true;
	}

	_schedule() {
		if (this._destroyed) return;
		this._scheduleFrame();
	}

	update() {
		if (this._destroyed || !this.panel) return;
		if (!this._shouldShow()) {
			this.hide();
			return;
		}
		this._syncButtonStates();
		this._show();
	}

	_syncButtonStates() {
		for (const { action, button } of this.buttons.values()) {
			if (!action.isActive) continue;
			const active = action.isActive(this.editor);
			const next = active ? "true" : "false";
			if (button.dataset.active !== next) {
				button.dataset.active = next;
				if (action.toggle) button.setAttribute("aria-pressed", next);
			}
		}
	}

	_show() {
		if (!this.panel) return;
		this._popoverHost.show(
			{
				hostAnchor: this.editor.view.dom,
				reference: this._reference(),
				getRect: () => selectionRect(this.editor),
			},
			() => {
				this.visible = true;
				this._tablePopover()?.hide();
			},
		);
	}

	_reference() {
		return {
			contextElement: this.editor.view.dom,
			getBoundingClientRect: () =>
				selectionRect(this.editor) ?? makeRect(0, 0, 0, 0),
		};
	}

	_handlePointerDown(event: PointerEvent) {
		if (event.button !== 0) return;
		this._pointerDown = true;
		this._dismissedSelection = null;
		this.hide();
	}

	_handlePointerUp() {
		if (!this._pointerDown) return;
		this._pointerDown = false;
		this._schedule();
	}

	_handleKeydown(event: KeyboardEvent) {
		if (!this.visible || event.key !== "Escape") return;
		event.preventDefault();
		event.stopPropagation();
		this._dismissedSelection = this._selectionKey();
		this.hide();
		if (!this.editor.isDestroyed) this.editor.commands.focus();
	}

	_handleBlur() {
		scheduleHideIfFocusOutside(
			() => this._destroyed,
			() => this.panel,
			() => this.hide(),
		);
	}

	hide() {
		if (!this.visible && !this._popoverHost.isPositioning) return;
		this.visible = false;
		this._popoverHost.hide();
		if (
			!this._destroyed &&
			!this.editor.isDestroyed &&
			this.editor.isActive("table")
		) {
			this._tablePopover()?._schedule?.();
		}
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this._scheduleFrame.cancel();
		this.hide();
		this.editor.off("selectionUpdate", this._scheduleUpdate);
		this.editor.off("transaction", this._scheduleUpdate);
		this.editor.off("blur", this._onBlur);
		this._detachEditorEvents?.();
		this._detachEditorEvents = null;
		document.removeEventListener("pointerup", this._onPointerUp);
		document.removeEventListener("pointercancel", this._onPointerUp);
		document.removeEventListener("keydown", this._onKeydown, { capture: true });
		this.panel?.removeEventListener("pointerdown", this._onPanelPointerDown);
		this.panel?.remove();
		this.panel = null;
		this.buttons.clear();
	}
}
