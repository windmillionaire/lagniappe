import { ENDPOINTS } from "./endpoints.ts";
import { captureError } from "./errors.ts";
import { createModalDialog } from "./modalShell.ts";
import { request } from "./request.ts";
import { withTransition } from "./transitions.ts";

const HELP_TOPIC_PATH_RE = /^\/help\/([a-z][a-z0-9]*(?:_[a-z0-9]+)*)$/;
const HELP_TOPIC_CACHE_LIMIT = 64;
const helpTopicCache = new Map<string, HTMLElement>();

const getHelpCacheKey = (topicId: string) => {
	const auth =
		document.querySelector("[lp-view]")?.getAttribute("data-authorization") ||
		"";
	return `${auth}:${topicId}`;
};

const readCachedHelpTopic = (topicId: string): HTMLElement | null => {
	const key = getHelpCacheKey(topicId);
	const cached = helpTopicCache.get(key);
	if (!cached) return null;
	// Refresh insertion order for simple LRU eviction.
	helpTopicCache.delete(key);
	helpTopicCache.set(key, cached);
	return cached.cloneNode(true) as HTMLElement;
};

const writeCachedHelpTopic = (topicId: string, modal: HTMLElement) => {
	if (!modal.querySelector("[data-role='help-modal-body']")) return;
	const key = getHelpCacheKey(topicId);
	if (helpTopicCache.has(key)) helpTopicCache.delete(key);
	helpTopicCache.set(key, modal.cloneNode(true) as HTMLElement);
	if (helpTopicCache.size > HELP_TOPIC_CACHE_LIMIT) {
		const oldest = helpTopicCache.keys().next().value;
		if (oldest !== undefined) helpTopicCache.delete(oldest);
	}
};

interface ModalView {
	_destroyed?: boolean;
	dataset?: DOMStringMap;
	reconcileChange?: (change: { type: "delete"; key: string | null }) => unknown;
}

type ModalElement = HTMLDialogElement & { _lp_modal?: Modal };
type BeforeModalAttach = (modal: ModalElement) => unknown;
type DeleteHost = HTMLElement & {
	_lp_widget?: { onDeleteLoadError?(status?: number): Promise<void> };
};
type ModalTrigger = HTMLElement & { disabled?: boolean };

const supportsClosedBy = () =>
	typeof HTMLDialogElement !== "undefined" &&
	"closedBy" in HTMLDialogElement.prototype;

const isOutsideDialog = (dialog: HTMLDialogElement, event: PointerEvent) => {
	const rect = dialog.getBoundingClientRect();
	return (
		event.clientX < rect.left ||
		event.clientX > rect.right ||
		event.clientY < rect.top ||
		event.clientY > rect.bottom
	);
};

type ComponentElement = HTMLElement & {
	_lp_component?: {
		active?: { target?: HTMLElement | null } | null;
		destroy(): void;
		help?: string;
	};
};

export class Modal {
	declare _destroyed: boolean;
	declare _listenersAttached: boolean;
	declare _backdropFallbackAttached: boolean;
	declare _backdropDown: boolean;
	declare _busy: boolean;
	declare _closedByBeforeBusy: string | null;
	declare _modal: ModalElement | null;
	declare _previousFocus: HTMLElement | null;
	declare trigger: ModalTrigger | null | undefined;
	declare view: ModalView | null | undefined;
	declare click: (event: MouseEvent) => void;
	declare _onClose: () => void;
	declare _onCancel: (event: Event) => void;
	declare _onPointerDown: (event: PointerEvent) => void;
	declare _onPointerUp: (event: PointerEvent) => void;
	declare key: string | null;

	constructor(view?: ModalView | null, trigger?: ModalTrigger | null) {
		this._destroyed = false;
		this._listenersAttached = false;
		this._backdropFallbackAttached = false;
		this._backdropDown = false;
		this._busy = false;
		this._closedByBeforeBusy = null;
		this._modal = null;
		this._previousFocus = null;
		this.trigger = trigger;
		this.view = view;
		this.click = this._click.bind(this);
		this._onClose = () => {
			if (!this._modal) return;
			void this.remove();
		};
		this._onCancel = (event: Event) => {
			if (this._busy) {
				event.preventDefault();
			}
		};
		this._onPointerDown = (event: PointerEvent) => {
			const modal = this._modal;
			this._backdropDown = Boolean(
				!this._busy &&
					modal &&
					event.button === 0 &&
					modal.getAttribute("closedby") === "any" &&
					event.target === modal &&
					isOutsideDialog(modal, event),
			);
		};
		this._onPointerUp = (event: PointerEvent) => {
			const modal = this._modal;
			const shouldDismiss = Boolean(
				!this._busy &&
					this._backdropDown &&
					modal &&
					event.button === 0 &&
					modal.getAttribute("closedby") === "any" &&
					event.target === modal &&
					isOutsideDialog(modal, event),
			);
			this._backdropDown = false;
			if (shouldDismiss && modal?.open) {
				modal.close();
			}
		};
		this.key = null;
	}

	_focusableElements(modal: HTMLElement): HTMLElement[] {
		const candidates = modal.querySelectorAll<HTMLElement>(
			'button:not([disabled]):not([hidden]), [href]:not([hidden]), input:not([disabled]):not([type="hidden"]):not([hidden]), select:not([disabled]):not([hidden]), textarea:not([disabled]):not([hidden]), [tabindex]:not([tabindex="-1"]):not([hidden])',
		);
		return Array.from(candidates).filter(
			(el) =>
				!el.hidden && !el.closest("[hidden]") && el.dataset.visible !== "false",
		);
	}

	_attachListeners() {
		const modal = this.modal;
		if (this._destroyed || this._listenersAttached || !modal) return;
		modal.addEventListener("close", this._onClose);
		modal.addEventListener("cancel", this._onCancel);
		modal.addEventListener("click", this.click);
		if (!supportsClosedBy()) {
			modal.addEventListener("pointerdown", this._onPointerDown);
			modal.addEventListener("pointerup", this._onPointerUp);
			this._backdropFallbackAttached = true;
		}
		modal._lp_modal = this;
		this._listenersAttached = true;
	}

	setBusy(busy: boolean) {
		this._busy = busy;
		const modal = this._modal;
		if (!modal) return;
		const closeBtn = modal.querySelector<HTMLButtonElement>(
			"[lp-control='close']",
		);
		if (busy) {
			if (this._closedByBeforeBusy === null) {
				this._closedByBeforeBusy = modal.getAttribute("closedby") ?? "any";
			}
			modal.setAttribute("closedby", "none");
			modal.setAttribute("aria-busy", "true");
			if (closeBtn) closeBtn.disabled = true;
		} else {
			const restore = this._closedByBeforeBusy ?? "any";
			this._closedByBeforeBusy = null;
			modal.setAttribute("closedby", restore);
			modal.removeAttribute("aria-busy");
			if (closeBtn) closeBtn.disabled = false;
		}
	}

	_resolveFocusTarget(
		element: HTMLElement | null | undefined,
	): HTMLElement | null {
		if (!element?.isConnected) return null;
		const menu = element.closest<HTMLElement>("[lp-menu]");
		if (menu && element.closest("[data-role='menu-items']")) {
			const menuTrigger = menu.querySelector<HTMLElement>(
				":scope > [data-role='menu-trigger']",
			);
			if (menuTrigger?.isConnected) return menuTrigger;
		}
		if (element.hidden || element.closest("[hidden], [data-visible='false']")) {
			return null;
		}
		return element;
	}

	_detach(restoreFocus = true) {
		const modal = this._modal;
		if (this._listenersAttached && modal) {
			modal.removeEventListener("close", this._onClose);
			modal.removeEventListener("cancel", this._onCancel);
			modal.removeEventListener("click", this.click);
			if (this._backdropFallbackAttached) {
				modal.removeEventListener("pointerdown", this._onPointerDown);
				modal.removeEventListener("pointerup", this._onPointerUp);
				this._backdropFallbackAttached = false;
			}
			this._listenersAttached = false;
		}
		this._busy = false;
		this._closedByBeforeBusy = null;
		this._backdropDown = false;
		if (modal?._lp_modal === this) delete modal._lp_modal;
		if (modal?.open) {
			modal.close();
		}
		modal?.remove();
		this._modal = null;
		if (this.trigger) this.trigger.disabled = false;
		if (restoreFocus) {
			const previousFocus =
				this._resolveFocusTarget(this._previousFocus) ||
				this._resolveFocusTarget(this.trigger);
			this._previousFocus = null;
			previousFocus?.focus({ preventScroll: true });
		}
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this._previousFocus = null;
		this._detach(false);
	}

	get modal() {
		return this._modal;
	}

	_click(event: MouseEvent) {
		if (this._busy) return;
		const target = event.target;
		if (!(target instanceof Element)) return;
		if (target.closest("[lp-control='close']")) {
			event.stopPropagation();
			void this.remove();
		}
	}

	async remove() {
		if (!this.modal) return;
		this._busy = false;
		await withTransition(
			() => {
				this._detach();
			},
			{ label: "modal:remove" },
		);
	}

	_capturePreviousFocus() {
		const active = document.activeElement;
		if (
			!this._previousFocus &&
			active instanceof HTMLElement &&
			active !== document.body &&
			!this._modal?.contains(active)
		) {
			this._previousFocus = this._resolveFocusTarget(active);
		}
	}

	async load(
		route: string,
		beforeAttach?: BeforeModalAttach,
		onLoadError?: (status?: number) => Promise<void>,
	) {
		if (this._destroyed || this.view?._destroyed) return null;
		this._capturePreviousFocus();
		if (this.trigger) this.trigger.disabled = true;
		try {
			const modal = onLoadError
				? await request.get(route, null, { replaceErrorPage: false })
				: await request.get(route);
			if (this._destroyed || this.view?._destroyed) {
				if (this.trigger) this.trigger.disabled = false;
				this._previousFocus = null;
				return null;
			}
			if (!modal?.html) {
				if (onLoadError && modal?.ok === false) {
					await onLoadError(modal.status);
				} else {
					captureError(new Error("No modal HTML provided"), this.trigger, {
						view: this.view?.dataset,
						route,
						modal,
					});
				}
				if (this.trigger) this.trigger.disabled = false;
				this._previousFocus = null;
				return null;
			}
			const attached = await this.attach(modal.html, undefined, beforeAttach);
			if (this.trigger && !attached) this.trigger.disabled = false;
			if (!attached) this._previousFocus = null;
			return attached;
		} catch (error) {
			captureError(error, this.trigger, this.view?.dataset);
			if (this.trigger) this.trigger.disabled = false;
			this._previousFocus = null;
		}
	}

	async attach(
		html: Document | HTMLElement,
		component?: unknown,
		beforeAttach?: BeforeModalAttach,
	): Promise<ModalElement | null | undefined> {
		if (this._destroyed || this.view?._destroyed) return null;
		try {
			const candidate =
				html instanceof HTMLDialogElement
					? html
					: html.querySelector<ModalElement>("dialog#modal, #modal") ||
						(html instanceof HTMLElement ? html : null);
			if (!(candidate instanceof HTMLDialogElement)) return null;
			const modal = candidate as ModalElement;
			if (beforeAttach?.(modal) === false) {
				if (this.trigger) this.trigger.disabled = false;
				return null;
			}
			this._capturePreviousFocus();
			if (this.trigger) this.trigger.disabled = true;
			await withTransition(
				() => {
					if (this._destroyed || this.view?._destroyed) return;
					this._detach(false);
					if (!modal.hasAttribute("closedby")) {
						modal.setAttribute("closedby", "any");
					}
					modal.returnValue = "";
					this._modal = modal;
					document.body.appendChild(modal);
					if (!modal.open) {
						modal.showModal();
					}
					this._attachListeners();
					if (!modal.contains(document.activeElement)) {
						const autofocusTarget = modal.querySelector<HTMLElement>(
							"[autofocus]:not([hidden])",
						);
						const focusTarget =
							(autofocusTarget &&
							!autofocusTarget.hidden &&
							!autofocusTarget.closest("[hidden]")
								? autofocusTarget
								: null) ||
							this._focusableElements(modal)[0] ||
							modal;
						if (focusTarget === modal && !modal.hasAttribute("tabindex")) {
							modal.tabIndex = -1;
						}
						focusTarget.focus({ preventScroll: true });
					}
				},
				{ label: "modal:attach" },
			);
			return this.modal;
		} catch (error) {
			captureError(error, component, this.view?.dataset);
			return null;
		}
	}
}

const SLOW_DELETE_NOTICE_MS = 2000;

export class DeleteModal extends Modal {
	declare deleteButton: HTMLButtonElement | null | undefined;
	declare _deleting: boolean;
	declare _slowTimer: ReturnType<typeof setTimeout> | null;

	constructor(view?: ModalView | null, trigger?: ModalTrigger | null) {
		super(view, trigger);
		this._deleting = false;
		this._slowTimer = null;
	}

	_clearSlowTimer() {
		if (this._slowTimer !== null) {
			clearTimeout(this._slowTimer);
			this._slowTimer = null;
		}
	}

	_setSlowStatus(visible: boolean) {
		const statusEl = this.modal?.querySelector<HTMLElement>(
			"[data-role='delete-status']",
		);
		if (!statusEl) return;
		statusEl.textContent = visible ? "Deleting… this may take a moment." : "";
		statusEl.hidden = !visible;
	}

	_showError(message: string | null) {
		const modal = this.modal;
		if (!modal) return;
		let errorEl = modal.querySelector<HTMLElement>(
			"[data-role='delete-error']",
		);
		if (!errorEl && message) {
			const container =
				modal.querySelector<HTMLElement>("section > div") ||
				modal.querySelector<HTMLElement>("#modal-content") ||
				modal;
			errorEl = document.createElement("p");
			errorEl.dataset.role = "delete-error";
			errorEl.setAttribute("role", "alert");
			errorEl.className = "mt-3 text-delete-default text-sm";
			container.appendChild(errorEl);
		}
		if (!errorEl) return;
		errorEl.textContent = message || "";
		errorEl.hidden = !message;
	}

	override _detach(restoreFocus = true) {
		this._clearSlowTimer();
		this._deleting = false;
		super._detach(restoreFocus);
	}

	async init() {
		const trigger = this.trigger;
		if (!trigger) return;
		const entity =
			trigger.closest<HTMLElement>("[lp-entity]") ||
			trigger
				.closest<ComponentElement>("[lp-component]")
				?._lp_component?.active?.target?.closest<HTMLElement>("[lp-entity]");
		this.key =
			trigger.dataset.deleteKey || entity?.dataset?.key || entity?.id || null;

		if (!this.key || !this.view) {
			captureError(
				new Error("No key or view provided"),
				this.trigger,
				this.view?.dataset,
			);
			return;
		}

		let missingDeleteButton = false;
		const widget = trigger.closest<DeleteHost>("[data-widget]")?._lp_widget;
		await this.load(
			trigger.dataset.deleteModalRoute || ENDPOINTS.delete(this.key),
			(modalElt) => {
				const deleteButton = modalElt.querySelector<HTMLButtonElement>(
					"[data-role='delete']",
				);
				if (!deleteButton) {
					missingDeleteButton = true;
					return false;
				}
				this.deleteButton = deleteButton;
				this.deleteButton.addEventListener("click", this.delete.bind(this));
			},
			widget?.onDeleteLoadError?.bind(widget),
		);

		if (missingDeleteButton) {
			captureError(
				new Error("Delete modal missing [data-role='delete']"),
				this.trigger,
				{ view: this.view?.dataset },
			);
			return;
		}

		const modal = this.modal;
		if (!modal) {
			if (this.trigger) this.trigger.disabled = false;
			return;
		}

		const closeBtn =
			modal.querySelector<HTMLElement>("[lp-control='close']") ??
			this.deleteButton;
		if (closeBtn) {
			closeBtn.focus();
			requestAnimationFrame(() => {
				if (this._destroyed || !modal.isConnected) return;
				if (!modal.contains(document.activeElement)) closeBtn.focus();
			});
		}
	}

	async delete() {
		const { deleteButton, modal } = this;
		if (this._deleting || !deleteButton || !modal) return;
		const spinner = deleteButton.querySelector<HTMLElement>("#spinner");
		this._deleting = true;
		try {
			const route = deleteButton.dataset.route;
			if (!spinner || !route)
				throw new Error("Delete action is missing its spinner or route");
			deleteButton.disabled = true;
			spinner.dataset.visible = "true";
			this.setBusy(true);
			this._showError(null);
			this._setSlowStatus(false);
			this._clearSlowTimer();
			this._slowTimer = setTimeout(() => {
				this._slowTimer = null;
				if (!this._destroyed && this._deleting) {
					this._setSlowStatus(true);
				}
			}, SLOW_DELETE_NOTICE_MS);
			const options = Array.from(
				modal.querySelectorAll<HTMLInputElement>("[data-delete-option][name]"),
			);
			const data = options.length
				? Object.fromEntries(
						options.map((option) => [option.name, option.checked]),
					)
				: null;

			const response = await request.delete(route, data, {
				replaceErrorPage: false,
			});
			this._clearSlowTimer();
			this._setSlowStatus(false);
			if (!response?.ok) {
				this._deleting = false;
				this.setBusy(false);
				deleteButton.disabled = false;
				spinner.dataset.visible = "false";
				this._showError(
					response?.error || "Could not delete. Please try again.",
				);
				return;
			}

			this._deleting = false;
			this.setBusy(false);
			await this.remove();
			const returnUrl = this.trigger?.dataset.returnUrl;
			if (returnUrl) {
				window.location.assign(returnUrl);
				return;
			}

			await this.view?.reconcileChange?.({ type: "delete", key: this.key });
		} catch (error) {
			this._clearSlowTimer();
			this._setSlowStatus(false);
			this._deleting = false;
			this.setBusy(false);
			deleteButton.disabled = false;
			if (spinner) spinner.dataset.visible = "false";
			this._showError(
				error instanceof Error && error.message
					? error.message
					: "Could not delete. Please try again.",
			);
			captureError(error, deleteButton, this.view?.dataset);
		}
	}
}

export class HelpModal extends Modal {
	declare _currentTopic: string | null;
	declare _topicHistory: string[];
	declare _navigating: boolean;

	async init() {
		const trigger = this.trigger;
		if (!trigger) return;
		const section =
			trigger.closest<ComponentElement>("[lp-component]")?._lp_component
				?.help ||
			trigger.getAttribute("lp-help") ||
			trigger.closest("nav[lp-help]")?.getAttribute("lp-help");

		if (!section) {
			captureError(
				new Error("No section provided"),
				this.trigger,
				this.view?.dataset,
			);
			return;
		}

		this._topicHistory = [];
		this._navigating = false;
		const cached = readCachedHelpTopic(section);
		if (cached) {
			await this.attach(cached);
		} else {
			await this.load(ENDPOINTS.help(section), (modal) => {
				writeCachedHelpTopic(section, modal);
			});
		}
		if (this.modal) this._currentTopic = section;
	}

	_detach(restoreFocus = true) {
		this._topicHistory = [];
		this._currentTopic = null;
		this._navigating = false;
		super._detach(restoreFocus);
	}

	_click(event: MouseEvent) {
		const modal = this.modal;
		const target = event.target;
		if (modal && target instanceof Element && modal.contains(target)) {
			if (target.closest("[data-role='help-modal-back']")) {
				event.preventDefault();
				event.stopPropagation();
				void this._goBack();
				return;
			}
			if (
				event.button === 0 &&
				!event.metaKey &&
				!event.ctrlKey &&
				!event.shiftKey &&
				!event.altKey
			) {
				const link = target.closest<HTMLAnchorElement>("a[href]");
				if (link && !link.target) {
					const rawHref = link.getAttribute("href");
					if (rawHref && !rawHref.startsWith("#")) {
						try {
							const url = new URL(rawHref, window.location.origin);
							if (
								url.origin === window.location.origin &&
								!link.hasAttribute("data-help-index")
							) {
								const match = HELP_TOPIC_PATH_RE.exec(url.pathname);
								if (match) {
									event.preventDefault();
									event.stopPropagation();
									void this._navigateTopic(match[1], { pushHistory: true });
									return;
								}
							}
							if (url.protocol === "http:" || url.protocol === "https:") {
								event.preventDefault();
								event.stopPropagation();
								window.open(url.href, "_blank", "noopener,noreferrer");
								return;
							}
						} catch {
							// Malformed hrefs fall through to default handling.
						}
					}
				}
			}
		}
		super._click(event);
	}

	async _goBack() {
		const previous = this._topicHistory.pop();
		if (!previous) return;
		await this._navigateTopic(previous, { pushHistory: false });
	}

	async _navigateTopic(topicId: string, options: { pushHistory: boolean }) {
		if (
			this._destroyed ||
			this.view?._destroyed ||
			!this.modal ||
			this._navigating ||
			topicId === this._currentTopic
		) {
			return;
		}
		this._navigating = true;
		try {
			let html: Document | HTMLElement | null = readCachedHelpTopic(topicId);
			if (!html) {
				const response = await request.get(ENDPOINTS.help(topicId));
				if (this._destroyed || this.view?._destroyed || !this.modal) return;
				html =
					response?.html && typeof response.html !== "string"
						? response.html
						: null;
				const fetchedModal = html?.querySelector<HTMLElement>("#modal");
				if (fetchedModal) writeCachedHelpTopic(topicId, fetchedModal);
			}
			const nextTitle = html
				?.querySelector("#modal-title")
				?.textContent?.trim();
			const nextBody = html?.querySelector("[data-role='help-modal-body']");
			if (!nextBody) {
				window.location.assign(`/help/${topicId}`);
				return;
			}
			const activeModal = this.modal;
			await withTransition(
				() => {
					if (this._destroyed || !activeModal.isConnected) return;
					if (options.pushHistory && this._currentTopic) {
						this._topicHistory.push(this._currentTopic);
					}
					this._currentTopic = topicId;
					const titleEl =
						activeModal.querySelector<HTMLElement>("#modal-title");
					if (titleEl && nextTitle) titleEl.textContent = nextTitle;
					const bodyEl = activeModal.querySelector<HTMLElement>(
						"[data-role='help-modal-body']",
					);
					if (bodyEl) {
						bodyEl.replaceChildren(...nextBody.childNodes);
						bodyEl.scrollTop = 0;
					}
					const backButton = activeModal.querySelector<HTMLButtonElement>(
						"[data-role='help-modal-back']",
					);
					if (backButton) {
						backButton.hidden = this._topicHistory.length === 0;
					}
					const focusTarget =
						backButton && !backButton.hidden
							? backButton
							: activeModal.querySelector<HTMLElement>("[lp-control='close']");
					focusTarget?.focus({ preventScroll: true });
				},
				{ label: "help-modal:navigate" },
			);
		} catch (error) {
			captureError(error, this.modal, this.view?.dataset);
		} finally {
			this._navigating = false;
		}
	}
}

interface OfflineModalRecord {
	id: string;
	kind?: string | null;
	action?: string | null;
	label?: string | null;
	source_url?: string | null;
	conflict_state?: string | null;
	conflict_message?: string | null;
	created_at?: number | null;
	target_key?: string | null;
}

interface OfflineModalSyncRecord {
	sync_id: string;
	key: string;
	source_url?: string | null;
	label?: string | null;
	timestamp?: number;
}

interface OfflineModalView extends ModalView {
	online?: boolean;
	offlineQueue?: {
		records: OfflineModalRecord[];
		retryOne?: (id: string) => Promise<number>;
		cancel?: (match: string) => Promise<unknown>;
		replay?: () => Promise<number>;
	} | null;
	ensureOfflineQueue?: () => Promise<OfflineModalView["offlineQueue"]>;
	SyncManager?: {
		sendUpdates?: (save?: boolean) => Promise<unknown>;
		discardLocalDraft?: (syncId: string) => Promise<boolean>;
	} | null;
	ensureSyncManager?: () => Promise<OfflineModalView["SyncManager"]>;
	syncOfflineIndicator?: () => Promise<void> | void;
	scheduleOfflineReplay?: () => Promise<number>;
}

function formatOfflineAge(timestamp?: number | null): string {
	if (!timestamp || !Number.isFinite(timestamp)) return "";
	const diffSeconds = Math.max(0, Math.floor((Date.now() - timestamp) / 1000));
	if (diffSeconds < 60) return "just now";
	const mins = Math.floor(diffSeconds / 60);
	if (mins < 60) return `${mins}m ago`;
	const hours = Math.floor(mins / 60);
	if (hours < 24) return `${hours}h ago`;
	const days = Math.floor(hours / 24);
	return `${days}d ago`;
}

function safeInternalPath(url?: string | null): string | null {
	if (!url || typeof url !== "string") return null;
	const trimmed = url.trim();
	if (!trimmed.startsWith("/") || trimmed.startsWith("//")) return null;
	return trimmed;
}

export class OfflineModal extends Modal {
	declare _enabled: boolean;
	declare _triggerClick: () => void;
	declare _body: HTMLElement | null;
	declare _refreshListener: (() => void) | null;
	declare _statusNotice: string | null;

	constructor(view?: OfflineModalView | null, trigger?: ModalTrigger | null) {
		super(view, trigger);
		this._enabled = false;
		this._body = null;
		this._refreshListener = null;
		this._statusNotice = null;
		this._triggerClick = () => {
			void this.attach();
		};
	}

	get _offlineView(): OfflineModalView | null {
		return (this.view as OfflineModalView | null) ?? null;
	}

	_isOnline(): boolean {
		const viewOnline = this._offlineView?.online;
		if (typeof viewOnline === "boolean") return viewOnline;
		return typeof navigator !== "undefined" ? navigator.onLine !== false : true;
	}

	async _loadSnapshot(): Promise<{
		mutations: OfflineModalRecord[];
		sync: OfflineModalSyncRecord[];
	}> {
		const queue = this._offlineView?.offlineQueue;
		let mutations: OfflineModalRecord[] = queue ? [...queue.records] : [];
		let sync: OfflineModalSyncRecord[] = [];
		try {
			const { getAllOfflineRecords } = await import("./offline.ts");
			const records = await getAllOfflineRecords();
			if (!queue) {
				mutations = (records.mutations ?? []) as OfflineModalRecord[];
			}
			sync = (records.sync ?? []) as OfflineModalSyncRecord[];
		} catch {
			// Storage unavailable (or mocked environment); keep in-memory view.
		}
		mutations.sort(
			(a, b) => Number(a.created_at || 0) - Number(b.created_at || 0),
		);
		sync.sort((a, b) => Number(b.timestamp || 0) - Number(a.timestamp || 0));
		return { mutations, sync };
	}

	async _renderContent() {
		const body = this._body;
		if (!body || this._destroyed || !this.modal?.isConnected) return;
		const online = this._isOnline();
		const { mutations, sync } = await this._loadSnapshot();
		if (this._destroyed || !this.modal?.isConnected || this._body !== body) {
			return;
		}

		body.replaceChildren();
		const conflicts = mutations.filter((record) =>
			Boolean(record.conflict_state),
		);
		const pendingCount = mutations.length + sync.length;

		// 1. Connection & Sync summary card.
		const summary = body.appendChild(document.createElement("section"));
		summary.dataset.role = "offline-summary";
		summary.className =
			"flex flex-col gap-2 rounded-lg border border-base-light/70 bg-base-bg/60 p-4";

		const summaryHeader = summary.appendChild(document.createElement("div"));
		summaryHeader.className =
			"flex flex-wrap items-center justify-between gap-2";

		const statusPill = summaryHeader.appendChild(
			document.createElement("span"),
		);
		statusPill.dataset.role = "offline-connection-state";
		if (!online) {
			statusPill.className =
				"inline-flex items-center rounded-md border border-task-light bg-task-bg px-2.5 py-0.5 text-xs font-semibold text-task-dark";
			statusPill.textContent = "Offline";
		} else if (conflicts.length > 0) {
			statusPill.className =
				"inline-flex items-center rounded-md border border-delete-light bg-delete-bg px-2.5 py-0.5 text-xs font-semibold text-delete-dark";
			statusPill.textContent = `${conflicts.length} ${conflicts.length === 1 ? "item needs" : "items need"} review`;
		} else if (pendingCount > 0) {
			statusPill.className =
				"inline-flex items-center rounded-md border border-task-light bg-task-bg px-2.5 py-0.5 text-xs font-semibold text-task-dark";
			statusPill.textContent = `${pendingCount} pending ${pendingCount === 1 ? "change" : "changes"}`;
		} else {
			statusPill.className =
				"inline-flex items-center rounded-md border border-project-light bg-project-bg px-2.5 py-0.5 text-xs font-semibold text-project-dark";
			statusPill.textContent = "Online · All synced";
		}

		if (online && mutations.length > 0) {
			const retryAllBtn = summaryHeader.appendChild(
				document.createElement("button"),
			);
			retryAllBtn.type = "button";
			retryAllBtn.dataset.role = "offline-retry-all";
			retryAllBtn.className =
				"cursor-pointer rounded-md border border-base-light bg-surface px-2.5 py-1 text-xs font-semibold text-base-dark transition-colors hover:bg-base-bg disabled:opacity-50";
			retryAllBtn.textContent = "Retry all";
			retryAllBtn.addEventListener("click", () => {
				void this._retryAll(retryAllBtn);
			});
		}

		const helpLink = summaryHeader.appendChild(document.createElement("a"));
		helpLink.href = "/help/offline";
		helpLink.target = "_blank";
		helpLink.rel = "noopener noreferrer";
		helpLink.dataset.help = "offline";
		helpLink.className =
			"ml-auto text-xs font-semibold text-page-default underline hover:text-page-dark";
		helpLink.textContent = "Offline help";

		const summaryCopy = summary.appendChild(document.createElement("p"));
		summaryCopy.className = "text-sm text-base-medium";
		if (!online) {
			summaryCopy.textContent =
				"You are offline (or the server is starting up). Cached pages remain available, and edits to " +
				"documents, notes, and supported forms are saved locally and sync when you reconnect. Search " +
				"and server-only actions are unavailable until you are online again.";
		} else if (conflicts.length > 0) {
			summaryCopy.textContent =
				"Some offline edits conflicted with newer server changes. Open the item to resolve it, retry syncing, or discard the local change.";
		} else if (pendingCount > 0) {
			summaryCopy.textContent =
				"Your browser is online and syncing saved offline changes.";
		} else {
			summaryCopy.textContent =
				"All local edits and queued changes are synced with the server.";
		}

		if (this._statusNotice) {
			const notice = body.appendChild(document.createElement("p"));
			notice.dataset.role = "offline-modal-notice";
			notice.setAttribute("role", "status");
			notice.className = "text-xs font-medium text-base-medium";
			notice.textContent = this._statusNotice;
		}

		// 2. Queued mutations section.
		if (mutations.length > 0) {
			const section = body.appendChild(document.createElement("section"));
			section.dataset.role = "offline-mutations-section";
			section.className = "flex flex-col gap-2";

			const heading = section.appendChild(document.createElement("h3"));
			heading.className =
				"text-xs font-semibold uppercase tracking-wide text-base-medium";
			heading.textContent = `Queued changes (${mutations.length})`;

			const list = section.appendChild(document.createElement("ul"));
			list.className =
				"divide-y divide-base-light/60 rounded-lg border border-base-light/70 bg-surface";

			for (const record of mutations) {
				const li = list.appendChild(document.createElement("li"));
				li.dataset.role = "offline-mutation-item";
				li.dataset.mutationId = record.id;
				li.className = "flex flex-col gap-2 p-3";

				const topRow = li.appendChild(document.createElement("div"));
				topRow.className = "flex items-start justify-between gap-2";

				const info = topRow.appendChild(document.createElement("div"));
				info.className = "min-w-0 flex-1";

				const title = info.appendChild(document.createElement("p"));
				title.className = "truncate text-sm font-semibold text-base-dark";
				title.textContent =
					record.label?.trim() ||
					`${record.kind || "Item"} ${record.action || "change"}`;

				const age = formatOfflineAge(record.created_at);
				if (age) {
					const meta = info.appendChild(document.createElement("p"));
					meta.className = "text-xs text-base-medium";
					meta.textContent = `Saved ${age}`;
				}

				const badge = topRow.appendChild(document.createElement("span"));
				badge.dataset.role = "offline-item-status";
				if (record.conflict_state === "conflict") {
					badge.className =
						"shrink-0 rounded-md border border-delete-light bg-delete-bg px-2 py-0.5 text-xs font-semibold text-delete-dark";
					badge.textContent = "Needs review";
				} else if (record.conflict_state === "locked") {
					badge.className =
						"shrink-0 rounded-md border border-task-light bg-task-bg px-2 py-0.5 text-xs font-semibold text-task-dark";
					badge.textContent = "Busy";
				} else if (record.conflict_state === "error") {
					badge.className =
						"shrink-0 rounded-md border border-delete-light bg-delete-bg px-2 py-0.5 text-xs font-semibold text-delete-dark";
					badge.textContent = "Failed";
				} else {
					badge.className =
						"shrink-0 rounded-md border border-base-light bg-base-bg px-2 py-0.5 text-xs font-semibold text-base-medium";
					badge.textContent = "Pending sync";
				}

				if (record.conflict_message) {
					const msg = li.appendChild(document.createElement("p"));
					msg.dataset.role = "offline-item-message";
					msg.className = "text-xs text-delete-default";
					msg.textContent = record.conflict_message;
				}

				const actions = li.appendChild(document.createElement("div"));
				actions.className = "flex flex-wrap items-center gap-2";

				const openHref = safeInternalPath(record.source_url);
				if (openHref) {
					const openLink = actions.appendChild(document.createElement("a"));
					openLink.href = openHref;
					openLink.dataset.role = "offline-item-open";
					openLink.className =
						"rounded-md border border-base-light bg-surface px-2.5 py-1 text-xs font-semibold text-page-default transition-colors hover:bg-page-bg";
					openLink.textContent = "Open page";
				}

				if (online) {
					const retryBtn = actions.appendChild(
						document.createElement("button"),
					);
					retryBtn.type = "button";
					retryBtn.dataset.role = "offline-item-retry";
					retryBtn.className =
						"cursor-pointer rounded-md border border-base-light bg-surface px-2.5 py-1 text-xs font-semibold text-base-dark transition-colors hover:bg-base-bg disabled:opacity-50";
					retryBtn.textContent = "Retry";
					retryBtn.addEventListener("click", () => {
						void this._retryOne(record.id, retryBtn);
					});
				}

				const discardBtn = actions.appendChild(
					document.createElement("button"),
				);
				discardBtn.type = "button";
				discardBtn.dataset.role = "offline-item-discard";
				discardBtn.className =
					"cursor-pointer rounded-md border border-delete-light/80 bg-surface px-2.5 py-1 text-xs font-semibold text-delete-default transition-colors hover:bg-delete-bg disabled:opacity-50";
				discardBtn.textContent = "Discard";
				discardBtn.addEventListener("click", () => {
					void this._discardMutation(record.id, discardBtn);
				});
			}
		}

		// 3. Pending local document edits section.
		if (sync.length > 0) {
			const section = body.appendChild(document.createElement("section"));
			section.dataset.role = "offline-sync-section";
			section.className = "flex flex-col gap-2";

			const headingRow = section.appendChild(document.createElement("div"));
			headingRow.className = "flex items-center justify-between gap-2";

			const heading = headingRow.appendChild(document.createElement("h3"));
			heading.className =
				"text-xs font-semibold uppercase tracking-wide text-base-medium";
			heading.textContent = `Pending document edits (${sync.length})`;

			if (online && this._offlineView?.ensureSyncManager) {
				const syncBtn = headingRow.appendChild(
					document.createElement("button"),
				);
				syncBtn.type = "button";
				syncBtn.dataset.role = "offline-sync-docs";
				syncBtn.className =
					"cursor-pointer rounded-md border border-base-light bg-surface px-2.5 py-1 text-xs font-semibold text-base-dark transition-colors hover:bg-base-bg disabled:opacity-50";
				syncBtn.textContent = "Sync now";
				syncBtn.addEventListener("click", () => {
					void this._syncDocuments(syncBtn);
				});
			}

			const list = section.appendChild(document.createElement("ul"));
			list.className =
				"divide-y divide-base-light/60 rounded-lg border border-base-light/70 bg-surface";

			for (const doc of sync) {
				const li = list.appendChild(document.createElement("li"));
				li.dataset.role = "offline-sync-item";
				li.dataset.syncId = doc.sync_id;
				li.className = "flex items-center justify-between gap-3 p-3";

				const info = li.appendChild(document.createElement("div"));
				info.className = "min-w-0 flex-1";

				const title = info.appendChild(document.createElement("p"));
				title.className = "truncate text-sm font-semibold text-base-dark";
				title.textContent = doc.label?.trim() || "Document draft";

				const age = formatOfflineAge(doc.timestamp);
				if (age) {
					const meta = info.appendChild(document.createElement("p"));
					meta.className = "text-xs text-base-medium";
					meta.textContent = `Edited ${age}`;
				}

				const actions = li.appendChild(document.createElement("div"));
				actions.className = "flex shrink-0 items-center gap-2";

				const href =
					safeInternalPath(doc.source_url) ||
					(doc.key
						? `/pages/${encodeURIComponent(doc.key)}?tab=document`
						: null);
				if (href) {
					const openLink = actions.appendChild(document.createElement("a"));
					openLink.href = href;
					openLink.dataset.role = "offline-sync-open";
					openLink.className =
						"rounded-md border border-base-light bg-surface px-2.5 py-1 text-xs font-semibold text-page-default transition-colors hover:bg-page-bg";
					openLink.textContent = "Open";
				}

				const discardBtn = actions.appendChild(
					document.createElement("button"),
				);
				discardBtn.type = "button";
				discardBtn.dataset.role = "offline-sync-discard";
				discardBtn.className =
					"cursor-pointer rounded-md border border-delete-light/80 bg-surface px-2.5 py-1 text-xs font-semibold text-delete-default transition-colors hover:bg-delete-bg disabled:opacity-50";
				discardBtn.textContent = "Discard";
				discardBtn.addEventListener("click", () => {
					void this._discardSyncRecord(doc.sync_id, discardBtn);
				});
			}
		}
	}

	async _retryOne(id: string, button: HTMLButtonElement) {
		button.disabled = true;
		this._statusNotice = null;
		try {
			const queue =
				this._offlineView?.offlineQueue ||
				(await this._offlineView?.ensureOfflineQueue?.());
			const replayed = (await queue?.retryOne?.(id)) || 0;
			this._statusNotice =
				replayed > 0
					? "Synced queued change."
					: "Change still needs review or could not sync yet.";
			await this._offlineView?.syncOfflineIndicator?.();
		} finally {
			await this._renderContent();
		}
	}

	async _retryAll(button: HTMLButtonElement) {
		button.disabled = true;
		this._statusNotice = null;
		try {
			const queue =
				this._offlineView?.offlineQueue ||
				(await this._offlineView?.ensureOfflineQueue?.());
			if (queue) {
				const replayed = (await queue.replay?.()) || 0;
				this._statusNotice =
					replayed > 0
						? `Synced ${replayed} queued ${replayed === 1 ? "change" : "changes"}.`
						: "Remaining changes still need review.";
			} else if (this._offlineView?.scheduleOfflineReplay) {
				await this._offlineView.scheduleOfflineReplay();
			}
			await this._offlineView?.syncOfflineIndicator?.();
		} finally {
			await this._renderContent();
		}
	}

	async _discardMutation(id: string, button: HTMLButtonElement) {
		button.disabled = true;
		this._statusNotice = null;
		try {
			const queue =
				this._offlineView?.offlineQueue ||
				(await this._offlineView?.ensureOfflineQueue?.());
			if (queue?.cancel) {
				await queue.cancel(id);
			} else {
				const { deleteOfflineMutations } = await import("./offline.ts");
				await deleteOfflineMutations([id]);
				if (
					typeof window !== "undefined" &&
					typeof window.dispatchEvent === "function" &&
					typeof CustomEvent === "function"
				) {
					window.dispatchEvent(new CustomEvent("offline-work-changed"));
				}
			}
			this._statusNotice = "Discarded local change.";
			await this._offlineView?.syncOfflineIndicator?.();
		} finally {
			await this._renderContent();
		}
	}

	async _discardSyncRecord(syncId: string, button: HTMLButtonElement) {
		button.disabled = true;
		this._statusNotice = null;
		try {
			const manager = this._offlineView?.SyncManager;
			let affectsActiveEditor = false;
			if (manager?.discardLocalDraft) {
				affectsActiveEditor = Boolean(await manager.discardLocalDraft(syncId));
			} else {
				const { deleteSyncRecord } = await import("./offline.ts");
				await deleteSyncRecord(syncId);
				if (
					typeof window !== "undefined" &&
					typeof window.dispatchEvent === "function" &&
					typeof CustomEvent === "function"
				) {
					window.dispatchEvent(new CustomEvent("offline-work-changed"));
				}
			}
			await this._offlineView?.syncOfflineIndicator?.();
			if (affectsActiveEditor && typeof window !== "undefined") {
				await this.remove();
				window.location?.reload?.();
				return;
			}
			this._statusNotice = "Discarded local document draft.";
		} finally {
			await this._renderContent();
		}
	}

	async _syncDocuments(button: HTMLButtonElement) {
		button.disabled = true;
		this._statusNotice = null;
		try {
			const manager =
				this._offlineView?.SyncManager ||
				(await this._offlineView?.ensureSyncManager?.());
			await manager?.sendUpdates?.(true);
			await this._offlineView?.syncOfflineIndicator?.();
		} finally {
			await this._renderContent();
		}
	}

	_detach(restoreFocus = true) {
		if (
			this._refreshListener &&
			typeof window !== "undefined" &&
			typeof window.removeEventListener === "function"
		) {
			window.removeEventListener("offline-work-changed", this._refreshListener);
		}
		this._refreshListener = null;
		this._body = null;
		this._statusNotice = null;
		super._detach(restoreFocus);
	}

	async attach() {
		if (this._destroyed || this.view?._destroyed || this.modal) {
			return this.modal;
		}
		const { modal, body } = createModalDialog({
			title: "Offline & Sync",
			widthClass: "w-[min(36rem,calc(100vw-2rem))]",
			bodyClass: "flex flex-col gap-4 p-6 text-base-medium",
		});

		const loading = body.appendChild(document.createElement("p"));
		loading.className = "text-sm text-base-medium";
		loading.textContent = this._isOnline()
			? "Checking sync status…"
			: "You are offline (or the server is starting up). Cached pages remain available, and edits to " +
				"documents, notes, and supported forms are saved locally and sync when you reconnect. Search " +
				"and server-only actions are unavailable until you are online again.";

		await super.attach(modal);
		if (this._destroyed || this.view?._destroyed || this.modal !== modal) {
			return this.modal;
		}
		this._body = body;
		this._statusNotice = null;
		if (
			!this._refreshListener &&
			typeof window !== "undefined" &&
			typeof window.addEventListener === "function"
		) {
			this._refreshListener = () => {
				void this._renderContent();
			};
			window.addEventListener("offline-work-changed", this._refreshListener);
		}
		await this._renderContent();
		return this.modal;
	}

	enable() {
		if (!this.trigger || this._destroyed || this._enabled) return;
		this.trigger.addEventListener("click", this._triggerClick);
		this._enabled = true;
	}

	disable() {
		if (!this.trigger || !this._enabled) return;
		this.trigger.removeEventListener("click", this._triggerClick);
		this._enabled = false;
	}

	destroy() {
		if (this._destroyed) return;
		this.disable();
		super.destroy();
	}
}
