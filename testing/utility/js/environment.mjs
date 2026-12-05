import assert from "node:assert/strict";
import * as idb from "fake-indexeddb";
import { JSDOM, VirtualConsole } from "jsdom";
import { unexpectedFetch } from "./bootstrap.mjs";

const nativeData = Object.fromEntries(
	["File", "Blob", "FormData", "structuredClone"].map((name) => [
		name,
		globalThis[name],
	]),
);

function replace(t, target, name, value) {
	const descriptor = Object.getOwnPropertyDescriptor(target, name);
	Object.defineProperty(target, name, {
		configurable: true,
		writable: true,
		value,
	});
	t.after(() => {
		if (descriptor) Object.defineProperty(target, name, descriptor);
		else delete target[name];
	});
}

function installTopLayerShims(window) {
	const {
		document,
		Element,
		HTMLElement,
		HTMLDialogElement,
		Event,
		DOMException,
	} = window;
	if (!window.PointerEvent) {
		window.PointerEvent = class PointerEvent extends window.MouseEvent {};
	}
	if (!window.ToggleEvent) {
		window.ToggleEvent = class ToggleEvent extends Event {
			constructor(type, init = {}) {
				super(type, init);
				this.oldState = init.oldState ?? "";
				this.newState = init.newState ?? "";
			}
		};
	}

	const modalStack = [];
	const openPopovers = new Set();
	const autoPopoverStack = [];
	const topLayerOrder = [];
	const popoverSources = new WeakMap();
	const popoverSavedDisplay = new WeakMap();
	const dialogReturnValues = new WeakMap();

	const removeFrom = (list, item) => {
		const idx = list.indexOf(item);
		if (idx >= 0) list.splice(idx, 1);
	};

	const normalizePopoverAttr = (raw) => {
		if (raw === null) return null;
		const lower = String(raw).toLowerCase();
		if (lower === "" || lower === "auto") return "auto";
		if (lower === "manual") return "manual";
		return "manual";
	};

	const focusableSelector =
		'button:not([disabled]):not([hidden]), [href]:not([hidden]), input:not([disabled]):not([type="hidden"]):not([hidden]), select:not([disabled]):not([hidden]), textarea:not([disabled]):not([hidden]), [tabindex]:not([tabindex="-1"]):not([hidden])';

	const visibleFocusable = (root) =>
		Array.from(root.querySelectorAll(focusableSelector)).filter(
			(el) =>
				!el.hidden &&
				!el.closest("[hidden]") &&
				el.dataset?.visible !== "false",
		);

	const findAncestorAutoPopover = (node, source) => {
		let cur = node?.parentElement ?? null;
		while (cur) {
			if (autoPopoverStack.includes(cur)) return cur;
			cur = cur.parentElement;
		}
		cur = source ?? null;
		while (cur) {
			if (autoPopoverStack.includes(cur)) return cur;
			cur = cur.parentElement;
		}
		return null;
	};

	const hideAutoPopoversAbove = (ancestor) => {
		const stopIndex = ancestor ? autoPopoverStack.indexOf(ancestor) : -1;
		while (autoPopoverStack.length - 1 > stopIndex) {
			const top = autoPopoverStack[autoPopoverStack.length - 1];
			if (!top) break;
			top.hidePopover();
		}
	};

	const pruneDisconnected = () => {
		for (const pop of [...openPopovers]) {
			if (!pop.isConnected) {
				openPopovers.delete(pop);
				removeFrom(autoPopoverStack, pop);
				removeFrom(topLayerOrder, pop);
			}
		}
		for (const dlg of [...modalStack]) {
			if (!dlg.isConnected || !dlg.open) {
				removeFrom(modalStack, dlg);
				removeFrom(topLayerOrder, dlg);
			}
		}
	};

	// HTMLDialogElement shims (show, showModal, close, returnValue, closedBy)
	if (HTMLDialogElement && !("showModal" in HTMLDialogElement.prototype)) {
		Object.defineProperty(HTMLDialogElement.prototype, "returnValue", {
			configurable: true,
			get() {
				return dialogReturnValues.get(this) ?? "";
			},
			set(value) {
				dialogReturnValues.set(this, String(value));
			},
		});
		Object.defineProperty(HTMLDialogElement.prototype, "closedBy", {
			configurable: true,
			get() {
				const raw = (this.getAttribute("closedby") || "").toLowerCase();
				if (raw === "any" || raw === "closerequest" || raw === "none") {
					return raw;
				}
				return "";
			},
			set(value) {
				if (value == null || value === "") this.removeAttribute("closedby");
				else this.setAttribute("closedby", String(value));
			},
		});
		HTMLDialogElement.prototype.show = function show() {
			if (this.open) return;
			this.setAttribute("open", "");
		};
		HTMLDialogElement.prototype.showModal = function showModal() {
			if (!this.isConnected) {
				throw new DOMException(
					"Failed to execute 'showModal' on 'HTMLDialogElement': The element is not connected.",
					"InvalidStateError",
				);
			}
			if (this.open) {
				throw new DOMException(
					"Failed to execute 'showModal' on 'HTMLDialogElement': The element already has an 'open' attribute.",
					"InvalidStateError",
				);
			}
			this.setAttribute("open", "");
			removeFrom(modalStack, this);
			modalStack.push(this);
			removeFrom(topLayerOrder, this);
			topLayerOrder.push(this);
			const autofocusTarget = Array.from(
				this.querySelectorAll("[autofocus]:not([hidden])"),
			).find(
				(el) =>
					!el.hidden &&
					!el.closest("[hidden]") &&
					el.dataset?.visible !== "false",
			);
			const target = autofocusTarget || visibleFocusable(this)[0] || this;
			if (target === this && !this.hasAttribute("tabindex")) {
				// Native showModal focuses the dialog itself if no focusable child exists.
				this.tabIndex = -1;
			}
			target.focus?.();
		};
		HTMLDialogElement.prototype.close = function close(returnValue) {
			if (!this.open) return;
			if (returnValue !== undefined) {
				this.returnValue = String(returnValue);
			}
			this.removeAttribute("open");
			removeFrom(modalStack, this);
			removeFrom(topLayerOrder, this);
			this.dispatchEvent(new Event("close"));
		};
	}

	// Popover API shims (popover, showPopover, hidePopover, togglePopover)
	if (HTMLElement && !("showPopover" in HTMLElement.prototype)) {
		Object.defineProperty(HTMLElement.prototype, "popover", {
			configurable: true,
			get() {
				return normalizePopoverAttr(this.getAttribute("popover"));
			},
			set(value) {
				if (value === null || value === undefined) {
					this.removeAttribute("popover");
				} else {
					this.setAttribute("popover", String(value));
				}
			},
		});
		HTMLElement.prototype.showPopover = function showPopover(options) {
			pruneDisconnected();
			const mode = this.popover;
			if (!mode) {
				throw new DOMException(
					"Not supported on elements that are not popovers.",
					"NotSupportedError",
				);
			}
			if (!this.isConnected) {
				throw new DOMException(
					"Cannot show a disconnected popover.",
					"InvalidStateError",
				);
			}
			if (openPopovers.has(this)) return;
			const before = new window.ToggleEvent("beforetoggle", {
				cancelable: true,
				oldState: "closed",
				newState: "open",
			});
			this.dispatchEvent(before);
			if (before.defaultPrevented) return;
			const source = options?.source ?? null;
			if (source) popoverSources.set(this, source);
			else popoverSources.delete(this);
			if (mode === "auto") {
				const ancestor = findAncestorAutoPopover(this, source);
				hideAutoPopoversAbove(ancestor);
				removeFrom(autoPopoverStack, this);
				autoPopoverStack.push(this);
			}
			openPopovers.add(this);
			removeFrom(topLayerOrder, this);
			topLayerOrder.push(this);
			// jsdom ships `[popover]:not(:popover-open) { display: none }` in its UA
			// stylesheet without matching `:popover-open`, which makes open popovers
			// unfocusable unless display is restored while open.
			if (
				!this.style.display &&
				window.getComputedStyle(this).display === "none"
			) {
				popoverSavedDisplay.set(this, this.style.display);
				this.style.display = "block";
			}
			this.dispatchEvent(
				new window.ToggleEvent("toggle", {
					oldState: "closed",
					newState: "open",
				}),
			);
		};
		HTMLElement.prototype.hidePopover = function hidePopover() {
			pruneDisconnected();
			if (!openPopovers.has(this)) return;
			if (this.popover === "auto") {
				const idx = autoPopoverStack.indexOf(this);
				while (idx >= 0 && autoPopoverStack.length - 1 > idx) {
					const child = autoPopoverStack[autoPopoverStack.length - 1];
					if (child && child !== this) child.hidePopover();
					else break;
				}
			}
			this.dispatchEvent(
				new window.ToggleEvent("beforetoggle", {
					oldState: "open",
					newState: "closed",
				}),
			);
			openPopovers.delete(this);
			removeFrom(autoPopoverStack, this);
			removeFrom(topLayerOrder, this);
			popoverSources.delete(this);
			if (popoverSavedDisplay.has(this)) {
				this.style.display = popoverSavedDisplay.get(this) ?? "";
				popoverSavedDisplay.delete(this);
			}
			this.dispatchEvent(
				new window.ToggleEvent("toggle", {
					oldState: "open",
					newState: "closed",
				}),
			);
		};
		HTMLElement.prototype.togglePopover = function togglePopover(force) {
			const shouldOpen =
				typeof force === "boolean" ? force : !openPopovers.has(this);
			if (shouldOpen) {
				this.showPopover();
				return openPopovers.has(this);
			}
			this.hidePopover();
			return openPopovers.has(this);
		};
	}

	// Selector support for :popover-open and :modal in jsdom without mutating DOM attributes.
	const PSEUDO_RE = /:(popover-open|modal)/;
	const origMatches = Element.prototype.matches;
	const origClosest = Element.prototype.closest;
	const origElemQS = Element.prototype.querySelector;
	const origElemQSA = Element.prototype.querySelectorAll;
	const origDocQS = window.Document.prototype.querySelector;
	const origDocQSA = window.Document.prototype.querySelectorAll;

	const matchesSinglePart = (el, part) => {
		pruneDisconnected();
		let selector = part.trim();
		const needsPopoverOpen = selector.includes(":popover-open");
		const needsModal = selector.includes(":modal");
		if (needsPopoverOpen && !openPopovers.has(el)) return false;
		if (needsModal && !modalStack.includes(el)) return false;
		selector = selector
			.replaceAll(":popover-open", "")
			.replaceAll(":modal", "")
			.trim();
		if (!selector) return true;
		return origMatches.call(el, selector);
	};

	const matchesEnhanced = (el, selector) => {
		if (!PSEUDO_RE.test(selector)) return origMatches.call(el, selector);
		return selector.split(",").some((part) => matchesSinglePart(el, part));
	};

	const queryEnhanced = (root, selector, origQSA) => {
		if (!PSEUDO_RE.test(selector))
			return Array.from(origQSA.call(root, selector));
		pruneDisconnected();
		const results = new Set();
		for (const part of selector.split(",")) {
			const trimmed = part.trim();
			const stripped = trimmed
				.replaceAll(":popover-open", "")
				.replaceAll(":modal", "")
				.trim();
			const candidates = origQSA.call(root, stripped || "*");
			for (const el of candidates) {
				if (matchesSinglePart(el, trimmed)) results.add(el);
			}
		}
		return Array.from(results);
	};

	Element.prototype.matches = function matches(selector) {
		return matchesEnhanced(this, selector);
	};
	Element.prototype.closest = function closest(selector) {
		if (!PSEUDO_RE.test(selector)) return origClosest.call(this, selector);
		let cur = this;
		while (cur && cur.nodeType === 1) {
			if (matchesEnhanced(cur, selector)) return cur;
			cur = cur.parentElement;
		}
		return null;
	};
	Element.prototype.querySelector = function querySelector(selector) {
		if (!PSEUDO_RE.test(selector)) return origElemQS.call(this, selector);
		return queryEnhanced(this, selector, origElemQSA)[0] ?? null;
	};
	Element.prototype.querySelectorAll = function querySelectorAll(selector) {
		if (!PSEUDO_RE.test(selector)) return origElemQSA.call(this, selector);
		return queryEnhanced(this, selector, origElemQSA);
	};
	window.Document.prototype.querySelector = function querySelector(selector) {
		if (!PSEUDO_RE.test(selector)) return origDocQS.call(this, selector);
		return queryEnhanced(this, selector, origDocQSA)[0] ?? null;
	};
	window.Document.prototype.querySelectorAll = function querySelectorAll(
		selector,
	) {
		if (!PSEUDO_RE.test(selector)) return origDocQSA.call(this, selector);
		return queryEnhanced(this, selector, origDocQSA);
	};

	// Light-dismiss for auto popovers and declarative popovertarget invocation.
	const resolveInvokerPopover = (target) => {
		const invoker =
			target instanceof Element ? target.closest("[popovertarget]") : null;
		if (!invoker) return null;
		const id = invoker.getAttribute("popovertarget");
		const popover = id ? document.getElementById(id) : null;
		return popover instanceof HTMLElement ? { invoker, popover } : null;
	};

	const lightDismissForTarget = (target) => {
		pruneDisconnected();
		if (
			!autoPopoverStack.length ||
			!(target instanceof Element) ||
			!target.isConnected
		) {
			return;
		}
		const invoked = resolveInvokerPopover(target);
		let ancestor = null;
		let cur = target;
		while (cur) {
			if (autoPopoverStack.includes(cur)) {
				ancestor = cur;
				break;
			}
			cur = cur.parentElement;
		}
		if (!ancestor && invoked && autoPopoverStack.includes(invoked.popover)) {
			// Clicking a declarative popovertarget lets the click handler toggle it.
			return;
		}
		hideAutoPopoversAbove(ancestor);
	};

	let dismissedOnPointerUp = false;
	document.addEventListener(
		"pointerup",
		(event) => {
			lightDismissForTarget(event.target);
			dismissedOnPointerUp = true;
			queueMicrotask(() => {
				dismissedOnPointerUp = false;
			});
		},
		true,
	);
	document.addEventListener("click", (event) => {
		const invoked = resolveInvokerPopover(event.target);
		if (invoked && !event.defaultPrevented) {
			const action = (
				invoked.invoker.getAttribute("popovertargetaction") || "toggle"
			).toLowerCase();
			if (action === "show")
				invoked.popover.showPopover({ source: invoked.invoker });
			else if (action === "hide") invoked.popover.hidePopover();
			else if (openPopovers.has(invoked.popover)) invoked.popover.hidePopover();
			else invoked.popover.showPopover({ source: invoked.invoker });
			return;
		}
		if (!dismissedOnPointerUp) {
			lightDismissForTarget(event.target);
		}
	});

	// Native Escape dismissal for top-most auto popover or modal dialog (bubble phase so
	// capture-phase preventDefault() on manual popovers can consume Escape first).
	document.addEventListener("keydown", (event) => {
		if (event.defaultPrevented || event.key !== "Escape") return;
		pruneDisconnected();
		for (let i = topLayerOrder.length - 1; i >= 0; i -= 1) {
			const entry = topLayerOrder[i];
			if (autoPopoverStack.includes(entry)) {
				const source = popoverSources.get(entry);
				entry.hidePopover();
				if (source?.isConnected && typeof source.focus === "function") {
					source.focus();
				}
				return;
			}
			if (modalStack.includes(entry)) {
				const closedBy =
					entry.closedBy ||
					(entry.getAttribute("closedby") || "").toLowerCase();
				if (closedBy === "none") return;
				const cancel = new Event("cancel", { cancelable: true });
				entry.dispatchEvent(cancel);
				if (!cancel.defaultPrevented) {
					entry.close();
				}
				return;
			}
		}
	});
}

export function createBrowser(
	t,
	{
		html = "<!doctype html><body></body>",
		url = "https://lagniappe.test/",
		formData = "dom",
	} = {},
) {
	assert.ok(
		["dom", "native"].includes(formData),
		"formData must be dom or native",
	);
	const errors = [];
	const virtualConsole = new VirtualConsole();
	virtualConsole.on("jsdomError", (error) => errors.push(error));
	const dom = new JSDOM(html, { url, virtualConsole, pretendToBeVisual: true });
	const { window } = dom;
	const globals = [
		"window",
		"document",
		"navigator",
		"location",
		"localStorage",
		"sessionStorage",
		"DOMParser",
		"Node",
		"Element",
		"HTMLElement",
		"HTMLDialogElement",
		"HTMLFormElement",
		"HTMLInputElement",
		"Event",
		"CustomEvent",
		"ToggleEvent",
		"EventTarget",
		"MouseEvent",
		"PointerEvent",
		"KeyboardEvent",
		"MutationObserver",
		"DOMException",
		"AbortController",
		"AbortSignal",
		"getComputedStyle",
		"requestAnimationFrame",
		"cancelAnimationFrame",
	];
	installTopLayerShims(window);
	for (const name of globals) {
		const value = [
			"getComputedStyle",
			"requestAnimationFrame",
			"cancelAnimationFrame",
		].includes(name)
			? window[name].bind(window)
			: window[name];
		replace(t, globalThis, name, value);
	}
	for (const name of ["FormData", "File", "Blob"]) {
		const value = formData === "native" ? nativeData[name] : window[name];
		replace(t, globalThis, name, value);
		if (formData === "native") replace(t, window, name, value);
	}
	for (const name of [
		"Request",
		"Response",
		"Headers",
		"structuredClone",
		"fetch",
	])
		window[name] = globalThis[name];
	// jsdom XHR/WebSocket can initiate networking even with subresources disabled.
	for (const name of ["XMLHttpRequest", "WebSocket"]) {
		const blocked = class {
			constructor() {
				const error = new Error(
					`Unexpected ${name}; provide an explicit test boundary`,
				);
				errors.push(error);
				throw error;
			}
		};
		replace(t, globalThis, name, blocked);
		window[name] = blocked;
	}
	t.after(() => {
		window.close();
		assert.deepEqual(
			errors,
			[],
			"Unhandled jsdom errors (use an explicit boundary for unsupported browser APIs)",
		);
	});
	return dom;
}

export function installIndexedDB(t, window = globalThis.window) {
	const factory = new idb.IDBFactory();
	const connections = new Set();
	const open = factory.open.bind(factory);
	factory.open = (...args) => {
		const request = open(...args);
		request.addEventListener("success", () => connections.add(request.result));
		return request;
	};
	for (const target of new Set([globalThis, window].filter(Boolean))) {
		replace(t, target, "indexedDB", factory);
		replace(t, target, "structuredClone", nativeData.structuredClone);
		for (const [name, value] of Object.entries(idb))
			if (name.startsWith("IDB")) replace(t, target, name, value);
	}
	t.after(() => {
		for (const db of connections) db.close();
	});
	return factory;
}

export function mockFetch(t, handler, window = globalThis.window) {
	const calls = [];
	const fetch = t.mock.fn(async (input, init = {}) => {
		const url = new URL(
			typeof input === "string" ? input : input?.url || String(input),
			window?.location.href || "https://lagniappe.test/",
		);
		const call = {
			url,
			input,
			init,
			method: init.method || input?.method || "GET",
		};
		calls.push(call);
		const signal = init.signal || input?.signal;
		if (signal?.aborted) throw signal.reason;
		let abort;
		try {
			const response = Promise.resolve(handler(call));
			const result = signal
				? await Promise.race([
						response,
						new Promise((_, reject) => {
							abort = () => reject(signal.reason);
							signal.addEventListener("abort", abort, { once: true });
							if (signal.aborted) abort();
						}),
					])
				: await response;
			return result === undefined ? unexpectedFetch(input) : result;
		} finally {
			if (abort) signal.removeEventListener("abort", abort);
		}
	});
	replace(t, globalThis, "fetch", fetch);
	if (window) replace(t, window, "fetch", fetch);
	return { fetch, calls };
}

export function useClock(t, { now = 0 } = {}) {
	t.mock.timers.enable({ apis: ["Date", "setTimeout", "setInterval"], now });
	if (globalThis.window) {
		for (const name of [
			"Date",
			"setTimeout",
			"clearTimeout",
			"setInterval",
			"clearInterval",
		])
			replace(t, window, name, globalThis[name]);
	}
	return t.mock.timers;
}
