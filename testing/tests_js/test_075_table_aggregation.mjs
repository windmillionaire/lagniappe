import assert from "node:assert/strict";
import { test } from "node:test";
import { createBrowser } from "../utility/js/environment.mjs";

test("test_aggregation_math_options_and_numeric_calculations", async () => {
	const {
		computeAggregation,
		extractRawValue,
		getAggregationOptions,
		isValidAggregationOp,
		normalizeOrdering,
	} = await import("../../src/script/widgets/tables/aggregationMath.ts");

	assert.equal(normalizeOrdering("NUMERIC"), "numeric");
	assert.equal(normalizeOrdering("unknown"), null);
	assert.equal(normalizeOrdering(undefined), null);

	const numericOps = getAggregationOptions("numeric").map((o) => o.op);
	assert.ok(numericOps.includes("sum"));
	assert.ok(numericOps.includes("median"));
	assert.ok(numericOps.includes("range"));
	assert.ok(numericOps.includes("count_unique"));
	assert.equal(isValidAggregationOp("sum", "numeric"), true);
	assert.equal(isValidAggregationOp("sum", "lexical"), false);
	assert.equal(isValidAggregationOp("checked", "boolean"), true);
	assert.equal(isValidAggregationOp("earliest", "date"), true);
	assert.equal(isValidAggregationOp("time_range", "time"), true);

	const vals = [10, 20, 30, 40, null, 20].map((v) =>
		extractRawValue(v, "numeric"),
	);

	assert.equal(computeAggregation(vals, "count_all", "numeric").formatted, "6");
	assert.equal(
		computeAggregation(vals, "count_values", "numeric").formatted,
		"5",
	);
	assert.equal(
		computeAggregation(vals, "count_empty", "numeric").formatted,
		"1",
	);
	assert.equal(
		computeAggregation(vals, "percent_empty", "numeric").formatted,
		"16.7%",
	);
	assert.equal(
		computeAggregation(vals, "percent_not_empty", "numeric").formatted,
		"83.3%",
	);
	assert.equal(
		computeAggregation(vals, "count_unique", "numeric").formatted,
		"4",
	);
	assert.equal(computeAggregation(vals, "sum", "numeric").formatted, "120");
	assert.equal(computeAggregation(vals, "average", "numeric").formatted, "24");
	assert.equal(computeAggregation(vals, "median", "numeric").formatted, "20");
	assert.equal(computeAggregation(vals, "min", "numeric").formatted, "10");
	assert.equal(computeAggregation(vals, "max", "numeric").formatted, "40");
	assert.equal(computeAggregation(vals, "range", "numeric").formatted, "30");

	// Even-count median & zero not treated as empty & precision tooltip
	const evenVals = [0, 1.111, 2.222, 10].map((v) =>
		extractRawValue(v, "numeric"),
	);
	assert.equal(
		computeAggregation(evenVals, "count_values", "numeric").formatted,
		"4",
	);
	const med = computeAggregation(evenVals, "median", "numeric");
	assert.equal(med.formatted, "1.67");
	assert.equal(med.tooltip, "1.6665");

	// Empty numeric set renders dash
	const emptyNums = [null, ""].map((v) => extractRawValue(v, "numeric"));
	const emptySum = computeAggregation(emptyNums, "sum", "numeric");
	assert.equal(emptySum.formatted, "—");
	assert.equal(emptySum.empty, true);
});

test("test_aggregation_math_boolean_exists_date_time_categorical_and_lexical", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/categories/cat-1",
		html: `
			<table><tbody>
				<tr>
					<td data-column="name" data-sort-value="&quot;matrix&quot;"><span data-role="title">The Matrix</span></td>
					<td data-column="notes" data-sort-value="false"></td>
					<td data-column="files" data-sort-value="[]"></td>
					<td data-column="tags" data-sort-value="{&quot;a&quot;:&quot;Alpha&quot;,&quot;b&quot;:&quot;Beta&quot;}">Alpha, Beta</td>
					<td data-column="time" data-sort-value="&quot;1900-01-01T08:15:00&quot;">8:15 AM</td>
				</tr>
				<tr>
					<td data-column="name" data-sort-value="&quot;matrix&quot;"><span data-role="title">Matrix</span></td>
					<td data-column="notes" data-sort-value="true">Some note</td>
					<td data-column="files" data-sort-value="2">2 files</td>
					<td data-column="tags" data-sort-value="{&quot;b&quot;:&quot;Beta&quot;}">Beta</td>
					<td data-column="time" data-sort-value="&quot;1900-01-01T14:45:00&quot;">2:45 PM</td>
				</tr>
			</tbody></table>
		`,
	});

	const { computeAggregation, extractDomCellValue, extractRawValue } =
		await import("../../src/script/widgets/tables/aggregationMath.ts");

	const rows = Array.from(document.querySelectorAll("tbody tr"));

	// Lexical uses display text so "The Matrix" and "Matrix" stay distinct
	const lexicalVals = rows.map((r) =>
		extractDomCellValue(r.querySelector("td[data-column='name']"), "lexical"),
	);
	assert.equal(
		computeAggregation(lexicalVals, "count_unique", "lexical").formatted,
		"2",
	);

	// Exists treats false as empty
	const existsVals = rows.map((r) =>
		extractDomCellValue(r.querySelector("td[data-column='notes']"), "exists"),
	);
	assert.equal(
		computeAggregation(existsVals, "count_values", "exists").formatted,
		"1",
	);
	assert.equal(
		computeAggregation(existsVals, "count_empty", "exists").formatted,
		"1",
	);

	// Unordered files treats [] as empty and positive integer as non-empty
	const fileVals = rows.map((r) =>
		extractDomCellValue(r.querySelector("td[data-column='files']"), null),
	);
	assert.equal(
		computeAggregation(fileVals, "count_values", null).formatted,
		"1",
	);
	assert.equal(
		computeAggregation(fileVals, "count_empty", null).formatted,
		"1",
	);

	// Categorical multi-value deduplicates across rows
	const catVals = rows.map((r) =>
		extractDomCellValue(
			r.querySelector("td[data-column='tags']"),
			"categorical",
		),
	);
	assert.equal(
		computeAggregation(catVals, "count_unique", "categorical").formatted,
		"2",
	);

	// Wall-clock time works without timezone drift
	const timeVals = rows.map((r) =>
		extractDomCellValue(r.querySelector("td[data-column='time']"), "time"),
	);
	assert.equal(
		computeAggregation(timeVals, "earliest", "time").formatted,
		"8:15 AM",
	);
	assert.equal(
		computeAggregation(timeVals, "latest", "time").formatted,
		"2:45 PM",
	);
	assert.equal(
		computeAggregation(timeVals, "time_range", "time").formatted,
		"6h 30m",
	);

	// Boolean distinguishes true, false, and unset (null)
	const boolVals = [true, false, null, true].map((v) =>
		extractRawValue(v, "boolean"),
	);
	assert.equal(
		computeAggregation(boolVals, "count_values", "boolean").formatted,
		"3",
	);
	assert.equal(
		computeAggregation(boolVals, "count_empty", "boolean").formatted,
		"1",
	);
	assert.equal(
		computeAggregation(boolVals, "checked", "boolean").formatted,
		"2",
	);
	assert.equal(
		computeAggregation(boolVals, "unchecked", "boolean").formatted,
		"2",
	);
	assert.equal(
		computeAggregation(boolVals, "percent_checked", "boolean").formatted,
		"50%",
	);

	// UTC date timestamps
	const d1 = Date.UTC(2025, 0, 15, 12, 0, 0) / 1000;
	const d2 = Date.UTC(2026, 0, 15, 12, 0, 0) / 1000;
	const dateVals = [d1, null, d2].map((v) => extractRawValue(v, "date"));
	assert.equal(
		computeAggregation(dateVals, "earliest", "date", { timeZone: "UTC" })
			.formatted,
		"Jan 15, 2025",
	);
	assert.equal(
		computeAggregation(dateVals, "latest", "date", { timeZone: "UTC" })
			.formatted,
		"Jan 15, 2026",
	);
	const span = computeAggregation(dateVals, "date_range", "date", {
		timeZone: "UTC",
	});
	assert.equal(span.formatted, "1 yr");
	assert.ok(span.tooltip?.includes("365 days"));
});

test("test_table_sorting_emits_rows_filtered_on_sort_and_reset", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/categories/cat-1",
		html: `
			<div lp-view data-hash="cat-hash">
				<table id="table" data-kind="page">
					<thead>
						<tr data-role="column-header">
							<th data-column="done" data-ordering="boolean">
								<span data-role="title">Done</span>
								<button type="button" data-toggle="filter"></button>
							</th>
						</tr>
						<tr data-widget="TableSorting" data-visible="false"></tr>
					</thead>
					<tbody data-widget="IndexTable" loaded>
						<tr lp-entity data-key="p1"><td data-column="done" data-sort-value="true">Yes</td></tr>
						<tr lp-entity data-key="p2"><td data-column="done" data-sort-value="false">No</td></tr>
					</tbody>
				</table>
			</div>
		`,
	});

	const { default: ViewComponent } = await import(
		"../../src/script/views/base/component.ts"
	);
	const { TableSorting } = await import(
		"../../src/script/widgets/tables/sorting.ts"
	);

	const root = document.querySelector("[lp-view]");
	const tableElt = document.querySelector("#table");
	const view = {
		elt: root,
		hash: "cat-hash",
		kind: "page",
		mobile: false,
		components: {},
		resolveTarget: () => null,
	};
	const component = new ViewComponent(tableElt, view);
	component.attributes = {
		preload: {
			columns: [{ field: "done", title: "Done", ordering: "boolean" }],
		},
	};

	let filterEvents = 0;
	const unsubscribe = component.onRowsFiltered(() => {
		filterEvents += 1;
	});

	const sorting = new TableSorting({
		view,
		component,
		target: tableElt.querySelector("[data-widget='TableSorting']"),
	});
	sorting.init();

	const doneSort = sorting.sorts.get("done");
	sorting._enableSort(doneSort);
	doneSort.sortValue = "true";
	doneSort.sortedBy = true;
	sorting.sort();
	assert.equal(filterEvents, 1);

	sorting.reset();
	assert.equal(filterEvents, 2);

	unsubscribe();
	sorting.destroy();
	component.destroy();
});

test("test_table_aggregation_controller_toggle_popover_persistence_and_partial_scope", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/categories/cat-1",
		html: `
			<div lp-view data-hash="cat-agg-1">
				<button type="button" data-role="table-summary-toggle" data-for="table" data-active="false" aria-pressed="false">Σ</button>
				<table id="table" data-kind="page" data-aggregatable="true">
					<thead>
						<tr data-role="column-header">
							<th data-column="name" data-ordering="lexical"><span data-role="title">Name</span></th>
							<th data-column="price" data-ordering="numeric"><span data-role="title">Price</span></th>
							<th data-column="done" data-ordering="boolean"><span data-role="title">Done</span></th>
							<th data-column="selector"></th>
						</tr>
					</thead>
					<tbody data-widget="IndexTable" loaded>
						<tr lp-entity data-key="p1">
							<td data-column="name" data-sort-value="&quot;alpha&quot;"><span data-role="title">Alpha</span></td>
							<td data-column="price" data-sort-value="10">10</td>
							<td data-column="done" data-sort-value="true">Yes</td>
							<td data-column="delete"></td>
						</tr>
						<tr lp-entity data-key="p2">
							<td data-column="name" data-sort-value="&quot;beta&quot;"><span data-role="title">Beta</span></td>
							<td data-column="price" data-sort-value="25.5">25.50</td>
							<td data-column="done" data-sort-value="false">No</td>
							<td data-column="delete"></td>
						</tr>
						<tr lp-entity data-key="p3" data-visible="false">
							<td data-column="name" data-sort-value="&quot;hidden&quot;"><span data-role="title">Hidden</span></td>
							<td data-column="price" data-sort-value="100">100</td>
							<td data-column="done" data-sort-value="true">Yes</td>
							<td data-column="delete"></td>
						</tr>
					</tbody>
				</table>
			</div>
		`,
	});

	const { TableAggregation, hasSavedTableAggregations } = await import(
		"../../src/script/widgets/tables/aggregation.ts"
	);

	const table = document.querySelector("#table");
	const toggleBtn = document.querySelector(
		"button[data-role='table-summary-toggle']",
	);
	let hasMore = true;

	assert.equal(hasSavedTableAggregations("cat-agg-1"), false);

	const agg = new TableAggregation({
		table,
		storageKey: "cat-agg-1",
		defaultOpen: false,
		hasTrailingActionColumn: true,
		toggleButtons: () => [toggleBtn],
		getScope: () =>
			hasMore
				? {
						partial: true,
						loadedCount: 2,
						label: "2 loaded",
						tooltip: "Calculated from 2 loaded rows",
					}
				: null,
	}).init();

	// Closed by default when nothing saved
	const tfoot = table.querySelector("tfoot[data-role='table-aggregation']");
	assert.ok(tfoot);
	assert.equal(tfoot.dataset.visible, "false");
	assert.equal(toggleBtn.getAttribute("aria-pressed"), "false");
	assert.equal(
		tfoot.querySelectorAll("tr[data-role='aggregation-row'] > td").length,
		4,
	);

	// Toggle open -> partial scope badge visible at trailing right spacer (not Name cell)
	agg.toggleOpen();
	assert.equal(tfoot.dataset.visible, "true");
	assert.equal(toggleBtn.getAttribute("aria-pressed"), "true");
	const badge = tfoot.querySelector("[data-role='aggregation-scope-badge']");
	assert.ok(badge);
	assert.equal(badge.hidden, false);
	assert.equal(badge.textContent, "2 loaded");
	const spacerCell = tfoot.querySelector("td[data-role='aggregation-spacer']");
	assert.ok(spacerCell);
	assert.equal(badge.parentElement, spacerCell);
	assert.equal(spacerCell.hasAttribute("aria-hidden"), false);

	// Open popover on Price column and select Sum
	const priceTrigger = tfoot.querySelector(
		"button[data-role='aggregation-trigger'][data-column='price']",
	);
	priceTrigger.click();
	const popover = document.querySelector("[data-role='aggregation-popover']");
	assert.ok(popover);
	assert.equal(popover.dataset.visible, "true");
	const sumOption = popover.querySelector(
		"button[data-role='aggregation-option'][data-op='sum']",
	);
	assert.ok(sumOption);
	sumOption.click();

	// Ignores hidden row (p3 = 100); sums visible p1 (10) + p2 (25.5) = 35.5
	assert.equal(
		priceTrigger.querySelector("[data-role='aggregation-value']")?.textContent,
		"35.5",
	);
	assert.equal(hasSavedTableAggregations("cat-agg-1"), true);

	// Unhiding p3 + recalculating updates sum live to 135.5
	table.querySelector("tr[data-key='p3']").dataset.visible = "true";
	hasMore = false;
	agg.recalculate();
	assert.equal(
		priceTrigger.querySelector("[data-role='aggregation-value']")?.textContent,
		"135.5",
	);
	assert.equal(badge.hidden, true);
	assert.equal(spacerCell.getAttribute("aria-hidden"), "true");

	// Inline edit updates sortValue + recalculates
	table.querySelector(
		"tr[data-key='p1'] td[data-column='price']",
	).dataset.sortValue = "20";
	agg.recalculate();
	assert.equal(
		priceTrigger.querySelector("[data-role='aggregation-value']")?.textContent,
		"145.5",
	);

	// Re-instantiating auto-opens because localStorage has saved selection
	agg.destroy();
	const restored = new TableAggregation({
		table,
		storageKey: "cat-agg-1",
		defaultOpen: false,
		hasTrailingActionColumn: true,
		toggleButtons: () => [toggleBtn],
	}).init();
	assert.equal(restored.open, true);
	assert.equal(restored.getResult("price")?.formatted, "145.5");

	// Empty table hides tfoot cleanly
	for (const row of table.querySelectorAll("tbody tr[lp-entity]")) {
		row.remove();
	}
	restored.recalculate();
	assert.equal(
		table.querySelector("tfoot[data-role='table-aggregation']")?.dataset.empty,
		"true",
	);
	assert.equal(
		table.querySelector("tfoot[data-role='table-aggregation']")?.dataset
			.visible,
		"false",
	);

	restored.destroy();
});

test("test_table_aggregation_external_data_source_and_keyboard_navigation", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/tasks/t1/history/view",
		html: `
			<table id="history-table" data-kind="task">
				<thead>
					<tr data-role="column-header">
						<th data-column="weight" data-ordering="numeric"><span data-role="title">Weight</span></th>
					</tr>
				</thead>
				<tbody>
					<tr lp-entity data-key="h1"><td data-column="weight" data-sort-value="180">180</td></tr>
				</tbody>
			</table>
		`,
	});

	const { TableAggregation } = await import(
		"../../src/script/widgets/tables/aggregation.ts"
	);
	const { extractRawValue } = await import(
		"../../src/script/widgets/tables/aggregationMath.ts"
	);

	const table = document.querySelector("#history-table");
	const fullWindowValues = [180, 178, 176, 174].map((n) =>
		extractRawValue(n, "numeric"),
	);

	const agg = new TableAggregation({
		table,
		storageKey: "history-t1",
		defaultOpen: true,
		hasTrailingActionColumn: false,
		dataSource: {
			getRowCount: () => fullWindowValues.length,
			getValues: () => fullWindowValues,
		},
	}).init();

	agg.setOperation("weight", "average");
	// Averages all 4 rows in the data source (177), not just the 1 DOM row (180)
	assert.equal(agg.getResult("weight")?.formatted, "177");

	// ArrowDown on trigger opens popover and focuses checked option; Escape closes
	const trigger = table.querySelector(
		"button[data-role='aggregation-trigger'][data-column='weight']",
	);
	trigger.focus();
	trigger.dispatchEvent(
		new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }),
	);
	const popover = document.querySelector("[data-role='aggregation-popover']");
	assert.equal(popover.dataset.visible, "true");
	assert.equal(document.activeElement?.getAttribute("data-op"), "average");

	popover.dispatchEvent(
		new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
	);
	assert.equal(popover.dataset.visible, "false");
	assert.equal(document.activeElement, trigger);

	agg.destroy();
});

test("test_table_sorting_init_awaits_saved_sort_drain_before_revealing", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/categories/c1",
		html: `
			<div lp-view data-kind="category">
				<table id="table" data-kind="page" data-visible="false">
					<thead>
						<tr data-role="column-header">
							<th data-column="name" data-ordering="lexical" data-sorting="false">
								<span data-role="title">Name</span>
								<button type="button" data-toggle="filter"></button>
							</th>
						</tr>
						<tr data-widget="TableSorting" data-visible="false"></tr>
					</thead>
					<tbody>
						<tr lp-entity data-key="p1"><td data-column="name" data-sort-value='"alpha"'>Alpha</td></tr>
					</tbody>
				</table>
			</div>
		`,
	});

	window.sessionStorage.setItem(
		"sorts-cat-sort-await",
		JSON.stringify({
			lastReorderColumn: "name",
			sorts: { name: { value: "desc" } },
		}),
	);

	const { TableSorting } = await import(
		"../../src/script/widgets/tables/sorting.ts"
	);
	const tbody = document.querySelector("tbody");
	let resolvedDrain = false;
	const indexTableStub = {
		hasMore: true,
		isFiltered: false,
		async loadAllRows() {
			await new Promise((resolve) => setTimeout(resolve, 15));
			const row = document.createElement("tr");
			row.setAttribute("lp-entity", "");
			row.dataset.key = "p2";
			row.innerHTML = `<td data-column="name" data-sort-value='"zeta"'>Zeta</td>`;
			tbody.appendChild(row);
			this.hasMore = false;
			resolvedDrain = true;
			return true;
		},
	};

	const component = {
		elt: document.querySelector("#table"),
		widgets: { IndexTable: indexTableStub },
		preload: () => [{ field: "name", title: "Name", ordering: "lexical" }],
		onRowsCommitted: () => () => {},
		onCellUpdated: () => () => {},
		emitRowsFiltered: () => {},
	};
	const view = {
		elt: document.querySelector("[lp-view]"),
		hash: "cat-sort-await",
		mobile: false,
	};

	const sorting = new TableSorting({
		view,
		component,
		target: document.querySelector("tr[data-widget='TableSorting']"),
		kind: "page",
	});
	try {
		await sorting.init();
		assert.equal(
			resolvedDrain,
			true,
			"TableSorting.init() must finish draining lazy rows before resolving",
		);
		assert.deepEqual(
			Array.from(tbody.querySelectorAll("tr[lp-entity]"), (r) => r.dataset.key),
			["p2", "p1"],
			"Saved desc sort must already be applied before table reveals",
		);
	} finally {
		sorting.destroy();
		window.sessionStorage.removeItem("sorts-cat-sort-await");
	}
});

test("test_format_aggregation_date_caches_intl_formatters_by_timezone", async (t) => {
	const { formatAggregationDate, formatAggregationDateCompact } = await import(
		"../../src/script/widgets/tables/aggregationMath.ts"
	);

	const OriginalDateTimeFormat = Intl.DateTimeFormat;
	let constructed = 0;
	function CountingDateTimeFormat(locales, options) {
		constructed += 1;
		return new OriginalDateTimeFormat(locales, options);
	}
	Object.setPrototypeOf(CountingDateTimeFormat, OriginalDateTimeFormat);
	Intl.DateTimeFormat = CountingDateTimeFormat;
	t.after(() => {
		Intl.DateTimeFormat = OriginalDateTimeFormat;
	});

	const ts1 = Date.UTC(2026, 0, 10, 12, 0, 0) / 1000;
	const ts2 = Date.UTC(2026, 5, 20, 12, 0, 0) / 1000;

	// Use unique valid zones to avoid interference from earlier tests in the same process.
	assert.equal(
		formatAggregationDateCompact(ts1, "Pacific/Guam"),
		"Jan 10, 2026",
	);
	assert.equal(
		formatAggregationDateCompact(ts2, "Pacific/Guam"),
		"Jun 20, 2026",
	);
	assert.equal(
		constructed,
		1,
		"compact formatter should be constructed once per timezone",
	);

	const full1 = formatAggregationDate(ts1, "Pacific/Guam");
	const full2 = formatAggregationDate(ts2, "Pacific/Guam");
	assert.equal(full1.compact, "Jan 10, 2026");
	assert.equal(full2.compact, "Jun 20, 2026");
	assert.ok(full1.full.includes("2026"));
	assert.equal(
		constructed,
		2,
		"full formatter should be constructed once per timezone while reusing compact",
	);

	formatAggregationDateCompact(ts1, "Atlantic/Azores");
	formatAggregationDate(ts2, "Atlantic/Azores");
	assert.equal(
		constructed,
		4,
		"distinct timezones should cache separate compact and full formatters",
	);
});
