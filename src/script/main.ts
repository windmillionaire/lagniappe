import "../style/main.css";

import { CoalescingRunner } from "./shared/coalescingRunner.ts";
import {
	type ConnectivityPatch,
	type ConnectivitySnapshot,
	connectivity,
} from "./shared/connectivity.ts";
import { applyNotificationStateHeader } from "./shared/notificationState.ts";
import { connectivityMessage } from "./shared/protocol.ts";
import { installUpstreamUnavailableBanner } from "./shared/upstreamUnavailable.ts";
import { type ActiveView, loadView } from "./viewRegistry.ts";
import type { ViewRoot, ViewSyncOptions } from "./views/base/shell.ts";

declare global {
	interface Window {
		__CONNECTIVITY__?: ConnectivitySnapshot;
		__CONNECTIVITY_READY__?: Promise<void>;
		__INITIALIZED__?: boolean;
		__NAVIGATION_TRANSITION_READY__?: Promise<void>;
		__NAVIGATION_TRANSITION_SETTLED__?: boolean;
		__PING_PENDING__?: Promise<boolean> | null;
	}
}

type LifecycleSyncOptions = ViewSyncOptions & {
	browser?: ConnectivitySnapshot["browser"];
};

async function onError(event: ErrorEvent | PromiseRejectionEvent) {
	const {
		captureError,
		isSkippedViewTransitionError,
		isTransientNetworkError,
	} = await import("./shared/errors.ts");
	const eventError: unknown = "error" in event ? event.error : undefined;
	const rejection: unknown = "reason" in event ? event.reason : undefined;
	const message = "message" in event ? event.message : undefined;
	const error = eventError || rejection || message || "Unknown error";
	if (isSkippedViewTransitionError(error) || isTransientNetworkError(error)) {
		event.preventDefault();
		return;
	}
	const context =
		event.type === "unhandledrejection"
			? { event: { type: "unhandledrejection" } }
			: {};
	const element =
		document.activeElement !== document.body ? document.activeElement : null;

	captureError(error, element, context);
}

window.__CONNECTIVITY__ = connectivity.snapshot();
// Optional observation boundary for callers that explicitly need the latest
// background connectivity cycle to settle. Rendering never awaits this.
window.__CONNECTIVITY_READY__ = Promise.resolve();

function publishNavigationTransitionReadiness() {
	// A parser-time observer can publish the exact `pagereveal` boundary before
	// this deferred module evaluates. Preserve it when available.
	if (window.__NAVIGATION_TRANSITION_READY__) return;
	window.__NAVIGATION_TRANSITION_SETTLED__ = false;
	window.__NAVIGATION_TRANSITION_READY__ = new Promise<void>((resolve) => {
		const publishWhenInactive = () => {
			const transition = document.activeViewTransition;
			if (transition) {
				Promise.resolve(transition.finished)
					.catch(() => undefined)
					.then(() => requestAnimationFrame(publishWhenInactive));
				return;
			}
			window.__NAVIGATION_TRANSITION_SETTLED__ = true;
			resolve();
		};

		if (document.activeViewTransition) {
			publishWhenInactive();
			return;
		}

		// Cross-document transitions begin after `pagereveal` and the first
		// rendered frame. Sample after that paint so an initially absent active
		// transition cannot be mistaken for a settled navigation.
		requestAnimationFrame(() => requestAnimationFrame(publishWhenInactive));
	});
}

// Product startup remains independent; browser tests can await visual
// completion after the destination view publishes structural readiness.
publishNavigationTransitionReadiness();

let __activeView: Promise<ActiveView | null> | null = null;
const COLD_VIEW_TRIGGER_SELECTOR =
	"[lp-show], [lp-close], [lp-control], [data-role='menu-trigger'], [data-role='flipper'], #filter-bar [data-role='add-trigger'], #filter-bar [data-role='saved-trigger'], #filter-bar [data-role='clear-filters']";
let _pendingColdTrigger: HTMLElement | null = null;

function _clearPendingColdTrigger() {
	_pendingColdTrigger?.removeAttribute("aria-busy");
	_pendingColdTrigger = null;
}

const getView = async () => {
	const viewElt = document.querySelector<ViewRoot>("[lp-view]");
	if (!viewElt) return null;

	if (viewElt._lp_view) return viewElt._lp_view;

	if (__activeView) return await __activeView;

	const disconnected = () => viewElt.isConnected === false;
	__activeView = (async () => {
		const viewModule = await loadView(viewElt.dataset.kind);
		if (!viewModule) {
			_clearPendingColdTrigger();
			const { captureError } = await import("./shared/errors.ts");
			captureError(
				new Error(`Unknown view kind: ${viewElt.dataset.kind || "missing"}`),
				viewElt,
				{ view_kind: viewElt.dataset.kind || "" },
			);
			return null;
		}

		if (disconnected()) {
			_clearPendingColdTrigger();
			return null;
		}
		const view = new viewModule.default(viewElt);
		await view.init();
		if (view._destroyed || disconnected()) {
			_clearPendingColdTrigger();
			return null;
		}
		view.publish?.();
		const replay = _pendingColdTrigger;
		_clearPendingColdTrigger();
		if (replay?.isConnected && viewElt.dataset?.interactive === "true") {
			replay.click();
		}
		return view;
	})();

	return await __activeView;
};

let _ping: Promise<boolean> | null = null;
// Include browser scheduling and connection setup, not just handler latency.
const SERVER_HEALTH_TIMEOUT_MS = 5_000;

export async function pingServer() {
	if (_ping) return _ping;

	_ping = (async () => {
		try {
			const response = await fetch("/l/ping", {
				method: "HEAD",
				priority: "low",
				signal: AbortSignal.timeout(SERVER_HEALTH_TIMEOUT_MS),
			} as RequestInit & { priority: "low" });
			applyNotificationStateHeader(response.headers);
			return response.ok;
		} catch {
			return false;
		} finally {
			_ping = null;
		}
	})();
	const pending = _ping;
	window.__PING_PENDING__ = pending;
	void pending.finally(() => {
		if (window.__PING_PENDING__ === pending) window.__PING_PENDING__ = null;
	});

	return pending;
}

let _pollTimeout: ReturnType<typeof setTimeout> | null = null;

const KEEP_AWAKE_MS = 10 * 60 * 1000;
const POLL_MS = 2 * 1000;
const OFFLINE_POLL_MS = 5 * 1000;

function stopPolling() {
	if (!_pollTimeout) return;
	clearTimeout(_pollTimeout);
	_pollTimeout = null;
}

function pollServer(online: boolean) {
	stopPolling();
	// Healthy testing-mode views do not need the production keep-awake timer,
	// but an offline view still needs a retry in case the browser misses the
	// native online transition after an offline reload.
	if (window.__TESTING__ && online) return;

	const browserOnline = connectivity.snapshot().browser === "online";
	const delay = online
		? KEEP_AWAKE_MS
		: browserOnline
			? POLL_MS
			: OFFLINE_POLL_MS;
	_pollTimeout = setTimeout(syncView, delay);
}

function resolveSyncOptions({
	hidden = documentInactive(),
	blurred = hidden && !document.hidden && document.hasFocus?.() === false,
	blurredAt = blurred ? Date.now() : null,
	force = false,
	browser = navigator.onLine === false ? "offline" : "online",
}: LifecycleSyncOptions = {}) {
	return { hidden, blurred, blurredAt, force, browser };
}

/**
 * Treat a visible tab in an unfocused browser window as inactive. Focus runs
 * an explicit catch-up cycle, so ordinary periodic work can stop while the
 * user is working elsewhere. Rendered deferred operations receive the bounded
 * visible-blur exception downstream.
 *
 */
function documentInactive() {
	return document.hidden || document.hasFocus?.() === false;
}

function updateConnectivity(patch: ConnectivityPatch) {
	const state = connectivity.transition(patch);
	window.__CONNECTIVITY__ = state;
	navigator.serviceWorker?.controller?.postMessage(connectivityMessage(state));
	return state;
}

function mergeSyncOptions(
	pending: LifecycleSyncOptions,
	incoming: LifecycleSyncOptions,
): LifecycleSyncOptions {
	const merged: LifecycleSyncOptions = {
		force: Boolean(pending.force || incoming.force),
	};
	const hidden =
		incoming.hidden === undefined ? pending.hidden : Boolean(incoming.hidden);
	const blurred =
		incoming.blurred === undefined
			? pending.blurred
			: Boolean(incoming.blurred);
	const blurredAt =
		incoming.blurredAt === undefined ? pending.blurredAt : incoming.blurredAt;
	const browser =
		incoming.browser === undefined ? pending.browser : incoming.browser;
	if (hidden !== undefined) merged.hidden = hidden;
	if (blurred !== undefined) merged.blurred = blurred;
	if (blurredAt !== undefined) merged.blurredAt = blurredAt;
	if (browser !== undefined) merged.browser = browser;
	return merged;
}

async function syncViewOnce({
	hidden = documentInactive(),
	blurred = hidden && !document.hidden && document.hasFocus?.() === false,
	blurredAt = blurred ? Date.now() : null,
	force = false,
	browser = navigator.onLine === false ? "offline" : "online",
}: LifecycleSyncOptions = {}) {
	const controller = navigator.serviceWorker?.controller
		? "controlled"
		: "uncontrolled";
	// Publish before view loading can issue a cached GET. A navigation may have
	// canceled the previous document's ping and left its worker state offline.
	updateConnectivity({
		browser,
		controller,
		visibility: hidden ? "hidden" : "visible",
	});
	const viewPromise = getView();
	if (hidden) {
		stopPolling();
		const view = await viewPromise;
		if (view?.sync) {
			await view.sync({ hidden: true, blurred, blurredAt, force });
		}
		return;
	}

	const online = await pingServer();

	updateConnectivity({ server: online ? "online" : "offline" });
	pollServer(online);

	const view = await viewPromise;
	if (view?.sync) {
		await view.sync({ hidden, blurred: false, blurredAt: null, force });
	}
}

let _activeSyncState: {
	hidden: boolean;
	blurred: boolean;
	browser: ConnectivitySnapshot["browser"];
} | null = null;

const _syncRunner = new CoalescingRunner<LifecycleSyncOptions>(
	async (pending) => {
		const nextSync = resolveSyncOptions(pending);
		_activeSyncState = {
			hidden: nextSync.hidden,
			blurred: nextSync.blurred,
			browser: nextSync.browser,
		};
		try {
			await syncViewOnce(nextSync);
		} finally {
			_activeSyncState = null;
		}
	},
	{
		coalesce: mergeSyncOptions,
		equals: (activeOrPending, incoming) => {
			if (
				incoming.force ||
				!_activeSyncState ||
				activeOrPending !== _syncRunner.currentItem
			) {
				return false;
			}
			const resolved = resolveSyncOptions(incoming);
			return (
				resolved.hidden === _activeSyncState.hidden &&
				resolved.blurred === _activeSyncState.blurred &&
				resolved.browser === _activeSyncState.browser
			);
		},
		continueOnError: true,
	},
);

export function syncView(options: LifecycleSyncOptions = {}) {
	const wasActive = _syncRunner.active;
	const pending = _syncRunner.run(options);
	if (!wasActive) window.__CONNECTIVITY_READY__ = pending;
	return pending;
}

/**
 * Publish native browser-link changes before scheduling health checks, view
 * synchronization, or replay. Consumers can read connectivity synchronously;
 * only callers that need the background cycle's completion await the result.
 *
 */
function browserConnectivityChanged(browser: ConnectivitySnapshot["browser"]) {
	updateConnectivity({ browser });
	return syncView({ browser });
}

export function suspendCurrentView({
	blurred = false,
	blurredAt = blurred ? Date.now() : null,
}: Pick<ViewSyncOptions, "blurred" | "blurredAt"> = {}) {
	updateConnectivity({
		browser: navigator.onLine === false ? "offline" : "online",
		controller: navigator.serviceWorker?.controller
			? "controlled"
			: "uncontrolled",
		visibility: "hidden",
	});
	return syncView({ hidden: true, blurred, blurredAt });
}

function setTestMode() {
	const mode = document
		?.querySelector("meta[name='mode']")
		?.getAttribute("content");
	if (mode === "testing") {
		window.__TESTING__ = true;
	}
}

function pageMode() {
	return document?.querySelector("meta[name='mode']")?.getAttribute("content");
}

async function startAnalytics() {
	const { analytics } = await import("./shared/analytics.ts");
	analytics.view();
}

function startErrorHandling() {
	window.addEventListener("unhandledrejection", onError);
	window.addEventListener("error", onError);
}

function startServiceWorker() {
	if (!("serviceWorker" in navigator)) return;
	navigator.serviceWorker.register("/sw.js").catch(async (error) => {
		const { captureNetworkError } = await import("./shared/errors.ts");
		captureNetworkError(error, "/sw.js", { context: "service_worker" });
	});

	navigator.serviceWorker.addEventListener("controllerchange", async () => {
		updateConnectivity({
			controller: navigator.serviceWorker?.controller
				? "controlled"
				: "uncontrolled",
		});
		const { clearRecentSearchResults } = await import("./shared/storage.ts");
		clearRecentSearchResults();
		syncView();
	});
}

async function startAuthenticatedLifecycle() {
	startErrorHandling();
	void syncView();

	document.addEventListener("visibilitychange", () => {
		document.hidden ? suspendCurrentView() : syncView();
	});
	window.addEventListener("offline", () =>
		browserConnectivityChanged("offline"),
	);
	window.addEventListener("online", () => browserConnectivityChanged("online"));
	window.addEventListener("blur", () =>
		suspendCurrentView({ blurred: !document.hidden }),
	);
	window.addEventListener("focus", () =>
		syncView({ hidden: false, blurred: false, blurredAt: null }),
	);
	window.addEventListener("pagehide", () => suspendCurrentView());
	window.addEventListener("pageshow", (event) => {
		if (!event.persisted) return;
		syncView({ force: true });
	});

	const [{ initializeLogoutForms }, { updateUserData }] = await Promise.all([
		import("./shared/logout.ts"),
		import("./shared/user.ts"),
	]);
	initializeLogoutForms();
	void startAnalytics();
	updateUserData();
}

export function installNavMenu() {
	const MENU = "[data-role='nav-menu']";
	const PANEL = "[data-role='nav-menu-panel']";
	const TRIGGER = "[data-role='nav-menu-trigger']";
	const ITEM = "[role='menuitem']";

	const supportsCssAnchorPositioning = () =>
		typeof CSS !== "undefined" &&
		typeof CSS.supports === "function" &&
		CSS.supports("position-area: block-end") &&
		CSS.supports("anchor-name: --a");

	const isOpen = (panel: HTMLElement) => {
		try {
			return panel.matches(":popover-open");
		} catch {
			return false;
		}
	};

	const positionPanel = (trigger: HTMLElement, panel: HTMLElement) => {
		const rect = trigger.getBoundingClientRect();
		const vw = document.documentElement.clientWidth || window.innerWidth || 0;
		const width =
			panel.getBoundingClientRect().width || panel.offsetWidth || 240;
		const left = vw
			? Math.max(8, Math.min(rect.left, vw - width - 8))
			: Math.max(8, rect.left);
		panel.style.left = `${Math.round(left)}px`;
		panel.style.top = `${Math.round(rect.bottom + 8)}px`;
	};

	const clearNavigationState = (panel: HTMLElement) => {
		delete panel.dataset.navigating;
		const busy = panel.querySelector<HTMLElement>("[data-navigating]");
		if (busy) {
			busy.removeAttribute("aria-busy");
			delete busy.dataset.navigating;
		}
	};

	const repositionOpenMenus = () => {
		if (supportsCssAnchorPositioning()) return;
		document.querySelectorAll<HTMLElement>(PANEL).forEach((panel) => {
			if (!isOpen(panel)) return;
			const trigger = panel
				.closest<HTMLElement>(MENU)
				?.querySelector<HTMLButtonElement>(TRIGGER);
			if (trigger) positionPanel(trigger, panel);
		});
	};

	let resizeAttached = false;
	const syncResizeListener = () => {
		if (supportsCssAnchorPositioning()) {
			if (resizeAttached) {
				window.removeEventListener("resize", repositionOpenMenus);
				resizeAttached = false;
			}
			return;
		}
		const anyOpen = Array.from(
			document.querySelectorAll<HTMLElement>(PANEL),
		).some((panel) => isOpen(panel));
		if (anyOpen && !resizeAttached) {
			window.addEventListener("resize", repositionOpenMenus, { passive: true });
			resizeAttached = true;
		} else if (!anyOpen && resizeAttached) {
			window.removeEventListener("resize", repositionOpenMenus);
			resizeAttached = false;
		}
	};

	const closeOpenMenus = () => {
		document.querySelectorAll<HTMLElement>(PANEL).forEach((panel) => {
			clearNavigationState(panel);
			if (isOpen(panel)) {
				try {
					panel.hidePopover();
				} catch {
					// Ignore if already dismissed.
				}
			}
			const trigger = panel
				.closest<HTMLElement>(MENU)
				?.querySelector<HTMLButtonElement>(TRIGGER);
			trigger?.setAttribute("aria-expanded", "false");
		});
		syncResizeListener();
	};

	// Position synchronously before first paint when CSS Anchor Positioning is
	// unavailable; native `toggle` fires asynchronously after paint.
	document.addEventListener(
		"beforetoggle",
		(event) => {
			if (supportsCssAnchorPositioning()) return;
			const panel = event.target;
			if (!(panel instanceof HTMLElement) || !panel.matches(PANEL)) return;
			if ((event as ToggleEvent).newState !== "open") return;
			const trigger = panel
				.closest<HTMLElement>(MENU)
				?.querySelector<HTMLButtonElement>(TRIGGER);
			if (trigger) positionPanel(trigger, panel);
		},
		true,
	);

	let unreadMessagesCheckedAt = 0;
	let unreadMessagesInflight = false;
	const UNREAD_MESSAGES_TTL_MS = 15_000;

	const syncNavMessagesUnread = (panel: HTMLElement) => {
		const link = panel.querySelector<HTMLAnchorElement>(
			"[data-role='nav-messages-link'][data-unread-route]",
		);
		const dot = link?.querySelector<HTMLElement>(
			"[data-role='messages-unread-dot']",
		);
		const route = link?.dataset.unreadRoute;
		if (!link || !dot || !route) return;
		if (typeof navigator !== "undefined" && navigator.onLine === false) return;
		const now = Date.now();
		if (
			unreadMessagesInflight ||
			(unreadMessagesCheckedAt > 0 &&
				now - unreadMessagesCheckedAt < UNREAD_MESSAGES_TTL_MS)
		) {
			return;
		}
		unreadMessagesInflight = true;
		void fetch(route, {
			credentials: "same-origin",
			headers: { Accept: "application/json" },
		})
			.then(async (response) => {
				if (!response.ok) return;
				const data = (await response.json()) as { has_unread?: unknown };
				unreadMessagesCheckedAt = Date.now();
				const hasUnread = Boolean(data?.has_unread);
				dot.dataset.visible = hasUnread ? "true" : "false";
				if (hasUnread) {
					link.setAttribute("aria-label", "Messages (unread)");
				} else {
					link.removeAttribute("aria-label");
				}
			})
			.catch(() => {
				// Best-effort nav indicator; ignore transient network errors.
			})
			.finally(() => {
				unreadMessagesInflight = false;
			});
	};

	if (
		document.querySelector("[data-role='nav-messages-link'][data-unread-route]")
	) {
		window.addEventListener("notification-state", () => {
			unreadMessagesCheckedAt = 0;
		});
	}

	document.addEventListener(
		"toggle",
		(event) => {
			const panel = event.target;
			if (!(panel instanceof HTMLElement) || !panel.matches(PANEL)) return;
			const open = (event as ToggleEvent).newState === "open";
			const trigger = panel
				.closest<HTMLElement>(MENU)
				?.querySelector<HTMLButtonElement>(TRIGGER);
			trigger?.setAttribute("aria-expanded", String(open));
			if (open) {
				if (trigger && !supportsCssAnchorPositioning()) {
					positionPanel(trigger, panel);
				}
				syncNavMessagesUnread(panel);
			} else {
				clearNavigationState(panel);
			}
			syncResizeListener();
		},
		true,
	);

	window.addEventListener("pageshow", closeOpenMenus);
	window.addEventListener("pagehide", closeOpenMenus);

	document.addEventListener("click", (event) => {
		const target = event.target instanceof Element ? event.target : null;
		const navLink = target?.closest<HTMLAnchorElement>(`${PANEL} a${ITEM}`);
		if (
			navLink &&
			!event.defaultPrevented &&
			event.button === 0 &&
			!(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) &&
			navLink.target !== "_blank"
		) {
			const panel = navLink.closest<HTMLElement>(PANEL);
			if (panel) {
				panel.dataset.navigating = "true";
				navLink.dataset.navigating = "true";
				navLink.setAttribute("aria-busy", "true");
			}
			return;
		}

		const viewElt = target?.closest<ViewRoot>("[lp-view]");
		if (
			viewElt &&
			viewElt.dataset?.interactive !== "true" &&
			!viewElt.hasAttribute("initialized")
		) {
			const coldTrigger = target?.closest<HTMLElement>(
				COLD_VIEW_TRIGGER_SELECTOR,
			);
			if (coldTrigger && viewElt.contains(coldTrigger)) {
				event.preventDefault();
				if (_pendingColdTrigger && _pendingColdTrigger !== coldTrigger) {
					_pendingColdTrigger.removeAttribute("aria-busy");
				}
				_pendingColdTrigger = coldTrigger;
				coldTrigger.setAttribute("aria-busy", "true");
			}
		}
	});

	document.addEventListener("keydown", (event) => {
		if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
		const openPanel = Array.from(
			document.querySelectorAll<HTMLElement>(PANEL),
		).find((panel) => isOpen(panel));
		if (!openPanel) return;
		const items = Array.from(openPanel.querySelectorAll<HTMLElement>(ITEM));
		if (!items.length) return;
		event.preventDefault();
		const current = items.indexOf(document.activeElement as HTMLElement);
		let next = 0;
		if (event.key === "ArrowDown") {
			next = current < 0 ? 0 : (current + 1) % items.length;
		} else if (event.key === "ArrowUp") {
			next = current <= 0 ? items.length - 1 : current - 1;
		} else if (event.key === "End") {
			next = items.length - 1;
		}
		items[next]?.focus();
	});
}

export function initialize() {
	if (window.__INITIALIZED__) return;
	window.__INITIALIZED__ = true;
	setTestMode();
	installUpstreamUnavailableBanner();
	installNavMenu();
	const mode = pageMode();
	// Registration is fire-and-forget, but the controller/cache boundary is
	// foundational infrastructure. Establish it before view startup instead of
	// introducing it later during live interaction.
	startServiceWorker();
	if (mode === "public") {
		void getView();
		startErrorHandling();
		void startAnalytics();
		return;
	}
	void startAuthenticatedLifecycle();
}

document.readyState === "loading"
	? document.addEventListener("DOMContentLoaded", initialize, { once: true })
	: initialize();
