import {
	autoUpdate,
	computePosition,
	flip,
	offset,
	shift,
} from "@floating-ui/dom";
import type { Editor } from "@tiptap/core";
import {
	hidePopover,
	overlayHostFor,
	showPopover,
} from "../../../shared/popover.ts";
import { attachEditorUIEvents } from "./ui.ts";

export interface CaretSuggestionPopupConfig {
	editor: Editor;
	padding: number;
	fallbackCoords?: boolean;
	roundCoordinates?: boolean;
	manageAriaExpanded?: boolean;
	keydownMode: "editorUI" | "capture";
	onPositionError?: (error: unknown, popup: HTMLDivElement | null) => void;
	getItemCount: () => number;
	onMove: (direction: 1 | -1) => void;
	onSelect: () => void;
	onDismiss: () => void;
	onOptionClick: (index: number) => void;
}

export interface CaretSuggestionPopupMountOptions {
	id: string;
	role: string;
	kind?: string;
	ariaLabel: string;
	className: string;
}

export class CaretSuggestionPopup {
	declare _config: CaretSuggestionPopupConfig;
	declare element: HTMLDivElement | null;
	declare _destroyed: boolean;
	declare _positionCleanup: (() => void) | null;
	declare _detachEditorEvents: (() => void) | null;
	declare _editorDom: HTMLElement | null;
	declare _onPopupPointerDown: (event: PointerEvent) => void;
	declare _onPopupClick: (event: MouseEvent) => void;
	declare _onDocumentPointerDown: (event: PointerEvent) => void;
	declare _onCaptureKeydown: (event: KeyboardEvent) => void;

	constructor(config: CaretSuggestionPopupConfig) {
		this._config = config;
		this.element = null;
		this._destroyed = false;
		this._positionCleanup = null;
		this._detachEditorEvents = null;
		this._editorDom = null;

		this._onPopupPointerDown = (event: PointerEvent) => {
			event.preventDefault();
		};
		this._onPopupClick = (event: MouseEvent) => {
			this.handleClick(event);
		};
		this._onDocumentPointerDown = (event: PointerEvent) => {
			this._handleDocumentPointerDown(event);
		};
		this._onCaptureKeydown = (event: KeyboardEvent) => {
			this.handleKeydown(event);
		};
	}

	get isPositioning(): boolean {
		return this._positionCleanup !== null;
	}

	mount(options: CaretSuggestionPopupMountOptions): HTMLDivElement | null {
		const { editor, keydownMode, manageAriaExpanded } = this._config;
		if (this._destroyed || !editor.view?.dom) return null;

		const popup = document.createElement("div");
		popup.id = options.id;
		popup.popover = "manual";
		popup.dataset.role = options.role;
		if (options.kind) popup.dataset.kind = options.kind;
		popup.dataset.visible = "false";
		popup.setAttribute("role", "listbox");
		popup.setAttribute("aria-label", options.ariaLabel);
		popup.className = options.className;
		overlayHostFor(editor.view.dom).appendChild(popup);
		this.element = popup;
		this._editorDom = editor.view.dom;

		if (manageAriaExpanded) {
			editor.view.dom.setAttribute("aria-controls", popup.id);
			editor.view.dom.setAttribute("aria-expanded", "false");
			editor.view.dom.setAttribute("aria-haspopup", "listbox");
		}

		if (keydownMode === "editorUI") {
			this._detachEditorEvents = attachEditorUIEvents(editor, {
				keydown: (_view, event) => this.handleKeydown(event),
			});
		} else {
			editor.view.dom.addEventListener("keydown", this._onCaptureKeydown, true);
		}
		popup.addEventListener("pointerdown", this._onPopupPointerDown);
		popup.addEventListener("click", this._onPopupClick);
		return popup;
	}

	isOpen(): boolean {
		const popup = this.element;
		if (!popup) return false;
		if (popup.classList?.contains?.("hidden")) return false;
		if (popup.dataset?.visible === "false") return false;
		return true;
	}

	show(
		nodes: Node[],
		focusedIndex: number,
		caretPos: number,
		{ requireConnected = false } = {},
	) {
		const popup = this.element;
		if (this._destroyed || !popup) return;
		if (requireConnected && !popup.isConnected) return;

		const { editor, manageAriaExpanded } = this._config;
		const host = overlayHostFor(editor.view.dom);
		if (popup.parentElement !== host) {
			host.appendChild(popup);
		}
		popup.replaceChildren(...nodes);
		popup.classList.remove("hidden");
		popup.dataset.visible = "true";
		showPopover(popup);
		if (manageAriaExpanded) {
			editor.view.dom.setAttribute("aria-expanded", "true");
		}
		const focused = popup.querySelector<HTMLElement>(
			`[data-index='${focusedIndex}']`,
		);
		if (focused) {
			editor.view.dom.setAttribute("aria-activedescendant", focused.id);
			focused.scrollIntoView?.({ block: "nearest" });
		} else if (manageAriaExpanded) {
			editor.view.dom.removeAttribute("aria-activedescendant");
		}
		globalThis.document?.addEventListener(
			"pointerdown",
			this._onDocumentPointerDown,
			{ capture: true },
		);
		this._startPositioning(caretPos);
	}

	_startPositioning(caretPos: number) {
		const popup = this.element;
		if (this._destroyed || !popup?.isConnected) return;
		this._cleanupPositioning();

		const {
			editor,
			padding,
			fallbackCoords,
			roundCoordinates,
			onPositionError,
		} = this._config;
		const contextElement = editor.view.dom;
		const reference = {
			contextElement,
			getBoundingClientRect: () => {
				if (fallbackCoords) {
					try {
						const coords = editor.view.coordsAtPos(caretPos);
						const height = Math.max(1, coords.bottom - coords.top);
						return {
							x: coords.left,
							y: coords.top,
							top: coords.top,
							left: coords.left,
							right: coords.left,
							bottom: coords.top + height,
							width: 0,
							height,
						};
					} catch {
						return {
							x: 0,
							y: 0,
							top: 0,
							left: 0,
							right: 0,
							bottom: 0,
							width: 0,
							height: 0,
						};
					}
				}
				const coordinates = editor.view.coordsAtPos(caretPos);
				return {
					x: coordinates.left,
					y: coordinates.top,
					top: coordinates.top,
					left: coordinates.left,
					right: coordinates.left,
					bottom: coordinates.bottom,
					width: 0,
					height: coordinates.bottom - coordinates.top,
				};
			},
		};

		this._positionCleanup = autoUpdate(reference, popup, () => {
			void computePosition(reference, popup, {
				placement: "bottom-start",
				strategy: "fixed",
				middleware: [offset(4), shift({ padding }), flip({ padding })],
			})
				.then(({ x, y }) => {
					if (
						this._destroyed ||
						!this.element?.isConnected ||
						this.element.dataset.visible !== "true"
					) {
						return;
					}
					Object.assign(this.element.style, {
						left: `${roundCoordinates ? Math.round(x) : x}px`,
						top: `${roundCoordinates ? Math.round(y) : y}px`,
					});
				})
				.catch((error) => {
					if (this._destroyed) return;
					onPositionError?.(error, this.element);
				});
		});
	}

	_cleanupPositioning() {
		this._positionCleanup?.();
		this._positionCleanup = null;
	}

	handleKeydown(event: KeyboardEvent): boolean {
		if (!this.isOpen()) return false;
		if (event.key === "Escape") {
			event.preventDefault();
			event.stopPropagation?.();
			this._config.onDismiss();
			return true;
		}
		const count = this._config.getItemCount();
		if (count > 0 && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
			event.preventDefault();
			event.stopPropagation?.();
			this._config.onMove(event.key === "ArrowDown" ? 1 : -1);
			return true;
		}
		if (count > 0 && (event.key === "Enter" || event.key === "Tab")) {
			event.preventDefault();
			event.stopPropagation?.();
			this._config.onSelect();
			return true;
		}
		return false;
	}

	handleClick(event: MouseEvent) {
		const button = (event.target as Element | null)?.closest<HTMLElement>(
			"[role='option'][data-index]",
		);
		if (!button) return;
		this._config.onOptionClick(Number(button.dataset.index));
	}

	_handleDocumentPointerDown(event: PointerEvent) {
		const target = event.target as globalThis.Node | null;
		if (!target) return;
		if (
			this.element?.contains(target) ||
			this._config.editor.view.dom.contains(target)
		) {
			return;
		}
		this._config.onDismiss();
	}

	hide() {
		this._cleanupPositioning();
		globalThis.document?.removeEventListener(
			"pointerdown",
			this._onDocumentPointerDown,
			{ capture: true },
		);
		hidePopover(this.element);
		this.element?.classList.add("hidden");
		if (this.element) this.element.dataset.visible = "false";
		const { editor, manageAriaExpanded } = this._config;
		if (manageAriaExpanded) {
			editor.view?.dom?.setAttribute("aria-expanded", "false");
			editor.view?.dom?.removeAttribute("aria-activedescendant");
		} else if (
			this.element &&
			editor.view?.dom
				?.getAttribute?.("aria-activedescendant")
				?.startsWith(this.element.id)
		) {
			editor.view.dom.removeAttribute("aria-activedescendant");
		}
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this._cleanupPositioning();
		globalThis.document?.removeEventListener(
			"pointerdown",
			this._onDocumentPointerDown,
			{ capture: true },
		);
		this._detachEditorEvents?.();
		this._detachEditorEvents = null;
		const editorDom = this._editorDom ?? this._config.editor.view?.dom ?? null;
		if (this._config.keydownMode === "capture") {
			editorDom?.removeEventListener("keydown", this._onCaptureKeydown, true);
		}
		this.element?.removeEventListener("pointerdown", this._onPopupPointerDown);
		this.element?.removeEventListener("click", this._onPopupClick);
		hidePopover(this.element);
		if (
			!this._config.manageAriaExpanded &&
			this.element &&
			editorDom
				?.getAttribute?.("aria-activedescendant")
				?.startsWith(this.element.id)
		) {
			editorDom.removeAttribute("aria-activedescendant");
		}
		this.element?.remove();
		this.element = null;
		if (this._config.manageAriaExpanded) {
			editorDom?.removeAttribute("aria-controls");
			editorDom?.removeAttribute("aria-expanded");
			editorDom?.removeAttribute("aria-haspopup");
			editorDom?.removeAttribute("aria-activedescendant");
		}
		this._editorDom = null;
	}
}
