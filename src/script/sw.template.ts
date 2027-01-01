/// <reference lib="webworker" />

import type BrowserProtocol from "../../config/browser_protocol.json";
import type { ConnectivitySnapshot } from "./shared/connectivity.ts";

declare const self: ServiceWorkerGlobalScope & {
	Sentry?: {
		captureException(error: Error, context: Record<string, unknown>): void;
		captureMessage(message: unknown, context: Record<string, unknown>): void;
	};
};

declare const __PRECACHE_URLS__: string[];
declare const __BROWSER_PROTOCOL__: typeof BrowserProtocol;
declare const __BUILD_ID__: string;

interface CacheConfirmation {
	cacheCleared: boolean;
	responseCacheCleared: boolean;
	cacheGeneration: number;
}

type CacheRevision = string | null;
type ValidationConfirmation = CacheConfirmation & {
	cacheRevision: CacheRevision;
};

const SW_VERSION = __BUILD_ID__;
const STATIC_CACHE_PREFIX = "static-cache";
const CACHE = `${STATIC_CACHE_PREFIX}-${SW_VERSION}`;
const RESPONSE_CACHE = "response-cache";
const ASSET_CACHE = "asset-cache";
const SHARE_TARGET_CACHE = "share-target-cache";
const SHARE_TARGET_PATH = "/tools/share-target";
const SHARE_TARGET_PREFIX = "/__lp-share-target/";
const SHARE_TARGET_MAX_FILES = 12;
const SHARE_TARGET_MAX_ENTRIES = 5;
const SHARE_TARGET_TTL_MS = 15 * 60 * 1000;
const SHARE_TARGET_MAX_TITLE_LENGTH = 1_000;
const SHARE_TARGET_MAX_TEXT_LENGTH = 50_000;
const SHARE_TARGET_MAX_URL_LENGTH = 4_096;
const ASSET_MEDIA_PATH = /^\/assets\/[^/]+\/[^/]+$/;
const PRECACHE_URLS = __PRECACHE_URLS__;
const PRECACHE_CONCURRENCY = 4;
const UPDATED_HEADER = "X-Lagniappe-Updated";
const UPSTREAM_UNAVAILABLE_HEADER = "X-Lagniappe-Upstream-Unavailable";
const UPSTREAM_STATUS_HEADER = "X-Lagniappe-Upstream-Status";
const STALE_CACHE_HEADER = "X-Lagniappe-Stale-Cache";
const UPSTREAM_STATUSES = new Set([500, 502, 503, 504]);
const STATIC_RETRY_DELAYS_MS = [250, 750];
const BROWSER_PROTOCOL = __BROWSER_PROTOCOL__;
const TOKEN_REQUEST: RequestInit = {
	credentials: "include",
	headers: { "X-Lagniappe-Request": "true" },
};

function captureError(error: unknown, context: Record<string, unknown> = {}) {
	if (typeof self.Sentry !== "undefined" && self.Sentry) {
		if (error instanceof Error) {
			self.Sentry.captureException(error, context);
		} else {
			self.Sentry.captureMessage(error, context);
		}
	}
}

async function updateCaches() {
	const existingCaches = await caches.keys();
	const obsoleteStaticCaches = existingCaches.filter(
		(name) =>
			(name === STATIC_CACHE_PREFIX ||
				name.startsWith(`${STATIC_CACHE_PREFIX}-`)) &&
			name !== CACHE,
	);
	await Promise.all([
		caches.delete(RESPONSE_CACHE),
		...obsoleteStaticCaches.map((name) => caches.delete(name)),
	]);

	const cache = await caches.open(CACHE);
	const cachedOffline = await cache.match("/offline", { ignoreVary: true });
	if (!cachedOffline) {
		await cache.add("/offline");
	}
}

async function precacheStaticAssets() {
	const cache = await caches.open(CACHE);
	let cursor = 0;
	const workerCount = Math.min(PRECACHE_CONCURRENCY, PRECACHE_URLS.length);
	const workers = Array.from({ length: workerCount }, async () => {
		while (cursor < PRECACHE_URLS.length) {
			const url = PRECACHE_URLS[cursor];
			cursor += 1;
			try {
				// Build-versioned URLs can reuse fresh HTTP-cached responses, including
				// modules fetched by HTML preloads before this worker took control.
				const request = new Request(new URL(url, self.location.origin).href);
				const cached = await cache.match(request, { ignoreVary: true });
				if (cached && !responsePreventsStorage(cached)) continue;
				const response = await fetchStaticAsset(request);
				if (response.ok && !responsePreventsStorage(response)) {
					await cache.put(request, response.clone());
				}
			} catch {
				// Best-effort warming matches Promise.allSettled semantics.
			}
		}
	});
	await Promise.all(workers);
}

async function fetchStaticAsset(request: Request) {
	let currentRequest = request;
	for (let attempt = 0; ; attempt += 1) {
		let response: Response | undefined;
		try {
			response = await fetch(currentRequest);
		} catch (error) {
			if (
				request.method !== "GET" ||
				request.signal.aborted ||
				(error != null &&
					(typeof error === "object" || typeof error === "function") &&
					"name" in error &&
					error.name === "AbortError") ||
				attempt === STATIC_RETRY_DELAYS_MS.length
			) {
				throw error;
			}
		}
		if (
			response &&
			(request.method !== "GET" ||
				request.signal.aborted ||
				!UPSTREAM_STATUSES.has(response.status) ||
				response.headers.has("X-Lagniappe-Error") ||
				attempt === STATIC_RETRY_DELAYS_MS.length)
		) {
			return response;
		}
		// Discard failed bodies before another attempt, and avoid replaying an
		// HTTP-cache error or a conditional request without a usable cached body.
		await response?.body?.cancel().catch(() => {});
		await new Promise((resolve) =>
			setTimeout(resolve, STATIC_RETRY_DELAYS_MS[attempt]),
		);
		if (request.signal.aborted) throw request.signal.reason;
		currentRequest = networkRequest(request, { cache: "reload" });
	}
}

const _validateUser = async (
	cacheConfirmation: Partial<ValidationConfirmation> = {},
) => {
	const failed = (stage: string, status: number | null = null) => {
		captureError(new Error("User validation acknowledgement failed."), {
			context: "validate_user",
			stage,
			...(Number.isInteger(status) ? { status } : {}),
		});
		return false;
	};

	let tokenResponse: Response;
	try {
		tokenResponse = await fetch("/l/token", TOKEN_REQUEST);
	} catch {
		return failed("token-request");
	}
	if (!tokenResponse?.ok)
		return failed("token-response", tokenResponse?.status);

	let newToken: string;
	try {
		newToken = (await tokenResponse.text()).trim();
	} catch {
		return failed("token-body", tokenResponse.status);
	}
	if (!newToken) return failed("token-empty", tokenResponse.status);

	let validationResponse: Response;
	try {
		validationResponse = await fetch("/l/validate-user", {
			method: "POST",
			headers: {
				"Content-Type": "application/json",
				"X-CSRFToken": newToken,
				"X-Lagniappe-Request": "true",
			},
			credentials: "include",
			body: JSON.stringify({
				cacheCleared: cacheConfirmation.cacheCleared === true,
				responseCacheCleared: cacheConfirmation.responseCacheCleared === true,
				cacheGeneration: cacheConfirmation.cacheGeneration,
				cacheRevision: cacheConfirmation.cacheRevision,
			}),
		});
	} catch {
		return failed("validation-request");
	}
	if (!validationResponse?.ok) {
		return failed("validation-response", validationResponse?.status);
	}

	let acknowledgement: unknown;
	try {
		acknowledgement = await validationResponse.json();
	} catch {
		return failed("validation-body", validationResponse.status);
	}
	if (!isRecord(acknowledgement) || acknowledgement.cacheCleared !== true) {
		// A newer permission mutation can legitimately supersede this clear.
		if (isRecord(acknowledgement) && acknowledgement.retry === true)
			return false;
		return failed("validation-acknowledgement", validationResponse.status);
	}
	return true;
};

let _cacheGeneration = 0;
const _cacheInvalidations = new Map<
	CacheRevision,
	Promise<CacheConfirmation>
>();
const _validateUserRequests = new Map<CacheRevision, Promise<boolean>>();

function responseInvalidatesCache(response: Response) {
	return response.headers.get("X-Lagniappe-Invalidate-Cache");
}

async function clearClientCache(cacheRevision: CacheRevision = null) {
	const current = _cacheInvalidations.get(cacheRevision);
	if (current) return current;
	const cacheGeneration = _cacheGeneration + 1;
	_cacheGeneration = cacheGeneration;
	const pending = (async () => {
		await Promise.all([
			caches.delete(RESPONSE_CACHE),
			caches.delete(ASSET_CACHE),
		]);
		const responseCacheCleared =
			typeof caches.has === "function"
				? !(await caches.has(RESPONSE_CACHE)) &&
					!(await caches.has(ASSET_CACHE))
				: true;
		return {
			cacheCleared: responseCacheCleared,
			responseCacheCleared,
			cacheGeneration,
		};
	})().finally(() => {
		_cacheInvalidations.delete(cacheRevision);
	});
	_cacheInvalidations.set(cacheRevision, pending);
	return pending;
}

function validateUserOnce(cacheConfirmation: ValidationConfirmation) {
	if (!cacheConfirmation.cacheCleared) return null;
	const revision = cacheConfirmation.cacheRevision;
	const current = _validateUserRequests.get(revision);
	if (current) return current;
	const pending = _validateUser(cacheConfirmation).finally(() => {
		_validateUserRequests.delete(revision);
	});
	_validateUserRequests.set(revision, pending);
	return pending;
}

async function checkForCacheInvalidation(
	response: Response,
	options: { validate?: boolean } = {},
) {
	if (!responseInvalidatesCache(response)) return { invalidated: false };
	const cacheRevision = response.headers.get("X-Lagniappe-Cache-Revision");
	const confirmation = {
		...(await clearClientCache(cacheRevision)),
		cacheRevision,
	};
	const acknowledged =
		options.validate !== false ? await validateUserOnce(confirmation) : null;
	return {
		invalidated: true,
		...confirmation,
		...(acknowledged === null ? {} : { acknowledged }),
	};
}

async function clearSiblingCacheEntries(
	newETag: string | null,
	storedETag: string | null | undefined,
	url: string,
	pathname: string,
) {
	if (storedETag && newETag && storedETag === newETag) return;
	const shouldClear =
		pathname === "/" ||
		pathname.startsWith("/l/get") ||
		pathname.startsWith("/categories") ||
		pathname.includes("/index") ||
		pathname.includes("/rows");
	if (!shouldClear) return;

	const cache = await caches.open(RESPONSE_CACHE);
	const siblingReqs = await cache.keys(new Request(url), {
		ignoreSearch: true,
	});
	const staleReqs = siblingReqs.filter((req) => req.url !== url);
	if (staleReqs.length > 0) {
		await Promise.all(staleReqs.map((req) => cache.delete(req)));
	}
}

function responsePreventsStorage(response: Response) {
	if (responseInvalidatesCache(response)) return true;
	if (response.redirected || response.type === "opaqueredirect") return true;

	return (
		response.headers
			.get("Cache-Control")
			?.split(",")
			.some((directive) => directive.trim().toLowerCase() === "no-store") ??
		false
	);
}

async function discardCachedResponse(cache: Cache, request: Request) {
	await cache.delete(request, { ignoreVary: true });
}

async function handleUncacheableResponse(
	event: FetchEvent,
	cache: Cache,
	request: Request,
	response: Response,
	options: { awaitDiscard?: boolean } = {},
) {
	if (!responsePreventsStorage(response)) return false;
	const discard = discardCachedResponse(cache, request);
	if (options.awaitDiscard) {
		await discard;
	} else {
		event.waitUntil(discard);
	}
	// Preserve the acknowledgement boundary for invalidating dynamic responses,
	// including those now explicitly marked no-store by the server.
	await checkForCacheInvalidation(response);
	return true;
}

let _lastEvictionCheck = 0;
const EVICTION_THROTTLE_MS = 60_000;

async function maybeEvictForQuota() {
	const now = Date.now();
	if (now - _lastEvictionCheck < EVICTION_THROTTLE_MS) return;
	_lastEvictionCheck = now;
	const storage = self.navigator?.storage;
	if (!storage?.estimate) return;

	try {
		const { usage, quota } = await storage.estimate();
		if (!usage || !quota) return;

		const THRESHOLD = 0.9; // 90%
		const BATCH_SIZE = 200; // delete up to 200 oldest entries per pass

		if (usage / quota < THRESHOLD) return;

		let remaining = BATCH_SIZE;
		for (const cacheName of [RESPONSE_CACHE, ASSET_CACHE]) {
			if (remaining <= 0) break;
			if (typeof caches.has === "function" && !(await caches.has(cacheName))) {
				continue;
			}
			const cache = await caches.open(cacheName);
			const keys = await cache.keys(); // insertion order: oldest first
			if (keys.length === 0) continue;

			const toDelete = keys.slice(0, Math.min(remaining, keys.length));
			await Promise.all(toDelete.map((req) => cache.delete(req)));
			remaining -= toDelete.length;
		}
	} catch (e) {
		console.warn("Quota-based eviction failed:", e);
	}
}

let _connectivity: ConnectivitySnapshot = {
	browser: navigator.onLine === false ? "offline" : "online",
	server: "unknown",
	visibility: "visible",
	controller: "uncontrolled",
};

function isRecord(value: unknown): value is Record<string, unknown> {
	return value !== null && typeof value === "object" && !Array.isArray(value);
}

function isConnectivitySnapshot(
	state: Record<string, unknown>,
): state is Record<string, unknown> & ConnectivitySnapshot {
	return Object.entries(BROWSER_PROTOCOL.connectivity).every(
		([field, values]) => {
			const value = state[field];
			return typeof value === "string" && values.includes(value);
		},
	);
}

function receiveConnectivityMessage(data: unknown) {
	if (
		!isRecord(data) ||
		data.protocol !== BROWSER_PROTOCOL.id ||
		Number(data.protocol_version) !== BROWSER_PROTOCOL.version ||
		data.type !== BROWSER_PROTOCOL.messages.CONNECTIVITY
	) {
		return false;
	}

	const state = data.state;
	if (!isRecord(state) || !isConnectivitySnapshot(state)) return false;

	_connectivity = { ...state };
	return true;
}

function isUpstreamUnavailableResponse(response: Response | null | undefined) {
	return Boolean(
		response &&
			UPSTREAM_STATUSES.has(response.status) &&
			response.headers.get("content-type")?.includes("text/html") &&
			!response.headers.get("X-Lagniappe-Error"),
	);
}

function upstreamRouteClass(pathname: string) {
	if (pathname === "/") return "root";
	const segment = pathname.split("/").filter(Boolean)[0] || "root";
	if (segment === "l") return "internal";
	const allowed = new Set([
		"admin",
		"analytics",
		"categories",
		"files",
		"filters",
		"forms",
		"home",
		"manual",
		"messages",
		"pages",
		"process",
		"projects",
		"public",
		"reports",
		"tasks",
		"testing",
		"users",
	]);
	return allowed.has(segment) ? segment : "other";
}

function boundedServer(response: Response) {
	return String(response.headers.get("Server") || "")
		.replace(/[^\x20-\x7E]/g, "")
		.slice(0, 128);
}

async function notifyUpstreamUnavailable(
	event: FetchEvent,
	response: Response,
	{ stale = false } = {},
) {
	const clientId = event.clientId || event.resultingClientId;
	if (!clientId) return;
	const client = await self.clients.get(clientId);
	if (!client) return;
	const { request } = event;
	const pathname = new URL(request.url).pathname;
	const method = String(request.method || "GET").toUpperCase();
	const message = {
		protocol: BROWSER_PROTOCOL.id,
		protocol_version: BROWSER_PROTOCOL.version,
		type: BROWSER_PROTOCOL.messages.UPSTREAM_UNAVAILABLE,
		state: {
			status: response.status,
			method,
			route_class: upstreamRouteClass(pathname),
			server: boundedServer(response),
			trace_header_present: Boolean(
				response.headers.get("X-Cloud-Trace-Context") ||
					response.headers.get("Traceparent"),
			),
			timestamp: new Date().toISOString(),
			online: _connectivity.browser !== "offline",
			service_worker: "controlled",
			stale: Boolean(stale),
			outcome_uncertain: method !== "GET",
			retry_outcome: "service_worker",
		},
	};
	client.postMessage(message);
}

function upstreamHeaders(
	response: Response,
	{ stale = false, originalResponse = response } = {},
) {
	const headers = new Headers(response?.headers || {});
	headers.set(UPSTREAM_UNAVAILABLE_HEADER, "true");
	headers.set(
		UPSTREAM_STATUS_HEADER,
		String(originalResponse?.status || response?.status || 503),
	);
	const server = boundedServer(originalResponse);
	if (server) headers.set("Server", server);
	headers.set(STALE_CACHE_HEADER, stale ? "true" : "false");
	headers.set("Cache-Control", "no-store");
	headers.set("Retry-After", "5");
	return headers;
}

function markedStaleResponse(cached: Response, upstream: Response) {
	return new Response(cached.body, {
		status: cached.status,
		statusText: cached.statusText,
		headers: upstreamHeaders(cached, {
			stale: true,
			originalResponse: upstream,
		}),
	});
}

function brandedUpstreamResponse(request: Request, upstream: Response) {
	const headers = upstreamHeaders(upstream);
	if (request.mode === "navigate") {
		headers.set("Content-Type", "text/html; charset=utf-8");
		return new Response(
			`<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light dark"><title>Lagniappe temporarily unavailable</title><body style="color-scheme:light dark;font:16px system-ui,sans-serif;margin:0;background:light-dark(#f8fafc,#11151b);color:light-dark(#0f172a,#d6dce6)"><main style="max-width:42rem;margin:12vh auto;padding:2rem"><section style="background:light-dark(#ffffff,#1b1f27);border:1px solid light-dark(#cbd5e1,#3a4250);border-radius:.75rem;padding:2rem;box-shadow:0 8px 24px rgb(0 0 0 / .16)"><h1>Lagniappe is temporarily unavailable</h1><p>The application server could not complete this request. Your saved work remains safe. Wait a moment, then try again.</p><a href="" style="display:inline-block;margin-top:1rem;padding:.65rem 1rem;border-radius:.4rem;background:light-dark(#334155,#3b6ea5);color:white;text-decoration:none;font-weight:650">Try again</a></section></main></body></html>`,
			{ status: 503, statusText: "Service Unavailable", headers },
		);
	}

	const applicationRequest =
		request.headers.get("X-Lagniappe-Request") === "true" ||
		request.method !== "GET";
	if (applicationRequest) {
		headers.set("Content-Type", "application/json");
		return new Response(
			JSON.stringify({
				ok: false,
				error: "The application server is temporarily unavailable.",
				code: "upstream_instance_unavailable",
				upstreamUnavailable: true,
				stale: false,
				retryable: request.method === "GET",
				outcomeUncertain: request.method !== "GET",
			}),
			{ status: 503, statusText: "Service Unavailable", headers },
		);
	}

	headers.set("Content-Type", "text/plain; charset=utf-8");
	return new Response(
		"Lagniappe is temporarily unavailable. Try again shortly.",
		{
			status: 503,
			statusText: "Service Unavailable",
			headers,
		},
	);
}

function handleUpstreamUnavailable(
	event: FetchEvent,
	request: Request,
	response: Response,
	cached?: Response | null,
) {
	event.waitUntil(
		notifyUpstreamUnavailable(event, response, { stale: Boolean(cached) }),
	);
	return cached
		? markedStaleResponse(cached, response)
		: brandedUpstreamResponse(request, response);
}

self.addEventListener("message", (event) => {
	receiveConnectivityMessage(event.data);
});

self.addEventListener("install", (event) => {
	event.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", (event) => {
	event.waitUntil(
		(async () => {
			await updateCaches();
			if (self.registration?.navigationPreload) {
				try {
					await self.registration.navigationPreload.enable();
				} catch (error) {
					captureError(error, {
						context: "navigation_preload_enable_failed",
					});
				}
			}
			await self.clients.claim();
			await precacheStaticAssets();
		})(),
	);
});

function discardPreloadResponse(event: FetchEvent) {
	if (!event.preloadResponse) return;
	event.waitUntil(
		Promise.resolve(event.preloadResponse).then(
			(response) => {
				if (response instanceof Response) {
					return response.body?.cancel?.().catch(() => {});
				}
			},
			() => {},
		),
	);
}

/**
 * Register a synchronous `waitUntil` guard for Chromium Navigation Preload
 * before any async cache lookup runs, so serving a cached response (e.g.
 * offline) never cancels the preload request before `preloadResponse` settles.
 */
function respondWithPreloadGuard(
	event: FetchEvent,
	handler: (decidePreload: (used: boolean) => void) => Promise<Response>,
) {
	let settled = false;
	let resolveUsage: ((used: boolean) => void) | null = null;
	const decidePreload = (used: boolean) => {
		if (settled) return;
		settled = true;
		resolveUsage?.(used);
	};

	if (event.preloadResponse) {
		const preloadUsage = new Promise<boolean>((resolve) => {
			resolveUsage = resolve;
		});
		event.waitUntil(
			Promise.allSettled([
				Promise.resolve(event.preloadResponse),
				preloadUsage,
			]).then(([preloadResult, usageResult]) => {
				const used = usageResult.status === "fulfilled" && usageResult.value;
				if (
					!used &&
					preloadResult.status === "fulfilled" &&
					preloadResult.value instanceof Response
				) {
					return preloadResult.value.body?.cancel?.().catch(() => {});
				}
			}),
		);
	}

	const responsePromise = Promise.resolve()
		.then(() => handler(decidePreload))
		.finally(() => {
			decidePreload(false);
		});
	event.respondWith(responsePromise);
}

function isAssetMedia(pathname: string) {
	return ASSET_MEDIA_PATH.test(pathname);
}

const ROOT_STATIC_FILE = /^\/[^/]+\.(?:css|js|mjs|wasm|map|json|txt|ico)$/;

function isStatic(pathname: string) {
	const path = pathname.split("?", 1)[0];
	if (
		path.startsWith("/fonts/") ||
		path.startsWith("/images/") ||
		path.startsWith("/chunks/") ||
		path.startsWith("/pdfjs/") ||
		path.startsWith("/offline") ||
		path === "/l/speculation-rules.json"
	) {
		return true;
	}
	return path !== "/robots.txt" && ROOT_STATIC_FILE.test(path);
}

function isShareHomeNavigation(request: Request, pathname: string) {
	if (request.mode !== "navigate" || pathname !== "/") return false;
	return new URL(request.url).searchParams.has("share");
}

function generateShareId() {
	if (
		typeof self.crypto !== "undefined" &&
		typeof self.crypto.randomUUID === "function"
	) {
		return self.crypto.randomUUID();
	}
	if (
		typeof crypto !== "undefined" &&
		typeof crypto.randomUUID === "function"
	) {
		return crypto.randomUUID();
	}
	return `share-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function readShareTextField(
	value: FormDataEntryValue | null,
	maxLength: number,
) {
	if (typeof value !== "string") return "";
	return value.trim().slice(0, maxLength);
}

function shareTargetUrl(shareId: string, suffix: string) {
	return new URL(
		`${SHARE_TARGET_PREFIX}${encodeURIComponent(shareId)}/${suffix}`,
		self.location.origin,
	).href;
}

function shareFileExtension(mimeType: string) {
	if (!mimeType) return "bin";
	const map: Record<string, string | undefined> = {
		"image/png": "png",
		"image/jpeg": "jpg",
		"image/jpg": "jpg",
		"image/webp": "webp",
		"image/gif": "gif",
		"application/pdf": "pdf",
		"text/plain": "txt",
		"text/markdown": "md",
		"text/csv": "csv",
		"application/json": "json",
	};
	if (map[mimeType]) return map[mimeType];
	const [, sub] = mimeType.split("/");
	if (!sub) return "bin";
	const base = sub.split("+")[0];
	return base.replace(/[^a-z0-9]/gi, "") || "bin";
}

async function deleteShareTargetGroup(
	cache: Cache,
	requests: readonly Request[],
) {
	if (requests.length === 0) return;
	await Promise.all(requests.map((req) => cache.delete(req)));
}

async function pruneShareTargetCache(cache: Cache, now: number) {
	const keys = await cache.keys();
	const groups = new Map<string, Request[]>();
	for (const req of keys) {
		try {
			const pathname = new URL(req.url).pathname;
			if (!pathname.startsWith(SHARE_TARGET_PREFIX)) continue;
			const id = pathname.slice(SHARE_TARGET_PREFIX.length).split("/")[0];
			if (!id) continue;
			const bucket = groups.get(id);
			if (bucket) {
				bucket.push(req);
			} else {
				groups.set(id, [req]);
			}
		} catch {
			// Ignore malformed cache keys.
		}
	}

	const active: Array<{ id: string; createdAt: number; requests: Request[] }> =
		[];
	for (const [id, requests] of groups) {
		const metaRes = await cache.match(shareTargetUrl(id, "meta"));
		if (!metaRes) {
			await deleteShareTargetGroup(cache, requests);
			continue;
		}
		try {
			const meta = (await metaRes.json()) as { createdAt?: unknown };
			if (
				typeof meta.createdAt !== "number" ||
				now - meta.createdAt > SHARE_TARGET_TTL_MS
			) {
				await deleteShareTargetGroup(cache, requests);
				continue;
			}
			active.push({ id, createdAt: meta.createdAt, requests });
		} catch {
			await deleteShareTargetGroup(cache, requests);
		}
	}

	if (active.length >= SHARE_TARGET_MAX_ENTRIES) {
		active.sort((a, b) => a.createdAt - b.createdAt);
		const overflow = active.slice(
			0,
			active.length - SHARE_TARGET_MAX_ENTRIES + 1,
		);
		for (const item of overflow) {
			await deleteShareTargetGroup(cache, item.requests);
		}
	}
}

async function handleShareTarget(event: FetchEvent) {
	try {
		const formData = await event.request.formData();
		const title = readShareTextField(
			formData.get("title"),
			SHARE_TARGET_MAX_TITLE_LENGTH,
		);
		const text = readShareTextField(
			formData.get("text"),
			SHARE_TARGET_MAX_TEXT_LENGTH,
		);
		const url = readShareTextField(
			formData.get("url"),
			SHARE_TARGET_MAX_URL_LENGTH,
		);

		const now = Date.now();
		let skippedEmptyCount = 0;
		const validFiles: Array<{
			blob: Blob;
			name: string;
			type: string;
			lastModified: number;
			size: number;
		}> = [];
		for (const entry of formData.getAll("files")) {
			if (typeof entry === "string" || !entry || typeof entry !== "object") {
				continue;
			}
			const size = typeof entry.size === "number" ? entry.size : 0;
			if (size === 0) {
				skippedEmptyCount += 1;
				continue;
			}
			const type = typeof entry.type === "string" ? entry.type : "";
			const rawName =
				"name" in entry && typeof entry.name === "string"
					? entry.name.trim()
					: "";
			const name =
				rawName ||
				`shared-${validFiles.length + 1}.${shareFileExtension(type)}`;
			const lastModified =
				"lastModified" in entry && typeof entry.lastModified === "number"
					? entry.lastModified
					: now;
			validFiles.push({ blob: entry, name, type, lastModified, size });
		}

		const keptFiles = validFiles.slice(0, SHARE_TARGET_MAX_FILES);
		const truncatedFileCount = Math.max(
			0,
			validFiles.length - SHARE_TARGET_MAX_FILES,
		);

		const cache = await caches.open(SHARE_TARGET_CACHE);
		await pruneShareTargetCache(cache, now);

		const shareId = generateShareId();
		const storedFiles: Array<{
			index: number;
			name: string;
			type: string;
			lastModified: number;
			size: number;
		}> = [];

		for (const [index, file] of keptFiles.entries()) {
			const fileUrl = shareTargetUrl(shareId, `file/${index}`);
			await cache.put(
				new Request(fileUrl),
				new Response(file.blob, {
					headers: {
						"Content-Type": file.type || "application/octet-stream",
					},
				}),
			);
			storedFiles.push({
				index,
				name: file.name,
				type: file.type,
				lastModified: file.lastModified,
				size: file.size,
			});
		}

		const meta = {
			id: shareId,
			title,
			text,
			url,
			createdAt: now,
			files: storedFiles,
			truncatedFileCount,
			skippedEmptyCount,
		};
		await cache.put(
			new Request(shareTargetUrl(shareId, "meta")),
			new Response(JSON.stringify(meta), {
				headers: { "Content-Type": "application/json" },
			}),
		);

		const redirectUrl = new URL(
			`/?share=${encodeURIComponent(shareId)}`,
			self.location.origin,
		).href;
		return Response.redirect(redirectUrl, 303);
	} catch (error) {
		captureError(error, { context: "share_target_failed" });
		const fallbackUrl = new URL("/?share=error", self.location.origin).href;
		return Response.redirect(fallbackUrl, 303);
	}
}

self.addEventListener("fetch", (event) => {
	const requestUrl = event.request.url;
	const url = new URL(requestUrl);
	const pathname = url.pathname;

	if (requestUrl.includes("extension://")) return;
	if (url.origin !== self.location.origin) return;
	if (pathname === "/l/ping") return;
	if (pathname === SHARE_TARGET_PATH && event.request.method === "POST") {
		respondWithPreloadGuard(event, () => handleShareTarget(event));
		return;
	}
	// Auth navigations commonly 302 with Set-Cookie; letting the browser handle
	// them natively avoids replaying Navigation Preload redirects.
	if (
		event.request.mode === "navigate" &&
		(pathname === "/users/login" ||
			pathname.startsWith("/users/login/") ||
			pathname === "/users/logout" ||
			pathname.startsWith("/oauth/"))
	) {
		return;
	}
	if (pathname === "/l/token" && event.request.method === "GET") {
		respondWithPreloadGuard(event, () => handleNetworkOnlyGet(event, true));
		return;
	}

	if (isStatic(pathname)) {
		respondWithPreloadGuard(event, () => handleStatic(event, true));
		return;
	} else if (event.request.method === "GET") {
		respondWithPreloadGuard(event, (decidePreload) =>
			handleCacheable(event, pathname, decidePreload),
		);
		return;
	}

	respondWithPreloadGuard(event, () => handleRequest(event, pathname, true));
});

async function handleStatic(event: FetchEvent, preloadGuarded = false) {
	if (!preloadGuarded) discardPreloadResponse(event);
	const cache = await caches.open(CACHE);
	const cached = await cache.match(event.request, { ignoreVary: true });

	if (cached) {
		if (!responsePreventsStorage(cached)) return cached;
		await cache.delete(event.request, { ignoreVary: true });
	}

	try {
		const response = await fetchStaticAsset(event.request);
		if (isUpstreamUnavailableResponse(response)) {
			return handleUpstreamUnavailable(event, event.request, response);
		}
		if (responsePreventsStorage(response)) {
			event.waitUntil(cache.delete(event.request, { ignoreVary: true }));
		} else if (response.ok) {
			event.waitUntil(cache.put(event.request, response.clone()));
		}
		return response;
	} catch (error) {
		captureError(error, {
			url: event.request.url,
			context: "fetch_static_asset_failed",
		});
		return unavailableResponse(event.request);
	}
}

async function offlineFallback() {
	const cache = await caches.open(CACHE);
	const fallback = await cache.match("/offline", { ignoreVary: true });
	if (fallback) return fallback;
	return new Response("Offline", { status: 503, statusText: "Offline" });
}

async function unavailableResponse(request: Request) {
	if (request.mode === "navigate") return offlineFallback();

	if (request.headers.get("X-Lagniappe-Request") === "true") {
		return new Response(
			JSON.stringify({
				ok: false,
				error: "You are offline",
				retryable: false,
				outcomeUncertain: true,
			}),
			{
				status: 503,
				headers: { "Content-Type": "application/json" },
			},
		);
	}

	return new Response("Offline", {
		status: 503,
		statusText: "Offline",
		headers: { "Content-Type": "text/plain" },
	});
}

function networkRequest(
	request: Request,
	{ etag, cache }: { etag?: string | null; cache?: RequestCache } = {},
) {
	const headers = new Headers(request.headers);
	if (cache === "reload") {
		headers.delete("If-None-Match");
		headers.delete("If-Modified-Since");
	}
	if (etag) {
		headers.set("If-None-Match", etag);
		headers.delete("If-Modified-Since");
	}

	const options: RequestInit = { headers };
	if (cache) options.cache = cache;
	return new Request(request, options);
}

function markResponseNotUpdated(response: Response) {
	const headers = new Headers(response.headers);
	headers.set(UPDATED_HEADER, "false");
	return new Response(response.body, {
		status: response.status,
		statusText: response.statusText,
		headers,
	});
}

async function handleNetworkOnlyGet(event: FetchEvent, preloadGuarded = false) {
	if (!preloadGuarded) discardPreloadResponse(event);
	const { request } = event;
	const cache = await caches.open(RESPONSE_CACHE);
	try {
		const response = await fetch(request);
		if (isUpstreamUnavailableResponse(response)) {
			return handleUpstreamUnavailable(event, request, response);
		}
		await discardCachedResponse(cache, request);
		event.waitUntil(checkForCacheInvalidation(response));
		return response;
	} catch (error) {
		captureError(error, {
			context: "fetch_network_only_failed",
			url: request.url,
		});
		return unavailableResponse(request);
	}
}

async function matchCachedNavigation(
	cache: Cache,
	request: Request,
	pathname: string,
): Promise<Response | null | undefined> {
	const direct = await cache.match(request, { ignoreVary: true });
	if (direct) return direct;
	if (request.mode === "navigate" && pathname === "/") {
		const parsed = new URL(request.url);
		if (parsed.searchParams.has("share")) {
			parsed.searchParams.delete("share");
			return cache.match(new Request(parsed.href), { ignoreVary: true });
		}
	}
	if (
		request.mode !== "navigate" ||
		!(pathname.startsWith("/pages/") || pathname.startsWith("/projects/"))
	) {
		return direct;
	}
	const parsed = new URL(request.url);
	if (!parsed.searchParams.has("tab")) return direct;
	parsed.searchParams.delete("tab");
	return cache.match(new Request(parsed.href), { ignoreVary: true });
}

async function handleCacheable(
	event: FetchEvent,
	pathname: string,
	decidePreload?: (used: boolean) => void,
) {
	const { request } = event;
	const url = request.url;
	const shareHomeNavigation = isShareHomeNavigation(request, pathname);
	const requestCacheGeneration = _cacheGeneration;
	const cacheName = isAssetMedia(pathname) ? ASSET_CACHE : RESPONSE_CACHE;
	const cache = await caches.open(cacheName);

	let cachedResponse: Response | null | undefined = await matchCachedNavigation(
		cache,
		request,
		pathname,
	);
	const storedInvalidation =
		cachedResponse && responseInvalidatesCache(cachedResponse);
	if (cachedResponse && responsePreventsStorage(cachedResponse)) {
		await discardCachedResponse(cache, request);
		cachedResponse = null;
	}
	const online =
		_connectivity.browser !== "offline" && _connectivity.server !== "offline";

	const canUsePreload =
		online &&
		!storedInvalidation &&
		request.mode === "navigate" &&
		Boolean(event.preloadResponse);
	if (decidePreload) {
		decidePreload(canUsePreload);
	} else if (!canUsePreload) {
		discardPreloadResponse(event);
	}

	if (!online && cachedResponse) return cachedResponse;

	const storedETag = shareHomeNavigation
		? null
		: cachedResponse?.headers.get("ETag");

	const fetchRequest = networkRequest(request, {
		etag: storedETag,
		...(storedInvalidation ? { cache: "reload" } : {}),
	});

	const networkPromise = (async () => {
		try {
			let response: Response | undefined;
			if (canUsePreload) {
				try {
					const preloaded = (await event.preloadResponse) as
						| Response
						| undefined;
					if (preloaded instanceof Response) {
						response = preloaded;
					}
				} catch {
					response = undefined;
				}
			}
			if (!response) {
				response = await fetch(fetchRequest);
			}
			if (isUpstreamUnavailableResponse(response)) {
				return handleUpstreamUnavailable(
					event,
					request,
					response,
					cachedResponse,
				);
			}
			let uncacheableResponse = await handleUncacheableResponse(
				event,
				cache,
				request,
				response,
				{ awaitDiscard: response.status === 304 },
			);
			if (uncacheableResponse) {
				cachedResponse = null;
			}

			if (response.status === 304) {
				if (!uncacheableResponse && cachedResponse) {
					return markResponseNotUpdated(cachedResponse);
				}
				if (!uncacheableResponse) {
					console.warn("304 but no cached response, fetching fresh:", url);
				}
				response = await fetch(networkRequest(request, { cache: "reload" }));
				if (isUpstreamUnavailableResponse(response)) {
					return handleUpstreamUnavailable(
						event,
						request,
						response,
						cachedResponse,
					);
				}
				uncacheableResponse = await handleUncacheableResponse(
					event,
					cache,
					request,
					response,
					{ awaitDiscard: response.status === 304 },
				);
				if (uncacheableResponse) {
					cachedResponse = null;
				}
			}

			if (response.ok) {
				if (uncacheableResponse || shareHomeNavigation) return response;
				if (requestCacheGeneration !== _cacheGeneration) {
					return response;
				}

				const newETag = response.headers.get("ETag");
				const sameETag = Boolean(
					newETag && storedETag && newETag === storedETag,
				);
				if (!sameETag) {
					event.waitUntil(cache.put(request, response.clone()));
					event.waitUntil(maybeEvictForQuota());
					event.waitUntil(
						clearSiblingCacheEntries(newETag, storedETag, url, pathname),
					);
				}
			} else if (
				cachedResponse &&
				(response.status === 401 ||
					response.status === 403 ||
					response.status === 404 ||
					response.status === 410)
			) {
				event.waitUntil(discardCachedResponse(cache, request));
			}

			return response;
		} catch {
			return null;
		}
	})();

	const result = await networkPromise;
	if (result) return result;
	if (cachedResponse) return cachedResponse;

	return unavailableResponse(request);
}

async function handleRequest(
	event: FetchEvent,
	pathname: string,
	preloadGuarded = false,
) {
	if (!preloadGuarded) discardPreloadResponse(event);
	const request = event.request;
	try {
		const response = await fetch(request);
		if (isUpstreamUnavailableResponse(response)) {
			return handleUpstreamUnavailable(event, request, response);
		}

		if (pathname !== "/l/validate-user" && responseInvalidatesCache(response)) {
			event.waitUntil(checkForCacheInvalidation(response));
		}

		return response;
	} catch (error) {
		captureError(error, {
			context: "request_fetch_failed",
			url: request.url,
			method: request.method,
		});
		return new Response(
			JSON.stringify({ ok: false, error: "You are offline" }),
			{
				status: 503,
				headers: { "Content-Type": "application/json" },
			},
		);
	}
}
