import type { Editor, Range } from "@tiptap/core";
import { STYLES } from "../../generated/styles.mjs";
import { setIcon } from "../../shared/icons.ts";
import type { Modal } from "../../shared/modal.ts";
import { QueryLifecycle } from "../../shared/queryLifecycle.ts";
import { withTransition } from "../../shared/transitions.ts";
import type { DocumentSaveState } from "../../types/sync.d.ts";
import type { Dropdown, DropdownItem } from "../combobox/dropdown.ts";
import { DocumentAIStatus } from "./aiStatus.ts";
import {
	type EditorDocumentAttributes,
	TOOLBAR_MENUS,
	TOOLBAR_TOOLS,
	TOOLBAR_UTILITY_TOOLS,
	type ToolbarFormCommand,
	type ToolbarMenu,
	type ToolbarOptionCommand,
	type ToolbarTool,
	type ToolSettings,
} from "./config.ts";
import { toolbarDropdown } from "./dropdowns.ts";
import { SelectionBubbleMenu } from "./extensions/bubbleMenu.ts";
import { ImagePopover } from "./extensions/imagePopover.ts";
import { ImageUploadController } from "./extensions/imageUpload.ts";
import { SlashCommandMenu } from "./extensions/slashCommands.ts";
import { TablePopover } from "./extensions/tablePopover.ts";
import type { DocumentOutline } from "./options/documentOutline.ts";
import { MarkdownPastePrompt } from "./options/markdownPaste.ts";
import { FORM_REGISTRY, OPTION_REGISTRY } from "./options/registry.ts";
import { UserManager } from "./users.ts";
import type { DocumentVersions } from "./versions.ts";

type ToolbarDocument = EditorDocumentAttributes & {
	editor: Editor | null;
	container: HTMLElement;
	draftOnly?: boolean;
	syncId?: string | null;
	_dirty?: boolean;
	updateQueue?: Uint8Array[];
	flush?: () => Promise<boolean>;
	builder?: {
		changeStatus?: {
			polling?:
				| (Pick<
						import("../../shared/polling.ts").PollingCoordinator,
						"subscribe" | "trigger"
				  > &
						Partial<
							Pick<
								import("../../shared/polling.ts").PollingCoordinator,
								"enqueue"
							>
						>)
				| null;
		} | null;
	} | null;
	addDraftImage?: (file: File) => string;
	versions?: DocumentVersions;
};

export type ToolbarOption = Pick<DropdownItem, "name" | "html" | "onClick"> & {
	active: boolean;
	button: HTMLElement | null;
	form?: boolean;
	command?: ToolSettings["command"];
	init(settings: ToolSettings): void;
	enable?(): void;
	disable?(): void;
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

const registeredOption = async <Key extends string, Option>(
	load: () => Promise<Partial<Record<Key, new (toolbar: Toolbar) => Option>>>,
	command: Key,
	toolbar: Toolbar,
) => {
	const module = await load();
	const OptionClass = module[command];
	if (!OptionClass)
		throw new Error(`Missing editor toolbar registration for ${command}`);
	return new OptionClass(toolbar);
};

const isFormCommand = (
	command: string | undefined,
): command is ToolbarFormCommand =>
	typeof command === "string" && Object.hasOwn(FORM_REGISTRY, command);

const createFrameCoalesced = (fn: () => void) => {
	let frameId: number | null = null;
	const scheduled = () => {
		if (frameId !== null) return;
		if (typeof requestAnimationFrame !== "function") {
			fn();
			return;
		}
		frameId = requestAnimationFrame(() => {
			frameId = null;
			fn();
		});
	};
	scheduled.cancel = () => {
		if (frameId !== null && typeof cancelAnimationFrame === "function") {
			cancelAnimationFrame(frameId);
			frameId = null;
		}
	};
	return scheduled;
};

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

const isCoarsePointer = () => {
	try {
		return Boolean(
			globalThis.window?.matchMedia?.("(pointer: coarse)")?.matches,
		);
	} catch {
		return false;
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

export const SAVED_HIDE_DELAY_MS = 2500;

export class Toolbar {
	declare document: ToolbarDocument;
	declare editor: Editor;
	declare kind: NonNullable<EditorDocumentAttributes["kind"]>;
	declare endpoints: EditorDocumentAttributes["endpoints"];
	declare aiCreate: boolean;
	declare publicLimited: boolean;
	declare error: HTMLElement | null;
	declare active: ToolbarOption | null;
	declare _destroyed: boolean;
	declare editorState: ReturnType<typeof createFrameCoalesced>;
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
	declare userManager: UserManager | null;
	declare markdownPastePrompt: MarkdownPastePrompt | null;
	declare aiStatus: DocumentAIStatus | null;
	declare bubbleMenu: SelectionBubbleMenu | null;
	declare slashCommands: SlashCommandMenu | null;
	declare imageUpload: ImageUploadController | null;
	declare imagePopover: ImagePopover | null;
	declare tablePopover: TablePopover | null;
	declare outline: DocumentOutline | null;
	declare _outlinePromise: Promise<DocumentOutline | null> | null;
	declare _findButton: HTMLButtonElement | null;
	declare _outlineButton: HTMLButtonElement | null;
	declare saveStatus: HTMLSpanElement | null;
	declare _saveState: DocumentSaveState;
	declare _saveHideTimer: ReturnType<typeof setTimeout> | null;
	declare _dropdowns: Dropdown[];
	declare _menuButtons: Record<string, HTMLButtonElement>;

	constructor(document: ToolbarDocument) {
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
		this.userManager = null;
		this.markdownPastePrompt = null;
		this.aiStatus = null;
		this.bubbleMenu = null;
		this.slashCommands = null;
		this.imageUpload = null;
		this.imagePopover = null;
		this.tablePopover = null;
		this.outline = null;
		this._outlinePromise = null;
		this._findButton = null;
		this._outlineButton = null;
		this.saveStatus = null;
		this._saveState = "idle";
		this._saveHideTimer = null;
		this._dropdowns = [];
		this._menuButtons = {};
		this.editorState = createFrameCoalesced(() => {
			void this._editorState();
		});
		this.windowClick = this._windowClick.bind(this);
		this.editorClick = this._editorClick.bind(this);
		this.editorKeydown = this._editorKeydown.bind(this);
		this.editorLinkEdit = this._editorLinkEdit.bind(this);
		this.formSubmit = this._formSubmit.bind(this);
		this.formKeydown = this._formKeydown.bind(this);
		this.submitFormOption = this._submitFormOption.bind(this);
		this.toggleForm = this._toggleForm.bind(this);
	}

	init() {
		this.element = document.createElement("div");
		this.element.tabIndex = -1;
		this.element.dataset.role = "toolbar";
		this.element.dataset.openForm = "false";
		this.element.className = `${STYLES.editor.toolbar.container[this.kind]} ${STYLES.editor.toolbar.iconContext}`;

		this._createTools();
		this.aiStatus = new DocumentAIStatus(this);
		this.aiStatus.init();
		this.markdownPastePrompt = new MarkdownPastePrompt(this);
		this.markdownPastePrompt.init();
		this.userManager = new UserManager(this);
		this.bubbleMenu = new SelectionBubbleMenu(this).init();
		this.slashCommands = new SlashCommandMenu(this).init();
		this.imageUpload = new ImageUploadController(this).init();
		this.imagePopover = new ImagePopover(this).init();
		this.tablePopover = new TablePopover(this).init();
		this.element.addEventListener("submit", this.formSubmit);
		this.element.addEventListener("keydown", this.formKeydown);
		this.editor.on("transaction", this.editorState);
		this.editorDom = this.editor.view.dom;
		this.editorDom.addEventListener("click", this.editorClick);
		this.editorDom.addEventListener("keydown", this.editorKeydown);
		this.editorDom.addEventListener("editor-link-edit", this.editorLinkEdit);
		document.addEventListener("click", this.windowClick, { capture: true });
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

	async _editorKeydown(event: KeyboardEvent) {
		if (!(event.ctrlKey || event.metaKey)) return;
		const key = event.key.toLowerCase();
		if (!event.altKey && !event.shiftKey && key === "k") {
			event.preventDefault();
			event.stopPropagation();
			await this.openForm("addLink");
		} else if (!event.altKey && !event.shiftKey && key === "f") {
			event.preventDefault();
			event.stopPropagation();
			await this.openFindReplace(false);
		} else if (key === "h" || (event.altKey && key === "f")) {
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
			form.openWithMode?.(showReplace);
		}
	}

	async toggleOutline() {
		if (this._destroyed || !this._outlineButton) return;
		if (this.outline) {
			this.outline.toggle();
			return;
		}
		if (!this._outlinePromise) {
			const trigger = this._outlineButton;
			this._outlinePromise = import("./options/documentOutline.ts")
				.then(({ DocumentOutline }) => {
					if (this._destroyed) return null;
					const outline = new DocumentOutline(this, trigger).init();
					this.outline = outline;
					return outline;
				})
				.finally(() => {
					this._outlinePromise = null;
				});
		}
		const outline = await this._outlinePromise;
		if (!this._destroyed && outline) {
			outline.show();
		}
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

	async _editorState() {
		if (this._destroyed || this.editor.isDestroyed) return;
		const { selection, storedMarks } = this.editor.state;
		const { $from } = selection;
		const marks = [...$from.marks()];
		if (selection.empty && storedMarks?.length) {
			marks.push(...storedMarks);
		}
		const attrs = $from.parent.attrs;

		const style = this.editor.getAttributes("textStyle");
		if (this.forms.setColor) {
			this.forms.setColor.setActiveColor?.(style.color);
		}
		if (this.forms.setFontFamily) {
			this.forms.setFontFamily.setActiveFontStyle?.(style.fontFamily);
		}

		const activeOptions = new Set(marks.map((mark) => mark.type.name));

		const image = this.editor.getAttributes("image");
		const onImage = Object.keys(image).length > 0;
		if (onImage) {
			activeOptions.add(`alignment:${image.alignment}`);
			activeOptions.add(`float:${image.float}`);
		}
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

		for (const [key, value] of Object.entries(attrs)) {
			if (value) activeOptions.add(`${key}:${value}`);
		}

		for (const node of [
			"bulletList",
			"orderedList",
			"taskList",
			"blockquote",
			"callout",
			"details",
		]) {
			if (this.editor.isActive(node)) activeOptions.add(node);
		}

		for (const [key, option] of Object.entries(this.options)) {
			const isActive =
				activeOptions.has(key) ||
				(option.name ? this.editor.isActive(option.name) : false);
			if (option.active !== isActive) {
				isActive ? option.enable?.() : option.disable?.();
			}
		}

		const can =
			typeof this.editor.can === "function" ? this.editor.can() : null;
		if (can) {
			this.toggles.undo?.setDisabled?.(!can.undo());
			this.toggles.redo?.setDisabled?.(!can.redo());
		}

		this._syncMenuTriggers(activeOptions, style);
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

	_syncMenuTriggers(
		activeOptions: Set<string>,
		style: Record<string, unknown>,
	) {
		const headingLevel = activeOptions.has("level:1")
			? "h1"
			: activeOptions.has("level:2")
				? "h2"
				: activeOptions.has("level:3")
					? "h3"
					: null;
		setMenuButtonState(
			this._menuButtons.headings,
			headingLevel !== null,
			headingLevel ?? "h1",
		);

		const activeList = activeOptions.has("bulletList")
			? "listUl"
			: activeOptions.has("orderedList")
				? "listOl"
				: activeOptions.has("taskList")
					? "checklist"
					: null;
		setMenuButtonState(
			this._menuButtons.lists,
			activeList !== null,
			activeList ?? "lists",
		);

		const activeAlign = activeOptions.has("textAlign:center")
			? "alignCenter"
			: activeOptions.has("textAlign:right")
				? "alignRight"
				: activeOptions.has("textAlign:justify")
					? "alignJustify"
					: null;
		setMenuButtonState(
			this._menuButtons.align,
			activeAlign !== null,
			activeAlign ?? "alignMenu",
		);

		const styleActive =
			activeOptions.has("underline") ||
			activeOptions.has("strike") ||
			activeOptions.has("code") ||
			activeOptions.has("superscript") ||
			activeOptions.has("subscript") ||
			Boolean(style.color) ||
			Boolean(style.fontFamily);
		setMenuButtonState(this._menuButtons.style, styleActive);

		setMenuButtonState(this._menuButtons.table, this.editor.isActive("table"));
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

	async _loadOption(command: ToolbarOptionCommand, settings: ToolSettings) {
		const option = await registeredOption<ToolbarOptionCommand, ToolbarOption>(
			OPTION_REGISTRY[command],
			command,
			this,
		);
		if (this._destroyed) return null;
		option.init(settings);
		return option;
	}

	_loadForm(command: ToolbarFormCommand) {
		this._loadingForms ??= {};
		const pending = this._loadingForms[command];
		if (pending) return pending;
		const load = registeredOption<ToolbarFormCommand, ToolbarForm>(
			FORM_REGISTRY[command],
			command,
			this,
		)
			.then((form) => {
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

	async _createTools() {
		const toolRow = document.createElement("div");
		toolRow.className = STYLES.editor.toolbar.section;
		toolRow.setAttribute("role", "toolbar");
		toolRow.setAttribute("aria-label", "Document formatting");

		const primaryTools = document.createElement("div");
		primaryTools.className = "contents";
		toolRow.appendChild(primaryTools);

		const menuTools = document.createElement("div");
		menuTools.className = "contents";
		menuTools.dataset.role = "toolbar-menus";
		toolRow.appendChild(menuTools);

		const utilityTools = document.createElement("div");
		utilityTools.className = "flex items-center gap-1.5 sm:gap-2 lg:ml-auto";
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
		findButton.title = "Find & Replace";
		findButton.setAttribute("aria-label", "Find & Replace");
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
		if (!this.document.draftOnly) {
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

		const [buttons, dropdownButtons, utilityButtons] = await Promise.all([
			Promise.all(TOOLBAR_TOOLS.map((tool) => this._createToolbarButton(tool))),
			Promise.all(
				Object.entries(TOOLBAR_MENUS).map(([key, menu]) =>
					this._createToolbarMenu(key, menu),
				),
			),
			Promise.all(
				TOOLBAR_UTILITY_TOOLS.map((tool) => this._createToolbarButton(tool)),
			),
		]);
		if (this._destroyed) return;
		primaryTools.append(...buttons.filter((button) => button !== null));
		menuTools.append(...dropdownButtons.filter((button) => button !== null));
		utilityTools.append(...utilityButtons.filter((button) => button !== null));
		void this._editorState();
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

	async _createToolbarButton(tool: ToolbarTool) {
		if (!this._toolAllowed(tool)) return null;

		const option = await this._loadOption(tool.command, tool);
		if (!option || this._destroyed) {
			option?.destroy?.();
			return null;
		}
		if (tool.name) {
			this.options[tool.name] = option;
		} else {
			this.toggles[tool.command] = option;
		}
		return option.button;
	}

	async _createToolbarMenu(key: string, menu: ToolbarMenu) {
		if ("command" in menu) return this._createToolbarButton(menu);
		const menuItems = menu.items.filter((item) => this._toolAllowed(item));
		const loadedItems = await Promise.all(
			menuItems.map((item) => this._loadOption(item.command, item)),
		);
		const items = loadedItems.filter(
			(item): item is ToolbarOption => item !== null,
		);
		if (this._destroyed) {
			items.forEach((item) => {
				item.destroy?.();
			});
			return null;
		}

		items.forEach((item) => {
			if (item.name) {
				this.options[item.name] = item;
			} else if (item.form && item.command) {
				this.toggles[item.command] = item;
			}
		});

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
					this.bubbleMenu?.hide();
					this.slashCommands?.hide();
					this.imagePopover?.hide();
					this.tablePopover?.hide();
					if (this.outline?.visible && !this.outline.docked) {
						this.outline.hide();
					}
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
		this.aiStatus?.destroy();
		this.markdownPastePrompt?.destroy();
		this.bubbleMenu?.destroy();
		this.slashCommands?.destroy();
		this.imageUpload?.destroy();
		this.imagePopover?.destroy();
		this.tablePopover?.destroy();
		this.outline?.destroy();
		this.outline = null;
		this._outlinePromise = null;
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
		if (this.userManager) {
			this.userManager.destroy();
		}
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
	}
}
