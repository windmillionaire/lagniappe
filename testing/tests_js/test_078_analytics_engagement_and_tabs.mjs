import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import test from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

registerHooks({
	load(url, context, nextLoad) {
		if (url.endsWith(".css")) {
			return { format: "module", source: "", shortCircuit: true };
		}
		return nextLoad(url, context);
	},
});

const replace = (t, target, key, value) => {
	const descriptor = Object.getOwnPropertyDescriptor(target, key);
	Object.defineProperty(target, key, {
		configurable: true,
		writable: true,
		value,
	});
	t.after(() => {
		if (descriptor) Object.defineProperty(target, key, descriptor);
		else delete target[key];
	});
};

test("test_public_analytics_uses_fetchLater_with_abort_and_visibility_state_time", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.site/public/why-not-react?utm_source=hn",
		html: `<!doctype html><html><head>
			<meta name="mode" content="public">
			<meta name="analytics" content="true">
			<meta name="analytics-action" content="public_view">
			<meta name="analytics-public-id" content="why123">
			<meta name="analytics-title" content="Why Not React?">
		</head><body>
			<input id="token" type="hidden" value="csrf-public">
			<a data-toc-target="section-1" href="#section-1">Section 1</a>
			<a id="ext-link" href="https://example.org/react">External</a>
		</body></html>`,
	});

	replace(t, document.documentElement, "scrollHeight", 2000);
	replace(t, window, "innerHeight", 500);
	replace(t, window, "innerWidth", 1280);
	replace(t, window, "scrollY", 0);
	replace(t, window, "matchMedia", () => ({ matches: true }));

	let now = 1000;
	const visibilityEntries = [
		{ name: "visible", startTime: 0 },
		{ name: "hidden", startTime: 30_000 },
		{ name: "visible", startTime: 90_000 },
	];
	replace(t, performance, "now", () => now);
	replace(t, performance, "getEntriesByType", (type) => {
		if (type === "navigation") {
			return [{ type: "navigate", requestStart: 10, responseStart: 95 }];
		}
		if (type === "visibility-state") {
			return visibilityEntries;
		}
		return [];
	});

	const queued = [];
	replace(t, globalThis, "fetchLater", (url, init) => {
		const record = {
			url,
			init,
			body: JSON.parse(init.body),
			aborted: false,
			activated: false,
		};
		init.signal?.addEventListener("abort", () => {
			record.aborted = true;
		});
		queued.push(record);
		return {
			get activated() {
				return record.activated;
			},
		};
	});

	const fetchCalls = [];
	replace(t, globalThis, "fetch", async (...args) => {
		fetchCalls.push(args);
		return { ok: true, status: 200 };
	});

	const { analytics, getTotalForegroundTimeMs } = await esmock.strict(
		"../../src/script/shared/analytics.ts",
		{
			"../../src/script/shared/request.ts": {
				request: { csrfFailed: () => false, token: async () => false },
			},
		},
	);
	t.after(() => analytics.reset());

	// VisibilityStateEntry foreground time excludes the 60s background gap.
	now = 120_000;
	assert.equal(getTotalForegroundTimeMs(), 60_000);

	analytics.view();
	assert.equal(fetchCalls.length, 0);
	assert.equal(queued.length, 1);
	assert.equal(queued[0].url, "/analytics/track");
	assert.equal(queued[0].body.action, "public_view");
	assert.equal(queued[0].body.scroll_depth, 25);
	assert.equal(queued[0].body.read_seconds, 60);
	assert.equal(queued[0].body.ttfb_ms, 85);
	assert.equal(queued[0].body.color_scheme, "dark");
	assert.equal(queued[0].body.viewport, "desktop");

	// Clicking ToC and external links aborts the prior beacon and queues updated counts.
	document.querySelector("[data-toc-target]").click();
	document.querySelector("#ext-link").click();
	assert.equal(queued.length, 3);
	assert.equal(queued[0].aborted, true);
	assert.equal(queued[1].aborted, true);
	assert.equal(queued[2].aborted, false);
	assert.equal(queued[2].body.toc_clicks, 1);
	assert.equal(queued[2].body.outbound_clicks, 1);

	// Scrolling to the bottom and hiding updates the single active beacon cleanly.
	now = 150_000;
	replace(t, window, "scrollY", 1500);
	replace(t, document, "visibilityState", "hidden");
	document.dispatchEvent(new window.Event("visibilitychange"));

	const active = queued.filter((item) => !item.aborted);
	assert.equal(active.length, 1);
	assert.equal(active[0].body.scroll_depth, 100);
	assert.equal(active[0].body.read_seconds, 90);
});

test("test_public_analytics_fallback_flushes_once_on_hidden_with_keepalive", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.site/public/why-not-react",
		html: `<!doctype html><html><head>
			<meta name="mode" content="public">
			<meta name="analytics" content="true">
			<meta name="analytics-action" content="public_view">
			<meta name="analytics-public-id" content="why123">
			<meta name="analytics-title" content="Why Not React?">
		</head><body>
			<input id="token" type="hidden" value="csrf-fallback">
		</body></html>`,
	});

	replace(t, globalThis, "fetchLater", undefined);
	replace(t, document.documentElement, "scrollHeight", 1000);
	replace(t, window, "innerHeight", 500);
	replace(t, window, "innerWidth", 390);
	replace(t, window, "scrollY", 0);
	replace(t, window, "matchMedia", () => ({ matches: false }));

	let now = 5_000;
	replace(t, performance, "now", () => now);
	replace(t, performance, "getEntriesByType", (type) =>
		type === "navigation"
			? [{ type: "navigate", requestStart: 20, responseStart: 120 }]
			: [],
	);

	const sent = [];
	replace(t, globalThis, "fetch", async (url, init) => {
		sent.push({ url, init, body: JSON.parse(init.body) });
		return { ok: true, status: 200 };
	});

	const { analytics } = await esmock.strict(
		"../../src/script/shared/analytics.ts",
		{
			"../../src/script/shared/request.ts": {
				request: { csrfFailed: () => false, token: async () => false },
			},
		},
	);
	t.after(() => analytics.reset());

	analytics.view();
	assert.equal(sent.length, 0);

	now = 45_000;
	replace(t, window, "scrollY", 250);
	replace(t, document, "visibilityState", "hidden");
	document.dispatchEvent(new window.Event("visibilitychange"));
	await Promise.resolve();

	assert.equal(sent.length, 1);
	assert.equal(sent[0].url, "/analytics/track");
	assert.equal(sent[0].init.keepalive, true);
	assert.equal(sent[0].init.headers["X-CSRFToken"], "csrf-fallback");
	assert.equal(sent[0].body.read_seconds, 40);
	assert.equal(sent[0].body.scroll_depth, 75);
	assert.equal(sent[0].body.ttfb_ms, 100);
	assert.equal(sent[0].body.viewport, "mobile");
	assert.equal(sent[0].body.color_scheme, "light");

	// Returning and hiding again never sends a duplicate POST.
	replace(t, document, "visibilityState", "visible");
	document.dispatchEvent(new window.Event("visibilitychange"));
	replace(t, document, "visibilityState", "hidden");
	document.dispatchEvent(new window.Event("visibilitychange"));
	await Promise.resolve();
	assert.equal(sent.length, 1);
});

test("test_public_hidden_open_waits_for_reading_and_falls_back_on_quota", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.site/public/article",
		html: '<meta name="mode" content="public"><meta name="analytics" content="true"><meta name="analytics-action" content="public_view">',
	});
	let now = 1000;
	replace(t, performance, "now", () => now);
	replace(t, performance, "getEntriesByType", () => []);
	replace(t, document, "visibilityState", "hidden");
	replace(t, globalThis, "fetchLater", () => {
		throw new Error("Quota");
	});
	const sent = [];
	replace(t, globalThis, "fetch", async (_url, init) => {
		sent.push(JSON.parse(init.body));
		throw new Error("Offline");
	});
	const { analytics } = await esmock.strict(
		"../../src/script/shared/analytics.ts",
		{ "../../src/script/shared/request.ts": { request: {} } },
	);
	t.after(() => analytics.reset());
	analytics.view();
	await Promise.resolve();
	assert.equal(sent.length, 0);
	now = 20000;
	replace(t, document, "visibilityState", "visible");
	document.dispatchEvent(new window.Event("visibilitychange"));
	now += 5000;
	replace(t, document, "visibilityState", "hidden");
	document.dispatchEvent(new window.Event("visibilitychange"));
	await Promise.resolve();
	assert.deepEqual(
		sent.map((body) => body.read_seconds),
		[5],
	);
});

test("test_authenticated_analytics_fires_immediately_on_load", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.site/home",
		html: `<!doctype html><html><head>
			<meta name="mode" content="production">
			<meta name="analytics" content="true">
		</head><body>
			<input id="token" type="hidden" value="csrf-auth">
			<div lp-view data-kind="home"></div>
		</body></html>`,
	});

	const sent = [];
	replace(t, globalThis, "fetch", async (url, init) => {
		sent.push({ url, init, body: JSON.parse(init.body) });
		return { ok: true, status: 200 };
	});

	const { analytics } = await esmock.strict(
		"../../src/script/shared/analytics.ts",
		{
			"../../src/script/shared/request.ts": {
				request: { csrfFailed: () => false, token: async () => false },
			},
		},
	);
	t.after(() => analytics.reset());

	analytics.view();
	await Promise.resolve();

	assert.equal(sent.length, 1);
	assert.equal(sent[0].body.action, "view");
	assert.equal(sent[0].body.path, "/home");
	assert.equal(sent[0].body.read_seconds, undefined);
});

const aiRoute = "/analytics/?period=7d&tab=ai";
const aiResponse = (content = '<span id="ai-match">Token summary</span>') => ({
	ok: true,
	html: new window.DOMParser().parseFromString(
		`<div id="analytics-panel-ai" data-route="${aiRoute}" data-loaded="true">${content}</div>`,
		"text/html",
	),
});

async function dashboard(t, get, clear) {
	createBrowser(t, {
		url: "https://lagniappe.site/analytics/?period=7d&tab=activity",
		html: `<!doctype html><html><body>
			<div lp-view data-kind="analytics" data-active-tab="activity">
				<div role="tablist" data-role="analytics-tabs">
					<button type="button" role="tab" id="analytics-tab-activity" data-role="analytics-tab" data-tab="activity" aria-selected="true" tabindex="0" focusgroupstart>Site Activity</button>
					<button type="button" role="tab" id="analytics-tab-ai" data-role="analytics-tab" data-tab="ai" aria-selected="false" tabindex="-1">AI Observability</button>
				</div>
				<nav aria-label="Analytics period">
					<a data-role="analytics-period-link" href="/analytics/?period=30d&tab=activity">Last 30 Days</a>
				</nav>
				<div role="tabpanel" id="analytics-panel-activity" data-role="analytics-panel" data-tab-panel="activity" data-loaded="true" data-route="/analytics/?period=7d&tab=activity">Activity</div>
				<div role="tabpanel" id="analytics-panel-ai" data-role="analytics-panel" data-tab-panel="ai" data-route="${aiRoute}" hidden></div>
			</div>
		</body></html>`,
	});

	class MockShellView {
		constructor(elt) {
			this.elt = elt;
		}
		async init() {
			this._onClick = (event) => this._click(event);
			this.elt.addEventListener("click", this._onClick);
			return this;
		}
		_click() {}
		destroy() {
			this.elt.removeEventListener("click", this._onClick);
		}
	}

	const { default: Analytics } = await esmock.strict(
		"../../src/script/views/analytics.ts",
		{
			"../../src/script/views/base/shell.ts": { default: MockShellView },
			"../../src/script/shared/transitions.ts": {
				withTransition: async (fn) => {
					fn();
					return true;
				},
			},
			"../../src/script/shared/request.ts": {
				request: { get, delete: clear },
			},
		},
	);

	const root = document.querySelector("[lp-view]");
	const view = await new Analytics(root).init();
	t.after(() => view.destroy());

	const activityTab = root.querySelector('[data-tab="activity"]');
	const aiTab = root.querySelector('[data-tab="ai"]');
	const activityPanel = root.querySelector('[data-tab-panel="activity"]');
	const aiPanel = root.querySelector('[data-tab-panel="ai"]');
	const periodLink = root.querySelector('[data-role="analytics-period-link"]');
	return { root, activityTab, aiTab, activityPanel, aiPanel, periodLink };
}

const settled = () => new Promise((resolve) => setImmediate(resolve));

test("test_analytics_view_switches_tabs_via_click_keyboard_and_beforematch", async (t) => {
	const requests = [];
	const { root, activityTab, aiTab, activityPanel, aiPanel, periodLink } =
		await dashboard(t, async (url) => {
			requests.push(url);
			return aiResponse();
		});

	assert.deepEqual(requests, []);
	assert.equal(aiPanel.getAttribute("hidden"), "");
	assert.equal(aiPanel.textContent, "");

	// Click switches to AI tab and updates period link + URL.
	aiTab.click();
	await settled();
	assert.deepEqual(requests, [aiRoute]);
	assert.equal(aiPanel.textContent, "Token summary");
	assert.equal(aiTab.getAttribute("aria-selected"), "true");
	assert.equal(activityTab.getAttribute("aria-selected"), "false");
	assert.equal(aiPanel.hasAttribute("hidden"), false);
	assert.equal(activityPanel.getAttribute("hidden"), "until-found");
	assert.equal(window.location.search, "?period=7d&tab=ai");
	assert.match(periodLink.getAttribute("href"), /tab=ai/);

	// ArrowLeft switches back to Site Activity tab.
	aiTab.dispatchEvent(
		new window.KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }),
	);
	await Promise.resolve();
	assert.equal(activityTab.getAttribute("aria-selected"), "true");
	assert.equal(aiPanel.getAttribute("hidden"), "until-found");

	// Find-in-page beforematch inside hidden AI panel activates AI tab automatically.
	root
		.querySelector("#ai-match")
		.dispatchEvent(new window.Event("beforematch", { bubbles: true }));
	await Promise.resolve();
	assert.equal(aiTab.getAttribute("aria-selected"), "true");
	assert.equal(aiPanel.hasAttribute("hidden"), false);
	assert.equal(activityPanel.getAttribute("hidden"), "until-found");
	assert.deepEqual(requests, [aiRoute]);
});

test("test_analytics_pending_tab_load_does_not_steal_focus_or_repeat", async (t) => {
	const pending = Promise.withResolvers();
	const requests = [];
	const { activityTab, aiTab, aiPanel } = await dashboard(t, (url) => {
		requests.push(url);
		return pending.promise;
	});
	aiTab.click();
	await settled();
	assert.equal(aiPanel.getAttribute("aria-busy"), "true");
	aiTab.click();
	await settled();
	activityTab.click();
	await settled();
	assert.equal(aiPanel.getAttribute("hidden"), "");
	pending.resolve(aiResponse("<details><summary>Run</summary></details>"));
	await settled();
	assert.equal(aiPanel.hasAttribute("aria-busy"), false);
	assert.equal(document.activeElement, activityTab);
	assert.equal(window.location.search, "?period=7d&tab=activity");
	assert.equal(aiPanel.getAttribute("hidden"), "until-found");
	aiTab.click();
	await settled();
	const run = aiPanel.querySelector("details");
	run.open = true;
	activityTab.click();
	await settled();
	aiTab.click();
	await settled();
	assert.equal(aiPanel.querySelector("details"), run);
	assert.equal(run.open, true);
	assert.deepEqual(requests, [aiRoute]);
});

test("test_analytics_panel_failure_retries_only_the_missing_tab", async (t) => {
	const requests = [];
	const { activityPanel, aiPanel, aiTab } = await dashboard(t, async (url) => {
		requests.push(url);
		return requests.length === 1 ? { ok: false } : aiResponse();
	});
	aiTab.click();
	await settled();
	assert.equal(aiPanel.hasAttribute("aria-busy"), false);
	assert.equal(aiPanel.dataset.loaded, undefined);
	aiPanel.querySelector("button").click();
	await settled();
	assert.equal(aiPanel.textContent, "Token summary");
	assert.equal(activityPanel.textContent, "Activity");
	assert.deepEqual(requests, [aiRoute, aiRoute]);
});

test("test_analytics_clear_refreshes_its_own_tab_after_switching_away", async (t) => {
	const pending = Promise.withResolvers();
	const requests = [];
	const { activityTab, activityPanel, aiPanel, aiTab } = await dashboard(
		t,
		async (url) => {
			requests.push(url);
			return aiResponse(`<details data-role="analytics-retention">
				<summary>Retention</summary>
				<div data-role="analytics-retention-panel" data-dataset="ai">
					<button data-role="analytics-clear" data-route="/analytics/ai/clear/all">Clear</button>
					<div data-role="analytics-clear-status"></div>
				</div></details>`);
		},
		() => pending.promise,
	);
	aiTab.click();
	await settled();
	aiPanel.querySelector("button").click();
	activityTab.click();
	await settled();
	pending.resolve({ ok: true, deleted: 3 });
	await settled();
	assert.equal(activityPanel.textContent, "Activity");
	assert.equal(activityPanel.hasAttribute("hidden"), false);
	assert.equal(aiPanel.getAttribute("hidden"), "until-found");
	assert.equal(aiPanel.querySelector("details").open, true);
	assert.match(aiPanel.textContent, /Deleted 3 AI generation records/);
	assert.deepEqual(requests, [aiRoute, aiRoute]);
});
