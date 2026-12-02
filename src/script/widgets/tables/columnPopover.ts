export interface PopoverOptions {
	placement?: "bottom-end" | "bottom-start";
	onDismiss?: () => void;
	restoreFocus?: boolean;
}

const VIEWPORT_PADDING = 8;
const POPOVER_GAP = 6;

/**
 * Position a fixed popover relative to its trigger and dismiss on outside click
 * or Escape. Returns a cleanup callback that detaches listeners.
 */
export function attachPopoverPositioning(
	anchor: HTMLElement,
	popover: HTMLElement,
	options: PopoverOptions = {},
): () => void {
	const { placement = "bottom-end", onDismiss, restoreFocus = true } = options;
	let disposed = false;

	const update = () => {
		if (disposed || !anchor.isConnected || !popover.isConnected) return;
		const anchorRect = anchor.getBoundingClientRect();
		const popRect = popover.getBoundingClientRect();
		const viewportWidth = window.innerWidth || 0;
		const viewportHeight = window.innerHeight || 0;
		if (!viewportWidth || !viewportHeight) return;

		const width = popRect.width || popover.offsetWidth || 240;
		const height = popRect.height || popover.offsetHeight || 0;

		let left =
			placement === "bottom-start" ? anchorRect.left : anchorRect.right - width;
		left = Math.max(
			VIEWPORT_PADDING,
			Math.min(left, viewportWidth - width - VIEWPORT_PADDING),
		);

		let top = anchorRect.bottom + POPOVER_GAP;
		if (
			height > 0 &&
			top + height > viewportHeight - VIEWPORT_PADDING &&
			anchorRect.top - POPOVER_GAP - height >= VIEWPORT_PADDING
		) {
			top = anchorRect.top - POPOVER_GAP - height;
		}
		top = Math.max(VIEWPORT_PADDING, top);

		popover.style.left = `${Math.round(left)}px`;
		popover.style.top = `${Math.round(top)}px`;
	};

	update();
	window.addEventListener("resize", update, { passive: true });
	window.addEventListener("scroll", update, { passive: true, capture: true });

	const onPointerDown = (event: Event) => {
		if (disposed || !onDismiss) return;
		const target = event.target;
		if (!(target instanceof Node)) return;
		if (popover.contains(target) || anchor.contains(target)) return;
		onDismiss();
	};

	const onKeydown = (event: KeyboardEvent) => {
		if (disposed || !onDismiss || event.key !== "Escape") return;
		event.preventDefault();
		event.stopPropagation();
		onDismiss();
		if (restoreFocus && anchor.isConnected) {
			anchor.focus({ preventScroll: true });
		}
	};

	if (onDismiss) {
		document.addEventListener("pointerdown", onPointerDown, true);
		document.addEventListener("keydown", onKeydown);
	}

	return () => {
		if (disposed) return;
		disposed = true;
		window.removeEventListener("resize", update);
		window.removeEventListener("scroll", update, true);
		if (onDismiss) {
			document.removeEventListener("pointerdown", onPointerDown, true);
			document.removeEventListener("keydown", onKeydown);
		}
	};
}
