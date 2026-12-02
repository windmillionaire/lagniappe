import assert from "node:assert/strict";
import { test } from "node:test";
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
			 data-hash="${hash}"
			 data-kind="report"
			 data-pending="false"
			 data-status="${retry ? "failed" : "ready"}"
			 ${defaultTab ? `data-default-tab="${defaultTab}"` : ""}>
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

		await view._showDeferredReportStatus("running", "Saving report changes...");

		const banners = document.querySelector("[data-role='report-banners']");
		const status = banners.querySelector("[data-role='report-status']");
		assert.ok(status, "status banner should be inserted inside report-banners");
		assert.equal(banners.firstElementChild, status);
		assert.equal(root.dataset.pending, "true");
		assert.equal(root.dataset.status, "running");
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
