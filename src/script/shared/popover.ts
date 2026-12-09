export interface FixedPopoverOptions {
	placement?: "bottom-end" | "bottom-start";
	gap?: number;
	viewportPadding?: number;
}

export interface ViewportPadding {
	top: number;
	right: number;
	bottom: number;
	left: number;
}

const DEFAULT_VIEWPORT_PADDING = 8;
const DEFAULT_POPOVER_GAP = 6;

/**
 * Compute Floating UI viewport padding that reserves space below the fixed
 * top navbar and any sticky bar (such as the editor toolbar) above the anchor,
 * so top-placed floating popovers flip below rather than overlapping chrome.
 */
export function floatingViewportPadding(
	stickyTopElement?: HTMLElement | null,
	basePadding = DEFAULT_VIEWPORT_PADDING,
): ViewportPadding {
	let top = basePadding;
	const viewportHeight =
		globalThis.window?.innerHeight || document.documentElement.clientHeight;
	const maxTop = viewportHeight > 0 ? Math.floor(viewportHeight * 0.6) : 0;

	const reserveBelow = (el: HTMLElement | null | undefined) => {
		if (!el?.isConnected) return;
		const rect = el.getBoundingClientRect();
		if (rect.height <= 0 || rect.bottom <= 0) return;
		const candidate = Math.ceil(rect.bottom) + basePadding;
		if (maxTop <= 0 || candidate <= maxTop) {
			top = Math.max(top, candidate);
		}
	};

	const nav = document.querySelector<HTMLElement>("nav.main-nav");
	if (nav) {
		const navRect = nav.getBoundingClientRect();
		if (navRect.top <= 4) reserveBelow(nav);
	}
	reserveBelow(stickyTopElement);

	return {
		top,
		right: basePadding,
		bottom: basePadding,
		left: basePadding,
	};
}

const openPopovers = new WeakSet<HTMLElement>();

/**
 * Return whether an element is currently open in the top layer as a popover.
 */
export function isPopoverOpen(
	element: HTMLElement | null | undefined,
): boolean {
	if (!element?.isConnected) return false;
	if (typeof element.showPopover === "function") {
		try {
			return element.matches(":popover-open");
		} catch {
			// Fall through to tracked state if :popover-open selector is unsupported.
		}
	}
	return openPopovers.has(element);
}

/**
 * Open a popover element in the top layer, tolerating already-open calls and
 * browsers without the optional `{ source }` dictionary argument.
 */
export function showPopover(
	element: HTMLElement | null | undefined,
	source?: HTMLElement | null,
): boolean {
	if (!element?.isConnected) return false;
	if (isPopoverOpen(element)) return true;
	const show = element.showPopover as
		| ((options?: { source?: HTMLElement }) => void)
		| undefined;
	if (typeof show !== "function") {
		openPopovers.add(element);
		return true;
	}
	try {
		if (source?.isConnected) {
			show.call(element, { source });
		} else {
			show.call(element);
		}
		openPopovers.add(element);
		return true;
	} catch {
		try {
			show.call(element);
			openPopovers.add(element);
			return true;
		} catch {
			return isPopoverOpen(element);
		}
	}
}

/**
 * Hide a popover element if it is currently open.
 */
export function hidePopover(element: HTMLElement | null | undefined): boolean {
	if (!element) return false;
	const wasOpen = isPopoverOpen(element);
	openPopovers.delete(element);
	if (!element.isConnected || !wasOpen) return wasOpen;
	if (typeof element.hidePopover === "function") {
		try {
			element.hidePopover();
		} catch {
			// Ignore if the browser already dismissed the popover.
		}
	}
	return wasOpen;
}

/**
 * Resolve the DOM host for a dynamically portaled overlay so overlays opened
 * from inside an open popover or modal `<dialog>` stay interactive (not inert)
 * and participate in nested top-layer stacking.
 */
export function overlayHostFor(
	anchor: Element | null | undefined,
): HTMLElement {
	if (anchor?.isConnected) {
		try {
			const openAncestorPopover = anchor.closest<HTMLElement>(
				"[popover]:popover-open",
			);
			if (openAncestorPopover) return openAncestorPopover;
		} catch {
			// Ignore selector error if :popover-open is unsupported.
		}
		const openDialog = anchor.closest<HTMLElement>("dialog[open]");
		if (openDialog) return openDialog;
	}
	return document.body;
}

/**
 * Guard a JS-toggled trigger button for a `popover="auto"` element against the
 * light-dismiss-then-reopen race: when the user clicks the trigger while the
 * popover is open, native light-dismiss hides the popover on pointerup before
 * the trigger's click handler runs. Recording open state on pointerdown lets
 * the click handler treat that click as a close rather than immediately
 * reopening.
 */
export function createTriggerToggleGuard(
	getPopover: () => HTMLElement | null | undefined,
) {
	let openAtPointerDown = false;
	let resetTimer: ReturnType<typeof setTimeout> | null = null;

	const clearPending = () => {
		openAtPointerDown = false;
		if (resetTimer !== null) {
			clearTimeout(resetTimer);
			resetTimer = null;
		}
	};

	return {
		onPointerDown() {
			clearPending();
			if (isPopoverOpen(getPopover())) {
				openAtPointerDown = true;
				// Clear if pointerdown never completes as a click (e.g. pointer dragged away).
				resetTimer = setTimeout(clearPending, 500);
			}
		},
		shouldSuppressOpen() {
			if (!openAtPointerDown) return false;
			clearPending();
			return !isPopoverOpen(getPopover());
		},
		reset: clearPending,
	};
}

/**
 * Keep a top-layer `position: fixed` popover anchored to its trigger within
 * the viewport across resizes and ancestor scrolls.
 */
export function positionFixedPopover(
	anchor: HTMLElement,
	popover: HTMLElement,
	options: FixedPopoverOptions = {},
): () => void {
	const {
		placement = "bottom-end",
		gap = DEFAULT_POPOVER_GAP,
		viewportPadding = DEFAULT_VIEWPORT_PADDING,
	} = options;
	let disposed = false;

	const update = () => {
		if (disposed || !anchor.isConnected || !popover.isConnected) return;
		const anchorRect = anchor.getBoundingClientRect();
		const popRect = popover.getBoundingClientRect();
		const viewportWidth =
			document.documentElement.clientWidth || window.innerWidth || 0;
		const viewportHeight =
			document.documentElement.clientHeight || window.innerHeight || 0;
		if (!viewportWidth || !viewportHeight) return;

		const width = popRect.width || popover.offsetWidth || 240;
		const height = popRect.height || popover.offsetHeight || 0;

		let left =
			placement === "bottom-start" ? anchorRect.left : anchorRect.right - width;
		left = Math.max(
			viewportPadding,
			Math.min(left, viewportWidth - width - viewportPadding),
		);

		let top = anchorRect.bottom + gap;
		if (
			height > 0 &&
			top + height > viewportHeight - viewportPadding &&
			anchorRect.top - gap - height >= viewportPadding
		) {
			top = anchorRect.top - gap - height;
		}
		top = Math.max(viewportPadding, top);

		popover.style.left = `${Math.round(left)}px`;
		popover.style.top = `${Math.round(top)}px`;
	};

	update();
	window.addEventListener("resize", update, { passive: true });
	window.addEventListener("scroll", update, { passive: true, capture: true });

	return () => {
		if (disposed) return;
		disposed = true;
		window.removeEventListener("resize", update);
		window.removeEventListener("scroll", update, true);
	};
}
