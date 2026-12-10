import type { Editor } from "@tiptap/core";
import { STYLES } from "../../../generated/styles.mjs";
import { setIcon } from "../../../shared/icons.ts";
import {
	createPopoverDeleteButton,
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

const activeTableElement = (editor: Editor): HTMLElement | null => {
	const { $from } = editor.state.selection;
	for (let depth = $from.depth; depth > 0; depth -= 1) {
		if ($from.node(depth).type.name === "table") {
			const tablePos = $from.before(depth);
			const dom = editor.view.nodeDOM(tablePos);
			if (dom instanceof HTMLElement) {
				return dom.closest<HTMLElement>(".tableWrapper") || dom;
			}
			break;
		}
	}
	try {
		const domAt = editor.view.domAtPos(editor.state.selection.from);
		const el =
			domAt.node instanceof Element ? domAt.node : domAt.node.parentElement;
		return el?.closest<HTMLElement>(".tableWrapper, table") ?? null;
	} catch {
		return null;
	}
};

interface TableBarAction {
	id: string;
	label: string;
	icon?: string;
	text?: string;
	danger?: boolean;
	dynamicVisibility?: boolean;
	isActive?: (state: {
		hasHeaderRow: boolean;
		hasHeaderCol: boolean;
	}) => boolean;
	isAvailable?: (editor: Editor) => boolean;
	run: (editor: Editor) => void;
}

const tableHeaderState = (editor: Editor) => {
	const { $from } = editor.state.selection;
	for (let depth = $from.depth; depth > 0; depth -= 1) {
		const node = $from.node(depth);
		if (node.type.name === "table") {
			const firstRow = node.firstChild;
			let hasHeaderRow = Boolean(firstRow && firstRow.childCount > 0);
			if (firstRow) {
				for (let i = 0; i < firstRow.childCount; i += 1) {
					if (firstRow.child(i).type.name !== "tableHeader") {
						hasHeaderRow = false;
						break;
					}
				}
			}
			let hasHeaderCol = node.childCount > 0;
			for (let r = 0; r < node.childCount; r += 1) {
				const firstCell = node.child(r).firstChild;
				if (firstCell?.type.name !== "tableHeader") {
					hasHeaderCol = false;
					break;
				}
			}
			return { hasHeaderRow, hasHeaderCol };
		}
	}
	return { hasHeaderRow: false, hasHeaderCol: false };
};

const TABLE_BAR_GROUPS: TableBarAction[][] = [
	[
		{
			id: "addRowBefore",
			icon: "tableRowAbove",
			label: "Add row above",
			run: (editor) => {
				editor.chain().focus().addRowBefore().run();
			},
		},
		{
			id: "addRowAfter",
			icon: "tableRowBelow",
			label: "Add row below",
			run: (editor) => {
				editor.chain().focus().addRowAfter().run();
			},
		},
		{
			id: "addColumnBefore",
			icon: "tableColumnLeft",
			label: "Add column left",
			run: (editor) => {
				editor.chain().focus().addColumnBefore().run();
			},
		},
		{
			id: "addColumnAfter",
			icon: "tableColumnRight",
			label: "Add column right",
			run: (editor) => {
				editor.chain().focus().addColumnAfter().run();
			},
		},
	],
	[
		{
			id: "toggleHeaderRow",
			icon: "tableHeader",
			label: "Toggle header row",
			isActive: (state) => state.hasHeaderRow,
			run: (editor) => {
				editor.chain().focus().toggleHeaderRow().run();
			},
		},
		{
			id: "toggleHeaderColumn",
			icon: "tableHeaderColumn",
			label: "Toggle header column",
			isActive: (state) => state.hasHeaderCol,
			run: (editor) => {
				editor.chain().focus().toggleHeaderColumn().run();
			},
		},
		{
			id: "mergeCells",
			text: "Merge",
			label: "Merge selected cells",
			dynamicVisibility: true,
			isAvailable: (editor) => editor.can().mergeCells(),
			run: (editor) => {
				editor.chain().focus().mergeCells().run();
			},
		},
		{
			id: "splitCell",
			text: "Split",
			label: "Split cell",
			dynamicVisibility: true,
			isAvailable: (editor) => editor.can().splitCell(),
			run: (editor) => {
				editor.chain().focus().splitCell().run();
			},
		},
	],
	[
		{
			id: "deleteRow",
			text: "−Row",
			label: "Delete row",
			isAvailable: (editor) => editor.can().deleteRow(),
			run: (editor) => {
				editor.chain().focus().deleteRow().run();
			},
		},
		{
			id: "deleteColumn",
			text: "−Col",
			label: "Delete column",
			isAvailable: (editor) => editor.can().deleteColumn(),
			run: (editor) => {
				editor.chain().focus().deleteColumn().run();
			},
		},
		{
			id: "deleteTable",
			label: "Delete table",
			danger: true,
			run: (editor) => {
				editor.chain().focus().deleteTable().run();
			},
		},
	],
];

export class TablePopover {
	declare toolbar: EditorUIContext;
	declare editor: Editor;
	declare panel: HTMLDivElement | null;
	declare buttons: Map<
		string,
		{ action: TableBarAction; button: HTMLButtonElement }
	>;
	declare visible: boolean;
	declare _destroyed: boolean;
	declare _tableEl: HTMLElement | null;
	declare _dismissedTable: HTMLElement | null;
	declare _popoverHost: FloatingPopoverHost;
	declare _scheduleFrame: FrameCoalesced;
	declare _scheduleUpdate: () => void;
	declare _onKeydown: (event: KeyboardEvent) => void;
	declare _onBlur: () => void;
	declare _detachEditorEvents: (() => void) | null;
	declare _onEditorPointerDown: (event: PointerEvent) => void;
	declare _onPanelPointerDown: (event: PointerEvent) => void;

	constructor(toolbar: EditorUIContext) {
		this.toolbar = toolbar;
		this.editor = toolbar.editor;
		this.panel = null;
		this.buttons = new Map();
		this.visible = false;
		this._destroyed = false;
		this._tableEl = null;
		this._dismissedTable = null;
		this._detachEditorEvents = null;
		this._popoverHost = new FloatingPopoverHost({
			getPanel: () => this.panel,
			getStickyTopElement: () => this.toolbar.element,
			placement: "top-start",
			crossAxis: true,
			isActive: () => !this._destroyed && this.visible,
			onHide: () => this.hide(),
		});
		this._scheduleFrame = createFrameCoalesced(() => {
			if (!this._destroyed) this.update();
		});

		this._scheduleUpdate = this._schedule.bind(this);
		this._onKeydown = this._handleKeydown.bind(this);
		this._onBlur = this._handleBlur.bind(this);
		this._onEditorPointerDown = (event: PointerEvent) => {
			if ((event.target as Element | null)?.closest("table")) {
				this._dismissedTable = null;
				this._schedule();
			}
		};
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
		this.editor.on("focus", this._scheduleUpdate);
		this.editor.on("blur", this._onBlur);
		this._detachEditorEvents = attachEditorUIEvents(this.editor, {
			pointerdown: (_view, event) => {
				this._onEditorPointerDown(event);
				return false;
			},
		});
		document.addEventListener("keydown", this._onKeydown, { capture: true });
		return this;
	}

	_createPanel() {
		const panel = document.createElement("div");
		panel.popover = "manual";
		panel.dataset.role = "editor-table-popover";
		panel.setAttribute("role", "toolbar");
		panel.setAttribute("aria-label", "Table controls");
		panel.className = `${STYLES.editor.toolbar.iconContext} max-w-[calc(100vw-1rem)] flex-wrap items-center gap-0.5 rounded-md bg-surface p-1 shadow-lg outline outline-base-light/60`;

		TABLE_BAR_GROUPS.forEach((group, groupIndex) => {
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

	_createButton(action: TableBarAction) {
		if (action.danger) {
			return createPopoverDeleteButton(action.id, action.label, () => {
				action.run(this.editor);
				this._schedule();
			});
		}

		const button = document.createElement("button");
		button.type = "button";
		button.dataset.action = action.id;
		button.setAttribute("aria-label", action.label);
		button.title = action.label;

		if (action.icon) {
			button.className =
				"grid h-7 w-7 cursor-pointer place-items-center rounded-sm text-base-dark hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-kind-default data-[active=true]:bg-page-bg data-[active=true]:text-page-dark";
			const icon = button.appendChild(document.createElement("span"));
			setIcon(icon, action.icon);
		} else {
			button.className =
				"inline-flex h-7 cursor-pointer items-center justify-center rounded-sm px-1.5 text-xs leading-none font-semibold text-base-dark hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-kind-default disabled:pointer-events-none disabled:opacity-40";
			const span = button.appendChild(document.createElement("span"));
			span.className = "translate-y-[0.5px]";
			span.textContent = action.text || action.label;
		}

		if (action.dynamicVisibility) {
			button.hidden = true;
		}

		button.addEventListener("click", (event) => {
			event.preventDefault();
			event.stopPropagation();
			if (button.disabled) return;
			action.run(this.editor);
			this._schedule();
		});
		return button;
	}

	_shouldShow(): HTMLElement | null {
		if (this._destroyed || this.editor.isDestroyed || !this.editor.isEditable) {
			return null;
		}
		if (isCoarsePointer()) return null;
		if (this.toolbar.element?.dataset.openForm !== "false") return null;
		const bubbleMenu =
			getEditorUIController(this.editor, "bubbleMenu") ??
			this.toolbar.bubbleMenu;
		if (bubbleMenu?.visible) return null;
		const imagePopover =
			getEditorUIController(this.editor, "imagePopover") ??
			this.toolbar.imagePopover;
		if (imagePopover?.visible) return null;
		if (
			document.querySelector(
				"[role='listbox'][data-visible='true'], [data-role='editor-link-popover']:popover-open, [data-role='editor-bubble-menu']:popover-open, dialog[open]",
			)
		) {
			return null;
		}
		if (!this.editor.isActive("table")) {
			this._dismissedTable = null;
			return null;
		}

		const hasFocus =
			this.editor.view.hasFocus() ||
			Boolean(this.panel?.contains(document.activeElement));
		if (!hasFocus) return null;

		const tableEl = activeTableElement(this.editor);
		if (!tableEl) return null;
		if (this._dismissedTable === tableEl) return null;
		this._dismissedTable = null;
		return tableEl;
	}

	_schedule() {
		if (this._destroyed) return;
		this._scheduleFrame();
	}

	update() {
		if (this._destroyed || !this.panel) return;
		const tableEl = this._shouldShow();
		if (!tableEl) {
			this.hide();
			return;
		}
		this._syncButtonStates();
		const targetChanged = this._tableEl !== tableEl;
		this._tableEl = tableEl;
		this._show(tableEl, targetChanged);
	}

	_syncButtonStates() {
		const headerState = tableHeaderState(this.editor);
		for (const { action, button } of this.buttons.values()) {
			if (action.isActive) {
				const active = action.isActive(headerState);
				button.dataset.active = active ? "true" : "false";
				button.setAttribute("aria-pressed", active ? "true" : "false");
			}
			if (!action.isAvailable) continue;
			const available = action.isAvailable(this.editor);
			if (action.dynamicVisibility) {
				button.hidden = !available;
			} else {
				button.disabled = !available;
			}
		}
	}

	_show(tableEl: HTMLElement, targetChanged: boolean) {
		if (!this.panel) return;
		this._popoverHost.show(
			{
				hostAnchor: tableEl,
				reference: tableEl,
				restart: targetChanged,
			},
			() => {
				this.visible = true;
			},
		);
	}

	_handleKeydown(event: KeyboardEvent) {
		if (!this.visible || event.key !== "Escape") return;
		event.preventDefault();
		event.stopPropagation();
		this._dismissedTable = this._tableEl;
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
		this._tableEl = null;
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this._scheduleFrame.cancel();
		this.hide();
		this.editor.off("selectionUpdate", this._scheduleUpdate);
		this.editor.off("transaction", this._scheduleUpdate);
		this.editor.off("focus", this._scheduleUpdate);
		this.editor.off("blur", this._onBlur);
		this._detachEditorEvents?.();
		this._detachEditorEvents = null;
		document.removeEventListener("keydown", this._onKeydown, { capture: true });
		this.panel?.removeEventListener("pointerdown", this._onPanelPointerDown);
		this.panel?.remove();
		this.panel = null;
		this.buttons.clear();
	}
}
