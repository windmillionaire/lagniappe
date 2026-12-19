import { STYLES } from "../generated/styles.mjs";
import { createIcon } from "./icons.ts";

export type ToastTone = "info" | "success" | "warning" | "error";

export interface ToastAction {
	label: string;
	onClick: () => unknown;
}

export interface ToastOptions {
	id?: string;
	message: string;
	tone?: ToastTone;
	duration?: number | null;
	action?: ToastAction | null;
}

export interface ToastHandle {
	id: string;
	dismiss: () => void;
}

interface ActiveToast {
	id: string;
	el: HTMLElement;
	timer: ReturnType<typeof setTimeout> | null;
	duration: number | null;
	paused: boolean;
}

const REGION_ID = "lp-toast-region";
const LIVE_POLITE_ID = "lp-toast-live-polite";
const LIVE_ASSERTIVE_ID = "lp-toast-live-assertive";

const TONE_META: Record<
	ToastTone,
	{ kind: string; icon: string; assertive: boolean; defaultDuration: number }
> = {
	info: {
		kind: "default",
		icon: "info",
		assertive: false,
		defaultDuration: 6000,
	},
	success: {
		kind: "success",
		icon: "success",
		assertive: false,
		defaultDuration: 6000,
	},
	warning: {
		kind: "task",
		icon: "calloutWarning",
		assertive: false,
		defaultDuration: 9000,
	},
	error: {
		kind: "error",
		icon: "error",
		assertive: true,
		defaultDuration: 10000,
	},
};

function hasOpenModalDialog(): boolean {
	if (typeof document === "undefined") return false;
	return Boolean(document.querySelector("dialog[open]"));
}

function announceToast(
	message: string,
	hasAction: boolean,
	assertive: boolean,
) {
	if (typeof document === "undefined") return;
	const announcement = hasAction ? `${message} Actions available.` : message;
	const docWithNotify = document as Document & {
		ariaNotify?: (text: string, options?: { priority?: string }) => void;
	};
	if (typeof docWithNotify.ariaNotify === "function") {
		try {
			docWithNotify.ariaNotify(announcement, {
				priority: assertive ? "high" : "normal",
			});
			return;
		} catch {
			// Fall back to pre-mounted live region.
		}
	}
	const liveId = assertive ? LIVE_ASSERTIVE_ID : LIVE_POLITE_ID;
	let region = document.getElementById(liveId);
	if (!region) {
		region = document.createElement("div");
		region.id = liveId;
		region.className = "sr-only";
		region.setAttribute("aria-live", assertive ? "assertive" : "polite");
		region.setAttribute("aria-atomic", "true");
		document.body.appendChild(region);
	}
	region.textContent = "";
	queueMicrotask(() => {
		if (region?.isConnected) region.textContent = announcement;
	});
}

let toastSequence = 0;

export class ShellToast {
	declare _region: HTMLElement | null;
	declare _toasts: Map<string, ActiveToast>;
	declare _deferred: ToastOptions[];
	declare _dialogCloseListener: (() => void) | null;
	declare _priorFocus: HTMLElement | null;

	constructor() {
		this._region = null;
		this._toasts = new Map();
		this._deferred = [];
		this._dialogCloseListener = null;
		this._priorFocus = null;
	}

	_ensureRegion(): HTMLElement {
		if (this._region?.isConnected) return this._region;
		const existing = document.getElementById(REGION_ID);
		if (existing) {
			this._region = existing;
			return existing;
		}
		const region = document.createElement("div");
		region.id = REGION_ID;
		region.setAttribute("role", "region");
		region.setAttribute("aria-label", "Status notifications");
		region.setAttribute("popover", "manual");
		region.className = STYLES.toast.region;
		region.dataset.visible = "false";
		region.addEventListener("focusin", () => {
			if (!this._priorFocus && document.activeElement instanceof HTMLElement) {
				// Track focus before entering the toast region only when outside.
			}
		});
		document.body.appendChild(region);
		this._region = region;
		return region;
	}

	_showRegion(region: HTMLElement) {
		region.dataset.visible = "true";
		if (
			typeof region.showPopover === "function" &&
			!region.matches?.(":popover-open")
		) {
			try {
				region.showPopover();
			} catch {
				// Fallback CSS handles environments without top-layer popover.
			}
		}
	}

	_hideRegionIfEmpty() {
		if (!this._region || this._toasts.size > 0) return;
		this._region.dataset.visible = "false";
		if (typeof this._region.hidePopover === "function") {
			try {
				if (this._region.matches?.(":popover-open")) {
					this._region.hidePopover();
				}
			} catch {
				// Ignore already-closed popovers.
			}
		}
	}

	_deferUntilDialogCloses(options: ToastOptions) {
		const id = options.id;
		if (id) {
			this._deferred = this._deferred.filter((item) => item.id !== id);
		}
		this._deferred.push(options);
		if (this._dialogCloseListener) return;
		this._dialogCloseListener = () => {
			if (hasOpenModalDialog()) return;
			const listener = this._dialogCloseListener;
			this._dialogCloseListener = null;
			if (listener) {
				document.removeEventListener("close", listener, true);
			}
			const pending = this._deferred.splice(0);
			for (const next of pending) {
				this.show(next);
			}
		};
		document.addEventListener("close", this._dialogCloseListener, true);
	}

	show(options: ToastOptions): ToastHandle {
		const message = options.message.trim();
		const id = options.id || `toast-${++toastSequence}`;
		if (!message || typeof document === "undefined") {
			return { id, dismiss: () => this.dismiss(id) };
		}

		if (hasOpenModalDialog()) {
			this._deferUntilDialogCloses({ ...options, id, message });
			return { id, dismiss: () => this.dismiss(id) };
		}

		const region = this._ensureRegion();
		if (this._toasts.has(id)) {
			this.dismiss(id, { restoreFocus: false });
		}

		const tone = options.tone ?? "info";
		const meta = TONE_META[tone];
		const hasAction = Boolean(options.action?.label);
		const duration =
			options.duration === undefined
				? hasAction
					? Math.max(meta.defaultDuration, 8000)
					: meta.defaultDuration
				: options.duration;

		const toast = document.createElement("div");
		toast.className = STYLES.toast.item;
		toast.dataset.role = "toast";
		toast.dataset.toastId = id;
		toast.dataset.tone = tone;
		toast.dataset.kind = meta.kind;

		const icon = createIcon(meta.icon, "icon-sm shrink-0 text-kind-default");
		toast.append(icon);

		const text = document.createElement("span");
		text.dataset.role = "toast-message";
		text.className = "min-w-0 flex-1 break-words text-sm text-base-dark";
		text.textContent = message;
		toast.append(text);

		if (options.action) {
			const actionConfig = options.action;
			const actionBtn = document.createElement("button");
			actionBtn.type = "button";
			actionBtn.dataset.role = "toast-action";
			actionBtn.dataset.kind = meta.kind;
			actionBtn.className = STYLES.toast.action;
			actionBtn.textContent = actionConfig.label;
			actionBtn.addEventListener("click", () => {
				if (actionBtn.disabled) return;
				actionBtn.disabled = true;
				actionBtn.setAttribute("aria-busy", "true");
				this._pauseToast(id);
				void Promise.resolve()
					.then(() => actionConfig.onClick())
					.then(() => {
						this.dismiss(id);
					})
					.catch((error) => {
						this.dismiss(id, { restoreFocus: false });
						const fallbackMsg =
							error instanceof Error && error.message
								? error.message
								: "Could not complete that action.";
						this.show({
							tone: "error",
							message: fallbackMsg,
						});
					});
			});
			toast.append(actionBtn);
		}

		const dismissBtn = document.createElement("button");
		dismissBtn.type = "button";
		dismissBtn.dataset.role = "toast-dismiss";
		dismissBtn.className = STYLES.toast.dismiss;
		dismissBtn.setAttribute("aria-label", "Dismiss notification");
		dismissBtn.title = "Dismiss";
		dismissBtn.append(createIcon("close", "icon-xs"));
		dismissBtn.addEventListener("click", () => {
			this.dismiss(id, { restoreFocus: true });
		});
		toast.append(dismissBtn);

		const entry: ActiveToast = {
			id,
			el: toast,
			timer: null,
			duration,
			paused: false,
		};

		toast.addEventListener("pointerenter", () => this._pauseToast(id));
		toast.addEventListener("pointerleave", () => this._resumeToast(id));
		toast.addEventListener("focusin", (event) => {
			const related = (event as FocusEvent).relatedTarget;
			if (related instanceof HTMLElement && !this._region?.contains(related)) {
				this._priorFocus = related;
			}
			this._pauseToast(id);
		});
		toast.addEventListener("focusout", (event) => {
			const next = (event as FocusEvent).relatedTarget;
			if (!(next instanceof Node) || !toast.contains(next)) {
				this._resumeToast(id);
			}
		});

		this._toasts.set(id, entry);
		region.appendChild(toast);
		this._showRegion(region);
		this._scheduleDismiss(entry);
		announceToast(message, hasAction, meta.assertive);

		return { id, dismiss: () => this.dismiss(id) };
	}

	_scheduleDismiss(entry: ActiveToast) {
		if (entry.timer) {
			clearTimeout(entry.timer);
			entry.timer = null;
		}
		if (!entry.duration || entry.duration <= 0 || entry.paused) return;
		entry.timer = setTimeout(() => {
			if (entry.el.contains(document.activeElement)) {
				entry.paused = true;
				entry.timer = null;
				return;
			}
			this.dismiss(entry.id, { restoreFocus: false });
		}, entry.duration);
	}

	_pauseToast(id: string) {
		const entry = this._toasts.get(id);
		if (!entry) return;
		entry.paused = true;
		if (entry.timer) {
			clearTimeout(entry.timer);
			entry.timer = null;
		}
	}

	_resumeToast(id: string) {
		const entry = this._toasts.get(id);
		if (!entry?.paused) return;
		if (entry.el.contains(document.activeElement)) return;
		entry.paused = false;
		this._scheduleDismiss(entry);
	}

	dismiss(id: string, { restoreFocus = false } = {}) {
		this._deferred = this._deferred.filter((item) => item.id !== id);
		const entry = this._toasts.get(id);
		if (!entry) return;
		if (entry.timer) clearTimeout(entry.timer);
		const hadFocus = entry.el.contains(document.activeElement);
		this._toasts.delete(id);
		entry.el.remove();
		this._hideRegionIfEmpty();

		if (hadFocus && restoreFocus) {
			const remaining = Array.from(this._toasts.values());
			const nextToast = remaining[remaining.length - 1];
			const focusTarget =
				nextToast?.el.querySelector<HTMLElement>(
					"[data-role='toast-action'], [data-role='toast-dismiss']",
				) ?? (this._priorFocus?.isConnected ? this._priorFocus : null);
			if (remaining.length === 0) this._priorFocus = null;
			focusTarget?.focus({ preventScroll: true });
		}
	}

	clear() {
		for (const id of Array.from(this._toasts.keys())) {
			this.dismiss(id, { restoreFocus: false });
		}
		this._deferred = [];
		if (this._dialogCloseListener) {
			document.removeEventListener("close", this._dialogCloseListener, true);
			this._dialogCloseListener = null;
		}
	}
}

let sharedToast: ShellToast | null = null;

export function getShellToast(): ShellToast {
	sharedToast ??= new ShellToast();
	return sharedToast;
}

export function showShellToast(options: ToastOptions): ToastHandle {
	return getShellToast().show(options);
}
