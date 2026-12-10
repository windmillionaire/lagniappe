import {
	autoUpdate,
	computePosition,
	flip,
	offset,
	type Placement,
	type ReferenceElement,
	shift,
} from "@floating-ui/dom";
import { STYLES } from "../../../generated/styles.mjs";
import { setIcon } from "../../../shared/icons.ts";
import {
	floatingViewportPadding,
	hidePopover,
	overlayHostFor,
	showPopover,
} from "../../../shared/popover.ts";

export interface RectLike {
	left: number;
	top: number;
	right: number;
	bottom: number;
	width: number;
	height: number;
}

export interface FloatingPopoverHostOptions {
	getPanel: () => HTMLElement | null;
	getBackingLayer?: () => HTMLElement | null;
	getStickyTopElement?: () => HTMLElement | null | undefined;
	placement: Placement;
	crossAxis?: boolean;
	offsetPx?: number;
	observeResize?: boolean;
	isActive: () => boolean;
	onHide: () => void;
	onPositionRect?: (rect: RectLike, hasRect: boolean) => void;
}

export interface FloatingPopoverShowTarget {
	hostAnchor: Element;
	reference: ReferenceElement;
	getRect?: () => RectLike | null;
	restart?: boolean;
}

export const createPopoverSeparator = (): HTMLSpanElement => {
	const sep = document.createElement("span");
	sep.setAttribute("role", "separator");
	sep.setAttribute("aria-orientation", "vertical");
	sep.className = "mx-0.5 h-5 w-px bg-base-light/60";
	return sep;
};

export const createPopoverDeleteButton = (
	action: string,
	label: string,
	onClick: () => void,
): HTMLButtonElement => {
	const button = document.createElement("button");
	button.type = "button";
	button.dataset.action = action;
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
		if (button.disabled) return;
		onClick();
	});
	return button;
};

export const scheduleHideIfFocusOutside = (
	isDestroyed: () => boolean,
	getPanel: () => HTMLElement | null,
	hide: () => void,
): void => {
	if (isDestroyed()) return;
	const check = () => {
		if (isDestroyed()) return;
		if (getPanel()?.contains(document.activeElement)) return;
		hide();
	};
	if (typeof requestAnimationFrame === "function") {
		requestAnimationFrame(check);
	} else {
		check();
	}
};

export class FloatingPopoverHost {
	declare _options: FloatingPopoverHostOptions;
	declare _target: FloatingPopoverShowTarget | null;
	declare _positionCleanup: (() => void) | null;
	declare _resizeObserver: ResizeObserver | null;

	constructor(options: FloatingPopoverHostOptions) {
		this._options = options;
		this._target = null;
		this._positionCleanup = null;
		this._resizeObserver = null;
	}

	get isPositioning(): boolean {
		return Boolean(this._positionCleanup || this._resizeObserver);
	}

	show(target: FloatingPopoverShowTarget, onOpen?: () => void) {
		const panel = this._options.getPanel();
		if (!panel) return;
		const backing = this._options.getBackingLayer?.() ?? null;
		const host = overlayHostFor(target.hostAnchor);
		if (backing && backing.parentElement !== host) {
			host.appendChild(backing);
		}
		if (panel.parentElement !== host) {
			host.appendChild(panel);
		}
		// Keep backing layers (e.g. image resize handles) beneath the toolbar panel in the top layer.
		if (backing) showPopover(backing);
		showPopover(panel);
		onOpen?.();

		this._target = target;
		if (target.restart || !this._positionCleanup) {
			this._startPositioning(target);
		} else {
			this.updatePosition(target);
		}
	}

	_startPositioning(target: FloatingPopoverShowTarget) {
		this.stopPositioning();
		const panel = this._options.getPanel();
		if (!panel) return;
		this._target = target;
		this._positionCleanup = autoUpdate(target.reference, panel, () => {
			this.updatePosition(target);
		});
		if (
			this._options.observeResize &&
			target.reference instanceof Element &&
			typeof ResizeObserver === "function"
		) {
			this._resizeObserver = new ResizeObserver(() => {
				this.updatePosition(target);
			});
			this._resizeObserver.observe(target.reference);
		}
	}

	updatePosition(target?: FloatingPopoverShowTarget) {
		const activeTarget = target ?? this._target;
		const panel = this._options.getPanel();
		if (!panel || !activeTarget || !this._options.isActive()) return;

		const viewportHeight =
			globalThis.window?.innerHeight || document.documentElement.clientHeight;
		if (activeTarget.getRect) {
			const rect = activeTarget.getRect();
			if (!rect) {
				this._options.onHide();
				return;
			}
			if (
				viewportHeight > 0 &&
				(rect.bottom < 0 || rect.top > viewportHeight)
			) {
				this._options.onHide();
				return;
			}
			this._options.onPositionRect?.(rect, rect.width > 0 || rect.height > 0);
		} else {
			const rect = activeTarget.reference.getBoundingClientRect();
			const hasRect = rect.width > 0 || rect.height > 0;
			if (
				hasRect &&
				viewportHeight > 0 &&
				(rect.bottom < 0 || rect.top > viewportHeight)
			) {
				this._options.onHide();
				return;
			}
			this._options.onPositionRect?.(rect, hasRect);
		}

		const padding = floatingViewportPadding(
			this._options.getStickyTopElement?.(),
		);
		const shiftMiddleware = this._options.crossAxis
			? shift({ padding, crossAxis: true })
			: shift({ padding });
		void computePosition(activeTarget.reference, panel, {
			placement: this._options.placement,
			strategy: "fixed",
			middleware: [
				offset(this._options.offsetPx ?? 8),
				flip({ padding }),
				shiftMiddleware,
			],
		})
			.then(({ x, y }) => {
				const currentPanel = this._options.getPanel();
				if (!currentPanel || !this._options.isActive()) return;
				Object.assign(currentPanel.style, {
					left: `${Math.round(x)}px`,
					top: `${Math.round(y)}px`,
				});
			})
			.catch(() => {});
	}

	stopPositioning() {
		this._positionCleanup?.();
		this._positionCleanup = null;
		this._resizeObserver?.disconnect();
		this._resizeObserver = null;
		this._target = null;
	}

	hide() {
		this.stopPositioning();
		hidePopover(this._options.getPanel());
		const backing = this._options.getBackingLayer?.();
		if (backing) hidePopover(backing);
	}
}
