import vm from "node:vm";
import { renderServiceWorker } from "../../../build/serviceWorker.mjs";

function requestUrl(request) {
	return typeof request === "string" ? request : request.url;
}

class CacheMock {
	constructor() {
		this.deletes = [];
		this.entries = new Map();
		this.puts = 0;
	}

	async delete(request) {
		const url = requestUrl(request);
		this.deletes.push(url);
		return this.entries.delete(url);
	}

	async add(request) {
		this.entries.set(requestUrl(request), new Response("offline"));
	}

	async keys(request = null, options = {}) {
		const keys = [...this.entries.keys()];
		if (!request) return keys.map((url) => new Request(url));

		const target = new URL(requestUrl(request));
		return keys
			.filter((url) => {
				const candidate = new URL(url);
				if (options.ignoreSearch) {
					return (
						candidate.origin === target.origin &&
						candidate.pathname === target.pathname
					);
				}
				return candidate.href === target.href;
			})
			.map((url) => new Request(url));
	}

	async match(request) {
		return this.entries.get(requestUrl(request));
	}

	async put(request, response) {
		this.puts += 1;
		this.entries.set(requestUrl(request), response.clone());
	}
}

export function createServiceWorkerContext() {
	const responseCache = new CacheMock();
	const assetCache = new CacheMock();
	const staticCache = new CacheMock();
	const shareTargetCache = new CacheMock();
	const fetchCalls = [];
	const clientMessages = [];
	const deletedCaches = [];
	const listeners = new Map();
	const cacheNames = new Set([
		"static-cache",
		"response-cache",
		"asset-cache",
		"third-party-cache",
	]);
	const context = {
		Blob,
		clearTimeout,
		console,
		crypto: globalThis.crypto,
		deletedCaches,
		fetchCalls,
		File,
		FormData,
		clientMessages,
		Headers,
		navigator: { onLine: true },
		Request,
		Response,
		listeners,
		self: {
			addEventListener(type, listener) {
				listeners.set(type, listener);
			},
			clients: {
				claim: async () => {},
				get: async (id) =>
					id === "requesting-tab"
						? { postMessage: (message) => clientMessages.push(message) }
						: undefined,
			},
			crypto: globalThis.crypto,
			location: new URL("https://example.test/"),
			navigator: {},
			Sentry: null,
			skipWaiting: async () => {},
		},
		setTimeout,
		URL,
	};
	context.caches = {
		async delete(name) {
			deletedCaches.push(name);
			return cacheNames.delete(name);
		},
		async keys() {
			return [...cacheNames];
		},
		async has(name) {
			return cacheNames.has(name);
		},
		async open(name) {
			cacheNames.add(name);
			if (name === "response-cache") return responseCache;
			if (name === "asset-cache") return assetCache;
			if (name === "share-target-cache") return shareTargetCache;
			return staticCache;
		},
	};

	vm.createContext(context);
	const workerSource = renderServiceWorker("development", []);
	vm.runInContext(workerSource, context);
	vm.runInContext(
		`realCheckForCacheInvalidation = checkForCacheInvalidation;
checkForCacheInvalidation = async () => {};`,
		context,
	);

	return {
		assetCache,
		cacheNames,
		clientMessages,
		context,
		deletedCaches,
		fetchCalls,
		listeners,
		responseCache,
		shareTargetCache,
		staticCache,
		vm,
	};
}
