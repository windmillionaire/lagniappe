import type { DeferredOperationManager } from "../shared/deferredOperations.ts";
import { captureError } from "../shared/errors.ts";
import type { DeferredOperationStatus, RequestResult } from "../types/api.d.ts";
import type { FormReviewOperation, FormReviewState } from "../types/forms.d.ts";
import {
	type BannerViewModel,
	createFormSyncState,
	currentReviewOperation,
	deriveBanner,
	type FormSyncHost,
	getFormSyncState,
	hydrateFormSyncState,
} from "./syncState.ts";

export { currentReviewOperation };

export interface ReviewBarView {
	addFlash?(marker: HTMLElement): void;
	ensureDeferredOperations?: () => Promise<
		Pick<DeferredOperationManager, "receive"> | null | undefined
	>;
}

export interface ReviewBarWidget extends FormSyncHost {
	target?: HTMLElement | null;
	view?: ReviewBarView | null;
	component?: { showError?: (message: string) => void } | null;
	revisionPreview?: boolean;
	reviewState?: FormReviewState | null;
	_reviewBar?: { destroy(): void } | null;
	_reviewedOperations?: Set<string> | ReadonlySet<string> | null;
	_usedAutofillOperations?: Set<string> | ReadonlySet<string> | null;
	_autofillRetryPending?: boolean;
	_autofillRetry?: string | null;
}

type AutofillCancelResponse = Omit<RequestResult, "status"> & {
	status?: number | DeferredOperationStatus | null;
};

type LockableControl =
	| HTMLInputElement
	| HTMLTextAreaElement
	| HTMLSelectElement
	| HTMLButtonElement;

const lockedFormControls = new WeakMap<HTMLElement, Set<LockableControl>>();

function roleElement<T extends HTMLElement>(
	marker: ParentNode,
	role: string,
	claimed: Set<unknown>,
): T | null {
	const element = marker.querySelector?.<T>(`[data-role='${role}']`) ?? null;
	if (!element || claimed.has(element)) return null;
	if (element.dataset?.role && element.dataset.role !== role) return null;
	claimed.add(element);
	return element;
}

function syncFormLock(
	target: HTMLElement,
	marker: HTMLElement,
	banner: BannerViewModel,
) {
	if (banner.lockForm) {
		target.setAttribute?.("aria-busy", "true");
		let locked = lockedFormControls.get(target);
		if (!locked) {
			locked = new Set();
			lockedFormControls.set(target, locked);
		}
		for (const control of target.querySelectorAll?.<LockableControl>(
			"input, textarea, select, button",
		) ?? []) {
			if (marker.contains?.(control)) continue;
			if (!control.disabled) {
				control.disabled = true;
				locked.add(control);
			}
		}
		return;
	}

	const previouslyLocked = lockedFormControls.get(target);
	if (!previouslyLocked) return;
	lockedFormControls.delete(target);
	target.removeAttribute?.("aria-busy");
	for (const control of previouslyLocked) {
		if (
			banner.disableAutofillSubmit &&
			control.dataset?.role === "autofill-submit"
		) {
			continue;
		}
		control.disabled = false;
	}
}

/**
 * Sole DOM writer for [lp-edited-marker] and form-change lock state.
 */
export function paintBanner(
	target: HTMLElement | null | undefined,
	marker: HTMLElement,
	banner: BannerViewModel,
) {
	const claimed = new Set<unknown>();
	// Query primary slots first so minimal test stubs with catch-all querySelector
	// mocks cannot map secondary roles onto the primary button or message.
	const review = roleElement<HTMLButtonElement>(
		marker,
		"edited-reset",
		claimed,
	);
	const copy = roleElement<HTMLElement>(marker, "edited-message", claimed);
	const progress = roleElement<HTMLElement>(marker, "form-operation", claimed);
	const changes = roleElement<HTMLButtonElement>(
		marker,
		"migration-changes",
		claimed,
	);
	const cancel = roleElement<HTMLButtonElement>(
		marker,
		"autofill-cancel",
		claimed,
	);
	const retry = roleElement<HTMLButtonElement>(
		marker,
		"autofill-retry",
		claimed,
	);

	if (copy) {
		copy.textContent = banner.messages.join(" ");
		copy.hidden = banner.messages.length === 0;
	}
	if (progress) {
		progress.hidden = banner.operationLine === null;
		progress.textContent = banner.operationLine ?? "";
	}
	if (review) {
		if (banner.primaryAction) {
			review.hidden = false;
			review.textContent = banner.primaryAction.label;
			review.disabled = banner.primaryAction.disabled;
			if (banner.primaryAction.busy) {
				review.setAttribute?.("aria-busy", "true");
			} else {
				review.removeAttribute?.("aria-busy");
			}
		} else {
			review.hidden = true;
			review.disabled = false;
			review.removeAttribute?.("aria-busy");
		}
	}
	if (changes) {
		changes.hidden = !banner.showMigrationChanges;
	}
	if (cancel) {
		if (banner.cancelAction) {
			cancel.hidden = false;
			cancel.disabled = banner.cancelAction.disabled;
			cancel.textContent = banner.cancelAction.label;
		} else {
			cancel.hidden = true;
			cancel.disabled = false;
			cancel.textContent = "Cancel autofill";
		}
	}
	if (retry) {
		if (banner.retryAction) {
			retry.hidden = false;
			retry.disabled = banner.retryAction.disabled;
			retry.textContent = banner.retryAction.label;
		} else {
			retry.hidden = true;
			retry.disabled = false;
			retry.textContent = "Retry autofill";
		}
	}
	if (target) {
		for (const control of target.querySelectorAll?.<HTMLButtonElement>(
			"[data-role='autofill-submit']",
		) ?? []) {
			control.disabled = banner.disableAutofillSubmit;
		}
		syncFormLock(target, marker, banner);
	}
	marker.dataset.visible = banner.visible ? "true" : "false";
}

/**
 * One notification surface for operation progress, schema changes, and remote edits.
 */
export function renderBanner(
	widget: ReviewBarWidget | null | undefined,
	incoming: FormReviewOperation | null = null,
	{
		target = widget?.target,
		flash = false,
	}: { target?: HTMLElement | null; flash?: boolean } = {},
): BannerViewModel | null {
	const marker = target?.querySelector?.<HTMLElement>("[lp-edited-marker]");
	if (!widget || !target || !marker) return null;
	const syncState = getFormSyncState(widget);
	if (incoming) {
		syncState.operation = incoming;
		syncState.reviewState.operation = incoming;
		syncState.ui.pollDelayed = false;
	}
	if (widget.reviewState !== syncState.reviewState) {
		widget.reviewState = syncState.reviewState;
	}
	const banner = deriveBanner(syncState);
	const wasVisible = marker.dataset.visible === "true";
	paintBanner(target, marker, banner);
	if (flash && banner.visible && !wasVisible) {
		widget.view?.addFlash?.(marker);
	}
	return banner;
}

export const renderReviewBar = renderBanner;

export function installReviewBar(
	widget: ReviewBarWidget,
	{
		target = widget.target,
		attach = true,
	}: { target?: HTMLElement | null; attach?: boolean } = {},
): { destroy(): void } | null {
	if (attach) widget._reviewBar?.destroy();
	if (widget.revisionPreview || !target?.dataset?.formState) return null;
	if (attach) {
		const syncState = getFormSyncState(widget);
		hydrateFormSyncState(syncState, target);
		widget.reviewState = syncState.reviewState;
		renderBanner(widget, null, { target });
	} else {
		const marker = target.querySelector?.<HTMLElement>("[lp-edited-marker]");
		if (marker) {
			const stagedState = createFormSyncState(target);
			if (widget.syncState) {
				stagedState.reviewedOperations = new Set(
					widget.syncState.reviewedOperations,
				);
				stagedState.usedAutofillOperations = new Set(
					widget.syncState.usedAutofillOperations,
				);
			}
			paintBanner(target, marker, deriveBanner(stagedState));
		}
	}

	const click = async (event: MouseEvent) => {
		if (!(event.target instanceof Element)) return;
		const button = event.target.closest<HTMLButtonElement>(
			"[data-role='autofill-cancel'], [data-role='autofill-retry']",
		);
		if (!button) return;
		event.preventDefault();
		if (button.disabled) return;
		const syncState = getFormSyncState(widget);
		if (button.dataset.role === "autofill-cancel") {
			const operation = syncState.operation ?? syncState.reviewState.operation;
			if (!operation?.can_cancel) return;
			syncState.ui.cancelling = true;
			renderBanner(widget);
			try {
				const data = new FormData();
				data.set("operation-id", String(operation.operation_id));
				const { request } = await import("../shared/request.ts");
				const response: AutofillCancelResponse | undefined = await request.post(
					`/tools/operations/${encodeURIComponent(operation.key)}/cancel`,
					data,
				);
				if (!response?.ok) {
					throw new Error(
						response?.error || "Could not cancel autofill. Try again.",
					);
				}
				syncState.ui.cancelling = false;
				if (response.status && typeof response.status === "object") {
					renderBanner(widget, response.status);
					const manager = await widget.view?.ensureDeferredOperations?.();
					await manager?.receive(response.status);
				} else {
					renderBanner(widget);
				}
			} catch (error) {
				syncState.ui.cancelling = false;
				renderBanner(widget);
				widget.component?.showError?.(
					error instanceof Error ? error.message : String(error),
				);
				captureError(error);
			}
			return;
		}

		syncState.ui.retrying = true;
		widget._autofillRetryPending = true;
		renderBanner(widget);
		try {
			widget._autofillRetry = syncState.reviewState.retry_operation ?? null;
			widget.target?.dispatchEvent(
				new CustomEvent("submit", {
					bubbles: true,
					cancelable: true,
					detail: {
						role: "autofill-submit",
						update: true,
						onSettled: () => {
							syncState.ui.retrying = false;
							widget._autofillRetryPending = false;
							renderBanner(widget);
						},
					},
				}),
			);
		} catch (error) {
			syncState.ui.retrying = false;
			widget._autofillRetryPending = false;
			renderBanner(widget);
			widget.component?.showError?.(
				error instanceof Error ? error.message : String(error),
			);
			captureError(error);
		}
	};
	target.addEventListener("click", click);
	const handle = {
		destroy: () => target.removeEventListener("click", click),
	};
	if (attach) widget._reviewBar = handle;
	return handle;
}
