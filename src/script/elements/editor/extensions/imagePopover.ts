import {
	autoUpdate,
	computePosition,
	flip,
	offset,
	shift,
} from "@floating-ui/dom";
import type { Editor } from "@tiptap/core";
import { NodeSelection } from "@tiptap/pm/state";
import { STYLES } from "../../../generated/styles.mjs";
import { setIcon } from "../../../shared/icons.ts";
import {
	floatingViewportPadding,
	hidePopover,
	overlayHostFor,
	showPopover,
} from "../../../shared/popover.ts";
import { attachEditorUIEvents, type EditorUIContext } from "./ui.ts";

const WIDTH_PRESETS = [25, 50, 75, 100] as const;
const MIN_WIDTH = 10;
const MAX_WIDTH = 100;
const RESIZE_STEP = 5;

const isCoarsePointer = () => {
	try {
		return Boolean(
			globalThis.window?.matchMedia?.("(pointer: coarse)")?.matches,
		);
	} catch {
		return false;
	}
};

const snapWidth = (rawPercent: number): number => {
	const snapped = Math.round(rawPercent / RESIZE_STEP) * RESIZE_STEP;
	return Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, snapped));
};

const parseWidthPercent = (value: unknown): number => {
	const parsed = Number.parseInt(String(value ?? ""), 10);
	if (!Number.isFinite(parsed)) return 100;
	return Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, parsed));
};

const editorContentWidth = (editor: Editor, img: HTMLImageElement): number => {
	const dom = editor.view?.dom;
	if (dom) {
		const style = globalThis.getComputedStyle?.(dom);
		const padLeft = Number.parseFloat(style?.paddingLeft || "0") || 0;
		const padRight = Number.parseFloat(style?.paddingRight || "0") || 0;
		const inner =
			(dom.clientWidth || dom.getBoundingClientRect().width) -
			padLeft -
			padRight;
		if (inner > 0) return inner;
	}
	const parentWidth = img.parentElement?.clientWidth || 0;
	if (parentWidth > 0) return parentWidth;
	return img.getBoundingClientRect().width || 600;
};

interface SelectedImageContext {
	pos: number;
	target: HTMLElement;
	img: HTMLImageElement;
	attrs: {
		width?: string;
		alignment?: string;
		float?: string;
		alt?: string | null;
		caption?: string | null;
	};
}

interface ResizeDragState {
	edge: "left" | "right";
	pointerId: number;
	handle: HTMLButtonElement;
	target: HTMLElement;
	img: HTMLImageElement;
	pos: number;
	startX: number;
	startWidthPx: number;
	containerWidth: number;
	startPercent: number;
	currentPercent: number;
	centered: boolean;
}

export class ImagePopover {
	declare toolbar: EditorUIContext;
	declare editor: Editor;
	declare panel: HTMLDivElement | null;
	declare handlesLayer: HTMLDivElement | null;
	declare leftHandle: HTMLButtonElement | null;
	declare rightHandle: HTMLButtonElement | null;
	declare resizeBadge: HTMLSpanElement | null;
	declare liveRegion: HTMLDivElement | null;
	declare altRow: HTMLDivElement | null;
	declare altInput: HTMLInputElement | null;
	declare altButton: HTMLButtonElement | null;
	declare captionRow: HTMLDivElement | null;
	declare captionInput: HTMLInputElement | null;
	declare captionButton: HTMLButtonElement | null;
	declare buttons: Map<string, HTMLButtonElement>;
	declare visible: boolean;
	declare altOpen: boolean;
	declare captionOpen: boolean;
	declare _destroyed: boolean;
	declare _selectedPos: number | null;
	declare _selectedTarget: HTMLElement | null;
	declare _selectedImg: HTMLImageElement | null;
	declare _dismissedPos: number | null;
	declare _frameId: number | null;
	declare _positionCleanup: (() => void) | null;
	declare _resizeObserver: ResizeObserver | null;
	declare _drag: ResizeDragState | null;
	declare _announceTimer: ReturnType<typeof setTimeout> | null;
	declare _scheduleUpdate: () => void;
	declare _onKeydown: (event: KeyboardEvent) => void;
	declare _onPointerDownDoc: (event: PointerEvent) => void;
	declare _detachEditorEvents: (() => void) | null;
	declare _onEditorClick: (event: MouseEvent) => void;
	declare _onDragMove: (event: PointerEvent) => void;
	declare _onDragEnd: (event: PointerEvent) => void;

	constructor(toolbar: EditorUIContext) {
		this.toolbar = toolbar;
		this.editor = toolbar.editor;
		this.panel = null;
		this.handlesLayer = null;
		this.leftHandle = null;
		this.rightHandle = null;
		this.resizeBadge = null;
		this.liveRegion = null;
		this.altRow = null;
		this.altInput = null;
		this.altButton = null;
		this.captionRow = null;
		this.captionInput = null;
		this.captionButton = null;
		this.buttons = new Map();
		this.visible = false;
		this.altOpen = false;
		this.captionOpen = false;
		this._destroyed = false;
		this._selectedPos = null;
		this._selectedTarget = null;
		this._selectedImg = null;
		this._dismissedPos = null;
		this._frameId = null;
		this._positionCleanup = null;
		this._resizeObserver = null;
		this._drag = null;
		this._announceTimer = null;
		this._detachEditorEvents = null;

		this._scheduleUpdate = this._schedule.bind(this);
		this._onKeydown = this._handleKeydown.bind(this);
		this._onPointerDownDoc = this._handleDocumentPointerDown.bind(this);
		this._onEditorClick = (event: MouseEvent) => {
			const target = event.target as Element | null;
			if (target?.closest("img, figure[data-type='image']")) {
				this._dismissedPos = null;
				if (target.closest("figcaption") && !isCoarsePointer()) {
					this.update();
					if (this.visible && !this.captionOpen) {
						this._toggleCaptionEditor();
					}
					return;
				}
				this._schedule();
			}
		};
		this._onDragMove = this._handleDragMove.bind(this);
		this._onDragEnd = this._handleDragEnd.bind(this);
	}

	init() {
		if (this._destroyed || !this.editor.view?.dom) return this;
		this.panel = this._createPanel();
		this.handlesLayer = this._createHandlesLayer();
		this.liveRegion = document.createElement("div");
		this.liveRegion.className = "sr-only";
		this.liveRegion.setAttribute("aria-live", "polite");
		this.liveRegion.setAttribute("aria-atomic", "true");
		this.toolbar.element?.appendChild(this.liveRegion);

		this.editor.on("selectionUpdate", this._scheduleUpdate);
		this.editor.on("transaction", this._scheduleUpdate);
		this._detachEditorEvents = attachEditorUIEvents(this.editor, {
			click: (_view, event) => {
				this._onEditorClick(event);
				return false;
			},
		});
		document.addEventListener("keydown", this._onKeydown, { capture: true });
		document.addEventListener("pointerdown", this._onPointerDownDoc, {
			capture: true,
		});
		return this;
	}

	_createSeparator() {
		const sep = document.createElement("span");
		sep.setAttribute("role", "separator");
		sep.setAttribute("aria-orientation", "vertical");
		sep.className = "mx-0.5 h-5 w-px bg-base-light/60";
		return sep;
	}

	_createIconButton(
		id: string,
		icon: string,
		label: string,
		onClick: () => void,
		extraClass = "",
	) {
		const button = document.createElement("button");
		button.type = "button";
		button.dataset.action = id;
		button.dataset.active = "false";
		button.setAttribute("aria-label", label);
		button.title = label;
		button.className =
			`grid h-7 w-7 cursor-pointer place-items-center rounded-sm text-base-dark hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-kind-default data-[active=true]:bg-page-bg data-[active=true]:text-page-dark ${extraClass}`.trim();
		const iconEl = button.appendChild(document.createElement("span"));
		setIcon(iconEl, icon);
		button.addEventListener("click", (event) => {
			event.preventDefault();
			event.stopPropagation();
			onClick();
		});
		this.buttons.set(id, button);
		return button;
	}

	_createDeleteButton(label: string, onClick: () => void) {
		const button = document.createElement("button");
		button.type = "button";
		button.dataset.action = "delete";
		button.dataset.active = "false";
		button.setAttribute("aria-label", label);
		button.title = label;
		button.className =
			"group/toggle grid h-7 w-7 cursor-pointer place-items-center rounded-sm text-base-default/75 transition-colors hover:bg-base-bg hover:text-delete-default focus-visible:text-delete-default focus-visible:outline-2 focus-visible:outline-delete-default";
		const activeIcon = button.appendChild(document.createElement("span"));
		setIcon(
			activeIcon,
			"trash.active",
			`${STYLES.toggle.icon.active} col-start-1 row-start-1`,
		);
		const inactiveIcon = button.appendChild(document.createElement("span"));
		setIcon(
			inactiveIcon,
			"trash.inactive",
			`${STYLES.toggle.icon.inactive} col-start-1 row-start-1`,
		);
		button.addEventListener("click", (event) => {
			event.preventDefault();
			event.stopPropagation();
			onClick();
		});
		this.buttons.set("delete", button);
		return button;
	}

	_createTextButton(
		id: string,
		text: string,
		label: string,
		onClick: () => void,
	) {
		const button = document.createElement("button");
		button.type = "button";
		button.dataset.action = id;
		button.dataset.active = "false";
		button.setAttribute("aria-label", label);
		button.title = label;
		button.className =
			"inline-flex h-7 cursor-pointer items-center justify-center rounded-sm px-1.5 text-xs leading-none font-semibold tabular-nums text-base-dark hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-kind-default data-[active=true]:bg-page-bg data-[active=true]:text-page-dark";
		const span = button.appendChild(document.createElement("span"));
		span.className = "translate-y-[0.5px]";
		span.textContent = text;
		button.addEventListener("click", (event) => {
			event.preventDefault();
			event.stopPropagation();
			onClick();
		});
		this.buttons.set(id, button);
		return button;
	}

	_createPanel() {
		const panel = document.createElement("div");
		panel.popover = "manual";
		panel.dataset.role = "editor-image-popover";
		panel.setAttribute("role", "toolbar");
		panel.setAttribute("aria-label", "Image options");
		panel.className = `${STYLES.editor.toolbar.iconContext} flex-col gap-2 rounded-md bg-surface p-1 shadow-lg outline outline-base-light/60`;
		panel.addEventListener("pointerdown", (event) => {
			const target = event.target as Element | null;
			if (target?.closest("input, textarea")) return;
			event.preventDefault();
		});

		const row = document.createElement("div");
		row.className = "flex flex-wrap items-center gap-0.5";

		row.append(
			this._createIconButton(
				"align-left",
				"imageAlign.left",
				"Align left",
				() =>
					this._runOnSelected(() =>
						this.editor.chain().focus().setImageAlignment("left").run(),
					),
			),
			this._createIconButton(
				"align-center",
				"imageAlign.center",
				"Align center",
				() =>
					this._runOnSelected(() =>
						this.editor.chain().focus().setImageAlignment("center").run(),
					),
			),
			this._createIconButton(
				"align-right",
				"imageAlign.right",
				"Align right",
				() =>
					this._runOnSelected(() =>
						this.editor.chain().focus().setImageAlignment("right").run(),
					),
			),
			this._createSeparator(),
			this._createIconButton("float-left", "floatLeft", "Float left", () =>
				this._runOnSelected(() =>
					this.editor.chain().focus().setImageFloat("left").run(),
				),
			),
			this._createIconButton("float-right", "floatRight", "Float right", () =>
				this._runOnSelected(() =>
					this.editor.chain().focus().setImageFloat("right").run(),
				),
			),
			this._createSeparator(),
		);

		for (const width of WIDTH_PRESETS) {
			row.append(
				this._createTextButton(
					`width-${width}`,
					`${width}%`,
					`Set image width to ${width}%`,
					() =>
						this._runOnSelected(() => {
							this.editor.chain().focus().setImageWidthPercent(width).run();
							this._announce(`Image width ${width}%`);
						}),
				),
			);
		}

		const altBtn = this._createTextButton("alt", "Alt", "Edit alt text", () =>
			this._toggleAltEditor(),
		);
		altBtn.setAttribute("aria-expanded", "false");
		this.altButton = altBtn;

		const captionBtn = this._createTextButton(
			"caption",
			"Caption",
			"Edit caption",
			() => this._toggleCaptionEditor(),
		);
		captionBtn.setAttribute("aria-expanded", "false");
		this.captionButton = captionBtn;

		const deleteBtn = this._createDeleteButton("Delete image", () =>
			this._deleteSelectedImage(),
		);

		row.append(this._createSeparator(), altBtn, captionBtn, deleteBtn);

		const altRow = document.createElement("div");
		altRow.dataset.role = "image-alt-row";
		altRow.className =
			"hidden items-center gap-1.5 border-t border-base-light/50 px-1 pt-1.5 pb-0.5";

		const altInput = document.createElement("input");
		altInput.type = "text";
		altInput.dataset.role = "image-alt-input";
		altInput.maxLength = 500;
		altInput.placeholder = "Describe this image for screen readers…";
		altInput.setAttribute("aria-label", "Image alt text");
		altInput.className =
			"min-w-48 flex-1 rounded-sm border border-base-light bg-canvas px-2 py-1 text-xs text-base-dark focus:border-page-default focus:outline-none";
		altInput.addEventListener("keydown", (event) => {
			if (event.key === "Enter") {
				event.preventDefault();
				event.stopPropagation();
				this._saveAltText();
			} else if (event.key === "Escape") {
				event.preventDefault();
				event.stopPropagation();
				this._closeAltEditor(true);
			}
		});

		const saveAlt = document.createElement("button");
		saveAlt.type = "button";
		saveAlt.dataset.action = "save-alt";
		saveAlt.textContent = "Save";
		saveAlt.className =
			"cursor-pointer rounded-sm bg-page-solid px-2 py-1 text-xs font-semibold text-white hover:bg-page-solid-hover";
		saveAlt.addEventListener("click", (event) => {
			event.preventDefault();
			event.stopPropagation();
			this._saveAltText();
		});

		const cancelAlt = document.createElement("button");
		cancelAlt.type = "button";
		cancelAlt.dataset.action = "cancel-alt";
		cancelAlt.textContent = "Cancel";
		cancelAlt.className =
			"cursor-pointer rounded-sm px-2 py-1 text-xs font-semibold text-base-medium hover:bg-base-bg";
		cancelAlt.addEventListener("click", (event) => {
			event.preventDefault();
			event.stopPropagation();
			this._closeAltEditor(true);
		});

		altRow.append(altInput, saveAlt, cancelAlt);
		this.altRow = altRow;
		this.altInput = altInput;

		const captionRow = document.createElement("div");
		captionRow.dataset.role = "image-caption-row";
		captionRow.className =
			"hidden items-center gap-1.5 border-t border-base-light/50 px-1 pt-1.5 pb-0.5";

		const captionInput = document.createElement("input");
		captionInput.type = "text";
		captionInput.dataset.role = "image-caption-input";
		captionInput.maxLength = 500;
		captionInput.placeholder = "Write a caption…";
		captionInput.setAttribute("aria-label", "Image caption");
		captionInput.className =
			"min-w-48 flex-1 rounded-sm border border-base-light bg-canvas px-2 py-1 text-xs text-base-dark focus:border-page-default focus:outline-none";
		captionInput.addEventListener("keydown", (event) => {
			if (event.key === "Enter") {
				event.preventDefault();
				event.stopPropagation();
				this._saveCaption();
			} else if (event.key === "Escape") {
				event.preventDefault();
				event.stopPropagation();
				this._closeCaptionEditor(true);
			}
		});

		const saveCaption = document.createElement("button");
		saveCaption.type = "button";
		saveCaption.dataset.action = "save-caption";
		saveCaption.textContent = "Save";
		saveCaption.className =
			"cursor-pointer rounded-sm bg-page-solid px-2 py-1 text-xs font-semibold text-white hover:bg-page-solid-hover";
		saveCaption.addEventListener("click", (event) => {
			event.preventDefault();
			event.stopPropagation();
			this._saveCaption();
		});

		const cancelCaption = document.createElement("button");
		cancelCaption.type = "button";
		cancelCaption.dataset.action = "cancel-caption";
		cancelCaption.textContent = "Cancel";
		cancelCaption.className =
			"cursor-pointer rounded-sm px-2 py-1 text-xs font-semibold text-base-medium hover:bg-base-bg";
		cancelCaption.addEventListener("click", (event) => {
			event.preventDefault();
			event.stopPropagation();
			this._closeCaptionEditor(true);
		});

		captionRow.append(captionInput, saveCaption, cancelCaption);
		this.captionRow = captionRow;
		this.captionInput = captionInput;

		panel.append(row, altRow, captionRow);
		return panel;
	}

	_createHandlesLayer() {
		const layer = document.createElement("div");
		layer.popover = "manual";
		layer.dataset.role = "editor-image-handles";
		layer.className = "pointer-events-none fixed";

		const left = this._createResizeHandle("left");
		const right = this._createResizeHandle("right");

		const badge = document.createElement("span");
		badge.dataset.role = "image-resize-badge";
		badge.className =
			"pointer-events-none absolute top-1/2 left-1/2 hidden -translate-x-1/2 -translate-y-1/2 rounded-md bg-slate-900/85 px-2 py-1 font-sans text-xs font-semibold tabular-nums text-white shadow";

		layer.append(left, right, badge);
		this.leftHandle = left;
		this.rightHandle = right;
		this.resizeBadge = badge;
		return layer;
	}

	_createResizeHandle(edge: "left" | "right") {
		const handle = document.createElement("button");
		handle.type = "button";
		handle.dataset.role = "image-resize-handle";
		handle.dataset.edge = edge;
		handle.setAttribute(
			"aria-label",
			`Resize image from ${edge} edge. Drag or use Left and Right arrow keys.`,
		);
		handle.title = "Drag to resize image";
		handle.className = `image-resize-handle pointer-events-auto absolute top-1/2 -translate-y-1/2 ${
			edge === "left" ? "left-1.5" : "right-1.5"
		}`;

		handle.addEventListener("pointerdown", (event) =>
			this._startDrag(event, edge, handle),
		);
		handle.addEventListener("keydown", (event) =>
			this._handleResizeKeydown(event),
		);
		return handle;
	}

	_selectedContext(): SelectedImageContext | null {
		const { selection } = this.editor.state;
		if (
			!(selection instanceof NodeSelection) ||
			selection.node.type.name !== "image"
		) {
			return null;
		}
		const pos = selection.from;
		const dom = this.editor.view.nodeDOM(pos);
		if (!(dom instanceof HTMLElement)) return null;
		const img =
			dom.tagName === "IMG"
				? (dom as HTMLImageElement)
				: dom.querySelector("img");
		if (!img) return null;
		return {
			pos,
			target: dom,
			img,
			attrs: selection.node.attrs as SelectedImageContext["attrs"],
		};
	}

	_shouldShow(ctx: SelectedImageContext | null): ctx is SelectedImageContext {
		if (this._destroyed || this.editor.isDestroyed || !this.editor.isEditable) {
			return false;
		}
		if (isCoarsePointer()) return false;
		if (!ctx) return false;
		if (this.toolbar.element?.dataset.openForm !== "false") return false;
		if (
			document.querySelector(
				"[role='listbox'][data-visible='true'], [data-role='editor-link-popover']:popover-open, dialog[open]",
			)
		) {
			return false;
		}
		if (this._dismissedPos === ctx.pos) return false;
		this._dismissedPos = null;
		return true;
	}

	_schedule() {
		if (this._destroyed) return;
		if (this._drag) return;
		if (this._frameId !== null) return;
		if (typeof requestAnimationFrame !== "function") {
			this.update();
			return;
		}
		this._frameId = requestAnimationFrame(() => {
			this._frameId = null;
			this.update();
		});
	}

	update() {
		if (this._destroyed || !this.panel || !this.handlesLayer) return;
		const ctx = this._selectedContext();
		if (!this._shouldShow(ctx)) {
			this.hide();
			return;
		}

		const posChanged = this._selectedPos !== ctx.pos;
		this._selectedPos = ctx.pos;
		this._selectedTarget = ctx.target;
		this._selectedImg = ctx.img;
		if (posChanged && this.altOpen) {
			this._closeAltEditor(false);
		}
		if (posChanged && this.captionOpen) {
			this._closeCaptionEditor(false);
		}
		this._syncStates(ctx.attrs);
		this._show(ctx.img);
	}

	_syncStates(attrs: SelectedImageContext["attrs"]) {
		const floatVal = attrs.float || "none";
		const alignVal = floatVal === "none" ? attrs.alignment || "center" : null;
		const widthPercent = parseWidthPercent(attrs.width);
		const hasAlt = Boolean(String(attrs.alt || "").trim());
		const hasCaption = Boolean(String(attrs.caption || "").trim());

		const setActive = (id: string, active: boolean) => {
			const btn = this.buttons.get(id);
			if (!btn) return;
			const next = active ? "true" : "false";
			if (btn.dataset.active !== next) btn.dataset.active = next;
		};

		setActive("align-left", alignVal === "left");
		setActive("align-center", alignVal === "center");
		setActive("align-right", alignVal === "right");
		setActive("float-left", floatVal === "left");
		setActive("float-right", floatVal === "right");
		for (const preset of WIDTH_PRESETS) {
			setActive(`width-${preset}`, widthPercent === preset);
		}
		setActive("alt", hasAlt || this.altOpen);
		setActive("caption", hasCaption || this.captionOpen);
		if (this.altInput && !this.altOpen) {
			this.altInput.value = String(attrs.alt || "");
		}
		if (this.captionInput && !this.captionOpen) {
			this.captionInput.value = String(attrs.caption || "");
		}
	}

	_show(img: HTMLImageElement) {
		const panel = this.panel;
		const layer = this.handlesLayer;
		if (!panel || !layer) return;
		const host = overlayHostFor(img);
		if (layer.parentElement !== host) host.appendChild(layer);
		if (panel.parentElement !== host) host.appendChild(panel);
		showPopover(layer);
		showPopover(panel);
		this.visible = true;
		this._startPositioning(img);
	}

	_startPositioning(img: HTMLImageElement) {
		this._cleanupPositioning();
		const panel = this.panel;
		if (!panel) return;
		this._positionCleanup = autoUpdate(img, panel, () => {
			this._updatePositions(img);
		});
		if (typeof ResizeObserver === "function") {
			this._resizeObserver = new ResizeObserver(() => {
				this._updatePositions(img);
			});
			this._resizeObserver.observe(img);
		}
	}

	_updatePositions(img: HTMLImageElement) {
		const panel = this.panel;
		const layer = this.handlesLayer;
		if (this._destroyed || !panel || !layer || !this.visible) return;
		const rect = img.getBoundingClientRect();
		const hasRect = rect.width > 0 || rect.height > 0;
		const viewportHeight =
			globalThis.window?.innerHeight || document.documentElement.clientHeight;
		if (
			hasRect &&
			viewportHeight > 0 &&
			(rect.bottom < 0 || rect.top > viewportHeight)
		) {
			this.hide();
			return;
		}

		if (hasRect) {
			Object.assign(layer.style, {
				left: `${Math.round(rect.left)}px`,
				top: `${Math.round(rect.top)}px`,
				width: `${Math.round(rect.width)}px`,
				height: `${Math.round(rect.height)}px`,
			});
		}

		const padding = floatingViewportPadding(this.toolbar.element);
		void computePosition(img, panel, {
			placement: "top",
			strategy: "fixed",
			middleware: [
				offset(8),
				flip({ padding }),
				shift({ padding, crossAxis: true }),
			],
		})
			.then(({ x, y }) => {
				if (this._destroyed || !this.panel || !this.visible) return;
				Object.assign(this.panel.style, {
					left: `${Math.round(x)}px`,
					top: `${Math.round(y)}px`,
				});
			})
			.catch(() => {});
	}

	_cleanupPositioning() {
		this._positionCleanup?.();
		this._positionCleanup = null;
		this._resizeObserver?.disconnect();
		this._resizeObserver = null;
	}

	_ensureImageSelection() {
		if (this._selectedPos === null) return false;
		const node = this.editor.state.doc.nodeAt(this._selectedPos);
		if (node?.type.name !== "image") return false;
		const { selection } = this.editor.state;
		if (
			!(selection instanceof NodeSelection) ||
			selection.from !== this._selectedPos
		) {
			this.editor.view.dispatch(
				this.editor.state.tr.setSelection(
					NodeSelection.create(this.editor.state.doc, this._selectedPos),
				),
			);
		}
		return true;
	}

	_runOnSelected(action: () => void) {
		if (!this._ensureImageSelection()) return;
		action();
		this.update();
	}

	_toggleAltEditor() {
		if (this.altOpen) {
			this._closeAltEditor(true);
			return;
		}
		if (this.captionOpen) {
			this._closeCaptionEditor(false);
		}
		const ctx = this._selectedContext();
		if (!ctx || !this.altRow || !this.altInput) return;
		this.altOpen = true;
		this.altInput.value = String(ctx.attrs.alt || "");
		this.altRow.classList.remove("hidden");
		this.altRow.classList.add("flex");
		this.altButton?.setAttribute("aria-expanded", "true");
		this._syncStates(ctx.attrs);
		if (this._selectedImg) this._updatePositions(this._selectedImg);
		this.altInput.focus();
		this.altInput.select();
	}

	_closeAltEditor(refocusEditor: boolean) {
		this.altOpen = false;
		this.altRow?.classList.add("hidden");
		this.altRow?.classList.remove("flex");
		this.altButton?.setAttribute("aria-expanded", "false");
		const ctx = this._selectedContext();
		if (ctx) {
			this._syncStates(ctx.attrs);
		}
		if (this._selectedImg && this.visible) {
			this._updatePositions(this._selectedImg);
		}
		if (refocusEditor && !this.editor.isDestroyed) {
			this._ensureImageSelection();
			this.editor.commands.focus();
		}
	}

	_saveAltText() {
		if (!this.altInput) return;
		const value = this.altInput.value;
		this._runOnSelected(() => {
			this.editor.commands.setImageAlt(value);
		});
		this._closeAltEditor(true);
	}

	_toggleCaptionEditor() {
		if (this.captionOpen) {
			this._closeCaptionEditor(true);
			return;
		}
		if (this.altOpen) {
			this._closeAltEditor(false);
		}
		const ctx = this._selectedContext();
		if (!ctx || !this.captionRow || !this.captionInput) return;
		this.captionOpen = true;
		this.captionInput.value = String(ctx.attrs.caption || "");
		this.captionRow.classList.remove("hidden");
		this.captionRow.classList.add("flex");
		this.captionButton?.setAttribute("aria-expanded", "true");
		this._syncStates(ctx.attrs);
		if (this._selectedImg) this._updatePositions(this._selectedImg);
		this.captionInput.focus();
		this.captionInput.select();
	}

	_closeCaptionEditor(refocusEditor: boolean) {
		this.captionOpen = false;
		this.captionRow?.classList.add("hidden");
		this.captionRow?.classList.remove("flex");
		this.captionButton?.setAttribute("aria-expanded", "false");
		const ctx = this._selectedContext();
		if (ctx) {
			this._syncStates(ctx.attrs);
		}
		if (this._selectedImg && this.visible) {
			this._updatePositions(this._selectedImg);
		}
		if (refocusEditor && !this.editor.isDestroyed) {
			this._ensureImageSelection();
			this.editor.commands.focus();
		}
	}

	_saveCaption() {
		if (!this.captionInput) return;
		const value = this.captionInput.value;
		const hasCaption = Boolean(value.trim());
		this._runOnSelected(() => {
			this.editor.commands.setImageCaption(value);
		});
		this._announce(
			hasCaption ? "Image caption updated" : "Image caption removed",
		);
		this._closeCaptionEditor(true);
	}

	_deleteSelectedImage() {
		if (!this._ensureImageSelection()) return;
		this.hide();
		this.editor.chain().focus().deleteSelection().run();
	}

	_startDrag(
		event: PointerEvent,
		edge: "left" | "right",
		handle: HTMLButtonElement,
	) {
		if (event.button !== 0 || this._destroyed) return;
		const ctx = this._selectedContext();
		if (!ctx) return;

		event.preventDefault();
		event.stopPropagation();

		const imgRect = ctx.img.getBoundingClientRect();
		const containerWidth = editorContentWidth(this.editor, ctx.img);
		const startPercent = parseWidthPercent(ctx.attrs.width);
		const startWidthPx =
			imgRect.width > 0 ? imgRect.width : (containerWidth * startPercent) / 100;
		const centered =
			(ctx.attrs.float || "none") === "none" &&
			(ctx.attrs.alignment || "center") === "center";

		this._drag = {
			edge,
			pointerId: event.pointerId,
			handle,
			target: ctx.target,
			img: ctx.img,
			pos: ctx.pos,
			startX: event.clientX,
			startWidthPx,
			containerWidth,
			startPercent,
			currentPercent: startPercent,
			centered,
		};

		handle.classList.add("dragging");
		document.body.style.cursor = "ew-resize";
		if (this.resizeBadge) {
			this.resizeBadge.textContent = `${startPercent}%`;
			this.resizeBadge.classList.remove("hidden");
		}
		try {
			handle.setPointerCapture?.(event.pointerId);
		} catch {
			// Fallback to document pointer listeners below.
		}
		document.addEventListener("pointermove", this._onDragMove);
		document.addEventListener("pointerup", this._onDragEnd);
		document.addEventListener("pointercancel", this._onDragEnd);
	}

	_handleDragMove(event: PointerEvent) {
		const drag = this._drag;
		if (!drag) return;
		const rawDelta =
			drag.edge === "right"
				? event.clientX - drag.startX
				: drag.startX - event.clientX;
		const deltaWidth = drag.centered ? rawDelta * 2 : rawDelta;
		const nextWidthPx = drag.startWidthPx + deltaWidth;
		const nextPercent = snapWidth((nextWidthPx / drag.containerWidth) * 100);
		if (nextPercent !== drag.currentPercent) {
			drag.currentPercent = nextPercent;
			drag.target.style.width = `${nextPercent}%`;
			if (this.resizeBadge) {
				this.resizeBadge.textContent = `${nextPercent}%`;
			}
			this._updatePositions(drag.img);
		}
	}

	_handleDragEnd(event: PointerEvent) {
		const drag = this._drag;
		if (!drag) return;
		this._drag = null;

		document.removeEventListener("pointermove", this._onDragMove);
		document.removeEventListener("pointerup", this._onDragEnd);
		document.removeEventListener("pointercancel", this._onDragEnd);
		drag.handle.classList.remove("dragging");
		document.body.style.cursor = "";
		try {
			if (drag.handle.hasPointerCapture?.(drag.pointerId)) {
				drag.handle.releasePointerCapture(drag.pointerId);
			}
		} catch {
			// Ignore capture release errors on detached handles.
		}
		this.resizeBadge?.classList.add("hidden");

		const cancelled = event.type === "pointercancel";
		if (cancelled) {
			drag.target.style.width = `${drag.startPercent}%`;
			this._updatePositions(drag.img);
			return;
		}

		if (
			drag.currentPercent !== drag.startPercent &&
			!this._destroyed &&
			!this.editor.isDestroyed
		) {
			this._selectedPos = drag.pos;
			if (this._ensureImageSelection()) {
				this.editor.commands.setImageWidthPercent(drag.currentPercent);
				this._announce(`Image width ${drag.currentPercent}%`);
			}
		}
		this.update();
	}

	_handleResizeKeydown(event: KeyboardEvent) {
		const delta =
			event.key === "ArrowRight" || event.key === "ArrowUp"
				? RESIZE_STEP
				: event.key === "ArrowLeft" || event.key === "ArrowDown"
					? -RESIZE_STEP
					: 0;
		if (!delta) return;
		event.preventDefault();
		event.stopPropagation();
		const ctx = this._selectedContext();
		if (!ctx) return;
		const next = snapWidth(parseWidthPercent(ctx.attrs.width) + delta);
		this._runOnSelected(() => {
			this.editor.commands.setImageWidthPercent(next);
			this._announce(`Image width ${next}%`);
		});
	}

	_handleKeydown(event: KeyboardEvent) {
		if (!this.visible || event.key !== "Escape") return;
		if (this.altOpen) {
			event.preventDefault();
			event.stopPropagation();
			this._closeAltEditor(true);
			return;
		}
		if (this.captionOpen) {
			event.preventDefault();
			event.stopPropagation();
			this._closeCaptionEditor(true);
			return;
		}
		event.preventDefault();
		event.stopPropagation();
		this._dismissedPos = this._selectedPos;
		this.hide();
		if (!this.editor.isDestroyed) this.editor.commands.focus();
	}

	_handleDocumentPointerDown(event: PointerEvent) {
		if (!this.visible) return;
		const target = event.target as Node | null;
		if (!target) return;
		if (
			this.panel?.contains(target) ||
			this.handlesLayer?.contains(target) ||
			this._selectedTarget?.contains(target) ||
			this._selectedImg?.contains(target)
		) {
			return;
		}
		if (this.altOpen) {
			this._closeAltEditor(false);
		}
		if (this.captionOpen) {
			this._closeCaptionEditor(false);
		}
		if (!this.editor.view.dom.contains(target)) {
			this.hide();
		}
	}

	_announce(message: string) {
		if (!this.liveRegion) return;
		this.liveRegion.textContent = message;
		if (this._announceTimer !== null) clearTimeout(this._announceTimer);
		this._announceTimer = setTimeout(() => {
			this._announceTimer = null;
			if (this.liveRegion) this.liveRegion.textContent = "";
		}, 1200);
	}

	hide() {
		if (this._drag) {
			document.removeEventListener("pointermove", this._onDragMove);
			document.removeEventListener("pointerup", this._onDragEnd);
			document.removeEventListener("pointercancel", this._onDragEnd);
			this._drag.handle.classList.remove("dragging");
			document.body.style.cursor = "";
			this._drag = null;
		}
		if (!this.visible && !this._positionCleanup) return;
		this.visible = false;
		this.altOpen = false;
		this.altRow?.classList.add("hidden");
		this.altRow?.classList.remove("flex");
		this.altButton?.setAttribute("aria-expanded", "false");
		this.captionOpen = false;
		this.captionRow?.classList.add("hidden");
		this.captionRow?.classList.remove("flex");
		this.captionButton?.setAttribute("aria-expanded", "false");
		this.resizeBadge?.classList.add("hidden");
		this._cleanupPositioning();
		hidePopover(this.panel);
		hidePopover(this.handlesLayer);
		this._selectedPos = null;
		this._selectedTarget = null;
		this._selectedImg = null;
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		if (this._frameId !== null && typeof cancelAnimationFrame === "function") {
			cancelAnimationFrame(this._frameId);
			this._frameId = null;
		}
		if (this._announceTimer !== null) {
			clearTimeout(this._announceTimer);
			this._announceTimer = null;
		}
		this.hide();
		this.editor.off("selectionUpdate", this._scheduleUpdate);
		this.editor.off("transaction", this._scheduleUpdate);
		this._detachEditorEvents?.();
		this._detachEditorEvents = null;
		document.removeEventListener("keydown", this._onKeydown, { capture: true });
		document.removeEventListener("pointerdown", this._onPointerDownDoc, {
			capture: true,
		});
		this.panel?.remove();
		this.handlesLayer?.remove();
		this.liveRegion?.remove();
		this.panel = null;
		this.handlesLayer = null;
		this.leftHandle = null;
		this.rightHandle = null;
		this.resizeBadge = null;
		this.liveRegion = null;
		this.altRow = null;
		this.altInput = null;
		this.altButton = null;
		this.captionRow = null;
		this.captionInput = null;
		this.captionButton = null;
		this.buttons.clear();
	}
}
