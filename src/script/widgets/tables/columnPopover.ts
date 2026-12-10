import {
	type FixedPopoverOptions,
	positionFixedPopover,
} from "../../shared/popover.ts";

export type PopoverOptions = FixedPopoverOptions;

/**
 * Keep a top-layer `position: fixed` popover anchored to its trigger within the
 * viewport. Light-dismiss and Escape handling are owned natively by `popover="auto"`.
 */
export function attachPopoverPositioning(
	anchor: HTMLElement,
	popover: HTMLElement,
	options: PopoverOptions = {},
): () => void {
	return positionFixedPopover(anchor, popover, {
		placement: options.placement ?? "bottom-end",
		gap: options.gap,
		viewportPadding: options.viewportPadding,
	});
}
