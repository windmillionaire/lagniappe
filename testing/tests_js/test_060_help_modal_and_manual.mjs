import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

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

function parseDocument(markup) {
	return new DOMParser().parseFromString(markup, "text/html");
}

test("test_modal_marks_page_landmarks_inert_and_restores_before_focus", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/",
		html: `
			<nav class="main-nav"><a id="nav-link" href="/home">Home</a></nav>
			<section data-role="upstream-unavailable" data-visible="false"></section>
			<main><button id="help-btn" type="button">Help</button></main>
		`,
	});

	const { Modal } = await esmock.strict("../../src/script/shared/modal.ts", {
		"../../src/script/generated/styles.mjs": {
			STYLES: {
				modal: { wrapper: "", content: "", header: "" },
				button: { close: "" },
			},
		},
		"../../src/script/shared/endpoints.ts": {
			ENDPOINTS: { delete: () => "", help: () => "" },
		},
		"../../src/script/shared/errors.ts": {
			captureError: (error) => {
				throw error;
			},
		},
		"../../src/script/shared/request.ts": {
			request: { get: async () => ({}) },
		},
		"../../src/script/shared/transitions.ts": {
			withTransition: async (callback) => {
				callback();
				return true;
			},
		},
	});

	const nav = document.querySelector("nav.main-nav");
	const upstream = document.querySelector(
		"section[data-role='upstream-unavailable']",
	);
	const main = document.querySelector("main");
	const trigger = document.querySelector("#help-btn");
	trigger.focus();

	const dialogOne = document.createElement("dialog");
	dialogOne.id = "modal";
	dialogOne.innerHTML =
		'<div id="modal-content"><button data-role="help-modal-back" hidden>Back</button><button id="close-one" lp-control="close">Close</button></div>';

	const modalOne = new Modal({}, trigger);
	await modalOne.attach(dialogOne);
	// Native showModal() makes background landmarks inert at the browser layer without mutating DOM attributes.
	assert.equal(dialogOne.open, true);
	assert.equal(dialogOne.matches(":modal"), true);
	for (const landmark of [nav, upstream, main]) {
		assert.equal(landmark.hasAttribute("inert"), false);
	}
	assert.equal(document.activeElement, dialogOne.querySelector("#close-one"));

	const dialogTwo = document.createElement("dialog");
	dialogTwo.id = "modal";
	dialogTwo.innerHTML =
		'<div id="modal-content"><button id="close-two">OK</button></div>';
	const modalTwo = new Modal({}, dialogOne.querySelector("#close-one"));
	await modalTwo.attach(dialogTwo);
	assert.equal(dialogTwo.open, true);
	assert.equal(dialogTwo.matches(":modal"), true);

	// Escape dismisses only the top-most native modal dialog.
	document.dispatchEvent(
		new KeyboardEvent("keydown", {
			key: "Escape",
			bubbles: true,
			cancelable: true,
		}),
	);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(dialogTwo.open, false);
	assert.equal(dialogTwo.isConnected, false);
	assert.equal(dialogOne.open, true);
	assert.equal(dialogOne.matches(":modal"), true);

	await modalOne.remove();
	assert.equal(dialogOne.open, false);
	assert.equal(document.activeElement, trigger);
});

test("test_help_modal_navigates_topic_links_in_place_and_supports_back", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/analytics/",
		html: '<main><button id="help-trigger" lp-control="help" lp-help="analytics">?</button></main>',
	});

	const modalMarkup = (topicId, title, extraLinks = "") =>
		parseDocument(`
			<dialog id="modal" closedby="any" aria-labelledby="modal-title">
				<div id="modal-content">
					<div>
						<button type="button" data-role="help-modal-back" hidden>Back</button>
						<h2 id="modal-title">${title}</h2>
						<button type="button" lp-control="close">Close</button>
					</div>
					<div data-role="help-modal-body">
						<div data-role="help-body" data-topic="${topicId}">${extraLinks}</div>
						<a href="/help/" data-help-index>All help topics</a>
						<a href="/manual/">User manual</a>
					</div>
				</div>
			</dialog>
		`);

	const calls = [];
	const { HelpModal } = await esmock.strict(
		"../../src/script/shared/modal.ts",
		{
			"../../src/script/generated/styles.mjs": {
				STYLES: {
					modal: { wrapper: "", content: "", header: "" },
					button: { close: "" },
				},
			},
			"../../src/script/shared/endpoints.ts": {
				ENDPOINTS: {
					delete: () => "",
					help: (section) => `/reference/section/${section}`,
				},
			},
			"../../src/script/shared/errors.ts": {
				captureError: (error) => {
					throw error;
				},
			},
			"../../src/script/shared/request.ts": {
				request: {
					get: async (route) => {
						calls.push(route);
						if (route === "/reference/section/analytics") {
							return {
								html: modalMarkup(
									"analytics",
									"Analytics & AI Observability",
									'<a id="next-topic" href="/help/external_ai">External AI Connections</a>',
								),
							};
						}
						if (route === "/reference/section/external_ai") {
							return {
								html: modalMarkup(
									"external_ai",
									"External AI Connections",
									"<p>Remote MCP details</p>",
								),
							};
						}
						throw new Error(`Unexpected route: ${route}`);
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => {
					callback();
					return true;
				},
			},
		},
	);

	const trigger = document.querySelector("#help-trigger");
	const modal = new HelpModal({}, trigger);
	await modal.init();

	assert.deepEqual(calls, ["/reference/section/analytics"]);
	assert.equal(
		document.querySelector("#modal-title").textContent,
		"Analytics & AI Observability",
	);
	const backButton = document.querySelector("[data-role='help-modal-back']");
	assert.equal(backButton.hidden, true);

	const currentWindow = window;
	const unintercepted = [];
	const preventRealNav = (event) => {
		if (!event.defaultPrevented && event.target?.closest?.("a")) {
			unintercepted.push(event.target.closest("a").getAttribute("href"));
			event.preventDefault();
		}
	};
	currentWindow.addEventListener("click", preventRealNav);
	t.after(() => currentWindow.removeEventListener("click", preventRealNav));

	// Modified clicks must not hijack the link into in-place modal navigation.
	const topicLink = document.querySelector("#next-topic");
	topicLink.dispatchEvent(
		new MouseEvent("click", { bubbles: true, cancelable: true, ctrlKey: true }),
	);
	assert.deepEqual(unintercepted, ["/help/external_ai"]);
	assert.deepEqual(calls, ["/reference/section/analytics"]);

	// Unmodified left-click loads the linked topic inside the existing modal.
	const linkClick = new MouseEvent("click", {
		bubbles: true,
		cancelable: true,
		button: 0,
	});
	topicLink.dispatchEvent(linkClick);
	assert.equal(linkClick.defaultPrevented, true);
	await new Promise((resolve) => setTimeout(resolve, 0));

	assert.deepEqual(calls, [
		"/reference/section/analytics",
		"/reference/section/external_ai",
	]);
	assert.equal(
		document.querySelector("#modal-title").textContent,
		"External AI Connections",
	);
	assert.equal(backButton.hidden, false);
	assert.equal(document.activeElement, backButton);
	assert.ok(document.querySelector("[data-topic='external_ai']"));

	// Index and manual links open safely in a new tab instead of navigating away from active edits.
	const openedTabs = [];
	const origOpen = window.open;
	window.open = (url, target, features) => {
		openedTabs.push({ url, target, features });
		return null;
	};
	try {
		document
			.querySelector("[data-help-index]")
			.dispatchEvent(
				new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 }),
			);
		document
			.querySelector("a[href='/manual/']")
			.dispatchEvent(
				new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 }),
			);
	} finally {
		window.open = origOpen;
	}
	assert.deepEqual(unintercepted, ["/help/external_ai"]);
	assert.deepEqual(
		openedTabs.map((entry) => [new URL(entry.url).pathname, entry.target]),
		[
			["/help/", "_blank"],
			["/manual/", "_blank"],
		],
	);
	assert.deepEqual(calls, [
		"/reference/section/analytics",
		"/reference/section/external_ai",
	]);

	// Back returns to the prior topic from the in-memory cache without re-fetching.
	const backClick = new MouseEvent("click", {
		bubbles: true,
		cancelable: true,
		button: 0,
	});
	backButton.dispatchEvent(backClick);
	assert.equal(backClick.defaultPrevented, true);
	await new Promise((resolve) => setTimeout(resolve, 0));

	assert.deepEqual(calls, [
		"/reference/section/analytics",
		"/reference/section/external_ai",
	]);
	assert.equal(
		document.querySelector("#modal-title").textContent,
		"Analytics & AI Observability",
	);
	assert.equal(backButton.hidden, true);
	assert.equal(
		document.activeElement,
		document.querySelector("[lp-control='close']"),
	);

	await modal.remove();

	// Reopening the same topic reuses the cached modal DOM without another fetch.
	const reopened = new HelpModal({}, trigger);
	await reopened.init();
	assert.deepEqual(calls, [
		"/reference/section/analytics",
		"/reference/section/external_ai",
	]);
	assert.equal(
		document.querySelector("#modal-title").textContent,
		"Analytics & AI Observability",
	);
	await reopened.remove();
});

test("test_manual_mobile_dropdown_marks_active_and_restores_from_popstate", async (t) => {
	const sections = [
		{
			key: "overview",
			name: "Overview",
			icon: "manual",
			kind: "page",
			metadata: {
				title: "Overview — Manual",
				description: "Overview",
				robots: "index, follow",
				canonical_url: "https://lagniappe.test/manual/",
				path: "/manual/",
			},
		},
		{
			key: "quickstart",
			name: "Quickstart",
			icon: "launch",
			kind: "page",
			metadata: {
				title: "Quickstart — Manual",
				description: "Quickstart",
				robots: "index, follow",
				canonical_url: "https://lagniappe.test/manual/quickstart",
				path: "/manual/quickstart",
			},
		},
		{
			key: "ai",
			name: "AI Integration",
			icon: "generate",
			kind: "form",
			metadata: {
				title: "AI Integration — Manual",
				description: "AI",
				robots: "index, follow",
				canonical_url: "https://lagniappe.test/manual/ai",
				path: "/manual/ai",
			},
		},
	];
	createBrowser(t, {
		url: "https://lagniappe.test/manual/quickstart",
		html: `
			<div id="manual-page">
				<button id="manual-nav-button" type="button">
					<span data-role="manual-nav-label">Quickstart</span>
				</button>
				<button type="button" data-section="overview" data-active="false">Overview</button>
				<button type="button" data-section="quickstart" data-active="true">Quickstart</button>
				<button type="button" data-section="ai" data-active="false">AI Integration</button>
				<div data-role="manual-content"><h1>Quickstart</h1></div>
			</div>
		`,
	});
	document.querySelector("#manual-nav-button").dataset.sections =
		JSON.stringify(sections);

	replace(t, window, "matchMedia", () => ({
		matches: true,
		addEventListener() {},
		removeEventListener() {},
	}));
	replace(t, window, "scrollTo", () => {});
	const pushed = [];
	replace(t, globalThis, "history", {
		pushState(state, _title, url) {
			pushed.push({ state, url });
		},
	});

	let capturedMenu = null;
	class FakeDropdown {
		init(menu) {
			capturedMenu = menu;
			return this;
		}
		destroy() {}
	}

	const fetched = [];
	const manualModule = await esmock.strict.p(
		"../../src/script/views/manual.ts",
		{
			"../../src/script/elements/combobox/dropdown.ts": {
				Dropdown: FakeDropdown,
			},
			"../../src/script/generated/styles.mjs": {
				STYLES: { manual: { mobilePanel: "mobile-panel-style" } },
			},
			"../../src/script/shared/connectivity.ts": {
				connectivity: { online: true, hidden: false },
			},
			"../../src/script/shared/endpoints.ts": {
				ENDPOINTS: { manual: { section: (key) => `/manual/section/${key}` } },
			},
			"../../src/script/shared/request.ts": {
				request: {
					get: async (route) => {
						fetched.push(route);
						return { html: parseDocument(`<p>${route}</p>`) };
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => {
					callback();
					return true;
				},
			},
		},
	);
	t.after(() => esmock.purge(manualModule));
	const { default: Manual } = manualModule;

	const root = document.querySelector("#manual-page");
	const view = new Manual(root);
	await view.init();

	assert.equal(view.activeSection, "quickstart");
	assert.equal(capturedMenu?.styles?.panel, "mobile-panel-style");
	assert.deepEqual(
		capturedMenu.loadOptions().map((item) => [item.name, item.active]),
		[
			["Overview", false],
			["Quickstart", true],
			["AI Integration", false],
		],
	);

	await view.fetchSection("ai", true);
	assert.equal(view.activeSection, "ai");
	assert.equal(
		root.querySelector("[data-role='manual-nav-label']").textContent,
		"AI Integration",
	);
	assert.equal(pushed[0].url, "/manual/ai");
	assert.deepEqual(
		capturedMenu.loadOptions().map((item) => [item.name, item.active]),
		[
			["Overview", false],
			["Quickstart", false],
			["AI Integration", true],
		],
	);

	// Popstate without state falls back cleanly to the current URL pathname.
	window.dispatchEvent(new window.PopStateEvent("popstate", { state: null }));
	await new Promise((resolve) => setTimeout(resolve, 0));

	assert.deepEqual(fetched, [
		"/manual/section/ai",
		"/manual/section/quickstart",
	]);
	assert.equal(view.activeSection, "quickstart");
	assert.equal(
		root.querySelector("[data-role='manual-nav-label']").textContent,
		"Quickstart",
	);
	view.destroy();
});

test("test_shell_view_routes_help_button_click_to_help_modal", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/analytics/",
		html: '<div id="view"><button id="help-btn" type="button" lp-control="help" lp-help="analytics">?</button></div>',
	});

	replace(t, window, "matchMedia", () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	}));

	const inits = [];
	class FakeHelpModal {
		constructor(view, trigger) {
			this.view = view;
			this.trigger = trigger;
		}
		async init() {
			inits.push(this.trigger.getAttribute("lp-help"));
		}
	}

	const shellModule = await esmock.strict.p(
		"../../src/script/views/base/shell.ts",
		{
			"../../src/script/shared/connectivity.ts": {
				connectivity: { online: true, hidden: false },
			},
			"../../src/script/shared/modal.ts": {
				HelpModal: FakeHelpModal,
			},
		},
	);
	t.after(() => esmock.purge(shellModule));
	const { default: ShellView } = shellModule;

	const root = document.querySelector("#view");
	const view = new ShellView(root);
	await view.init();

	document
		.querySelector("#help-btn")
		.dispatchEvent(
			new MouseEvent("click", { bubbles: true, cancelable: true }),
		);
	await new Promise((resolve) => setTimeout(resolve, 0));

	assert.deepEqual(inits, ["analytics"]);
	view.destroy();
});

test("test_modal_restores_focus_after_async_disable_and_resolves_menu_trigger", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/pages/page-1",
		html: `
			<main>
				<button id="help-btn" type="button" lp-help="analytics">Help</button>
				<div lp-menu>
					<button id="menu-trigger" type="button" data-role="menu-trigger">Page actions</button>
					<div data-role="menu-items">
						<button id="menu-delete" type="button" lp-key="page-1">Delete</button>
					</div>
				</div>
			</main>
		`,
	});

	const modalHtml = (id) =>
		parseDocument(
			`<dialog id="modal" closedby="any"><div id="modal-content"><button id="close-${id}" lp-control="close">Close</button></div></dialog>`,
		);

	const { Modal } = await esmock.strict("../../src/script/shared/modal.ts", {
		"../../src/script/generated/styles.mjs": {
			STYLES: {
				modal: { wrapper: "", content: "", header: "" },
				button: { close: "" },
			},
		},
		"../../src/script/shared/endpoints.ts": {
			ENDPOINTS: { delete: () => "/delete", help: () => "/help" },
		},
		"../../src/script/shared/errors.ts": {
			captureError: (error) => {
				throw error;
			},
		},
		"../../src/script/shared/request.ts": {
			request: {
				get: async (route) => ({ html: modalHtml(route.slice(1)) }),
			},
		},
		"../../src/script/shared/transitions.ts": {
			withTransition: async (callback) => {
				callback();
				return true;
			},
		},
	});

	// Async load disables the trigger while fetching; focus must still return to it on close.
	const helpBtn = document.querySelector("#help-btn");
	helpBtn.focus();
	const helpModal = new Modal({}, helpBtn);
	await helpModal.load("/help");
	assert.equal(helpBtn.disabled, false);
	await helpModal.remove();
	assert.equal(document.activeElement, helpBtn);

	// A modal opened from an item inside [lp-menu] [data-role='menu-items'] returns focus to menu-trigger
	// even after the menu collapses while the modal is open.
	const menuTrigger = document.querySelector("#menu-trigger");
	const menuItems = document.querySelector("[data-role='menu-items']");
	const menuDelete = document.querySelector("#menu-delete");
	menuDelete.focus();
	const deleteModal = new Modal({}, menuDelete);
	await deleteModal.load("/delete");
	menuItems.hidden = true;
	await deleteModal.remove();
	assert.equal(document.activeElement, menuTrigger);
});

test("test_manual_assignment_only_grants_practice_and_payment_requires_unrestricted_page_access", async () => {
	const { exampleAccess } = await import(
		"../../src/script/views/manualExamples.ts"
	);
	for (const [choices, page, practice, payment] of [
		[[], "Hidden", "Hidden", "Hidden"],
		[["restrict"], "Hidden", "Hidden", "Hidden"],
		[["assign"], "Hidden", "Edit", "Hidden"],
		[["assign", "restrict"], "Hidden", "Edit", "Hidden"],
		[["view"], "View", "View", "View"],
		[["view", "restrict"], "View", "View", "Hidden"],
		[["view", "assign"], "View", "Edit", "View"],
		[["view", "assign", "restrict"], "View", "Edit", "Hidden"],
	]) {
		const access = exampleAccess("assignment", new Set(choices));
		assert.deepEqual(
			access.results,
			{ page, practice, payment },
			choices.join(", "),
		);
	}
});

test("test_manual_access_examples_distinguish_restrictions_and_public_listing", async () => {
	const { exampleAccess } = await import(
		"../../src/script/views/manualExamples.ts"
	);
	for (const membership of [
		[],
		["family"],
		["drivers"],
		["family", "drivers"],
	]) {
		assert.deepEqual(
			exampleAccess("restrictions", new Set(membership)).results,
			{ car: "Hidden", bike: "Hidden" },
			`without category view: ${membership.join(", ")}`,
		);
	}
	for (const membership of [
		["vehicles"],
		["vehicles", "family"],
		["vehicles", "drivers"],
	]) {
		assert.deepEqual(
			exampleAccess("restrictions", new Set(membership)).results,
			{ car: "Hidden", bike: "View" },
			membership.join(", "),
		);
	}
	assert.deepEqual(
		exampleAccess("restrictions", new Set(["vehicles", "family", "drivers"]))
			.results,
		{ car: "View", bike: "View" },
	);

	for (const [settings, link, directory] of [
		[[], "Hidden", "Hidden"],
		[["list"], "Hidden", "Hidden"],
		[["publish"], "View", "Hidden"],
		[["publish", "list"], "View", "Listed"],
	]) {
		assert.deepEqual(exampleAccess("publishing", new Set(settings)).results, {
			link,
			directory,
			private: "Hidden",
		});
	}
});

test("test_manual_examples_handle_facets_delivery_privacy_and_plan_states", async (t) => {
	const { initManualExample } = await import(
		"../../src/script/views/manualExamples.ts"
	);

	// Multi-select facets (OR) vs. Filter (AND)
	createBrowser(t, {
		url: "https://lagniappe.test/manual/search",
		html: `
			<div data-manual-example="find">
				<input type="radio" name="find" value="matches" checked>
				<div data-manual-panel="matches" data-match-mode="any">
					<button type="button" data-role="example-facet-reset">All</button>
					<input type="checkbox" value="page">
					<input type="checkbox" value="file">
					<span data-count></span>
					<div data-match="page">Bed 4</div>
					<div data-match="task">Pick</div>
					<div data-match="file">Photo</div>
				</div>
			</div>
		`,
	});
	const findRoot = document.body;
	initManualExample(findRoot);
	assert.equal(findRoot.querySelector("[data-count]").textContent, "3 matches");
	const fileBox = findRoot.querySelector('input[value="file"]');
	const pageBox = findRoot.querySelector('input[value="page"]');
	fileBox.checked = true;
	fileBox.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(findRoot.querySelector("[data-count]").textContent, "1 match");
	pageBox.checked = true;
	pageBox.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(findRoot.querySelector("[data-count]").textContent, "2 matches");
	findRoot.querySelector("[data-role='example-facet-reset']").click();
	assert.equal(findRoot.querySelector("[data-count]").textContent, "3 matches");

	// Plan 4-state check: deletion with auto-run OFF vs. ON
	document.body.innerHTML = `
		<div data-manual-example="plan">
			<input type="radio" name="plan" value="proposal" checked>
			<div data-manual-panel="proposal">
				<span data-plan-badge></span>
				<p data-plan-delete hidden>Delete</p>
				<input type="checkbox" value="automatic">
				<input type="checkbox" value="delete">
				<p data-reason></p>
			</div>
		</div>
	`;
	initManualExample(document.body);
	const autoBox = document.querySelector('input[value="automatic"]');
	const delBox = document.querySelector('input[value="delete"]');
	const planReason = document.querySelector("[data-reason]");
	const planBadge = document.querySelector("[data-plan-badge]");
	assert.equal(planBadge.textContent, "Needs review");
	delBox.checked = true;
	delBox.dispatchEvent(new Event("change", { bubbles: true }));
	assert.match(planReason.textContent, /Automatic execution is off/);
	assert.equal(document.querySelector("[data-plan-delete]").hidden, false);
	autoBox.checked = true;
	autoBox.dispatchEvent(new Event("change", { bubbles: true }));
	assert.match(planReason.textContent, /pauses automatic execution/);
	delBox.checked = false;
	delBox.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(planBadge.textContent, "Auto-run eligible");
	assert.match(planReason.textContent, /run automatically/);

	// Personalization email delivery + active suppression
	document.body.innerHTML = `
		<div data-manual-example="delivery">
			<input type="radio" name="delivery" value="soon" checked>
			<input type="radio" name="delivery" value="digest">
			<input type="checkbox" id="example-active" value="active">
			<span data-delivery-time></span>
			<p data-reason></p>
		</div>
	`;
	initManualExample(document.body);
	assert.equal(
		document.querySelector("[data-delivery-time]").textContent,
		"Friday, 4:05 pm",
	);
	const activeBox = document.querySelector("#example-active");
	activeBox.checked = true;
	activeBox.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(
		document.querySelector("[data-delivery-time]").textContent,
		"Skipped",
	);
	const digestRadio = document.querySelector('input[value="digest"]');
	digestRadio.checked = true;
	digestRadio.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(
		document.querySelector("[data-delivery-time]").textContent,
		"Saturday, 8:00 am",
	);
	assert.match(
		document.querySelector("[data-reason]").textContent,
		/Still included/,
	);

	// Security data boundary toggles
	document.body.innerHTML = `
		<div data-manual-example="privacy">
			<input type="checkbox" value="ocr">
			<div data-boundary="core"><span data-boundary-state></span></div>
			<div data-boundary="ocr"><span data-boundary-state></span></div>
			<p data-reason></p>
		</div>
	`;
	initManualExample(document.body);
	assert.equal(
		document.querySelector('[data-boundary="core"] [data-boundary-state]')
			.textContent,
		"Receives data",
	);
	assert.equal(
		document.querySelector('[data-boundary="ocr"] [data-boundary-state]')
			.textContent,
		"Not used",
	);
	const ocrBox = document.querySelector('input[value="ocr"]');
	ocrBox.checked = true;
	ocrBox.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(
		document.querySelector('[data-boundary="ocr"] [data-boundary-state]')
			.textContent,
		"Receives data",
	);

	// Overview 3-view repair toggle syncs Page, Category open count, and Project
	document.body.innerHTML = `
		<div data-manual-example="repair">
			<input type="radio" name="repair" value="property" checked>
			<input type="radio" name="repair" value="category">
			<input type="radio" name="repair" value="maintenance">
			<div data-manual-panel="property">
				<input type="checkbox" id="p" data-repair-toggle>
			</div>
			<div data-manual-panel="category">
				<span data-cedar-open-count>1 open</span>
			</div>
			<div data-manual-panel="maintenance">
				<input type="checkbox" id="m" data-repair-toggle>
			</div>
		</div>
	`;
	initManualExample(document.body);
	const pageBoxRepair = document.querySelector("#p");
	const projectBoxRepair = document.querySelector("#m");
	const openCount = document.querySelector("[data-cedar-open-count]");
	assert.equal(openCount.textContent, "1 open");
	pageBoxRepair.checked = true;
	pageBoxRepair.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(projectBoxRepair.checked, true);
	assert.equal(openCount.textContent, "0 open");
	projectBoxRepair.checked = false;
	projectBoxRepair.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(pageBoxRepair.checked, false);
	assert.equal(openCount.textContent, "1 open");
});

test("test_help_modal_opens_manual_links_in_new_tab", async (t) => {
	createBrowser(t, {
		html: `<div id="host"></div>`,
	});
	const opened = [];
	window.open = (url, target, features) => {
		opened.push({ url, target, features });
		return null;
	};

	const { HelpModal } = await import("../../src/script/shared/modal.ts");
	const modal = new HelpModal({ elt: document.body });
	const dialog = document.createElement("dialog");
	dialog.id = "modal";
	dialog.innerHTML = `<a href="/manual/ai">User manual</a>`;
	document.body.append(dialog);
	modal._modal = dialog;

	const link = dialog.querySelector("a");
	let prevented = false;
	modal._click({
		button: 0,
		metaKey: false,
		ctrlKey: false,
		shiftKey: false,
		altKey: false,
		target: link,
		preventDefault: () => {
			prevented = true;
		},
		stopPropagation: () => {},
	});

	assert.equal(prevented, true);
	assert.equal(opened.length, 1);
	assert.match(opened[0].url, /\/manual\/ai$/);
	assert.equal(opened[0].target, "_blank");
});
