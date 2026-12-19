import type { Editor, Range } from "@tiptap/core";
import { STYLES } from "../../generated/styles.mjs";
import { setIcon } from "../../shared/icons.ts";
import type { Modal } from "../../shared/modal.ts";
import { QueryLifecycle } from "../../shared/queryLifecycle.ts";
import { withTransition } from "../../shared/transitions.ts";
import type { DocumentSaveState } from "../../types/sync.d.ts";
import type { Dropdown, DropdownItem } from "../combobox/dropdown.ts";
import {
	type EditorDocumentAttributes,
	TOOLBAR_MENUS,
	TOOLBAR_TOOLS,
	TOOLBAR_UTILITY_TOOLS,
	type ToolbarFormCommand,
	type ToolbarMenu,
	type ToolbarTool,
	type ToolSettings,
} from "./config.ts";
import { toolbarDropdown } from "./dropdowns.ts";
import { EditorUIControllers } from "./extensions/controllers.ts";
import {
	createFrameCoalesced,
	type EditorUIDocument,
	type FrameCoalesced,
	isCoarsePointer,
} from "./extensions/ui.ts";
import { DocumentHistoryButton } from "./options/documentHistory.ts";
import { createMenuItem } from "./options/menuItems.ts";
import { FORM_REGISTRY } from "./options/registry.ts";
import { ToggleFocusButton, ToolbarButton } from "./options/toolbarButtons.ts";

export type ToolbarOption = Pick<DropdownItem, "name" | "html" | "onClick"> & {
	active: boolean;
	button: HTMLElement | null;
	form?: boolean;
	command?: ToolSettings["command"];
	init(settings: ToolSettings): void;
	enable?(): void;
	disable?(): void;
	syncActive?(): void;
	setDisabled?(disabled: boolean): void;
	isAvailable?(): boolean;
	show?(): void;
	refresh?(): Promise<void>;
	destroy?(): void;
};

interface ToolbarForm {
	active: boolean;
	usedWithEditor?: boolean;
	init(): void | Promise<void>;
	submit?(
		submitter: HTMLButtonElement | HTMLInputElement | null,
	): void | Promise<void>;
	focus?(): void;
	openWithMode?(showReplace: boolean): void;
	reset?(): void;
	destroy?(): void;
	captureSelection?(): void;
	setActiveColor?(color: string | null | undefined): void;
	setActiveFontStyle?(font: string | null | undefined): void;
}

const isFormCommand = (
	command: string | undefined,
): command is ToolbarFormCommand =>
	typeof command === "string" && Object.hasOwn(FORM_REGISTRY, command);

const setMenuButtonState = (
	button: HTMLButtonElement | undefined,
	active: boolean,
	iconName?: string,
) => {
	if (!button) return;
	const nextActive = active ? "true" : "false";
	if (button.dataset.active !== nextActive) {
		button.dataset.active = nextActive;
	}
	if (iconName) {
		const iconEl = button.querySelector<HTMLElement>("[data-role='menu-icon']");
		if (iconEl && iconEl.dataset.icon !== iconName) {
			setIcon(iconEl, iconName, STYLES.editor.toolbar.menuIcon);
		}
	}
};

const hasDocumentHeadings = (doc: Editor["state"]["doc"] | undefined) => {
	if (typeof doc?.descendants !== "function") return false;
	let found = false;
	doc.descendants((node) => {
		if (found) return false;
		if (node.type.name === "heading" && node.textContent.trim()) {
			found = true;
			return false;
		}
		return true;
	});
	return found;
};

const createButtonOption = (
	toolbar: Toolbar,
	settings: ToolbarTool,
): ToolbarOption => {
	if (settings.command === "toggleFocus") return new ToggleFocusButton(toolbar);
	if (settings.command === "documentHistory") {
		return new DocumentHistoryButton(toolbar);
	}
	return new ToolbarButton(toolbar);
};

export const SAVED_HIDE_DELAY_MS = 2500;

export class Toolbar {
	declare document: EditorUIDocument;
	declare editor: Editor;
	declare kind: NonNullable<EditorDocumentAttributes["kind"]>;
	declare endpoints: EditorDocumentAttributes["endpoints"];
	declare aiCreate: boolean;
	declare publicLimited: boolean;
	declare error: HTMLElement | null;
	declare active: ToolbarOption | null;
	declare _destroyed: boolean;
	declare editorState: FrameCoalesced;
	declare toggleForm: Toolbar["_toggleForm"] & {
		cancel?: () => void;
	};
	declare _loadingForms: Partial<
		Record<ToolbarFormCommand, Promise<ToolbarForm>>
	>;
	declare _formToggleLifecycle: QueryLifecycle;
	declare windowClick: Toolbar["_windowClick"];
	declare editorClick: Toolbar["_editorClick"];
	declare editorKeydown: Toolbar["_editorKeydown"];
	declare documentKeydown: Toolbar["_documentKeydown"];
	declare editorLinkEdit: Toolbar["_editorLinkEdit"];
	declare formSubmit: Toolbar["_formSubmit"];
	declare formKeydown: Toolbar["_formKeydown"];
	declare submitFormOption: Toolbar["_submitFormOption"];
	declare builder?: ConstructorParameters<typeof Modal>[0];
	declare element: HTMLDivElement;
	declare editorDom: HTMLElement | null;
	declare options: Record<string, ToolbarOption>;
	declare forms: Partial<Record<ToolbarFormCommand, ToolbarForm>>;
	declare toggles: Partial<
		Record<ToolSettings["command"] | ToolbarFormCommand, ToolbarOption>
	>;
	declare controllers: EditorUIControllers | null;
	declare _findButton: HTMLButtonElement | null;
	declare _outlineButton: HTMLButtonElement | null;
	declare saveStatus: HTMLSpanElement | null;
	declare _saveState: DocumentSaveState;
	declare _saveHideTimer: ReturnType<typeof setTimeout> | null;
	declare _dropdowns: Dropdown[];
	declare _menuButtons: Record<string, HTMLButtonElement>;

	constructor(document: EditorUIDocument) {
		this._destroyed = false;
		this.document = document;
		if (!document.editor)
			throw new Error("Toolbar requires an initialized editor");
		this.editor = document.editor;
		this.kind = document.kind || "default";
		this.endpoints = document.endpoints;
		this.publicLimited = document.target?.dataset?.publicLimited === "true";
		this.aiCreate = document.target?.dataset?.aiCreate === "true";
		this.editorDom = null;
		this.options = {};
		this.forms = {};
		this._loadingForms = {};
		this._formToggleLifecycle = new QueryLifecycle();
		this.toggles = {};
		this.error = null;
		this.active = null;
		this.controllers = null;
		this._findButton = null;
		this._outlineButton = null;
		this.saveStatus = null;
		this._saveState = "idle";
		this._saveHideTimer = null;
		this._dropdowns = [];
		this._menuButtons = {};
		this.editorState = createFrameCoalesced(() => {
			this._editorState();
		});
		this.windowClick = this._windowClick.bind(this);
		this.editorClick = this._editorClick.bind(this);
		this.editorKeydown = this._editorKeydown.bind(this);
		this.documentKeydown = this._documentKeydown.bind(this);
		this.editorLinkEdit = this._editorLinkEdit.bind(this);
		this.formSubmit = this._formSubmit.bind(this);
		this.formKeydown = this._formKeydown.bind(this);
		this.submitFormOption = this._submitFormOption.bind(this);
		this.toggleForm = this._toggleForm.bind(this);
	}

	get readonly() {
		return Boolean(this.document.readonly);
	}

	get aiStatus() {
		return this.controllers?.aiStatus ?? null;
	}

	get markdownPastePrompt() {
		return this.controllers?.markdownPastePrompt ?? null;
	}

	get bubbleMenu() {
		return this.controllers?.bubbleMenu ?? null;
	}

	get slashCommands() {
		return this.controllers?.slashCommands ?? null;
	}

	get imageUpload() {
		return this.controllers?.imageUpload ?? null;
	}

	get imagePopover() {
		return this.controllers?.imagePopover ?? null;
	}

	get tablePopover() {
		return this.controllers?.tablePopover ?? null;
	}

	get outline() {
		return this.controllers?.outline ?? null;
	}

	init() {
		this.element = document.createElement("div");
		this.element.tabIndex = -1;
		this.element.dataset.role = "toolbar";
		this.element.dataset.openForm = "false";
		if (this.readonly) this.element.dataset.readonly = "true";
		this.element.className = `${STYLES.editor.toolbar.container[this.kind]} ${STYLES.editor.toolbar.iconContext}`;

		this._createTools();
		this.controllers = new EditorUIControllers(this).init();
		this.element.addEventListener("keydown", this.formKeydown);
		this.editor.on("transaction", this.editorState);
		this.editorDom = this.editor.view.dom;
		this.editorDom.addEventListener("keydown", this.editorKeydown);
		if (!this.readonly) {
			this.element.addEventListener("submit", this.formSubmit);
			this.editorDom.addEventListener("click", this.editorClick);
			this.editorDom.addEventListener("editor-link-edit", this.editorLinkEdit);
		}
		document.addEventListener("click", this.windowClick, { capture: true });
		if (this.kind === "page" || this.kind === "project") {
			document.addEventListener("keydown", this.documentKeydown);
		}
	}

	async flushDocumentBeforeAI() {
		if (this.document.syncId) {
			const hasPending =
				this.document._dirty || (this.document.updateQueue?.length ?? 0) > 0;
			if (hasPending) {
				const syncManager = await (this.document.view?.ensureSyncManager?.() ??
					this.document.view?.syncReady ??
					this.document.view?.SyncManager);
				await syncManager?.sendUpdates?.(true);
			}
			return;
		}
		await this.document.flush?.();
	}

	_windowClick(e: MouseEvent) {
		const openForm = this.element.dataset.openForm;
		if (!isFormCommand(openForm)) return;
		if (this.document.view?.isDragging) return;
		const target = e.target as Element | null;
		if (!target) return;
		if (
			this.element.contains(target) ||
			target.closest(
				"[role='listbox'], [role='menu'], [role='dialog'], [data-role='editor-image-popover'], [data-role='editor-image-handles'], [data-role='editor-table-popover'], [data-role='editor-outline-popover'], dialog, #modal",
			)
		) {
			return;
		}
		const form = this.forms[openForm];
		if (form && !form.usedWithEditor) {
			this.toggleForm(openForm);
		}
	}

	_formKeydown(event: KeyboardEvent) {
		if (event.key !== "Escape" || event.defaultPrevented) return;
		const openForm = this.element.dataset.openForm;
		if (!isFormCommand(openForm)) return;
		const form = this.forms[openForm];
		if (!form?.active) return;
		if (document.querySelector("[role='listbox'][data-visible='true']")) return;
		event.preventDefault();
		event.stopPropagation();
		void this.toggleForm(openForm);
		this.editor.commands.focus();
	}

	_isShortcutActive() {
		if (this._destroyed || !this.element?.isConnected || this.element.inert) {
			return false;
		}
		if (this.element.closest("[data-visible='false'], [hidden], [inert]")) {
			return false;
		}
		if (
			document.querySelector(
				"dialog[open], [role='dialog'][data-visible='true']",
			)
		) {
			return false;
		}
		return true;
	}

	async _documentKeydown(event: KeyboardEvent) {
		if (event.defaultPrevented || !(event.ctrlKey || event.metaKey)) return;
		const key = event.key.toLowerCase();
		if (event.altKey || event.shiftKey || key !== "f") return;
		if (!this._isShortcutActive()) return;
		const target = event.target instanceof Element ? event.target : null;
		if (
			target &&
			!this.document.target?.contains(target) &&
			target.closest("input, textarea, select, [contenteditable='true']")
		) {
			return;
		}
		event.preventDefault();
		event.stopPropagation();
		await this.openFindReplace(false);
	}

	async _editorKeydown(event: KeyboardEvent) {
		if (!(event.ctrlKey || event.metaKey)) return;
		const key = event.key.toLowerCase();
		if (!event.altKey && !event.shiftKey && key === "f") {
			event.preventDefault();
			event.stopPropagation();
			await this.openFindReplace(false);
		} else if (
			!this.readonly &&
			!event.altKey &&
			!event.shiftKey &&
			key === "k"
		) {
			event.preventDefault();
			event.stopPropagation();
			await this.openForm("addLink");
		} else if (
			!this.readonly &&
			(key === "h" || (event.altKey && key === "f"))
		) {
			event.preventDefault();
			event.stopPropagation();
			await this.openFindReplace(true);
		}
	}

	async openFindReplace(showReplace: boolean) {
		await this.openForm("findReplace");
		if (this._destroyed) return;
		const form = this.forms.findReplace;
		if (this.element.dataset.openForm === "findReplace" && form?.active) {
			form.openWithMode?.(showReplace && !this.readonly);
		}
	}

	async toggleOutline() {
		if (this._destroyed || !this._outlineButton) return;
		await this.controllers?.toggleOutline(this._outlineButton);
	}

	async _editorLinkEdit(event: CustomEvent<{ range: Range }>) {
		event.preventDefault();
		event.stopPropagation();

		const range = event.detail?.range;
		if (range) {
			this.editor.chain().focus().setTextSelection(range).run();
		}

		await this.openForm("addLink");
		this.forms.addLink?.captureSelection?.();
		this.forms.addLink?.focus?.();
	}

	async _editorClick() {
		const image = this.editor.getAttributes("image");
		const onImage = Object.keys(image).length > 0;
		const setImageActive = this.forms.setImage?.active;
		if (onImage && !setImageActive && isCoarsePointer()) {
			await this._toggleForm("setImage");
		} else if (!onImage && setImageActive) {
			await this._toggleForm("setImage");
		}
	}

	_editorState() {
		if (this._destroyed || this.editor.isDestroyed) return;
		if (this.readonly) {
			for (const option of Object.values(this.options)) {
				option.syncActive?.();
			}
			this._syncOutlineVisibility();
			return;
		}

		const style = this.editor.getAttributes("textStyle");
		this.forms.setColor?.setActiveColor?.(style.color);
		this.forms.setFontFamily?.setActiveFontStyle?.(style.fontFamily);

		const image = this.editor.getAttributes("image");
		const onImage = Object.keys(image).length > 0;
		const setImageActive = this.forms.setImage?.active;
		if (
			onImage &&
			!setImageActive &&
			!this._loadingForms?.setImage &&
			isCoarsePointer() &&
			this.element?.dataset.openForm === "false"
		) {
			void this._toggleForm("setImage");
		} else if (!onImage && setImageActive) {
			void this._toggleForm("setImage");
		}

		for (const option of Object.values(this.options)) {
			option.syncActive?.();
		}

		const can =
			typeof this.editor.can === "function" ? this.editor.can() : null;
		if (can) {
			this.toggles.undo?.setDisabled?.(!can.undo());
			this.toggles.redo?.setDisabled?.(!can.redo());
		}

		for (const [key, menu] of Object.entries(TOOLBAR_MENUS)) {
			if ("command" in menu || !menu.triggerState) continue;
			const { active, icon } = menu.triggerState(this.editor);
			setMenuButtonState(this._menuButtons[key], active, icon);
		}

		this._syncOutlineVisibility();
	}

	_syncOutlineVisibility() {
		if (!this._outlineButton || this.editor.isDestroyed) return;
		const visible =
			Boolean(this.outline?.visible) ||
			hasDocumentHeadings(this.editor.state.doc);
		this._outlineButton.hidden = !visible;
	}

	_syncFindButton() {
		if (!this._findButton) return;
		const active = this.element.dataset.openForm === "findReplace";
		this._findButton.dataset.active = active ? "true" : "false";
		this._findButton.setAttribute("aria-pressed", active ? "true" : "false");
	}

	_formSubmit(e: SubmitEvent) {
		e.preventDefault();
		e.stopPropagation();
		this.submitFormOption(
			e.submitter as HTMLButtonElement | HTMLInputElement | null,
		);
	}

	_submitFormOption(submitter: HTMLButtonElement | HTMLInputElement | null) {
		const command = this.element.dataset.openForm;
		if (isFormCommand(command)) this.forms[command]?.submit?.(submitter);
	}

	async openForm(command: ToolbarFormCommand) {
		const form = this.forms[command];
		if (this.element.dataset.openForm === command && form?.active) {
			this._focusForm(command);
			return;
		}

		await this._toggleForm(command);
	}

	async closeForm(command: ToolbarFormCommand) {
		const form = this.forms[command];
		if (this.element.dataset.openForm !== command || !form?.active) return;

		await this._toggleForm(command);
	}

	_focusForm(command: ToolbarFormCommand) {
		const focus = () => {
			if (this._destroyed) return;
			const form = this.forms[command];
			if (this.element.dataset.openForm === command && form?.active) {
				form.focus?.();
			}
		};

		focus();
		if (typeof requestAnimationFrame === "function") {
			requestAnimationFrame(focus);
		}
	}

	_loadForm(command: ToolbarFormCommand) {
		this._loadingForms ??= {};
		const pending = this._loadingForms[command];
		if (pending) return pending;
		const load = FORM_REGISTRY[command]()
			.then((module) => {
				const FormClass = (
					module as Partial<
						Record<ToolbarFormCommand, new (toolbar: Toolbar) => ToolbarForm>
					>
				)[command];
				if (!FormClass) {
					throw new Error(`Missing editor toolbar registration for ${command}`);
				}
				const form = new FormClass(this);
				if (this._destroyed) {
					form.destroy?.();
					return form;
				}
				form.init();
				return form;
			})
			.finally(() => {
				if (this._loadingForms?.[command] === load) {
					delete this._loadingForms[command];
				}
			});
		this._loadingForms[command] = load;
		return load;
	}

	_createTools() {
		const toolRow = document.createElement("div");
		toolRow.className = `@container/toolbar-row ${STYLES.editor.toolbar.section}`;
		toolRow.setAttribute("role", "toolbar");
		toolRow.setAttribute(
			"aria-label",
			this.readonly ? "Document tools" : "Document formatting",
		);

		let primaryTools: HTMLDivElement | null = null;
		let menuTools: HTMLDivElement | null = null;
		if (!this.readonly) {
			primaryTools = document.createElement("div");
			primaryTools.className = "contents";
			toolRow.appendChild(primaryTools);

			menuTools = document.createElement("div");
			menuTools.className = "contents";
			menuTools.dataset.role = "toolbar-menus";
			toolRow.appendChild(menuTools);
		}

		const utilityTools = document.createElement("div");
		utilityTools.className = STYLES.editor.toolbar.utilities;
		utilityTools.dataset.role = "toolbar-utilities";
		toolRow.appendChild(utilityTools);

		const outlineButton = document.createElement("button");
		outlineButton.type = "button";
		outlineButton.title = "Document Outline";
		outlineButton.setAttribute("aria-label", "Document Outline");
		outlineButton.setAttribute("aria-expanded", "false");
		outlineButton.setAttribute("aria-pressed", "false");
		outlineButton.dataset.active = "false";
		outlineButton.dataset.action = "documentOutline";
		outlineButton.hidden = true;
		outlineButton.className = `${STYLES.editor.toolbar.tool} cursor-pointer data-[active=true]:bg-page-bg data-[active=true]:text-page-dark data-[active=true]:outline-page-default`;
		const outlineIcon = outlineButton.appendChild(
			document.createElement("span"),
		);
		setIcon(outlineIcon, "outline");
		outlineButton.addEventListener("click", () => {
			void this.toggleOutline();
		});
		this._outlineButton = outlineButton;

		const findButton = document.createElement("button");
		findButton.type = "button";
		const findLabel = this.readonly ? "Find in document" : "Find & Replace";
		findButton.title = findLabel;
		findButton.setAttribute("aria-label", findLabel);
		findButton.setAttribute("aria-pressed", "false");
		findButton.dataset.active = "false";
		findButton.dataset.action = "findReplace";
		findButton.className = `${STYLES.editor.toolbar.tool} cursor-pointer data-[active=true]:bg-page-bg data-[active=true]:text-page-dark data-[active=true]:outline-page-default`;
		const findIcon = findButton.appendChild(document.createElement("span"));
		setIcon(findIcon, "search");
		findButton.addEventListener("click", () => {
			void this.toggleForm("findReplace");
		});
		this._findButton = findButton;

		utilityTools.append(outlineButton, findButton);
		this.element.appendChild(toolRow);
		if (!this.readonly && !this.document.draftOnly) {
			const status = document.createElement("span");
			status.dataset.role = "save-status";
			status.dataset.saveState = "idle";
			status.setAttribute("role", "status");
			status.setAttribute("aria-live", "polite");
			status.className = STYLES.editor.toolbar.saveStatus;
			status.hidden = true;
			this.saveStatus = status;
			this.element.appendChild(status);
			if (this._saveState !== "idle") this.setSaveState(this._saveState);
		}

		if (primaryTools && menuTools) {
			for (const tool of TOOLBAR_TOOLS) {
				const button = this._createToolbarButton(tool);
				if (button) primaryTools.append(button);
			}
			for (const [key, menu] of Object.entries(TOOLBAR_MENUS)) {
				const button = this._createToolbarMenu(key, menu);
				if (button) menuTools.append(button);
			}
		}
		for (const tool of TOOLBAR_UTILITY_TOOLS) {
			const button = this._createToolbarButton(tool);
			if (button) utilityTools.append(button);
		}
		this._editorState();
	}

	_clearSaveHideTimer() {
		if (this._saveHideTimer !== null) {
			clearTimeout(this._saveHideTimer);
			this._saveHideTimer = null;
		}
	}

	setSaveState(state: DocumentSaveState) {
		this._saveState = state;
		this._clearSaveHideTimer();
		const el = this.saveStatus;
		if (!el) return;
		el.dataset.saveState = state;
		if (state === "idle" || state === "dirty") {
			el.hidden = true;
			el.removeAttribute("title");
			el.removeAttribute("aria-label");
			el.textContent = "";
			return;
		}
		el.hidden = false;
		if (state === "saved") {
			el.title = "Saved";
			el.setAttribute("aria-label", "Saved");
			el.textContent = "Saved";
			this._saveHideTimer = setTimeout(() => {
				this._saveHideTimer = null;
				if (this._destroyed || this._saveState !== "saved") return;
				el.hidden = true;
			}, SAVED_HIDE_DELAY_MS);
			return;
		}
		if (state === "saving") {
			el.title = "Saving…";
			el.setAttribute("aria-label", "Saving…");
			el.textContent = "Saving…";
			return;
		}
		el.title = "Queued";
		el.setAttribute("aria-label", "Queued");
		el.textContent = "Queued";
	}

	_toolAllowed(tool: ToolbarTool) {
		if (
			this.document.draftOnly &&
			["documentHistory", "toggleFocus"].includes(tool.command)
		)
			return false;
		if (this.publicLimited && tool.command === "addImage") return false;
		if (!this.aiCreate && tool.command === "generateText") return false;
		return true;
	}

	_createToolbarButton(tool: ToolbarTool) {
		if (!this._toolAllowed(tool)) return null;

		const option = createButtonOption(this, tool);
		option.init(tool);
		if (tool.name) {
			this.options[tool.name] = option;
		} else {
			this.toggles[tool.command] = option;
		}
		return option.button;
	}

	_createToolbarMenu(key: string, menu: ToolbarMenu) {
		if ("command" in menu) return this._createToolbarButton(menu);
		const items: ToolbarOption[] = [];
		for (const itemSettings of menu.items) {
			if (!this._toolAllowed(itemSettings)) continue;
			const item = createMenuItem(this, itemSettings);
			item.init(itemSettings);
			if (item.name) {
				this.options[item.name] = item;
			} else if (item.form && item.command) {
				this.toggles[item.command] = item;
			}
			items.push(item);
		}

		const created = toolbarDropdown(menu, items, () => this._editorState());
		if (!created) return null;
		if ("dropdown" in created && created.dropdown) {
			this._dropdowns.push(created.dropdown);
			this._menuButtons[key] = created.button;
			return created.button;
		}
		return created as unknown as HTMLButtonElement;
	}

	async _toggleForm(command: ToolbarFormCommand) {
		this._formToggleLifecycle ??= new QueryLifecycle();
		const token = this._formToggleLifecycle.begin(command, {
			cancelTransport: false,
		});
		if (!token) return;
		const existing = this.forms[command];
		const toggle = this.toggles[command];
		const loaded = existing || (await this._loadForm(command));
		if (this._destroyed) {
			if (!existing && this.forms[command] !== loaded) loaded.destroy?.();
			return;
		}
		if (!existing) this.forms[command] = loaded;
		if (!this._formToggleLifecycle.isCurrent(token)) return;

		const result = await withTransition(
			() => {
				if (this._destroyed || !this._formToggleLifecycle.isCurrent(token))
					return;
				const nextActive = existing ? !existing.active : true;
				if (nextActive) {
					this.controllers?.hideContextual();
					for (const [otherCmd, otherForm] of Object.entries(this.forms)) {
						if (otherCmd === command || !otherForm?.active) continue;
						otherForm.active = false;
						this.toggles[otherCmd as ToolbarFormCommand]?.disable?.();
						otherForm.reset?.();
					}
				}
				this.element.dataset.openForm = nextActive ? command : "false";
				loaded.active = nextActive;
				nextActive ? toggle?.enable?.() : toggle?.disable?.();
				if (!nextActive && loaded.reset) loaded.reset();
				this._syncFindButton();
			},
			{ label: `editor:toggle-${command}` },
		);
		if (
			!this._destroyed &&
			this._formToggleLifecycle.isCurrent(token) &&
			this.element.dataset.openForm === command &&
			loaded.active
		) {
			this._focusForm(command);
		}
		return result;
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this._formToggleLifecycle?.destroy();
		if (this._saveHideTimer != null) {
			clearTimeout(this._saveHideTimer);
			this._saveHideTimer = null;
		}
		this.editorState.cancel?.();
		this.toggleForm.cancel?.();
		this.controllers?.destroy();
		this.controllers = null;
		this._findButton = null;
		this._outlineButton = null;
		for (const dropdown of this._dropdowns ?? []) {
			dropdown.destroy();
		}
		this._dropdowns = [];
		const destroyedOptions = new Set<ToolbarOption>();
		for (const option of [
			...Object.values(this.options ?? {}),
			...Object.values(this.toggles ?? {}),
		]) {
			if (!option || destroyedOptions.has(option)) continue;
			destroyedOptions.add(option);
			option.destroy?.();
		}
		Object.values(this.forms).forEach((form) => {
			if (form.destroy) form.destroy();
		});
		this.editor.off("transaction", this.editorState);
		this.editorDom?.removeEventListener("click", this.editorClick);
		this.editorDom?.removeEventListener("keydown", this.editorKeydown);
		this.editorDom?.removeEventListener(
			"editor-link-edit",
			this.editorLinkEdit,
		);
		this.element?.removeEventListener("submit", this.formSubmit);
		this.element?.removeEventListener("keydown", this.formKeydown);
		document.removeEventListener("click", this.windowClick, { capture: true });
		document.removeEventListener("keydown", this.documentKeydown);
	}
}
