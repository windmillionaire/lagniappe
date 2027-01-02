import assert from "node:assert/strict";
import test from "node:test";
import { createBrowser } from "../utility/js/environment.mjs";

function historyViewHtml() {
	return `
		<div lp-view
		     data-kind="task_history"
		     data-key="task-1"
		     data-hash="hist1234"
		     data-data-url="/tasks/task-1/history/data"
		     data-can-edit="true"
		     data-task-name="Daily Weigh-in">
			<div>
				<nav data-nav="view">
					<div><span data-role="title">Daily Weigh-in</span></div>
					<div data-role="actions">
						<button type="button"
						        data-role="table-summary-toggle"
						        data-for="task-history-table"
						        data-active="true"
						        aria-pressed="true">Summary</button>
						<button type="button"
						        data-role="history-mobile-controls-toggle"
						        data-active="false"
						        aria-expanded="false"></button>
						<button type="button"
						        data-role="history-columns-toggle"
						        aria-expanded="false">Columns</button>
					</div>
				</nav>
				<div id="mobile-controls" data-role="history-mobile-controls" data-visible="false" data-kind="task">
					<div data-role="mobile-controls-header"></div>
				</div>
			</div>
			<div data-role="history-columns-popover" popover="auto" data-visible="false">
				<button type="button" data-role="history-columns-reset">Reset</button>
				<div data-role="columns-list"></div>
			</div>
			<section data-role="history-charts-host" data-visible="false" hidden></section>
			<section data-role="history-toolbar">
				<button type="button" data-role="history-period" data-period="30d" data-active="false" aria-pressed="false">30d</button>
				<button type="button" data-role="history-period" data-period="90d" data-active="false" aria-pressed="false">90d</button>
				<button type="button" data-role="history-period" data-period="1y" data-active="false" aria-pressed="false">1y</button>
				<button type="button" data-role="history-period" data-period="all" data-active="true" aria-pressed="true">All</button>
				<div data-role="history-date-from-wrap"><input type="date" data-role="history-date-from"></div>
				<div data-role="history-date-to-wrap"><input type="date" data-role="history-date-to"></div>
				<button type="button" data-role="history-dates-clear" hidden>Clear</button>
				<input type="search" data-role="history-search">
				<span data-role="history-window-summary"></span>
				<span data-role="history-generations-note" hidden></span>
				<span data-role="history-truncation-note" hidden></span>
			</section>
			<div data-role="table-scroll" data-overflow-x="false">
				<table id="task-history-table" data-card-table="true" data-kind="task" data-aggregatable="true" data-visible="true">
					<thead>
						<tr data-role="column-header"></tr>
						<tr data-widget="TableSorting" data-visible="false"></tr>
					</thead>
					<tbody data-role="history-tbody"></tbody>
				</table>
			</div>
			<div data-role="history-pager-bar" hidden>
				<span data-role="history-page-range"></span>
				<span data-role="history-summary-scope-note" hidden></span>
				<select data-role="history-page-size">
					<option value="50" selected>50</option>
					<option value="100">100</option>
				</select>
				<button type="button" data-role="history-prev-page" disabled>Previous</button>
				<span data-role="history-page-indicator">1 / 1</span>
				<button type="button" data-role="history-next-page" disabled>Next</button>
			</div>
		</div>
	`;
}

function buildPayload(rowCount = 60) {
	const rows = [];
	const baseDate = Date.UTC(2026, 11, 18); // 2026-12-18
	for (let i = 0; i < rowCount; i += 1) {
		const dt = new Date(baseDate - i * 86_400_000);
		const iso = dt.toISOString().slice(0, 10);
		rows.push({
			key: i === 0 ? "task-1" : `hist-${i}`,
			current: i === 0,
			can_inspect: true,
			has_form: true,
			generation: i < 20 ? 2 : 1,
			completed_on: Math.floor(dt.getTime() / 1000),
			completed_date: iso,
			completed_display: iso,
			completed_by: "Owner",
			name: "Daily Weigh-in",
			description: i === 0 ? "Today note" : "",
			files: i === 0 ? 1 : 0,
			values: {
				f_weight: 170 + i, // 170..229
				f_ran: i % 2 === 0,
				f_mood: i % 3 === 0 ? "Great" : "Good",
			},
		});
	}

	return {
		task: {
			key: "task-1",
			hash: "hist1234",
			name: "Daily Weigh-in",
			completed: true,
		},
		total: rowCount,
		loaded: rowCount,
		truncated: false,
		limit: 2000,
		has_current: true,
		timezone: "UTC",
		columns: [
			{
				id: "completed_on",
				field_id: "completed_on",
				title: "Completed",
				ordering: "date",
				kind: "builtin",
				field_type: "date",
				selected: true,
				generations: [],
				form_key: null,
			},
			{
				id: "f_weight",
				field_id: "f_weight",
				title: "Weight",
				ordering: "numeric",
				kind: "form",
				field_type: "number",
				selected: true,
				generations: [1, 2],
				form_key: "form-1",
			},
			{
				id: "f_ran",
				field_id: "f_ran",
				title: "Ran",
				ordering: "boolean",
				kind: "form",
				field_type: "checkbox",
				selected: true,
				generations: [1, 2],
				form_key: "form-1",
			},
			{
				id: "f_mood",
				field_id: "f_mood",
				title: "Mood",
				ordering: "categorical",
				kind: "form",
				field_type: "select",
				selected: true,
				generations: [1, 2],
				form_key: "form-1",
			},
			{
				id: "completed_by",
				field_id: "completed_by",
				title: "Completed By",
				ordering: "categorical",
				kind: "builtin",
				field_type: "user",
				selected: false,
				generations: [],
				form_key: null,
			},
		],
		generations: [
			{ form_key: "form-1", form_name: "Daily Log", generation: 2, count: 20 },
			{ form_key: "form-1", form_name: "Daily Log", generation: 1, count: 40 },
		],
		rows,
		etag: "abcdef1234567890abcdef12",
	};
}

test("test_task_history_view_windowed_paging_full_window_aggregation_and_filters", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/tasks/task-1/history/view",
		html: historyViewHtml(),
	});

	// Simulate real Chromium native <dialog> showModal + async close event
	const DialogProto = HTMLDialogElement.prototype;
	const originalShowModal = DialogProto.showModal;
	const originalClose = DialogProto.close;
	DialogProto.showModal = function showModal() {
		this.setAttribute("open", "");
	};
	DialogProto.close = function close() {
		this.removeAttribute("open");
		queueMicrotask(() => {
			this.dispatchEvent(new Event("close"));
		});
	};
	t.after(() => {
		DialogProto.showModal = originalShowModal;
		DialogProto.close = originalClose;
	});

	const payload = buildPayload(60);
	const { request } = await import("../../src/script/shared/request.ts");
	const originalGet = request.get;
	request.get = async (route) => {
		if (route === "/tasks/task-1/history/data") {
			return payload;
		}
		return {
			schema: [],
			submission: {},
			html_fields: {},
		};
	};
	t.after(() => {
		request.get = originalGet;
	});

	const { default: TaskHistoryView } = await import(
		"../../src/script/views/taskHistory.ts"
	);
	const root = document.querySelector("[lp-view]");
	const view = new TaskHistoryView(root);
	await view.init();

	try {
		// Custom DatePicker wrappers mounted on both From & To inputs
		assert.equal(
			document.querySelectorAll("[data-role='date-picker-trigger']").length,
			2,
			"Both custom date inputs should be wrapped with Lagniappe DatePicker triggers",
		);

		// Renders first 50 windowed DOM rows out of 60 total
		const bodyRows = document.querySelectorAll(
			"#task-history-table > tbody > tr[lp-entity]",
		);
		assert.equal(bodyRows.length, 50);
		const currentBadge = bodyRows[0].querySelector(
			"[data-role='history-current-badge']",
		);
		assert.ok(currentBadge, "Current completion must render Current badge");
		assert.ok(
			currentBadge.className.includes("rounded-md"),
			"Current badge should use standard rounded-md badge styling",
		);

		// Boolean cells use standard check/x icon markup (not pill text)
		const ranCell = bodyRows[0].querySelector("td[data-column='f_ran']");
		assert.equal(ranCell?.dataset.compact, "true");
		assert.ok(
			ranCell?.querySelector(".text-success [data-icon='check']"),
			"Boolean true cell should render standard text-success check icon",
		);

		assert.equal(
			document.querySelector("[data-role='history-generations-note']")
				?.textContent,
			"Unified across 2 form versions",
		);
		assert.equal(
			document.querySelector("[data-role='history-page-range']")?.textContent,
			"Showing 1–50 of 60",
		);

		// Summary footer is ON by default and aggregates ALL 60 rows (not just 50 DOM rows!)
		const tfoot = document.querySelector(
			"tfoot[data-role='table-aggregation']",
		);
		assert.ok(tfoot);
		assert.equal(tfoot.dataset.visible, "true");

		// Single click on Summary toggle turns it OFF cleanly (regression for double-binding bug)
		const desktopSummaryBtn = document.querySelector(
			"nav[data-nav='view'] button[data-role='table-summary-toggle']",
		);
		desktopSummaryBtn.click();
		assert.equal(tfoot.dataset.visible, "false");
		assert.equal(desktopSummaryBtn.dataset.active, "false");
		desktopSummaryBtn.click();
		assert.equal(tfoot.dataset.visible, "true");
		assert.equal(desktopSummaryBtn.dataset.active, "true");

		// Single click on Columns button opens popover cleanly
		const columnsBtn = document.querySelector(
			"button[data-role='history-columns-toggle']",
		);
		const columnsPopover = document.querySelector(
			"[data-role='history-columns-popover']",
		);
		columnsBtn.click();
		assert.equal(columnsPopover.dataset.visible, "true");

		// Single click on Mobile Controls button toggles mobile drawer cleanly
		const mobileToggle = document.querySelector(
			"button[data-role='history-mobile-controls-toggle']",
		);
		const mobileDrawer = document.querySelector(
			"[data-role='history-mobile-controls']",
		);
		mobileToggle.click();
		assert.equal(mobileDrawer.dataset.visible, "true");
		mobileToggle.click();
		assert.equal(mobileDrawer.dataset.visible, "false");

		view._tableAggregation.setOperation("f_weight", "average");
		// Average of 170..229 (60 values) = (170 + 229) / 2 = 199.5
		assert.equal(
			view._tableAggregation.getResult("f_weight")?.formatted,
			"199.5",
		);

		view._tableAggregation.setOperation("f_ran", "percent_checked");
		assert.equal(view._tableAggregation.getResult("f_ran")?.formatted, "50%");

		// Standard TableSorting UX: open Weight sort bar -> High -> Low -> close via × button (sort stays active) -> click active header icon to clear
		const weightHeader = document.querySelector(
			"#task-history-table > thead th[data-column='f_weight']",
		);
		const weightFilterBtn = weightHeader.querySelector(
			"button[data-toggle='filter']",
		);
		weightFilterBtn.click();
		await new Promise((resolve) => setTimeout(resolve, 0));
		const sortRow = document.querySelector(
			"#task-history-table > thead > tr[data-widget='TableSorting']",
		);
		assert.equal(sortRow.dataset.visible, "true");
		const closeBarBtn = sortRow.querySelector(
			"button[data-role='sort-bar-close']",
		);
		assert.ok(
			closeBarBtn,
			"Desktop sort bar should render a right-aligned close button",
		);
		const descRadio = sortRow.querySelector(
			"input[type='radio'][value='desc']",
		);
		assert.ok(descRadio, "Numeric sort bar should render High -> Low radio");
		descRadio.checked = true;
		descRadio.dispatchEvent(new Event("change", { bubbles: true }));
		assert.equal(weightHeader.dataset.sorting, "true");
		assert.equal(
			document
				.querySelector(
					"#task-history-table > tbody > tr[lp-entity] td[data-column='f_weight']",
				)
				?.textContent?.trim(),
			"229",
		);
		// Clicking the × button closes the drawer while keeping the active sort applied
		closeBarBtn.click();
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(sortRow.dataset.visible, "false");
		assert.equal(weightHeader.dataset.sorting, "true");
		assert.equal(
			document
				.querySelector(
					"#task-history-table > tbody > tr[lp-entity] td[data-column='f_weight']",
				)
				?.textContent?.trim(),
			"229",
		);
		// Clicking active header icon immediately clears the sort!
		weightFilterBtn.click();
		assert.equal(weightHeader.dataset.sorting, "false");
		assert.equal(sortRow.dataset.visible, "false");
		assert.equal(
			document
				.querySelector(
					"#task-history-table > tbody > tr[lp-entity] td[data-column='f_weight']",
				)
				?.textContent?.trim(),
			"170",
		);

		// Standard categorical filter via Mood column checkboxes updates Summary across all rows & closes via Escape
		const moodHeader = document.querySelector(
			"#task-history-table > thead th[data-column='f_mood']",
		);
		const moodFilterBtn = moodHeader.querySelector(
			"button[data-toggle='filter']",
		);
		moodFilterBtn.click();
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.ok(
			sortRow.querySelector("button[data-role='sort-bar-close']"),
			"Categorical sort bar should also render a close button",
		);
		const greatCheckbox = sortRow.querySelector(
			"input[type='checkbox'][name='Great']",
		);
		assert.ok(greatCheckbox, "Categorical column should render checkboxes");
		greatCheckbox.checked = true;
		greatCheckbox.dispatchEvent(new Event("change", { bubbles: true }));
		assert.equal(moodHeader.dataset.sorting, "true");
		assert.equal(view.getActiveWindowState().rows.length, 20);
		// Pressing Escape closes the open sort drawer while keeping the filter active
		document.dispatchEvent(
			new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
		);
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(sortRow.dataset.visible, "false");
		assert.equal(view.getActiveWindowState().rows.length, 20);
		// Clear categorical filter by clicking active icon
		moodFilterBtn.click();
		assert.equal(moodHeader.dataset.sorting, "false");
		assert.equal(view.getActiveWindowState().rows.length, 60);

		// Switching to 30d preset slices to 31 rows (today + 30 days back) and recalculates summary live!
		const btn30d = document.querySelector("button[data-period='30d']");
		btn30d.click();
		assert.equal(view.getActiveWindowState().rows.length, 31);
		// Average of 170..200 (31 values) = 185
		assert.equal(
			view._tableAggregation.getResult("f_weight")?.formatted,
			"185",
		);

		// Quick search is debounced and narrows to "Great" rows (indices 0, 3, 6, ..., 30 -> 11 rows)
		const search = document.querySelector("input[data-role='history-search']");
		search.value = "Great";
		search.dispatchEvent(new Event("input", { bubbles: true }));
		assert.equal(
			view.getActiveWindowState().rows.length,
			31,
			"search input should be debounced rather than filtering synchronously",
		);
		await new Promise((resolve) => setTimeout(resolve, 160));
		assert.equal(view.getActiveWindowState().rows.length, 11);
		assert.equal(
			view._tableAggregation.getResult("f_weight")?.formatted,
			"185",
		);

		// Clearing search & switching back to All cancels any pending debounce and restores 60 rows; Next page shows 51-60
		search.value = "";
		search.dispatchEvent(new Event("input", { bubbles: true }));
		document.querySelector("button[data-period='all']").click();
		assert.equal(view._searchDebounceTimer, null);
		assert.equal(view.getActiveWindowState().rows.length, 60);
		document.querySelector("button[data-role='history-next-page']").click();
		assert.equal(
			document.querySelectorAll("#task-history-table > tbody > tr[lp-entity]")
				.length,
			10,
		);
		assert.equal(
			document.querySelector("[data-role='history-page-range']")?.textContent,
			"Showing 51–60 of 60",
		);

		// Toggle full-width button inside trailing header cell (single click ON, single click OFF)
		const expandBtn = document.querySelector(
			"#task-history-table > thead th[data-column='selector'] button[data-role='table-expand']",
		);
		assert.ok(expandBtn, "Expand button should live in trailing selector th");
		expandBtn.click();
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(root.dataset.fullWidth, "true");
		expandBtn.click();
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(root.dataset.fullWidth, "false");

		// Row click opens completion details dialog and keeps it open (regression for double-click modal close)
		const firstRow = document.querySelector(
			"#task-history-table > tbody > tr[data-entry-key]",
		);
		firstRow.click();
		await new Promise((resolve) => setTimeout(resolve, 20));
		const dialog = document.querySelector(
			"dialog[data-role='history-completion-modal']",
		);
		assert.ok(dialog, "Row click must open completion details modal");
		assert.ok(dialog.hasAttribute("open"), "Modal must stay open after click");
		dialog.querySelector("button[lp-control='close']").click();
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(
			document.querySelector("dialog[data-role='history-completion-modal']"),
			null,
		);
		// Back-to-top floating button is mounted and cleans up on destroy
		assert.ok(
			document.querySelector(
				"button[data-role='back-to-top'][data-for='task-history-table']",
			),
			"Expanded Task History should mount the shared back-to-top button",
		);
	} finally {
		view.destroy();
	}
	assert.equal(
		document.querySelector(
			"button[data-role='back-to-top'][data-for='task-history-table']",
		),
		null,
		"Back-to-top button should be removed on destroy",
	);
});

test("test_task_history_search_coalesces_keystrokes_caches_rows_and_clears_timer_on_destroy", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/tasks/task-1/history/view",
		html: historyViewHtml(),
	});

	const payload = buildPayload(30);
	const { request } = await import("../../src/script/shared/request.ts");
	const originalGet = request.get;
	request.get = async (route) => {
		if (route === "/tasks/task-1/history/data") return payload;
		return { schema: [], submission: {}, html_fields: {} };
	};
	t.after(() => {
		request.get = originalGet;
	});

	const { default: TaskHistoryView } = await import(
		"../../src/script/views/taskHistory.ts"
	);
	const root = document.querySelector("[lp-view]");
	const view = new TaskHistoryView(root);
	await view.init();

	let renders = 0;
	const originalApply = view._applyFiltersAndRender.bind(view);
	view._applyFiltersAndRender = () => {
		renders += 1;
		return originalApply();
	};

	const cached = view._searchIndex.get(payload.rows[0]);
	assert.ok(cached?.includes("great"));
	assert.ok(cached?.includes("current"));
	assert.ok(!cached?.includes("ownergreat"), "fields should stay separated");

	const search = document.querySelector("input[data-role='history-search']");
	search.value = "g";
	search.dispatchEvent(new Event("input", { bubbles: true }));
	search.value = "gr";
	search.dispatchEvent(new Event("input", { bubbles: true }));
	search.value = "great";
	search.dispatchEvent(new Event("input", { bubbles: true }));

	assert.equal(renders, 0, "rapid keystrokes should coalesce before debounce");
	await new Promise((resolve) => setTimeout(resolve, 160));
	assert.equal(renders, 1, "coalesced keystrokes should render exactly once");
	assert.equal(view.getActiveWindowState().rows.length, 10);

	// Reloading search index invalidates stale cached entries on updated rows
	payload.rows[0].description = "Updated keyword";
	view._indexSearchStrings();
	assert.ok(
		view._searchIndex.get(payload.rows[0])?.includes("updated keyword"),
	);

	// destroy() clears any pending debounce timer so no post-destroy render runs
	search.value = "good";
	search.dispatchEvent(new Event("input", { bubbles: true }));
	assert.notEqual(view._searchDebounceTimer, null);
	view.destroy();
	assert.equal(view._searchDebounceTimer, null);
	await new Promise((resolve) => setTimeout(resolve, 160));
	assert.equal(renders, 1, "destroyed view must not run debounced render");
});
