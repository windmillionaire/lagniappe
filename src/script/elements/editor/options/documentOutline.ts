import {
	autoUpdate,
	computePosition,
	flip,
	offset,
	shift,
} from "@floating-ui/dom";
import type { Editor } from "@tiptap/core";
import type { Node as ProseMirrorNode } from "@tiptap/pm/model";
import { STYLES } from "../../../generated/styles.mjs";
import { setIcon } from "../../../shared/icons.ts";
import {
	hidePopover,
	overlayHostFor,
	showPopover,
} from "../../../shared/popover.ts";
import { expandEnclosingDetails } from "../extensions/details.ts";
import type { EditorUIContext } from "../extensions/ui.ts";

export interface OutlineHeading {
	pos: number;
	level: number;
	text: string;
}

const FOCUS_DOCK_MIN_WIDTH = 1440;
const FOCUS_COLUMN_PX = 1024;
const SCROLL_GAP_BELOW_TOOLBAR_PX = 16;
const SCROLL_ACTIVE_MARGIN_PX = 32;
const CLICK_LOCK_MS = 650;

const isCoarsePointer = () => {
	try {
		return Boolean(
			globalThis.window?.matchMedia?.("(pointer: coarse)")?.matches,
		);
	} catch {
		return false;
	}
};

const prefersReducedMotion = () => {
	try {
		return Boolean(
			globalThis.window?.matchMedia?.("(prefers-reduced-motion: reduce)")
				?.matches,
		);
	} catch {
		return false;
	}
};

export const extractHeadings = (doc: ProseMirrorNode): OutlineHeading[] => {
	const headings: OutlineHeading[] = [];
	doc.descendants((node, pos) => {
		if (node.type.name !== "heading") return true;
		const text = node.textContent.trim();
		if (text) {
			const level = Number(node.attrs?.level) || 1;
			headings.push({ pos, level, text });
		}
		return false;
	});
	return headings;
};

const headingSignature = (headings: OutlineHeading[]) =>
	headings
		.map((item) => `${item.pos}:${item.level}:${item.text}`)
		.join("\u001f");

const headingElementAt = (editor: Editor, pos: number): HTMLElement | null => {
	if (editor.isDestroyed || !editor.view) return null;
	const nodeDom = editor.view.nodeDOM(pos);
	if (nodeDom instanceof HTMLElement) return nodeDom;
	try {
		const domAt = editor.view.domAtPos(
			Math.min(pos + 1, editor.state.doc.content.size),
		);
		const el =
			domAt.node instanceof Element ? domAt.node : domAt.node.parentElement;
		return el?.closest<HTMLElement>("h1, h2, h3, h4, h5, h6") ?? null;
	} catch {
		return null;
	}
};

export class DocumentOutline {
	declare toolbar: EditorUIContext;
	declare editor: Editor;
	declare trigger: HTMLButtonElement;
	declare panel: HTMLElement | null;
	declare listEl: HTMLUListElement | null;
	declare emptyEl: HTMLParagraphElement | null;
	declare visible: boolean;
	declare docked: boolean;
	declare _destroyed: boolean;
	declare _headings: OutlineHeading[];
	declare _signature: string;
	declare _activePos: number | null;
	declare _lockedPos: number | null;
	declare _lockTimer: ReturnType<typeof setTimeout> | null;
	declare _updateFrame: number | null;
	declare _scrollFrame: number | null;
	declare _positionCleanup: (() => void) | null;
	declare _scrollContainer: HTMLElement | Window | null;
	declare _onEditorChange: () => void;
	declare _onSelectionChange: () => void;
	declare _onResize: () => void;
	declare _onScroll: () => void;
	declare _onManualScroll: () => void;
	declare _onKeydown: (event: KeyboardEvent) => void;
	declare _onPointerDownDoc: (event: PointerEvent) => void;
	declare _onFullscreenChange: () => void;

	constructor(toolbar: EditorUIContext, trigger: HTMLButtonElement) {
		this.toolbar = toolbar;
		this.editor = toolbar.editor;
		this.trigger = trigger;
		this.panel = null;
		this.listEl = null;
		this.emptyEl = null;
		this.visible = false;
		this.docked = false;
		this._destroyed = false;
		this._headings = [];
		this._signature = "";
		this._activePos = null;
		this._lockedPos = null;
		this._lockTimer = null;
		this._updateFrame = null;
		this._scrollFrame = null;
		this._positionCleanup = null;
		this._scrollContainer = null;

		this._onEditorChange = () => this._scheduleRefresh();
		this._onSelectionChange = () => {
			this._clearActiveLock();
			this._syncActiveFromSelection();
		};
		this._onResize = () => {
			if (this.visible) this._position();
		};
		this._onScroll = () => this._scheduleScrollSync();
		this._onManualScroll = () => this._clearActiveLock();
		this._onKeydown = (event: KeyboardEvent) =>
			this._handleDocumentKeydown(event);
		this._onPointerDownDoc = (event: PointerEvent) =>
			this._handleOutsidePointerDown(event);
		this._onFullscreenChange = () => {
			if (this.visible) this._position();
		};
	}

	init() {
		if (this._destroyed) return this;
		this.panel = this._createPanel();
		this.toolbar.element.addEventListener(
			"editor-fullscreen-change",
			this._onFullscreenChange,
		);
		return this;
	}

	_createPanel() {
		const panel = document.createElement("nav");
		panel.popover = "manual";
		panel.dataset.role = "editor-outline-popover";
		panel.dataset.docked = "false";
		panel.setAttribute("aria-label", "Document outline");
		panel.className = `${STYLES.editor.toolbar.iconContext} w-64 max-w-[calc(100vw-1rem)] max-h-80 flex-col gap-1.5 overflow-y-auto rounded-md bg-surface p-2.5 shadow-lg outline outline-base-light/60`;

		const header = document.createElement("div");
		header.className =
			"flex items-center justify-between gap-2 border-b border-base-light/40 pb-1.5";

		const title = document.createElement("span");
		title.className =
			"pl-1 text-[11px] font-semibold tracking-wider uppercase text-base-medium";
		title.textContent = "Outline";

		const closeBtn = document.createElement("button");
		closeBtn.type = "button";
		closeBtn.dataset.action = "close-outline";
		closeBtn.setAttribute("aria-label", "Close outline");
		closeBtn.title = "Close outline (Escape)";
		closeBtn.className =
			"grid h-6 w-6 cursor-pointer place-items-center rounded-sm text-base-medium hover:bg-base-bg hover:text-base-dark focus-visible:outline-2 focus-visible:outline-kind-default";
		const closeIcon = closeBtn.appendChild(document.createElement("span"));
		setIcon(closeIcon, "close");
		closeBtn.addEventListener("click", (event) => {
			event.preventDefault();
			event.stopPropagation();
			this.hide();
			if (!this.editor.isDestroyed) this.editor.commands.focus();
		});

		header.append(title, closeBtn);

		const list = document.createElement("ul");
		list.dataset.role = "outline-list";
		list.className = "m-0 flex list-none flex-col gap-0.5 p-0";
		list.addEventListener("keydown", (event) => this._handleListKeydown(event));
		this.listEl = list;

		const empty = document.createElement("p");
		empty.dataset.role = "outline-empty";
		empty.className = "m-0 px-1.5 py-2 text-xs text-base-medium";
		empty.textContent = "Add a heading to see the outline.";
		empty.hidden = true;
		this.emptyEl = empty;

		panel.append(header, list, empty);
		return panel;
	}

	toggle() {
		if (this.visible) {
			this.hide();
		} else {
			this.show();
		}
	}

	show() {
		if (this._destroyed || this.editor.isDestroyed || !this.panel) return;
		this._refreshHeadings(true);
		const host = overlayHostFor(this.trigger);
		if (this.panel.parentElement !== host) {
			host.appendChild(this.panel);
		}
		showPopover(this.panel);
		this.visible = true;
		this.trigger.dataset.active = "true";
		this.trigger.setAttribute("aria-expanded", "true");
		this.trigger.setAttribute("aria-pressed", "true");

		this.editor.on("update", this._onEditorChange);
		this.editor.on("selectionUpdate", this._onSelectionChange);
		window.addEventListener("resize", this._onResize, { passive: true });
		window.addEventListener("wheel", this._onManualScroll, { passive: true });
		window.addEventListener("touchmove", this._onManualScroll, {
			passive: true,
		});
		document.addEventListener("keydown", this._onKeydown, { capture: true });
		document.addEventListener("pointerdown", this._onPointerDownDoc, {
			capture: true,
		});
		this._position();
		this._syncInitialActive();
	}

	hide() {
		if (!this.visible && !this._positionCleanup) return;
		this.visible = false;
		this.docked = false;
		this._clearActiveLock();
		this._cleanupPositioning();
		this._detachScrollListener();
		this._cancelFrames();
		this.editor.off("update", this._onEditorChange);
		this.editor.off("selectionUpdate", this._onSelectionChange);
		window.removeEventListener("resize", this._onResize);
		window.removeEventListener("wheel", this._onManualScroll);
		window.removeEventListener("touchmove", this._onManualScroll);
		document.removeEventListener("keydown", this._onKeydown, { capture: true });
		document.removeEventListener("pointerdown", this._onPointerDownDoc, {
			capture: true,
		});
		hidePopover(this.panel);
		this.trigger.dataset.active = "false";
		this.trigger.setAttribute("aria-expanded", "false");
		this.trigger.setAttribute("aria-pressed", "false");
		this.toolbar._syncOutlineVisibility?.();
	}

	_fullscreenContainer() {
		return this.trigger.closest<HTMLElement>("[data-fullscreen='true']");
	}

	_scrollParent(): HTMLElement | Window {
		const fullscreen = this._fullscreenContainer();
		if (fullscreen) return fullscreen;
		let node = this.editor.view?.dom?.parentElement ?? null;
		while (
			node &&
			node !== document.body &&
			node !== document.documentElement
		) {
			const style = globalThis.getComputedStyle?.(node);
			if (
				style &&
				/(auto|scroll)/.test(style.overflowY) &&
				node.scrollHeight > node.clientHeight + 2
			) {
				return node;
			}
			node = node.parentElement;
		}
		return window;
	}

	_toolbarBottomOffset() {
		const rect = this.toolbar.element?.getBoundingClientRect?.();
		return rect && rect.height > 0 ? Math.max(0, rect.bottom) : 0;
	}

	_lockActive(pos: number) {
		this._clearActiveLock();
		this._lockedPos = pos;
		this._lockTimer = setTimeout(() => {
			this._lockTimer = null;
			this._lockedPos = null;
		}, CLICK_LOCK_MS);
	}

	_clearActiveLock() {
		if (this._lockTimer !== null) {
			clearTimeout(this._lockTimer);
			this._lockTimer = null;
		}
		this._lockedPos = null;
	}

	_shouldDock() {
		const viewportWidth =
			globalThis.window?.innerWidth || document.documentElement.clientWidth;
		return Boolean(
			this._fullscreenContainer() && viewportWidth >= FOCUS_DOCK_MIN_WIDTH,
		);
	}

	_attachScrollListener() {
		const target = this._scrollParent();
		if (this._scrollContainer === target) return;
		this._detachScrollListener();
		this._scrollContainer = target;
		target.addEventListener("scroll", this._onScroll, { passive: true });
	}

	_detachScrollListener() {
		if (!this._scrollContainer) return;
		this._scrollContainer.removeEventListener("scroll", this._onScroll);
		this._scrollContainer = null;
	}

	_position() {
		if (this._destroyed || !this.panel || !this.visible) return;
		this._cleanupPositioning();
		this._attachScrollListener();

		const shouldDock = this._shouldDock();
		this.docked = shouldDock;
		this.panel.dataset.docked = shouldDock ? "true" : "false";

		if (shouldDock) {
			const viewportWidth =
				globalThis.window?.innerWidth || document.documentElement.clientWidth;
			const gutterWidth = Math.max(0, (viewportWidth - FOCUS_COLUMN_PX) / 2);
			const width = Math.min(224, Math.max(176, Math.floor(gutterWidth - 32)));
			const left = Math.max(16, Math.round(gutterWidth - width - 16));
			Object.assign(this.panel.style, {
				position: "fixed",
				left: `${left}px`,
				top: "5rem",
				width: `${width}px`,
				maxHeight: "calc(100dvh - 6.5rem)",
			});
			return;
		}

		this.panel.style.width = "";
		this.panel.style.maxHeight = "";
		this._positionCleanup = autoUpdate(this.trigger, this.panel, () => {
			this._updateAnchoredPosition();
		});
	}

	_updateAnchoredPosition() {
		if (this._destroyed || !this.panel || !this.visible || this.docked) return;
		void computePosition(this.trigger, this.panel, {
			placement: "bottom-end",
			strategy: "fixed",
			middleware: [offset(6), flip({ padding: 8 }), shift({ padding: 8 })],
		})
			.then(({ x, y }) => {
				if (this._destroyed || !this.panel || !this.visible || this.docked)
					return;
				Object.assign(this.panel.style, {
					position: "fixed",
					left: `${Math.round(x)}px`,
					top: `${Math.round(y)}px`,
				});
			})
			.catch(() => {});
	}

	_cleanupPositioning() {
		this._positionCleanup?.();
		this._positionCleanup = null;
	}

	_scheduleRefresh() {
		if (this._destroyed || !this.visible || this._updateFrame !== null) return;
		if (typeof requestAnimationFrame !== "function") {
			this._refreshHeadings(false);
			return;
		}
		this._updateFrame = requestAnimationFrame(() => {
			this._updateFrame = null;
			if (!this._destroyed && this.visible) {
				this._refreshHeadings(false);
			}
		});
	}

	_scheduleScrollSync() {
		if (this._destroyed || !this.visible || this._scrollFrame !== null) return;
		if (typeof requestAnimationFrame !== "function") {
			this._syncActiveFromScroll();
			return;
		}
		this._scrollFrame = requestAnimationFrame(() => {
			this._scrollFrame = null;
			if (!this._destroyed && this.visible) {
				this._syncActiveFromScroll();
			}
		});
	}

	_cancelFrames() {
		if (typeof cancelAnimationFrame === "function") {
			if (this._updateFrame !== null) {
				cancelAnimationFrame(this._updateFrame);
				this._updateFrame = null;
			}
			if (this._scrollFrame !== null) {
				cancelAnimationFrame(this._scrollFrame);
				this._scrollFrame = null;
			}
		}
	}

	_refreshHeadings(force: boolean) {
		if (this._destroyed || this.editor.isDestroyed || !this.listEl) return;
		const headings = extractHeadings(this.editor.state.doc);
		const sig = headingSignature(headings);
		if (!force && sig === this._signature) {
			this._syncActiveFromSelection();
			return;
		}

		this._headings = headings;
		this._signature = sig;

		if (headings.length === 0) {
			this.listEl.replaceChildren();
			if (this.emptyEl) this.emptyEl.hidden = false;
			this._activePos = null;
			return;
		}

		if (this.emptyEl) this.emptyEl.hidden = true;
		const minLevel = Math.min(...headings.map((item) => item.level));
		const fragment = document.createDocumentFragment();

		for (const heading of headings) {
			const depth = Math.max(0, Math.min(3, heading.level - minLevel));
			const li = document.createElement("li");
			li.className = "m-0 p-0";

			const button = document.createElement("button");
			button.type = "button";
			button.dataset.headingPos = String(heading.pos);
			button.dataset.level = String(heading.level);
			button.dataset.active = "false";
			button.title = heading.text;

			const indentClass =
				depth === 0
					? "pl-2.5 text-sm font-medium text-base-dark"
					: depth === 1
						? "pl-5 text-xs font-medium text-base-default"
						: "pl-7 text-xs text-base-medium";

			button.className = `block w-full cursor-pointer truncate rounded-r-sm border-l-2 border-transparent py-1 pr-2 text-left transition-colors hover:bg-base-bg hover:text-base-dark focus-visible:outline-2 focus-visible:outline-kind-default data-[active=true]:border-page-default data-[active=true]:bg-page-bg/70 data-[active=true]:font-semibold data-[active=true]:text-page-dark ${indentClass}`;
			button.textContent = heading.text;
			button.addEventListener("click", (event) => {
				event.preventDefault();
				event.stopPropagation();
				this.jumpTo(heading.pos);
			});

			li.appendChild(button);
			fragment.appendChild(li);
		}

		this.listEl.replaceChildren(fragment);
		this._syncActiveFromSelection();
	}

	_setActivePos(pos: number | null) {
		this._activePos = pos;
		if (!this.listEl) return;
		const buttons = this.listEl.querySelectorAll<HTMLButtonElement>(
			"button[data-heading-pos]",
		);
		for (const button of buttons) {
			const isActive =
				pos !== null && Number(button.dataset.headingPos) === pos;
			button.dataset.active = isActive ? "true" : "false";
			if (isActive) {
				button.setAttribute("aria-current", "true");
			} else {
				button.removeAttribute("aria-current");
			}
		}
	}

	_syncActiveFromSelection() {
		if (
			!this.visible ||
			this.editor.isDestroyed ||
			this._headings.length === 0
		) {
			return;
		}
		const selPos = this.editor.state.selection.from;
		let active = this._headings[0].pos;
		for (const heading of this._headings) {
			if (heading.pos <= selPos) {
				active = heading.pos;
			} else {
				break;
			}
		}
		this._setActivePos(active);
	}

	_syncInitialActive() {
		if (!this.visible || this.editor.isDestroyed || this._headings.length === 0)
			return;
		const hasLayout = this._headings.some((heading) => {
			const rect = headingElementAt(
				this.editor,
				heading.pos,
			)?.getBoundingClientRect?.();
			return Boolean(rect && (rect.height > 0 || rect.top !== 0));
		});
		if (hasLayout) {
			this._syncActiveFromScroll();
		} else {
			this._syncActiveFromSelection();
		}
	}

	_syncActiveFromScroll() {
		if (
			!this.visible ||
			this.editor.isDestroyed ||
			this._headings.length === 0 ||
			this._lockedPos !== null
		) {
			return;
		}
		const scrollParent = this._scrollParent();
		const threshold = this._toolbarBottomOffset() + SCROLL_ACTIVE_MARGIN_PX;
		const isWindow = scrollParent === window;
		const viewportBottom = isWindow
			? window.innerHeight || document.documentElement.clientHeight
			: (scrollParent as HTMLElement).getBoundingClientRect().bottom;
		const atBottom = isWindow
			? document.documentElement.scrollHeight > window.innerHeight + 4 &&
				window.scrollY + window.innerHeight >=
					document.documentElement.scrollHeight - 4
			: (scrollParent as HTMLElement).scrollHeight >
					(scrollParent as HTMLElement).clientHeight + 4 &&
				(scrollParent as HTMLElement).scrollTop +
					(scrollParent as HTMLElement).clientHeight >=
					(scrollParent as HTMLElement).scrollHeight - 4;

		if (atBottom) {
			let bottomVisible: number | null = null;
			for (const heading of this._headings) {
				const rect = headingElementAt(
					this.editor,
					heading.pos,
				)?.getBoundingClientRect?.();
				if (!rect) continue;
				if (rect.bottom > threshold && rect.top < viewportBottom) {
					bottomVisible = heading.pos;
				}
			}
			if (bottomVisible !== null) {
				this._setActivePos(bottomVisible);
				return;
			}
		}

		let active = this._headings[0].pos;
		for (const heading of this._headings) {
			const el = headingElementAt(this.editor, heading.pos);
			if (!el) continue;
			const rect = el.getBoundingClientRect();
			if (rect.height === 0 && rect.top === 0) continue;
			if (rect.top <= threshold) {
				active = heading.pos;
			} else {
				break;
			}
		}
		this._setActivePos(active);
	}

	jumpTo(pos: number) {
		if (this._destroyed || this.editor.isDestroyed) return;
		this._lockActive(pos);
		this._setActivePos(pos);
		expandEnclosingDetails(this.editor, pos);

		const headingEl = headingElementAt(this.editor, pos);
		if (headingEl) {
			const behavior: ScrollBehavior = prefersReducedMotion()
				? "auto"
				: "smooth";
			const scrollParent = this._scrollParent();
			const toolbarBottom = this._toolbarBottomOffset();
			const headingRect = headingEl.getBoundingClientRect();

			if (scrollParent === window) {
				const targetTop = Math.max(
					0,
					window.scrollY +
						headingRect.top -
						toolbarBottom -
						SCROLL_GAP_BELOW_TOOLBAR_PX,
				);
				if (typeof window.scrollTo === "function") {
					window.scrollTo({ top: targetTop, behavior });
				} else {
					headingEl.scrollIntoView?.({
						block: "start",
						inline: "nearest",
						behavior,
					});
				}
			} else {
				const container = scrollParent as HTMLElement;
				const containerRect = container.getBoundingClientRect();
				const offsetBelowToolbar =
					Math.max(0, toolbarBottom - containerRect.top) +
					SCROLL_GAP_BELOW_TOOLBAR_PX;
				const targetTop = Math.max(
					0,
					container.scrollTop +
						(headingRect.top - containerRect.top) -
						offsetBelowToolbar,
				);
				if (typeof container.scrollTo === "function") {
					container.scrollTo({ top: targetTop, behavior });
				} else {
					headingEl.scrollIntoView?.({
						block: "start",
						inline: "nearest",
						behavior,
					});
				}
			}
		}
		if (!this.docked && isCoarsePointer()) {
			this.hide();
		}
	}

	_handleListKeydown(event: KeyboardEvent) {
		if (!this.listEl) return;
		const buttons = Array.from(
			this.listEl.querySelectorAll<HTMLButtonElement>(
				"button[data-heading-pos]",
			),
		);
		if (buttons.length === 0) return;
		const currentIndex = buttons.indexOf(
			document.activeElement as HTMLButtonElement,
		);
		if (event.key === "ArrowDown") {
			event.preventDefault();
			const next = buttons[(currentIndex + 1) % buttons.length];
			next?.focus();
		} else if (event.key === "ArrowUp") {
			event.preventDefault();
			const prev =
				buttons[(currentIndex - 1 + buttons.length) % buttons.length];
			prev?.focus();
		} else if (event.key === "Home") {
			event.preventDefault();
			buttons[0]?.focus();
		} else if (event.key === "End") {
			event.preventDefault();
			buttons[buttons.length - 1]?.focus();
		}
	}

	_handleDocumentKeydown(event: KeyboardEvent) {
		if (!this.visible || event.key !== "Escape" || event.defaultPrevented) {
			return;
		}
		// In docked Focus Mode, only steal Escape if focus is inside the outline itself
		// (otherwise let Escape exit Focus Mode or close other popovers cleanly).
		if (this.docked && !this.panel?.contains(document.activeElement)) {
			return;
		}
		event.preventDefault();
		event.stopPropagation();
		this.hide();
		if (!this.editor.isDestroyed) {
			this.editor.commands.focus();
		}
	}

	_handleOutsidePointerDown(event: PointerEvent) {
		if (!this.visible || this.docked) return;
		const target = event.target as Element | null;
		if (!target) return;
		if (this.panel?.contains(target) || this.trigger.contains(target)) {
			return;
		}
		this.hide();
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this.hide();
		this.toolbar.element?.removeEventListener(
			"editor-fullscreen-change",
			this._onFullscreenChange,
		);
		this.panel?.remove();
		this.panel = null;
		this.listEl = null;
		this.emptyEl = null;
	}
}
