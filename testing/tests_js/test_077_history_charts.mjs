import assert from "node:assert/strict";
import test from "node:test";
import { createBrowser } from "../utility/js/environment.mjs";

const DAY_MS = 86_400_000;

function makeRow(index, isoDate, values, extra = {}) {
	const ms = Date.parse(`${isoDate}T12:00:00Z`);
	return {
		key: extra.key ?? `hist-${index}`,
		current: Boolean(extra.current),
		can_inspect: true,
		has_form: true,
		generation: extra.generation ?? 1,
		completed_on: Math.floor(ms / 1000),
		completed_date: isoDate,
		completed_display: isoDate,
		completed_by: "Owner",
		name: "Morning Health Check-in",
		description: extra.description ?? "",
		files: extra.files ?? 0,
		values,
	};
}

function historyViewHtml() {
	return `
		<div lp-view
		     data-kind="task_history"
		     data-key="task-1"
		     data-hash="charts12"
		     data-data-url="/tasks/task-1/history/data"
		     data-can-edit="true"
		     data-task-name="Morning Health Check-in">
			<div>
				<nav data-nav="view">
					<div><span data-role="title">Morning Health Check-in</span></div>
					<div data-role="actions">
						<button type="button"
						        data-role="history-charts-toggle"
						        data-active="false"
						        aria-pressed="false">Charts</button>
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
			<section data-role="history-charts-host" data-visible="false" hidden></section>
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

function buildHealthPayload() {
	const rows = [];
	const endMs = Date.UTC(2026, 11, 18); // 2026-12-18
	for (let i = 0; i < 45; i++) {
		const dt = new Date(endMs - i * 3 * DAY_MS);
		const iso = dt.toISOString().slice(0, 10);
		// Weight decreases from ~186 to ~172 as dates approach Dec 18 (i=0)
		const weight = Number((172 + i * 0.3).toFixed(1));
		// Latest 5 entries (i = 0..4) are workouts -> current streak = 5
		const workout = i < 5 ? true : i % 3 !== 0;
		const energy = i % 5 === 0 ? "High" : i % 3 === 0 ? "Low" : "Steady";
		const wakeMin = 390 + (i % 6) * 10; // 06:30 .. 07:20
		const wake = `${String(Math.floor(wakeMin / 60)).padStart(2, "0")}:${String(wakeMin % 60).padStart(2, "0")}`;
		rows.push(
			makeRow(
				i,
				iso,
				{
					f_weight: weight,
					f_workout: workout,
					f_energy: energy,
					f_wake: wake,
				},
				{
					key: i === 0 ? "task-1" : `hist-${i}`,
					current: i === 0,
					description: i === 0 ? "Latest weigh-in" : "",
				},
			),
		);
	}

	return {
		task: {
			key: "task-1",
			hash: "charts12",
			name: "Morning Health Check-in",
			completed: true,
		},
		total: rows.length,
		loaded: rows.length,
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
				title: "Weight (lbs)",
				ordering: "numeric",
				kind: "form",
				field_type: "number",
				selected: true,
				generations: [1],
				form_key: "form-1",
			},
			{
				id: "f_workout",
				field_id: "f_workout",
				title: "Workout",
				ordering: "boolean",
				kind: "form",
				field_type: "checkbox",
				selected: true,
				generations: [1],
				form_key: "form-1",
			},
			{
				id: "f_energy",
				field_id: "f_energy",
				title: "Energy",
				ordering: "categorical",
				kind: "form",
				field_type: "select",
				selected: true,
				generations: [1],
				form_key: "form-1",
			},
			{
				id: "f_wake",
				field_id: "f_wake",
				title: "Wake Time",
				ordering: "time",
				kind: "form",
				field_type: "time",
				selected: true,
				generations: [1],
				form_key: "form-1",
			},
		],
		generations: [
			{
				form_key: "form-1",
				form_name: "Daily Health Log",
				generation: 1,
				count: rows.length,
			},
		],
		rows,
		etag: "etag-charts-1",
	};
}

test("test_chart_math_trendline_moving_average_rollups_and_lttb", async () => {
	const math = await import("../../src/script/widgets/charts/chartMath.ts");

	// 1. Exact linear series: y = 200 - 0.5 * day over 100 days
	const linearPoints = [];
	const startMs = Date.UTC(2026, 0, 1, 12, 0, 0);
	for (let day = 0; day <= 100; day += 5) {
		const x = startMs + day * DAY_MS;
		const iso = new Date(x).toISOString().slice(0, 10);
		linearPoints.push({
			x,
			y: 200 - 0.5 * day,
			isoDate: iso,
			label: iso,
			rowKey: `r-${day}`,
			current: day === 100,
			count: 1,
		});
	}

	const trend = math.computeLinearTrendline(linearPoints);
	assert.ok(trend);
	assert.ok(Math.abs(trend.slopePerDay - -0.5) < 1e-9);
	assert.ok(Math.abs(trend.slopePer30Days - -15) < 1e-9);
	assert.ok(Math.abs(trend.startY - 200) < 1e-9);
	assert.ok(Math.abs(trend.endY - 150) < 1e-9);
	assert.ok(Math.abs(trend.delta - -50) < 1e-9);
	assert.ok(Math.abs((trend.percentDelta ?? 0) - -25) < 1e-9);
	assert.ok(Math.abs(trend.r2 - 1) < 1e-9);

	// Single point & identical timestamps return null
	assert.equal(math.computeLinearTrendline(linearPoints.slice(0, 1)), null);
	assert.equal(
		math.computeLinearTrendline([
			linearPoints[0],
			{ ...linearPoints[0], y: 190 },
		]),
		null,
	);

	// 2. Calendar-window moving average (7d vs 30d)
	const dailyPoints = [
		{
			x: Date.UTC(2026, 5, 1),
			y: 10,
			isoDate: "2026-06-01",
			label: "Jun 1",
			rowKey: "a",
			current: false,
			count: 1,
		},
		{
			x: Date.UTC(2026, 5, 3),
			y: 20,
			isoDate: "2026-06-03",
			label: "Jun 3",
			rowKey: "b",
			current: false,
			count: 1,
		},
		{
			x: Date.UTC(2026, 5, 10),
			y: 40,
			isoDate: "2026-06-10",
			label: "Jun 10",
			rowKey: "c",
			current: false,
			count: 1,
		},
		{
			x: Date.UTC(2026, 5, 12),
			y: 50,
			isoDate: "2026-06-12",
			label: "Jun 12",
			rowKey: "d",
			current: true,
			count: 1,
		},
	];
	const ma7 = math.computeMovingAverage(dailyPoints, 7);
	assert.equal(ma7.length, 4);
	// Jun 10 is 7 days after Jun 3 (inclusive) and 9 days after Jun 1 (excluded) -> avg(20, 40) = 30
	assert.equal(ma7[2].y, 30);
	assert.equal(ma7[2].sampleCount, 2);
	// Jun 12 is 2 days after Jun 10, 9 days after Jun 3 -> avg(40, 50) = 45
	assert.equal(ma7[3].y, 45);
	const ma30 = math.computeMovingAverage(dailyPoints, 30);
	assert.equal(ma30[3].y, 30); // avg(10, 20, 40, 50)
	assert.equal(ma30[3].sampleCount, 4);

	// 3. Weekly & Monthly rollups (average & sum)
	const weeklyAvg = math.rollupSeries(dailyPoints, "weekly", "average");
	// Jun 1 & Jun 3 (Mon-Wed) share week of 2026-06-01; Jun 10 & Jun 12 share week of 2026-06-08
	assert.equal(weeklyAvg.length, 2);
	assert.equal(weeklyAvg[0].y, 15);
	assert.equal(weeklyAvg[0].count, 2);
	assert.equal(weeklyAvg[0].min, 10);
	assert.equal(weeklyAvg[0].max, 20);
	assert.equal(weeklyAvg[1].y, 45);
	assert.equal(weeklyAvg[1].current, true);

	const monthlySum = math.rollupSeries(dailyPoints, "monthly", "sum");
	assert.equal(monthlySum.length, 1);
	assert.equal(monthlySum[0].y, 120);
	assert.equal(monthlySum[0].count, 4);

	// 4. LTTB downsampling on 2,000 points
	const dense = [];
	for (let i = 0; i < 2000; i++) {
		const x = startMs + i * DAY_MS;
		dense.push({
			x,
			y: 100 + Math.sin(i / 17) * 15 + i * 0.01,
			isoDate: new Date(x).toISOString().slice(0, 10),
			label: `Day ${i}`,
			rowKey: `p-${i}`,
			current: i === 1999,
			count: 1,
		});
	}
	const sampled = math.downsampleLTTB(dense, 200);
	assert.equal(sampled.downsampled, true);
	assert.equal(sampled.rawCount, 2000);
	assert.equal(sampled.points.length, 200);
	assert.equal(sampled.points[0].rowKey, "p-0");
	assert.equal(sampled.points[199].rowKey, "p-1999");
	for (let i = 1; i < sampled.points.length; i++) {
		assert.ok(sampled.points[i].x > sampled.points[i - 1].x);
	}
	assert.equal(math.downsampleLTTB(dailyPoints, 200).downsampled, false);
});

test("test_chart_math_boolean_categorical_cadence_and_ticks", async () => {
	const math = await import("../../src/script/widgets/charts/chartMath.ts");

	const boolCol = {
		id: "f_workout",
		title: "Workout",
		ordering: "boolean",
		kind: "form",
		field_type: "checkbox",
	};
	const catCol = {
		id: "f_tags",
		title: "Tags",
		ordering: "categorical",
		kind: "form",
		field_type: "select",
	};

	// Rows given newest-first (as returned by /history/data)
	// ISO Monday weeks: 2026-06-01, 2026-06-08 (empty gap), 2026-06-15, 2026-06-22
	const rows = [
		makeRow(0, "2026-06-23", {
			f_workout: true,
			f_tags: ["Cardio", "Strength"],
		}),
		makeRow(1, "2026-06-22", { f_workout: true, f_tags: ["Cardio"] }),
		makeRow(2, "2026-06-19", { f_workout: false, f_tags: ["Rest"] }),
		makeRow(3, "2026-06-18", { f_workout: true, f_tags: ["Strength"] }),
		makeRow(4, "2026-06-17", { f_workout: true, f_tags: ["Cardio"] }),
		makeRow(5, "2026-06-16", { f_workout: true, f_tags: ["Mobility"] }),
		makeRow(6, "2026-06-01", { f_workout: null, f_tags: null }),
	];

	const boolSummary = math.computeBooleanSeries(rows, boolCol, "weekly");
	assert.equal(boolSummary.checkedCount, 5);
	assert.equal(boolSummary.uncheckedCount, 1);
	assert.equal(boolSummary.missingCount, 1);
	assert.equal(boolSummary.totalCount, 6);
	assert.ok(Math.abs(boolSummary.overallRate - (5 / 6) * 100) < 1e-6);
	assert.equal(boolSummary.currentStreak, 2); // Jun 21, Jun 22
	assert.equal(boolSummary.longestStreak, 3); // Jun 13, 14, 15
	assert.ok(boolSummary.buckets.length >= 2);

	const catDist = math.computeCategoricalDistribution(rows, catCol, 3);
	assert.equal(catDist.respondedRows, 6);
	assert.equal(catDist.uniqueCount, 4);
	assert.equal(catDist.isMultiSelect, true);
	assert.equal(catDist.items.length, 3); // top 2 + Other (2)
	assert.equal(catDist.items[0].label, "Cardio");
	assert.equal(catDist.items[0].count, 3);
	assert.equal(catDist.items[1].label, "Strength");
	assert.equal(catDist.items[1].count, 2);
	assert.equal(catDist.items[2].isOther, true);
	assert.equal(catDist.items[2].count, 2);

	// Cadence fills continuous zero-count gap week (week of Jun 8 between Jun 1 and Jun 15)
	const cadence = math.computeCompletionCadence(rows, "weekly");
	assert.equal(cadence.totalCompletions, 7);
	assert.equal(cadence.buckets.length, 4); // Jun 1, Jun 8 (0), Jun 15, Jun 22
	assert.equal(cadence.buckets[1].count, 0);
	assert.equal(cadence.activeBuckets, 3);

	// Constant value ticks pad safely without NaN
	const flatTicks = math.computeNiceTicks(175, 175, 5);
	assert.ok(flatTicks.max > flatTicks.min);
	assert.ok(flatTicks.ticks.length >= 2);

	// Time ticks snap to clean human times
	const timeTicks = math.computeTimeTicks(
		6 * 3600 + 15 * 60,
		7 * 3600 + 30 * 60,
		5,
	);
	assert.ok(timeTicks.ticks.length >= 3);
	assert.match(timeTicks.ticks[0].label, /AM/);
});

test("test_task_history_charts_panel_modes_live_sync_tooltips_and_persistence", async (t) => {
	createBrowser(t, {
		url: "https://example.test/tasks/task-1/history/view",
		html: historyViewHtml(),
	});

	const DialogProto = HTMLDialogElement.prototype;
	const origShowModal = DialogProto.showModal;
	const origClose = DialogProto.close;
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
		DialogProto.showModal = origShowModal;
		DialogProto.close = origClose;
	});

	const payload = buildHealthPayload();
	const { request } = await import("../../src/script/shared/request.ts");
	const originalGet = request.get;
	request.get = async (route) => {
		if (route === "/tasks/task-1/history/data") {
			return payload;
		}
		if (String(route).includes("/completion-details")) {
			return {
				schema: [
					{
						id: "f_weight",
						type: "input",
						input: "number",
						title: "Weight (lbs)",
					},
				],
				submission: { f_weight: 172 },
				html_fields: {},
			};
		}
		return {};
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

	// Default: charts closed & lazy (not mounted yet)
	const host = root.querySelector("[data-role='history-charts-host']");
	const toggleBtn = root.querySelector(
		"button[data-role='history-charts-toggle']",
	);
	assert.equal(host.dataset.visible, "false");
	assert.equal(host.hidden, true);
	assert.equal(host.querySelector("svg"), null);
	assert.equal(toggleBtn.dataset.active, "false");

	// Click Charts toggle -> lazily mounts SVG on Weight (lbs)
	toggleBtn.click();
	await new Promise((r) => setTimeout(r, 30));

	assert.equal(host.dataset.visible, "true");
	assert.equal(host.hidden, false);
	assert.equal(toggleBtn.dataset.active, "true");
	assert.equal(toggleBtn.getAttribute("aria-pressed"), "true");

	let svg = host.querySelector("svg");
	assert.ok(svg);
	assert.equal(svg.dataset.chartKind, "numeric");
	assert.ok(svg.querySelector("[data-chart-layer='series']"));
	assert.ok(svg.querySelector("[data-chart-layer='trendline']"));
	assert.equal(
		svg.querySelectorAll("circle[data-chart-point='true']").length,
		45,
	);
	assert.equal(host.querySelectorAll("[data-role='chart-kpi']").length, 4);

	// Toggle 7d avg & 30d avg on, Trendline off
	host.querySelector("button[data-overlay='ma7']").click();
	host.querySelector("button[data-overlay='ma30']").click();
	host.querySelector("button[data-overlay='trendline']").click();
	svg = host.querySelector("svg");
	assert.ok(svg.querySelector("[data-chart-layer='ma7']"));
	assert.ok(svg.querySelector("[data-chart-layer='ma30']"));
	assert.equal(svg.querySelector("[data-chart-layer='trendline']"), null);

	// Switch rollup to Monthly and reducer to Sum
	host
		.querySelector(
			"button[data-role='chart-rollup-option'][data-value='monthly']",
		)
		.click();
	const sumBtn = host.querySelector(
		"button[data-role='chart-reducer-option'][data-value='sum']",
	);
	assert.ok(sumBtn);
	sumBtn.click();
	const kpiTexts = Array.from(
		host.querySelectorAll("[data-role='chart-kpi']"),
	).map((el) => el.textContent);
	assert.ok(kpiTexts.some((txt) => txt.includes("Total (monthly)")));

	// Return to Raw and test keyboard focus tooltip + arrow navigation + point-click modal
	host
		.querySelector("button[data-role='chart-rollup-option'][data-value='raw']")
		.click();
	const points = host.querySelectorAll("circle[data-chart-point='true']");
	points[0].focus();
	const tooltip = host.querySelector("[data-role='chart-tooltip']");
	assert.equal(tooltip.dataset.visible, "true");
	assert.ok(tooltip.textContent.includes("Weight (lbs)"));
	assert.ok(
		host
			.querySelector("[data-role='chart-live-region']")
			.textContent.includes("Weight (lbs)"),
	);

	// Click latest raw point -> opens completion details modal
	points[points.length - 1].dispatchEvent(
		new MouseEvent("click", { bubbles: true, cancelable: true }),
	);
	await new Promise((r) => setTimeout(r, 20));
	const modal = document.querySelector(
		"dialog[data-role='history-completion-modal']",
	);
	assert.ok(modal);
	modal.close();

	// Switch metrics via SelectBox combobox: Wake Time, Workout, Energy, Completion cadence
	const comboboxInput = () =>
		host.querySelector(
			"[data-role='chart-metric-combobox'] input[role='combobox']",
		);
	assert.ok(comboboxInput());

	const pickMetric = (label) => {
		const input = comboboxInput();
		input.click();
		const panelId = input.getAttribute("aria-controls");
		const panel = document.getElementById(panelId);
		assert.ok(panel);
		const option = Array.from(panel.querySelectorAll("[role='option']")).find(
			(el) => el.textContent.trim() === label,
		);
		assert.ok(option, `Missing combobox option: ${label}`);
		option.click();
	};

	pickMetric("Wake Time");
	assert.equal(host.querySelector("svg").dataset.chartKind, "time");

	pickMetric("Workout");
	assert.equal(host.querySelector("svg").dataset.chartKind, "boolean");
	assert.ok(
		host
			.querySelector("[data-role='chart-kpis']")
			.textContent.includes("Current Streak"),
	);
	assert.ok(
		host.querySelector("[data-role='chart-kpis']").textContent.includes("5"),
	);

	pickMetric("Energy");
	assert.equal(host.querySelector("svg").dataset.chartKind, "categorical");
	assert.equal(host.querySelectorAll("rect[data-chart-bar='true']").length, 3);

	pickMetric("Completion cadence");
	assert.equal(host.querySelector("svg").dataset.chartKind, "cadence");

	// Live sync with date window preset (30d), column filter indicator, and search filter
	pickMetric("Weight (lbs)");
	assert.equal(
		host.querySelectorAll("circle[data-chart-point='true']").length,
		45,
	);
	assert.equal(host.querySelector("[data-role='chart-active-filters']"), null);

	// Apply a table column filter (Energy = High) -> right-aligned legend indicator reflects it
	const energyTh = root.querySelector("th[data-column='f_energy']");
	energyTh.click();
	await new Promise((r) => setTimeout(r, 10));
	const highCheckbox = root.querySelector(
		"tr[data-widget='TableSorting'] input[type='checkbox'][name='High']",
	);
	assert.ok(highCheckbox);
	highCheckbox.checked = true;
	highCheckbox.dispatchEvent(new Event("change", { bubbles: true }));
	const filterIndicator = host.querySelector(
		"[data-role='chart-active-filters']",
	);
	assert.ok(filterIndicator);
	assert.ok(filterIndicator.textContent.includes("Energy: High"));
	assert.ok(filterIndicator.textContent.includes("of 45"));

	// Clear the Energy filter -> indicator disappears
	energyTh.querySelector("button[data-toggle='filter']").click();
	assert.equal(host.querySelector("[data-role='chart-active-filters']"), null);
	assert.equal(
		host.querySelectorAll("circle[data-chart-point='true']").length,
		45,
	);

	root
		.querySelector("button[data-role='history-period'][data-period='30d']")
		.click();
	const count30d = host.querySelectorAll(
		"circle[data-chart-point='true']",
	).length;
	assert.ok(count30d > 0 && count30d < 45);

	const search = root.querySelector("input[data-role='history-search']");
	search.value = "zzzz-no-match";
	search.dispatchEvent(new Event("input", { bubbles: true }));
	assert.ok(host.querySelector("[data-role='chart-empty']"));
	assert.ok(
		host
			.querySelector("[data-role='chart-active-filters']")
			?.textContent.includes("zzzz-no-match"),
	);
	assert.equal(host.querySelector("svg"), null);

	search.value = "";
	search.dispatchEvent(new Event("input", { bubbles: true }));
	assert.ok(host.querySelector("svg"));

	// Persistence across reload: select Workout and reload view
	pickMetric("Workout");
	const savedRaw = localStorage.getItem("charts-history-charts12");
	assert.ok(savedRaw);
	const saved = JSON.parse(savedRaw);
	assert.equal(saved.open, true);
	assert.equal(saved.metricId, "f_workout");

	view.destroy();
	document.body.innerHTML = historyViewHtml();
	const reloadedRoot = document.querySelector("[lp-view]");
	const reloaded = new TaskHistoryView(reloadedRoot);
	await reloaded.init();

	const reloadedHost = reloadedRoot.querySelector(
		"[data-role='history-charts-host']",
	);
	assert.equal(reloadedHost.dataset.visible, "true");
	assert.equal(reloadedHost.querySelector("svg")?.dataset.chartKind, "boolean");
	reloaded.destroy();
});
