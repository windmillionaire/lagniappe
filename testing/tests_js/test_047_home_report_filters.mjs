import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

function replaceGlobal(t, name, value) {
	const descriptor = Object.getOwnPropertyDescriptor(globalThis, name);
	Object.defineProperty(globalThis, name, {
		configurable: true,
		writable: true,
		value,
	});
	t.after(() => {
		if (descriptor) Object.defineProperty(globalThis, name, descriptor);
		else delete globalThis[name];
	});
}

async function loadToolReportList() {
	let stored = null;
	const { ToolReportList } = await esmock.strict(
		"../../src/script/widgets/home/lists.ts",
		{
			"../../src/script/shared/storage.ts": {
				localStore: {
					getJSON: () => stored,
					setJSON: (_key, value) => {
						stored = value;
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (commit) => await commit(),
			},
		},
	);
	return {
		ToolReportList,
		getStored: () => stored,
		setStored: (value) => {
			stored = value;
		},
	};
}

function fixture(ToolReportList) {
	const items = [];
	const flashed = [];
	const buttons = ["active", "executed", "answers"].map((filter) => ({
		dataset: { filter },
		count: {},
		setAttribute(name, value) {
			this[name] = value;
		},
		querySelector() {
			return this.count;
		},
	}));
	const empty = {};
	const clear = {};
	const result = {};
	const target = {
		dataset: {},
		setAttribute() {},
		querySelectorAll(selector) {
			return selector.includes("report-filter") ? buttons : items;
		},
		querySelector(selector) {
			const key = selector.match(/^\[data-key="(.+)"\]$/)?.[1];
			if (key) return items.find((item) => item.dataset.key === key) || null;
			return (
				{
					"[data-role='report-empty']": empty,
					"[data-role='delete-executed-reports']": clear,
					"[data-role='report-delete-result']": result,
					"[data-role='report-items']": {
						prepend: (...rows) => items.unshift(...rows),
					},
				}[selector] || null
			);
		},
	};
	const component = {
		elt: {
			dataset: { reportUser: "user-1" },
			querySelector: () => null,
		},
	};
	const view = {
		addFlash(row) {
			flashed.push(row.dataset.key);
		},
		async _refreshHomeWidget() {},
	};
	const widget = new ToolReportList({
		target,
		component,
		view,
		name: "ToolReportList",
		visible: true,
	});
	component.active = widget;
	function add(key, tool, status) {
		const item = {
			dataset: { key, outputKind: tool, status },
			remove() {
				items.splice(items.indexOf(this), 1);
			},
		};
		items.push(item);
		return item;
	}
	return { widget, items, flashed, buttons, empty, clear, result, add, target };
}

test("test_report_list_flashes_each_new_row_in_a_batch", async (t) => {
	createBrowser(t);
	const { ToolReportList } = await loadToolReportList();
	const f = fixture(ToolReportList);
	const html = new DOMParser().parseFromString(
		`<ul>
			<li lp-entity data-kind="report" data-key="first" data-output-kind="answer" data-status="complete"></li>
			<li lp-entity data-kind="report" data-key="second" data-output-kind="answer" data-status="complete"></li>
		</ul>`,
		"text/html",
	);
	f.widget.created({ html });
	f.widget.postreconcile();
	assert.deepEqual(new Set(f.flashed), new Set(["first", "second"]));
});

function renderedCategory(ToolReportList, dataset) {
	const f = fixture(ToolReportList);
	f.add("report", dataset.outputKind, dataset.status);
	f.widget._renderFilters();
	const populated = f.buttons.filter(
		(button) => button.count.textContent === "1",
	);
	assert.equal(populated.length, 1);
	return populated[0].dataset.filter;
}

test("test_report_categories_and_saved_filter_selection", async () => {
	const state = await loadToolReportList();
	for (const status of [
		"pending",
		"ready",
		"failed",
		"revising",
		"running",
		"undoing",
		"undone",
		"undo_failed",
		"draft",
		"complete",
	]) {
		assert.equal(
			renderedCategory(state.ToolReportList, {
				outputKind: "answer",
				status,
			}),
			"answers",
		);
		assert.equal(
			renderedCategory(state.ToolReportList, {
				outputKind: "proposal",
				status,
			}),
			status === "complete" ? "executed" : "active",
		);
	}
	assert.equal(
		renderedCategory(state.ToolReportList, {
			outputKind: "unknown",
			status: "complete",
		}),
		"active",
	);
	for (const invalid of [null, "executed", {}, ["obsolete"]]) {
		state.setStored(invalid);
		assert.deepEqual(
			[...fixture(state.ToolReportList).widget.filters],
			["active", "answers"],
		);
	}
	state.setStored([]);
	assert.deepEqual([...fixture(state.ToolReportList).widget.filters], []);
	state.setStored(["executed"]);
	assert.deepEqual(
		[...fixture(state.ToolReportList).widget.filters],
		["executed"],
	);
	assert.equal(
		fixture(state.ToolReportList).widget.storageKey,
		"home-report-filters:user-1",
	);
});

test("test_report_filters_count_hidden_categories_and_empty_selections", async (t) => {
	createBrowser(t);
	const state = await loadToolReportList();
	const f = fixture(state.ToolReportList);
	const ready = f.add("ready", "proposal", "ready");
	const executed = f.add("done", "proposal", "complete");
	const answer = f.add("answer", "answer", "complete");
	f.widget.postreconcile();
	assert.equal(ready.hidden, false);
	assert.equal(executed.hidden, true);
	assert.equal(answer.hidden, false);
	assert.deepEqual(
		f.buttons.map((button) => button.count.textContent),
		["1", "1", "1"],
	);
	assert.equal(f.clear.hidden, true);
	for (const selection of [
		[],
		["active"],
		["executed"],
		["answers"],
		["active", "executed"],
		["executed", "answers"],
		["active", "answers"],
		["active", "executed", "answers"],
	]) {
		f.widget.filters = new Set(selection);
		f.widget._renderFilters();
		assert.equal(
			f.clear.hidden,
			!(selection.length === 1 && selection[0] === "executed"),
		);
		assert.equal(f.empty.hidden, selection.length > 0);
	}
	f.widget.filters.clear();
	f.widget._renderFilters();
	assert.equal(f.empty.textContent, "Select a report type to show.");
	assert.equal(f.target.dataset.visible, "true");

	f.widget.filters = new Set(["executed"]);
	executed.remove();
	f.widget.postreconcile();
	assert.equal(f.empty.textContent, "No executed proposals.");
	assert.equal(f.empty.hidden, false);
	assert.equal(f.clear.hidden, true);
	assert.equal(f.target.dataset.visible, "true");

	ready.dataset.status = "complete";
	f.widget.postreconcile();
	assert.equal(ready.hidden, false);
	assert.deepEqual(
		f.buttons.map((button) => button.count.textContent),
		["0", "1", "1"],
	);
	const html = new DOMParser().parseFromString(
		'<ul><li lp-entity data-kind="report" data-key="new" data-output-kind="answer" data-status="pending"></li></ul>',
		"text/html",
	);
	const created = html.querySelector("li");
	f.widget.created({ html });
	f.widget.postreconcile();
	assert.equal(created.hidden, false);
	assert.deepEqual([...f.widget.filters], ["executed", "answers"]);

	f.widget.filters = new Set(["executed"]);
	f.widget.created({ html });
	f.widget.postreconcile();
	assert.equal(f.items.filter((item) => item.dataset.key === "new").length, 1);
	assert.equal(created.hidden, false);
	assert.deepEqual([...f.widget.filters], ["executed", "answers"]);
	assert.deepEqual(state.getStored(), ["executed", "answers"]);
});

test("test_paginated_report_list_clarifies_page_scoped_empty_and_delete_labels", async () => {
	const state = await loadToolReportList();
	const f = fixture(state.ToolReportList);
	const clearLabel = { textContent: "" };
	f.clear.querySelector = (selector) =>
		selector === "[data-role='delete-executed-label']" ? clearLabel : null;
	const originalQuery = f.target.querySelector.bind(f.target);
	f.target.querySelector = (selector) => {
		if (selector === "[lp-control='next'], [lp-control='previous']") {
			return { dataset: { route: "/internal/get/tools?cursor=next" } };
		}
		return originalQuery(selector);
	};
	f.add("done-1", "proposal", "complete");
	f.widget.filters = new Set(["active", "answers"]);
	f.widget._renderFilters();
	assert.equal(f.empty.hidden, false);
	assert.equal(
		f.empty.textContent,
		"No reports match the selected types on this page.",
	);

	f.widget.filters = new Set(["executed"]);
	f.widget._renderFilters();
	assert.equal(f.clear.hidden, false);
	assert.equal(
		clearLabel.textContent,
		"Delete executed proposals on this page",
	);
});

test("test_bulk_delete_recovers_from_partial_and_network_failures", async (t) => {
	replaceGlobal(t, "DOMParser", class {});
	const { request } = await import("../../src/script/shared/request.ts");
	const originalDelete = request.delete;
	t.after(() => {
		request.delete = originalDelete;
	});
	const state = await loadToolReportList();
	const f = fixture(state.ToolReportList);
	f.widget.filters = new Set(["executed"]);
	f.add("deleted", "proposal", "complete");
	f.add("failed", "proposal", "complete");
	f.add("new-arrival", "proposal", "complete");
	const spinner = { dataset: { visible: "false" } };
	const confirm = { querySelector: () => spinner };
	const error = {};
	const modal = {
		modal: {
			querySelector: (selector) =>
				selector.includes("error") ? error : confirm,
		},
		async remove() {
			this.modal = null;
		},
	};
	request.delete = async (route, data) => {
		assert.equal(route, "/tools/reports/executed");
		assert.deepEqual(Array.from(data.keys), ["deleted", "failed", "changed"]);
		assert.equal(confirm.disabled, true);
		assert.equal(spinner.dataset.visible, "true");
		return {
			ok: true,
			deleted: ["deleted"],
			skipped: ["changed"],
			failed: ["failed"],
		};
	};
	await f.widget._deleteExecuted(
		["deleted", "failed", "changed"],
		"/tools/reports/executed",
		modal,
	);
	assert.deepEqual(
		f.items.map((item) => item.dataset.key),
		["failed", "new-arrival"],
	);
	assert.match(f.result.textContent, /1 could not be deleted/);
	assert.equal(f.clear.disabled, false);
	assert.equal(spinner.dataset.visible, "false");

	modal.modal = {
		querySelector: (selector) => (selector.includes("error") ? error : confirm),
	};
	for (const failure of ["network", "http"]) {
		request.delete = async () => {
			assert.equal(confirm.disabled, true);
			assert.equal(spinner.dataset.visible, "true");
			if (failure === "network") throw new Error("offline");
			return { ok: false };
		};
		await f.widget._deleteExecuted(
			["failed"],
			"/tools/reports/executed",
			modal,
		);
		assert.equal(error.hidden, false);
		assert.equal(confirm.disabled, false);
		assert.equal(spinner.dataset.visible, "false");
		assert.deepEqual(
			f.items.map((item) => item.dataset.key),
			["failed", "new-arrival"],
		);
	}
});

test("test_server_filtered_report_list_threads_filters_and_hides_empty_pagination", async (t) => {
	createBrowser(t);
	const state = await loadToolReportList();
	const f = fixture(state.ToolReportList);
	f.widget.route = "/l/get/tools";
	f.target.dataset.serverFiltered = "true";
	f.target.dataset.totalReports = "37";
	f.buttons[0].dataset.totalCount = "0";
	f.buttons[1].dataset.totalCount = "35";
	f.buttons[2].dataset.totalCount = "2";
	const pagination = { hidden: false };
	const baseQuery = f.target.querySelector.bind(f.target);
	f.target.querySelector = (selector) =>
		selector === "[data-role='report-pagination']"
			? pagination
			: baseQuery(selector);

	// Default route includes active + answers filters.
	assert.equal(f.widget.route, "/l/get/tools?filters=active%2Canswers");
	f.widget._renderFilters();
	assert.deepEqual(
		f.buttons.map((button) => button.count.textContent),
		["0", "35", "2"],
	);
	assert.equal(pagination.hidden, false);

	// Clearing all filters hides pagination immediately and keeps route clean.
	f.widget.filters.clear();
	f.widget._renderFilters();
	assert.equal(pagination.hidden, true);
	assert.equal(f.empty.textContent, "Select a report type to show.");
	assert.equal(f.widget.route, "/l/get/tools?filters=");

	// Selecting executed refreshes via view._refreshHomeWidget with updated filters.
	let refreshedRoute = null;
	f.widget.view.online = true;
	f.widget.view._refreshHomeWidget = async (_component, widget) => {
		refreshedRoute = widget.route;
		return true;
	};
	const execBtn = document.createElement("button");
	execBtn.dataset.role = "report-filter";
	execBtn.dataset.filter = "executed";
	f.target.contains = (node) => node === execBtn;
	f.widget._click({ target: execBtn });
	assert.equal(refreshedRoute, "/l/get/tools?filters=executed");
});
