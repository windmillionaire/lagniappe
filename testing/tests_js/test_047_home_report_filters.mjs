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
		radio: { checked: filter === "active" },
		setAttribute(name, value) {
			this[name] = value;
		},
		querySelector(selector) {
			if (selector === "input[type='radio']") return this.radio;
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

test("test_missing_report_delete_dialog_preserves_the_list_and_refreshes_only_on_404", async (t) => {
	createBrowser(t, {
		html: `<main><div data-widget="ToolReportList">
			<li lp-entity data-kind="report" data-key="obsolete"><button>Delete</button></li>
		</div></main>`,
	});
	const { ToolReportList } = await loadToolReportList();
	const { widget, result } = fixture(ToolReportList);
	const refresh = t.mock.method(widget.view, "_refreshHomeWidget");
	const trigger = document.querySelector("button");
	trigger.closest("[data-widget]")._lp_widget = widget;
	const captureError = t.mock.fn();
	let status = 404;
	const { DeleteModal } = await esmock.strict(
		"../../src/script/shared/modal.ts",
		{
			"../../src/script/shared/errors.ts": { captureError },
			"../../src/script/shared/request.ts": {
				request: {
					get: async (url, _params, options) => {
						assert.equal(url, "/l/delete/obsolete");
						assert.equal(options.replaceErrorPage, false);
						return { ok: false, status };
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (commit) => commit(),
			},
		},
	);
	await new DeleteModal(widget.view, trigger).init();
	assert.equal(refresh.mock.callCount(), 1);
	assert.equal(result.hidden, false);
	assert.match(result.textContent, /no longer available/);
	assert.equal(trigger.disabled, false);
	status = 500;
	await new DeleteModal(widget.view, trigger).init();
	assert.equal(refresh.mock.callCount(), 1);
	assert.match(result.textContent, /try again/i);
	assert.equal(captureError.mock.callCount(), 0);
});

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
	for (const invalid of [null, "invalid", {}, ["obsolete"], []]) {
		state.setStored(invalid);
		assert.equal(fixture(state.ToolReportList).widget.filter, "active");
	}
	// Legacy multi-select arrays migrate cleanly to a single active segment.
	state.setStored(["active", "answers"]);
	assert.equal(fixture(state.ToolReportList).widget.filter, "active");
	state.setStored(["executed"]);
	assert.equal(fixture(state.ToolReportList).widget.filter, "executed");
	state.setStored(["answers"]);
	assert.equal(fixture(state.ToolReportList).widget.filter, "answers");
	state.setStored("executed");
	assert.equal(fixture(state.ToolReportList).widget.filter, "executed");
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
	assert.equal(answer.hidden, true);
	assert.deepEqual(
		f.buttons.map((button) => button.count.textContent),
		["1", "1", "1"],
	);
	assert.equal(f.clear.hidden, true);
	for (const selection of ["active", "executed", "answers"]) {
		f.widget.filter = selection;
		f.widget._renderFilters();
		assert.equal(f.clear.hidden, selection !== "executed");
		assert.equal(f.empty.hidden, true);
		assert.deepEqual(
			f.buttons.map((button) => button.radio.checked),
			["active", "executed", "answers"].map((value) => value === selection),
		);
	}

	f.widget.filter = "executed";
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
	assert.equal(f.widget.filter, "answers");

	f.widget.filter = "executed";
	f.widget.created({ html });
	f.widget.postreconcile();
	assert.equal(f.items.filter((item) => item.dataset.key === "new").length, 1);
	assert.equal(created.hidden, false);
	assert.equal(f.widget.filter, "answers");
	assert.equal(state.getStored(), "answers");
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
	f.widget.filter = "active";
	f.widget._renderFilters();
	assert.equal(f.empty.hidden, false);
	assert.equal(f.empty.textContent, "No active proposals on this page.");

	f.widget.filter = "executed";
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
	f.widget.filter = "executed";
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

test("test_server_filtered_report_list_threads_filters_on_segment_change", async (t) => {
	createBrowser(t);
	const state = await loadToolReportList();
	const f = fixture(state.ToolReportList);
	f.widget.route = "/l/get/tools";
	f.target.dataset.serverFiltered = "true";
	f.target.dataset.totalReports = "37";
	f.buttons[0].dataset.totalCount = "0";
	f.buttons[1].dataset.totalCount = "35";
	f.buttons[2].dataset.totalCount = "2";

	// Default route requests the active segment.
	assert.equal(f.widget.route, "/l/get/tools?filters=active");
	f.widget._renderFilters();
	assert.deepEqual(
		f.buttons.map((button) => button.count.textContent),
		["0", "35", "2"],
	);
	assert.equal(f.empty.textContent, "No active proposals.");

	// Selecting executed refreshes via view._refreshHomeWidget with updated filters.
	let refreshedRoute = null;
	f.widget.view.online = true;
	f.widget.view._refreshHomeWidget = async (_component, widget) => {
		refreshedRoute = widget.route;
		return true;
	};
	const execLabel = document.createElement("label");
	execLabel.dataset.role = "report-filter";
	execLabel.dataset.filter = "executed";
	const execRadio = document.createElement("input");
	execRadio.type = "radio";
	execRadio.name = "report-filter";
	execRadio.value = "executed";
	execRadio.checked = true;
	execLabel.appendChild(execRadio);
	f.target.contains = (node) => node === execLabel || node === execRadio;
	f.widget._change({ target: execRadio });
	assert.equal(refreshedRoute, "/l/get/tools?filters=executed");
});

test("test_watched_pending_report_follows_completion_to_answers", async (t) => {
	createBrowser(t);
	const state = await loadToolReportList();
	const f = fixture(state.ToolReportList);
	const html = new DOMParser().parseFromString(
		'<ul><li lp-entity data-kind="report" data-key="ask-1" data-output-kind="proposal" data-status="pending"></li></ul>',
		"text/html",
	);
	f.widget.created({ html });
	f.widget.postreconcile();
	assert.equal(f.widget.filter, "active");

	// Inline completion transitions the watched item from proposal/pending to answer/complete.
	const item = f.items.find((entry) => entry.dataset.key === "ask-1");
	item.dataset.outputKind = "answer";
	item.dataset.status = "complete";
	f.widget.postreconcile();
	assert.equal(f.widget.filter, "answers");
	assert.equal(item.hidden, false);

	// Server-filtered completion triggers a refresh for the Answers segment when the item moves out of Active.
	const f2 = fixture(state.ToolReportList);
	f2.widget.route = "/l/get/tools";
	f2.target.dataset.serverFiltered = "true";
	f2.buttons[2].dataset.totalCount = "1";
	const origQuery = f2.target.querySelector.bind(f2.target);
	f2.target.querySelector = (selector) => {
		if (selector === "[data-role='report-filter'][data-filter='answers']") {
			return f2.buttons[2];
		}
		return origQuery(selector);
	};
	let refreshedRoute = null;
	f2.widget.view.online = true;
	f2.widget.view._refreshHomeWidget = async (_component, widget) => {
		refreshedRoute = widget.route;
		return true;
	};
	const html2 = new DOMParser().parseFromString(
		'<ul><li lp-entity data-kind="report" data-key="ask-2" data-output-kind="proposal" data-status="pending"></li></ul>',
		"text/html",
	);
	f2.widget.created({ html: html2 });
	f2.widget.postreconcile();
	assert.equal(f2.widget.filter, "active");

	// Simulate server refresh for ?filters=active where ask-2 graduated to Answers.
	f2.items.length = 0;
	f2.buttons[2].dataset.totalCount = "2";
	f2.widget.postreconcile();
	assert.equal(f2.widget.filter, "answers");
	assert.equal(refreshedRoute, "/l/get/tools?filters=answers");
});
