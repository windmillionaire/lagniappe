import { request } from "./request.ts";

export interface AnalyticsPayload {
	path?: string;
	[key: string]: string | number | undefined;
}

interface FetchLaterInit extends RequestInit {
	activateAfter?: number;
}

interface FetchLaterResult {
	readonly activated: boolean;
}

type FetchLaterFn = (
	input: RequestInfo | URL,
	init?: FetchLaterInit,
) => FetchLaterResult;

interface GlobalWithFetchLater {
	fetchLater?: FetchLaterFn;
}

const ANALYTICS_ENDPOINT = "/analytics/track";
const BEACON_REFRESH_MS = 15_000;
const SCROLL_MILESTONES = [25, 50, 75, 90, 100] as const;

const meta = (name: string) =>
	document.querySelector(`meta[name="${name}"]`)?.getAttribute("content") || "";

const token = () =>
	document.querySelector<HTMLInputElement>("#token")?.value || "";

const analyticsEnabled = () => meta("analytics") === "true";

const navigationEntry = (): PerformanceNavigationTiming | null => {
	const entry = performance.getEntriesByType?.("navigation")?.[0];
	if (!entry || !("type" in entry)) return null;
	return entry as PerformanceNavigationTiming;
};

const navigationType = () => {
	const navigation = navigationEntry();
	return navigation && typeof navigation.type === "string"
		? navigation.type
		: "";
};

const ttfbMs = (): number | undefined => {
	const navigation = navigationEntry();
	if (!navigation) return undefined;
	const start = Number(navigation.requestStart);
	const responseStart = Number(navigation.responseStart);
	if (!Number.isFinite(start) || !Number.isFinite(responseStart)) {
		return undefined;
	}
	const value = Math.round(responseStart - start);
	return value > 0 && value < 60_000 ? value : undefined;
};

const colorScheme = (): "dark" | "light" | undefined => {
	if (
		typeof window === "undefined" ||
		typeof window.matchMedia !== "function"
	) {
		return undefined;
	}
	try {
		return window.matchMedia("(prefers-color-scheme: dark)").matches
			? "dark"
			: "light";
	} catch {
		return undefined;
	}
};

const viewportBucket = (): "mobile" | "tablet" | "desktop" | undefined => {
	if (typeof window === "undefined" || !Number.isFinite(window.innerWidth)) {
		return undefined;
	}
	const width = window.innerWidth;
	if (width <= 0) return undefined;
	if (width < 640) return "mobile";
	if (width < 1024) return "tablet";
	return "desktop";
};

const pageTitle = () =>
	meta("analytics-title") ||
	document
		.querySelector("[lp-view] [data-nav='view'] [data-role='title']")
		?.textContent?.trim() ||
	document.title.trim();

const environmentData = (): AnalyticsPayload => {
	const data: AnalyticsPayload = {};
	const scheme = colorScheme();
	if (scheme) data.color_scheme = scheme;
	const viewport = viewportBucket();
	if (viewport) data.viewport = viewport;
	const ttfb = ttfbMs();
	if (ttfb !== undefined) data.ttfb_ms = ttfb;
	return data;
};

const viewData = (action: string): AnalyticsPayload => {
	const view = document.querySelector<HTMLElement>("[lp-view]");
	return {
		action,
		path: window.location.pathname,
		query: window.location.search || "",
		page_title: pageTitle(),
		view_kind: view?.dataset.kind || "",
		entity_key: view?.dataset.key || "",
		entity_hash: view?.dataset.hash || "",
		index: view?.dataset.index || "",
		public_id: meta("analytics-public-id"),
		referrer: document.referrer || "",
		navigation_type: navigationType(),
		...environmentData(),
	};
};

export function getTotalForegroundTimeMs(fallbackMs?: number): number {
	const now = performance.now();
	const entries = performance.getEntriesByType?.("visibility-state") ?? [];
	if (entries.length > 0) {
		let total = 0;
		for (let i = 0; i < entries.length; i++) {
			const entry = entries[i];
			if (entry.name === "visible") {
				const start = entry.startTime;
				const end = i + 1 < entries.length ? entries[i + 1].startTime : now;
				if (end > start) total += end - start;
			}
		}
		return total;
	}
	return fallbackMs !== undefined ? Math.max(0, fallbackMs) : Math.max(0, now);
}

function measureScrollDepth(): number {
	const root = document.documentElement;
	const body = document.body;
	const docHeight = Math.max(root?.scrollHeight || 0, body?.scrollHeight || 0);
	const viewportHeight = window.innerHeight || root?.clientHeight || 0;
	if (docHeight <= 0 || viewportHeight <= 0) return 0;
	if (docHeight <= viewportHeight + 24) return 100;
	const reached = (window.scrollY || 0) + viewportHeight;
	return Math.min(100, Math.max(0, Math.round((reached / docHeight) * 100)));
}

function fallbackFetchLater(
	url: RequestInfo | URL,
	init: FetchLaterInit = {},
): FetchLaterResult {
	let timeoutHandle: ReturnType<typeof setTimeout> | undefined;
	let activated = false;

	const destroy = () => {
		document.removeEventListener("visibilitychange", onVisibility);
		window.removeEventListener("pagehide", sendNow);
		if (timeoutHandle !== undefined) {
			clearTimeout(timeoutHandle);
			timeoutHandle = undefined;
		}
	};

	const sendNow = () => {
		if (activated) return;
		if (!init.signal?.aborted) {
			activated = true;
			const { activateAfter: _ignored, signal: _signal, ...fetchInit } = init;
			try {
				void fetch(url, {
					...fetchInit,
					keepalive: true,
				}).catch(() => {
					// A rejected keepalive must not cause an unhandled rejection.
				});
			} catch {
				// Analytics must never affect the page using it.
			}
		}
		destroy();
	};

	const onVisibility = () => {
		if (document.visibilityState === "hidden") {
			sendNow();
		}
	};

	if (document.visibilityState === "hidden") {
		queueMicrotask(sendNow);
	} else {
		document.addEventListener("visibilitychange", onVisibility);
		window.addEventListener("pagehide", sendNow);
		if (typeof init.activateAfter === "number" && init.activateAfter >= 0) {
			timeoutHandle = setTimeout(sendNow, init.activateAfter);
		}
	}

	init.signal?.addEventListener("abort", destroy, { once: true });

	return {
		get activated() {
			return activated;
		},
	};
}

function resolveFetchLater(): { fn: FetchLaterFn; native: boolean } {
	const candidate = (globalThis as GlobalWithFetchLater).fetchLater;
	if (typeof candidate === "function") {
		return { fn: candidate.bind(globalThis), native: true };
	}
	return { fn: fallbackFetchLater, native: false };
}

class PublicEngagementTracker {
	private basePayload: AnalyticsPayload;
	private maxScrollDepth = 0;
	private lastQueuedMilestone = 0;
	private lcpMs: number | undefined;
	private tocClicks = 0;
	private outboundClicks = 0;
	private accumulatedVisibleMs = 0;
	private visibleSince: number | null = null;
	private scrollRaf: number | null = null;
	private refreshTimer: ReturnType<typeof setInterval> | null = null;
	private lcpObserver: PerformanceObserver | null = null;
	private controller: AbortController | null = null;
	private pending: FetchLaterResult | null = null;
	private destroyed = false;

	constructor(basePayload: AnalyticsPayload) {
		this.basePayload = basePayload;
		if (document.visibilityState === "visible") {
			this.visibleSince = performance.now();
		}
		this.maxScrollDepth = measureScrollDepth();
		this.lastQueuedMilestone = this._milestoneFor(this.maxScrollDepth);
		this._observeLcp();
		document.addEventListener("visibilitychange", this._onVisibilityChange);
		window.addEventListener("scroll", this._onScroll, { passive: true });
		document.addEventListener("click", this._onClick, { passive: true });
		window.addEventListener("load", this._onLoad, { once: true });
		this.refreshTimer = setInterval(this._onRefreshTick, BEACON_REFRESH_MS);
		this.queueBeacon();
	}

	private _milestoneFor(depth: number): number {
		let highest = 0;
		for (const milestone of SCROLL_MILESTONES) {
			if (depth >= milestone) highest = milestone;
		}
		return highest;
	}

	private _observeLcp() {
		if (typeof PerformanceObserver !== "function") return;
		try {
			const observer = new PerformanceObserver((list) => {
				const entries = list.getEntries();
				const latest = entries[entries.length - 1];
				if (!latest) return;
				const value = Math.round(latest.startTime);
				if (value > 0 && value < 60_000) {
					this.lcpMs = value;
				}
			});
			observer.observe({ type: "largest-contentful-paint", buffered: true });
			this.lcpObserver = observer;
		} catch {
			// LCP observation is optional when unsupported.
		}
	}

	private _foregroundMs(): number {
		const fallbackMs =
			this.accumulatedVisibleMs +
			(this.visibleSince !== null
				? Math.max(0, performance.now() - this.visibleSince)
				: 0);
		return getTotalForegroundTimeMs(fallbackMs);
	}

	private _buildPayload(): AnalyticsPayload {
		const payload: AnalyticsPayload = {
			...this.basePayload,
			read_seconds: Math.max(0, Math.round(this._foregroundMs() / 1000)),
			scroll_depth: this.maxScrollDepth,
			toc_clicks: this.tocClicks,
			outbound_clicks: this.outboundClicks,
		};
		const ttfb = ttfbMs();
		if (ttfb !== undefined) payload.ttfb_ms = ttfb;
		if (this.lcpMs !== undefined) payload.lcp_ms = this.lcpMs;
		return payload;
	}

	queueBeacon() {
		if (this.destroyed || this.pending?.activated) return;
		// A background open has no reading time yet. Arm on first visibility.
		if (this.visibleSince === null && !this.pending) return;

		if (this.controller) {
			this.controller.abort();
		}
		this.controller = new AbortController();

		const init: FetchLaterInit = {
			method: "POST",
			headers: {
				"Content-Type": "application/json",
				"X-CSRFToken": token(),
				"X-Lagniappe-Request": "true",
			},
			credentials: "include",
			body: JSON.stringify(this._buildPayload()),
			signal: this.controller.signal,
		};
		const { fn, native } = resolveFetchLater();
		try {
			this.pending = fn(ANALYTICS_ENDPOINT, init);
		} catch {
			// Native deferred fetch may reject this request (e.g. quota).
			if (native) this.pending = fallbackFetchLater(ANALYTICS_ENDPOINT, init);
		}
	}

	private _updateScrollState(): boolean {
		const depth = measureScrollDepth();
		if (depth > this.maxScrollDepth) {
			this.maxScrollDepth = depth;
		}
		const milestone = this._milestoneFor(this.maxScrollDepth);
		if (milestone > this.lastQueuedMilestone) {
			this.lastQueuedMilestone = milestone;
			return true;
		}
		return false;
	}

	private _updateScroll(forceQueue = false) {
		const crossedMilestone = this._updateScrollState();
		if (forceQueue || crossedMilestone) {
			this.queueBeacon();
		}
	}

	private _onLoad = () => {
		this._updateScroll(true);
	};

	private _onScroll = () => {
		if (this.scrollRaf !== null) return;
		const schedule =
			typeof window.requestAnimationFrame === "function"
				? window.requestAnimationFrame.bind(window)
				: (cb: FrameRequestCallback) =>
						window.setTimeout(() => cb(performance.now()), 16);
		this.scrollRaf = schedule(() => {
			this.scrollRaf = null;
			this._updateScroll(false);
		});
	};

	private _onClick = (event: MouseEvent) => {
		const target = event.target as Element | null;
		if (!target?.closest) return;
		const tocLink = target.closest("a[data-toc-target]");
		if (tocLink) {
			this.tocClicks += 1;
			this.queueBeacon();
			return;
		}
		const anchor = target.closest<HTMLAnchorElement>("a[href]");
		if (!anchor) return;
		try {
			const href = new URL(anchor.href, window.location.href);
			if (
				(href.protocol === "http:" || href.protocol === "https:") &&
				href.origin !== window.location.origin
			) {
				this.outboundClicks += 1;
			}
			this.queueBeacon();
		} catch {
			// Ignore malformed hrefs.
		}
	};

	private _onVisibilityChange = () => {
		const now = performance.now();
		if (document.visibilityState === "hidden") {
			if (this.visibleSince !== null) {
				this.accumulatedVisibleMs += Math.max(0, now - this.visibleSince);
				this.visibleSince = null;
			}
			this._updateScrollState();
			this.queueBeacon();
		} else if (document.visibilityState === "visible") {
			if (this.visibleSince === null) {
				this.visibleSince = now;
				this.queueBeacon();
			}
		}
	};

	private _onRefreshTick = () => {
		if (this.pending?.activated) {
			this.destroy();
			return;
		}
		if (document.visibilityState === "visible") {
			this.queueBeacon();
		}
	};

	destroy() {
		if (this.destroyed) return;
		this.destroyed = true;
		if (this.refreshTimer !== null) {
			clearInterval(this.refreshTimer);
			this.refreshTimer = null;
		}
		if (this.scrollRaf !== null) {
			if (
				typeof window !== "undefined" &&
				typeof window.cancelAnimationFrame === "function"
			) {
				window.cancelAnimationFrame(this.scrollRaf);
			} else {
				clearTimeout(this.scrollRaf);
			}
			this.scrollRaf = null;
		}
		this.lcpObserver?.disconnect();
		this.lcpObserver = null;
		if (typeof document !== "undefined") {
			document.removeEventListener(
				"visibilitychange",
				this._onVisibilityChange,
			);
			document.removeEventListener("click", this._onClick);
		}
		if (typeof window !== "undefined") {
			window.removeEventListener("scroll", this._onScroll);
			window.removeEventListener("load", this._onLoad);
		}
	}
}

class AnalyticsManager {
	private _publicTracker: PublicEngagementTracker | null = null;

	get enabled() {
		return analyticsEnabled();
	}

	get mode() {
		return meta("mode");
	}

	async tag(action: string, payload: AnalyticsPayload = {}) {
		if (!this.enabled) return;

		const path = payload.path || window.location.pathname;
		if (/^\/(?:analytics|api|mcp|l)(?:\/|$)/.test(path)) {
			return;
		}

		try {
			const body = JSON.stringify({ ...payload, action, path });
			const send = () =>
				fetch(ANALYTICS_ENDPOINT, {
					method: "POST",
					headers: {
						"Content-Type": "application/json",
						"X-CSRFToken": token(),
						"X-Lagniappe-Request": "true",
					},
					credentials: "include",
					keepalive: true,
					priority: "low",
					body,
				} as RequestInit & { priority: "low" });
			const response = await send();
			if (request.csrfFailed(response) && (await request.token())) {
				await send();
			}
		} catch {
			// Analytics must never affect the page using it.
		}
	}

	view() {
		if (!this.enabled) return;
		const action = meta("analytics-action") || "view";
		const payload = viewData(action);
		const path = String(payload.path || window.location.pathname);
		if (/^\/(?:analytics|api|mcp|l)(?:\/|$)/.test(path)) {
			return;
		}
		if (this.mode === "public") {
			this._publicTracker?.destroy();
			this._publicTracker = new PublicEngagementTracker(payload);
			return;
		}
		void this.tag(action, payload);
	}

	reset() {
		this._publicTracker?.destroy();
		this._publicTracker = null;
	}
}

export const analytics = new AnalyticsManager();
