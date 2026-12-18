import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

function reportMarkup({
	hash = "report-hash-1",
	defaultTab = "plan",
	tabs = ["plan"],
	withStatus = false,
	withForms = true,
	retry = false,
} = {}) {
	const tabButtons = (nav) =>
		tabs.length > 1
			? `<nav data-nav="${nav}" data-persistent="true" data-standalone="true">
					${tabs
						.map(
							(id) =>
								`<button type="button" lp-show="${id}:active" aria-label="${id}">${id}</button>`,
						)
						.join("")}
				</nav>`
			: `<nav data-nav="${nav}" data-persistent="true" data-standalone="true" hidden></nav>`;

	const tabPanels = tabs
		.map(
			(id) => `
			<div id="${id}"
				 lp-component
				 data-title="${id[0].toUpperCase()}${id.slice(1)}"
				 data-tab="true"
				 data-visible="${id === defaultTab ? "true" : "false"}"
				 data-kind="report"
				 data-parent-nav="tabs">
				<div>
					${
						id === "plan" && withForms && !retry
							? `<form data-role="revise-report-form" action="/tools/reports/k/revise"><textarea name="feedback"></textarea><button type="submit">Revise Plan</button></form>
							   <form data-role="run-report-form" action="/tools/reports/k/run"><button type="submit"></button></form>`
							: ""
					}
					${
						id === "result" && withForms && retry
							? `<form data-role="retry-report-form" action="/tools/reports/k/run"><button type="submit">Retry Proposal</button></form>
							   <form data-role="revise-report-form" action="/tools/reports/k/revise"><textarea name="feedback"></textarea><button type="submit">Create corrective plan</button></form>`
							: ""
					}
				</div>
			</div>`,
		)
		.join("");

	const tabsSection = tabs.length
		? `
			<div lp-nav data-visible="false" data-nav="mobile">
				<div data-role="header"><span data-role="title">${defaultTab}</span></div>
				${
					tabs.length > 1
						? `<div data-flipped="false"><button type="button" data-role="flipper"></button>${tabButtons("mobile")}</div>`
						: tabButtons("mobile")
				}
			</div>
			<div id="layout" data-visible="false">
				<div id="tabs" lp-component data-visible="false">
					<div lp-nav data-nav="tabs">
						<div data-role="header"><span data-role="title">${defaultTab}</span></div>
						${tabButtons("tabs")}
					</div>
					${tabPanels}
				</div>
			</div>`
		: "";

	return `
		<div lp-view
			 lp-entity
			 data-key="report-key-1"
			 data-fingerprint="fp-1"
			 data-hash="${hash}"
			 data-kind="report"
			 data-pending="false"
			 data-status="${retry ? "failed" : "ready"}"
			 data-can-rename="true"
			 data-rename-route="/tools/reports/report-key-1/rename"
			 ${defaultTab ? `data-default-tab="${defaultTab}"` : ""}>
			<div>
				<nav data-nav="view">
					<div>
						<span data-menu-anchor>
							<span data-role="title">Test Plan</span>
							<span lp-menu="title">
								<button type="button" data-role="menu-trigger" aria-label="Plan actions"></button>
								<span data-role="menu-items" hidden>
									<button type="button" data-menu-item data-report-action="rename">Rename</button>
									<button type="button" data-menu-item lp-control="delete" lp-delete data-return-url="/">Delete</button>
								</span>
							</span>
						</span>
					</div>
				</nav>
			</div>
			<div data-role="report-banners">${
				withStatus
					? `<div data-role="report-status"><h2>Status</h2><p data-role="report-status-note"><span>Previous failure</span></p></div>`
					: ""
			}</div>
			${tabsSection}
		</div>`;
}

function installMatchMedia(isReduced = () => false, isMobile = () => false) {
	window.matchMedia = (query) => ({
		matches: query.includes("prefers-reduced-motion")
			? isReduced()
			: query.includes("max-width")
				? isMobile()
				: false,
		media: query,
		addEventListener() {},
		removeEventListener() {},
	});
}

test("test_report_defaults_to_result_tab_even_when_plan_was_previously_saved", async (t) => {
	createBrowser(t, {
		url: "https://example.test/tools/reports/report-key-1",
		html: reportMarkup({
			hash: "rep-exec",
			defaultTab: "result",
			tabs: ["plan", "result"],
			withForms: false,
		}),
	});
	installMatchMedia();
	// Simulate pre-execution visit having persisted "plan" under both legacy and plan-stage keys.
	localStorage.setItem("rep-exec-active", "plan");
	localStorage.setItem("rep-exec-plan-active", "plan");

	const { default: Report } = await import("../../src/script/views/report.ts");
	const root = document.querySelector("[lp-view]");
	const view = new Report(root);
	try {
		await view.init();

		assert.equal(document.querySelector("#result").dataset.visible, "true");
		assert.equal(document.querySelector("#plan").dataset.visible, "false");
		assert.equal(
			document.querySelector("[data-nav='tabs'] [data-role='title']")
				.textContent,
			"Result",
		);
		assert.equal(
			document.querySelector(
				"[data-nav='tabs'] button[lp-show='result:active']",
			).dataset.selected,
			"true",
		);
	} finally {
		view.destroy();
	}
});

test("test_report_honors_tab_and_schema_page_query_parameters", async (t) => {
	createBrowser(t, {
		url: "https://example.test/tools/reports/report-key-1?schema_page=2",
		html: reportMarkup({
			hash: "rep-schema",
			defaultTab: "result",
			tabs: ["plan", "result"],
			withForms: false,
		}),
	});
	installMatchMedia();

	const { default: Report } = await import("../../src/script/views/report.ts");
	const root = document.querySelector("[lp-view]");
	const view = new Report(root);
	try {
		await view.init();

		assert.equal(document.querySelector("#plan").dataset.visible, "true");
		assert.equal(document.querySelector("#result").dataset.visible, "false");
	} finally {
		view.destroy();
	}
});

test("test_report_without_tabs_initializes_cleanly", async (t) => {
	createBrowser(t, {
		url: "https://example.test/tools/reports/report-key-1",
		html: reportMarkup({
			hash: "rep-pending",
			defaultTab: "",
			tabs: [],
			withStatus: true,
			withForms: false,
		}),
	});
	installMatchMedia();

	const { default: Report } = await import("../../src/script/views/report.ts");
	const root = document.querySelector("[lp-view]");
	const view = new Report(root);
	try {
		await view.init();

		assert.ok(document.querySelector("[data-role='report-status']"));
	} finally {
		view.destroy();
	}
});

test("test_show_deferred_status_inserts_banner_above_tabs_hides_forms_and_respects_reduced_motion", async (t) => {
	createBrowser(t, {
		url: "https://example.test/tools/reports/report-key-1",
		html: reportMarkup({
			hash: "rep-run",
			defaultTab: "plan",
			tabs: ["plan"],
			withStatus: false,
			withForms: true,
		}),
	});

	let reduced = false;
	installMatchMedia(() => reduced);

	const scrollCalls = [];
	const origCreateElement = document.createElement.bind(document);
	document.createElement = (...args) => {
		const el = origCreateElement(...args);
		el.scrollIntoView = (options) => {
			scrollCalls.push({ role: el.dataset.role, options });
		};
		return el;
	};

	const { default: Report } = await import("../../src/script/views/report.ts");
	const root = document.querySelector("[lp-view]");
	const view = new Report(root);
	try {
		await view.init();
		assert.equal(
			document.querySelectorAll("[data-role='form-footer']").length,
			0,
			"compact report forms should not mount sticky white form footers",
		);

		await view._showDeferredReportStatus("running", "Saving report changes...");

		const banners = document.querySelector("[data-role='report-banners']");
		const status = banners.querySelector("[data-role='report-status']");
		assert.ok(status, "status banner should be inserted inside report-banners");
		assert.equal(banners.firstElementChild, status);
		assert.equal(root.dataset.pending, "true");
		assert.equal(root.dataset.status, "running");
		assert.equal(root.dataset.canRename, "false");
		assert.equal(
			document.querySelector("[data-report-action='rename']").dataset.visible,
			"false",
		);
		assert.match(
			status.querySelector("[data-role='report-status-note']").textContent,
			/Saving report changes\.\.\./,
		);
		assert.equal(
			status.querySelector("[data-role='deferred-phase']").textContent,
			"Waiting to start",
		);
		assert.equal(
			document.querySelector("[data-role='run-report-form']").hidden,
			true,
		);
		assert.equal(
			document.querySelector("[data-role='revise-report-form']").hidden,
			true,
		);
		assert.deepEqual(scrollCalls, [
			{
				role: "report-status",
				options: { behavior: "smooth", block: "start" },
			},
		]);

		// Calling again with prefers-reduced-motion: reduce uses instant scroll and reuses banner.
		reduced = true;
		await view._showDeferredReportStatus("revising", "Revising report...");
		assert.equal(
			document.querySelectorAll("[data-role='report-status']").length,
			1,
		);
		assert.deepEqual(scrollCalls[1], {
			role: "report-status",
			options: { behavior: "auto", block: "start" },
		});
	} finally {
		view.destroy();
	}
});

test("test_report_inline_rename_posts_and_updates_title_and_handles_escape", async (t) => {
	createBrowser(t, {
		url: "https://example.test/tools/reports/report-key-1",
		html: reportMarkup({
			hash: "rep-rename",
			defaultTab: "plan",
			tabs: ["plan"],
			withForms: false,
		}),
	});
	installMatchMedia();

	const requests = [];
	globalThis.fetch = async (url, options = {}) => {
		requests.push({ url: String(url), options });
		return new Response(
			JSON.stringify({ name: "Renamed Plan", fingerprint: "fp-2" }),
			{
				status: 200,
				headers: { "content-type": "application/json" },
			},
		);
	};

	const { default: Report } = await import("../../src/script/views/report.ts");
	const root = document.querySelector("[lp-view]");
	const view = new Report(root);
	try {
		await view.init();

		const renameButton = root.querySelector("[data-report-action='rename']");
		const titleSpan = root.querySelector(
			"[data-nav='view'] [data-role='title']",
		);
		const menuWrap = root.querySelector("[lp-menu='title']");

		// Escape cancels without sending a request.
		renameButton.click();
		const escapeForm = root.querySelector("[data-role='rename-form']");
		assert.ok(escapeForm);
		assert.equal(titleSpan.hidden, true);
		assert.equal(menuWrap.hidden, true);
		const escapeInput = escapeForm.querySelector("input[name='name']");
		escapeInput.value = "Canceled Name";
		escapeInput.dispatchEvent(
			new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
		);
		assert.equal(root.querySelector("[data-role='rename-form']"), null);
		assert.equal(titleSpan.hidden, false);
		assert.equal(menuWrap.hidden, false);
		assert.equal(titleSpan.textContent, "Test Plan");
		assert.equal(requests.length, 0);

		// Submitting posts trimmed name and updates title, document.title, and fingerprint.
		renameButton.click();
		const form = root.querySelector("[data-role='rename-form']");
		const input = form.querySelector("input[name='name']");
		input.value = "  Renamed   Plan  ";
		form.dispatchEvent(
			new window.Event("submit", { bubbles: true, cancelable: true }),
		);
		await new Promise((resolve) => setTimeout(resolve, 0));

		assert.equal(requests.length, 1);
		assert.equal(requests[0].url, "/tools/reports/report-key-1/rename");
		assert.equal(requests[0].options.method, "POST");
		assert.deepEqual(JSON.parse(requests[0].options.body), {
			name: "Renamed Plan",
		});
		assert.equal(titleSpan.textContent, "Renamed Plan");
		assert.equal(document.title, "Renamed Plan");
		assert.equal(root.dataset.fingerprint, "fp-2");
		assert.equal(titleSpan.hidden, false);
		assert.equal(menuWrap.hidden, false);
	} finally {
		view.destroy();
	}
});

test("test_open_ask_ai_modal_submits_scope_calls_onSubmitted_and_allows_clearing_scope", async (t) => {
	createBrowser(t, {
		formData: "native",
		html: `<div id="app"></div>`,
	});
	if (!HTMLDialogElement.prototype.showModal) {
		HTMLDialogElement.prototype.showModal = function showModal() {
			this.open = true;
		};
		HTMLDialogElement.prototype.close = function close() {
			this.open = false;
			this.dispatchEvent(new Event("close"));
		};
	}

	const calls = [];
	const submittedUrls = [];
	const { openAskAiModal } = await esmock.strict(
		"../../src/script/shared/askAiModal.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					post: async (route, body) => {
						calls.push({ route, entries: Object.fromEntries(body.entries()) });
						return { ok: true, report_url: "/tools/reports/rep-99" };
					},
				},
			},
		},
	);

	// 1. Submit with scope intact -> closes modal, calls onSubmitted, stays in place.
	const modal1 = openAskAiModal({
		route: "/tools/ai",
		scopeKey: "page-key-42",
		scopeKind: "page",
		scopeName: "Pump Station",
		canCreate: true,
		canAuto: true,
		autoDefault: true,
		onSubmitted: (url) => submittedUrls.push(url),
	});
	assert.ok(modal1.textContent.includes("Ask AI / Create Plan"));
	const pill1 = modal1.querySelector("[data-role='ask-ai-scope-pill']");
	assert.ok(pill1?.classList.contains("lp-filter-chip"));
	assert.ok(pill1?.textContent.includes("Page: Pump Station"));
	const textarea1 = modal1.querySelector("[data-role='ask-ai-instructions']");
	textarea1.value = "Summarize open work";
	modal1
		.querySelector("form")
		.dispatchEvent(new Event("submit", { cancelable: true }));
	await new Promise((resolve) => setTimeout(resolve, 10));
	assert.equal(calls.length, 1);
	assert.equal(calls[0].route, "/tools/ai");
	assert.equal(calls[0].entries.scope_key, "page-key-42");
	assert.equal(calls[0].entries.response_mode, "json");
	assert.equal(calls[0].entries.auto_execute, "true");
	assert.deepEqual(submittedUrls, ["/tools/reports/rep-99"]);
	assert.equal(modal1.isConnected, false);

	// 2. Clear scope pill before submitting -> omits scope_key.
	const modal2 = openAskAiModal({
		route: "/tools/ai",
		scopeKey: "page-key-42",
		scopeKind: "page",
		scopeName: "Pump Station",
		canCreate: false,
		canAuto: false,
		autoDefault: false,
		onSubmitted: (url) => submittedUrls.push(url),
	});
	modal2.querySelector("[data-role='ask-ai-clear-scope']").click();
	assert.equal(modal2.querySelector("[data-role='ask-ai-scope-pill']"), null);
	modal2.querySelector("[data-role='ask-ai-instructions']").value =
		"Global question";
	modal2
		.querySelector("form")
		.dispatchEvent(new Event("submit", { cancelable: true }));
	await new Promise((resolve) => setTimeout(resolve, 10));
	assert.equal(calls.length, 2);
	assert.equal("scope_key" in calls[1].entries, false);
	assert.equal(submittedUrls.length, 2);
});
